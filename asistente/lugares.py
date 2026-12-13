"""Agente 2 — Lugares (Chroma desde las 30 fichas).

- parsea ``datos_mapa/fichas_puntos_seguros.txt`` reutilizando el lector del
  motor y crea **un chunk por ficha**;
- guarda ``lat``/``lon`` en la metadata, nunca en el texto que se embebe;
- construye la colección persistente ``chroma_db/lugares`` con métrica coseno;
- expone la tool ``buscar_lugar(texto)`` con candidatos, similitud y
  desambiguación;
- ofrece un índice conservador para la cascada del ``Geocoder``: solo resuelve
  por Chroma cuando la consulta respeta el nombre del lugar, para no confundir
  ``Mercado de Conocoto`` con un parque de Conocoto.

La configuración común vive en :mod:`asistente.config`. Las funciones aceptan
dependencias inyectables para probarse sin red ni clave de API.

Uso::

    python -m asistente.lugares --reconstruir
    python -m asistente.lugares --buscar "Parque La Moya"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from langchain_core.tools import tool

from ruta_segura.core import AMBIGUEDAD_METROS, leer_fichas_puntos_seguros
from ruta_segura.geocoding import ChromaPlaceIndex, normalizar

from .config import (
    CHROMA_LUGARES_DIR,
    COLECCION_LUGARES,
    FICHAS_PUNTOS_SEGUROS,
    TOP_K_LUGARES,
    ConfiguracionError,
    crear_cliente_chroma,
    crear_embeddings,
)

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
VERSION_CHUNKER = 1
NOMBRE_MANIFIESTO = "manifest_lugares.json"
SIMILITUD_MINIMA = 0.20
UMBRAL_EMPATE = 0.04

MENSAJE_RECONSTRUIR = (
    "Reconstruye la colección con: python -m asistente.lugares --reconstruir"
)

DESCRIPCION_TOOL = (
    "Busca puntos seguros y lugares del Valle de los Chillos en la colección "
    "de fichas. Devuelve el ID, nombre, dirección, capacidad, latitud, "
    "longitud y similitud de cada candidato. Si dos resultados son parecidos, "
    "devuelve necesita_desambiguacion=true y debes preguntar al usuario cuál "
    "elige; nunca inventes un lugar ni sus coordenadas."
)

# Artículos y palabras de relleno que no distinguen un lugar de otro.
_PALABRAS_GENERICAS = frozenset(
    {
        "a",
        "al",
        "de",
        "del",
        "e",
        "el",
        "en",
        "la",
        "las",
        "los",
        "para",
        "por",
        "con",
        "sin",
        "y",
        "punto",
        "seguro",
        "concentracion",
        "parque",
        "lugar",
        "cerca",
    }
)


# ---------------------------------------------------------------------------
# Modelo de ficha
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FichaLugar:
    """Una ficha de punto seguro, sin coordenadas en el texto embebido."""

    id: str
    nombre: str
    tipo: str
    direccion: str
    capacidad: int
    lat: float
    lon: float
    archivo: str

    @property
    def texto(self) -> str:
        """Texto que se embebe: identificador, nombre, tipo y dirección."""
        lineas = [
            f"Ficha {self.id}",
            f"Nombre: {self.nombre}",
            f"Tipo: {self.tipo}",
            f"Dirección: {self.direccion}",
            f"Capacidad (personas): {self.capacidad}",
        ]
        return "\n".join(lineas)

    @property
    def cita(self) -> str:
        """Cita corta y legible para el usuario."""
        if self.direccion:
            return f"{self.id} — {self.nombre} ({self.direccion})"
        return f"{self.id} — {self.nombre}"

    def metadata(self) -> dict[str, Any]:
        """Metadata de Chroma; aquí sí viven las coordenadas."""
        return {
            "id": self.id,
            "nombre": self.nombre,
            "direccion": self.direccion,
            "capacidad": int(self.capacidad),
            "tipo": self.tipo,
            "lat": float(self.lat),
            "lon": float(self.lon),
            "archivo": self.archivo,
        }


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------
def cargar_fichas(ruta: Path | str = FICHAS_PUNTOS_SEGUROS) -> list[FichaLugar]:
    """Carga las fichas de puntos seguros como una lista de :class:`FichaLugar`.

    Reutiliza :func:`ruta_segura.core.leer_fichas_puntos_seguros` para no
    duplicar el parser del motor. Es una función pura sobre archivos: no usa
    red, Chroma ni la API key.
    """
    origen = Path(ruta)
    puntos = leer_fichas_puntos_seguros(origen)
    return [
        FichaLugar(
            id=punto.id,
            nombre=punto.nombre,
            tipo=punto.tipo,
            direccion=punto.direccion,
            capacidad=int(punto.capacidad),
            lat=float(punto.lat),
            lon=float(punto.lon),
            archivo=origen.name,
        )
        for punto in puntos
    ]


def huella_corpus(fichas: Sequence[FichaLugar]) -> str:
    """Huella estable del corpus y del chunker para evitar reconstrucciones."""
    digest = hashlib.sha256(f"v{VERSION_CHUNKER}".encode("utf-8"))
    for ficha in fichas:
        digest.update(ficha.id.encode("utf-8"))
        digest.update(b"\0")
        digest.update(ficha.texto.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _documentos(fichas: Sequence[FichaLugar]) -> list[Any]:
    """Convierte las fichas en ``Document`` de LangChain (import perezoso)."""
    from langchain_core.documents import Document

    return [
        Document(page_content=ficha.texto, metadata=ficha.metadata())
        for ficha in fichas
    ]


# ---------------------------------------------------------------------------
# Colección Chroma
# ---------------------------------------------------------------------------
def _ruta_manifiesto(directorio: Path | str) -> Path:
    return Path(directorio) / NOMBRE_MANIFIESTO


def _leer_manifiesto(directorio: Path | str) -> dict[str, Any]:
    ruta = _ruta_manifiesto(directorio)
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _guardar_manifiesto(
    directorio: Path | str, huella: str, total: int, modelo: str
) -> None:
    ruta = _ruta_manifiesto(directorio)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    datos = {
        "version_chunker": VERSION_CHUNKER,
        "huella": huella,
        "total": total,
        "coleccion": COLECCION_LUGARES,
        "metrica": "cosine",
        "modelo_embeddings": modelo,
    }
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _modelo_embeddings(embeddings: Any) -> str:
    """Identifica el modelo de embeddings para invalidar colecciones obsoletas."""
    return str(getattr(embeddings, "model", type(embeddings).__name__))


def _abrir_coleccion(cliente: Any, embeddings: Any) -> Any:
    """Abre la colección existente (o la crea vacía) con métrica coseno."""
    from langchain_chroma import Chroma

    return Chroma(
        collection_name=COLECCION_LUGARES,
        embedding_function=embeddings,
        client=cliente,
        collection_metadata={"hnsw:space": "cosine"},
    )


def _borrar_coleccion(cliente: Any) -> None:
    try:
        cliente.delete_collection(COLECCION_LUGARES)
    except Exception:  # no existía: Chroma lanza errores distintos por versión
        pass


def construir_coleccion_lugares(
    *,
    forzar: bool = False,
    embeddings: Any | None = None,
    cliente: Any | None = None,
    directorio: Path | str = CHROMA_LUGARES_DIR,
    fichas: Sequence[FichaLugar] | None = None,
) -> Any:
    """Construye (o reutiliza) la colección Chroma de lugares.

    Args:
        forzar: reconstruye aunque el corpus no haya cambiado.
        embeddings: modelo de embeddings; por defecto Gemini.
        cliente: cliente Chroma inyectable (``EphemeralClient`` en tests).
        directorio: carpeta persistente de la colección.
        fichas: corpus ya cargado (útil en pruebas).

    Returns:
        Un ``langchain_chroma.Chroma`` listo para consultar.
    """
    from langchain_chroma import Chroma

    corpus = list(fichas) if fichas is not None else cargar_fichas()
    if not corpus:
        raise ValueError(
            "No se encontraron fichas en datos_mapa/fichas_puntos_seguros.txt. "
            "Revisa que el archivo exista."
        )

    if embeddings is None:
        embeddings = crear_embeddings()

    propio = cliente is None
    if propio:
        cliente = crear_cliente_chroma(directorio)
        manifiesto = _leer_manifiesto(directorio)
        modelo = _modelo_embeddings(embeddings)
        if (
            not forzar
            and manifiesto.get("huella") == huella_corpus(corpus)
            and manifiesto.get("modelo_embeddings") == modelo
        ):
            existente = _abrir_coleccion(cliente, embeddings)
            if existente._collection.count() == len(corpus):
                return existente

    _borrar_coleccion(cliente)
    documentos = _documentos(corpus)
    identificadores = [ficha.id for ficha in corpus]
    coleccion = Chroma.from_documents(
        documents=documentos,
        embedding=embeddings,
        ids=identificadores,
        collection_name=COLECCION_LUGARES,
        client=cliente,
        collection_metadata={"hnsw:space": "cosine"},
    )
    if propio:
        _guardar_manifiesto(
            directorio,
            huella_corpus(corpus),
            len(corpus),
            _modelo_embeddings(embeddings),
        )
    return coleccion


_COLECCION_ACTUAL: Any | None = None


def obtener_coleccion(*, recargar: bool = False) -> Any:
    """Devuelve la colección persistente, construyéndola la primera vez."""
    global _COLECCION_ACTUAL
    if _COLECCION_ACTUAL is None or recargar:
        _COLECCION_ACTUAL = construir_coleccion_lugares()
    return _COLECCION_ACTUAL


def reiniciar_cache() -> None:
    """Olvida la colección en memoria (útil para pruebas y reconstrucciones)."""
    global _COLECCION_ACTUAL
    _COLECCION_ACTUAL = None


# ---------------------------------------------------------------------------
# Búsqueda y desambiguación
# ---------------------------------------------------------------------------
def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _error(code: str, mensaje: str, **extra: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": "buscar_lugar",
        "error": code,
        "mensaje": mensaje,
        **extra,
    }


def _distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia haversine aproximada en metros."""
    radio = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radio * math.asin(min(1.0, math.sqrt(a)))


def _candidato(documento: Any, distancia: float) -> dict[str, Any]:
    metadata = dict(documento.metadata or {})
    similitud = round(max(0.0, min(1.0, 1.0 - float(distancia))), 4)
    return {
        "id": str(metadata.get("id", "")),
        "nombre": str(metadata.get("nombre", "")),
        "direccion": str(metadata.get("direccion", "")),
        "capacidad": int(metadata.get("capacidad", 0) or 0),
        "tipo": str(metadata.get("tipo", "")),
        "lat": float(metadata.get("lat", 0.0) or 0.0),
        "lon": float(metadata.get("lon", 0.0) or 0.0),
        "similitud": similitud,
    }


def _necesita_desambiguacion(candidatos: Sequence[dict[str, Any]]) -> bool:
    """True si los dos mejores candidatos empatan y están lejos entre sí."""
    if len(candidatos) < 2:
        return False
    primero, segundo = candidatos[0], candidatos[1]
    if primero["similitud"] - segundo["similitud"] > UMBRAL_EMPATE:
        return False
    return _distancia_m(
        primero["lat"], primero["lon"], segundo["lat"], segundo["lon"]
    ) > AMBIGUEDAD_METROS


def buscar_lugar_datos(
    texto: str,
    *,
    k: int | None = None,
    coleccion: Any | None = None,
    min_similitud: float = SIMILITUD_MINIMA,
) -> dict[str, Any]:
    """Recupera lugares con su similitud y detecta ambigüedad.

    Nunca lanza excepciones por datos de entrada: devuelve un dict con
    ``ok: bool``. La colección se puede inyectar para pruebas.
    """
    consulta = (texto or "").strip()
    if not consulta:
        return _error(
            "texto_vacio",
            "Indica el nombre o la dirección del lugar que buscas.",
        )

    limite = int(k if k is not None else TOP_K_LUGARES)
    if limite < 1:
        return _error(
            "top_k_invalido",
            "top_k debe ser un entero mayor o igual a 1.",
        )

    try:
        almacen = coleccion if coleccion is not None else obtener_coleccion()
        resultados = almacen.similarity_search_with_score(consulta, k=limite)
    except ConfiguracionError as exc:
        return _error(
            "configuracion",
            str(exc),
            reconstruir=MENSAJE_RECONSTRUIR,
        )
    except Exception as exc:  # colección ausente, dimensión distinta, red, etc.
        return _error(
            "coleccion_no_disponible",
            "No pude abrir la colección de lugares. Verifica tu GOOGLE_API_KEY "
            "y reconstruye la colección.",
            detalle=str(exc),
            reconstruir=MENSAJE_RECONSTRUIR,
        )

    candidatos = [
        _candidato(documento, distancia) for documento, distancia in resultados
    ]
    candidatos.sort(key=lambda candidato: candidato["similitud"], reverse=True)
    candidatos = [
        candidato
        for candidato in candidatos
        if candidato["similitud"] >= float(min_similitud)
    ]

    if not candidatos:
        return _error(
            "sin_coincidencias",
            "No encontré un lugar suficientemente parecido a "
            f"«{consulta}». Pide una referencia más específica; no se "
            "inventaron coordenadas.",
            consulta=consulta,
        )

    for candidato in candidatos:
        candidato["cita"] = (
            f"{candidato['id']} — {candidato['nombre']} "
            f"({candidato['direccion']})"
            if candidato["direccion"]
            else f"{candidato['id']} — {candidato['nombre']}"
        )

    necesita = _necesita_desambiguacion(candidatos)
    if necesita:
        mensaje = (
            f"Encontré varios lugares parecidos para «{consulta}». "
            "¿A cuál te refieres? No se calculó ninguna ruta hasta confirmar."
        )
    else:
        mensaje = (
            f"Mejor coincidencia: {candidatos[0]['id']} — "
            f"{candidatos[0]['nombre']}."
        )

    return {
        "ok": True,
        "tool": "buscar_lugar",
        "consulta": consulta,
        "top_k": limite,
        "necesita_desambiguacion": necesita,
        "lugar": None if necesita else candidatos[0],
        "candidatos": candidatos,
        "mensaje": mensaje,
        "instruccion": (
            "Usa solo estos datos. Si necesita_desambiguacion es true, pide al "
            "usuario que elija entre los candidatos. No inventes lugares ni "
            "coordenadas."
        ),
    }


def buscar_lugar_texto(texto: str) -> str:
    """Implementación de la tool: siempre devuelve JSON compacto (``str``)."""
    return _json(buscar_lugar_datos(texto))


buscar_lugar = tool("buscar_lugar", description=DESCRIPCION_TOOL)(buscar_lugar_texto)

TOOLS_LUGARES = (buscar_lugar,)


# ---------------------------------------------------------------------------
# Índice conservador para la cascada del Geocoder
# ---------------------------------------------------------------------------
def _tokens_distintivos(texto: str) -> set[str]:
    """Tokens que sirven para confirmar que un lugar es el buscado."""
    tokens = {
        token
        for token in normalizar(texto).split()
        if len(token) >= 3 and token not in _PALABRAS_GENERICAS
    }
    return tokens


def _soporte_lexico(texto: str, candidato: dict[str, Any]) -> bool:
    """Confirma que el nombre del candidato contiene los tokens de la consulta.

    Evita que una consulta como ``Mercado de Conocoto`` se resuelva como
    ``Parque La Moya`` solo porque comparten el sector. Si la consulta no tiene
    tokens distintivos, se acepta el candidato semántico.
    """
    tokens = _tokens_distintivos(texto)
    if not tokens:
        return True
    nombre = set(normalizar(str(candidato.get("nombre", ""))).split())
    return tokens <= nombre


class IndiceLugaresParaRutas(ChromaPlaceIndex):
    """``ChromaPlaceIndex`` que exige respaldo léxico en el nombre.

    La cascada del ``Geocoder`` consulta este índice antes del catálogo local.
    El filtro conservador mantiene el catálogo como fuente para direcciones de
    partida que no son puntos seguros (Mercado de Conocoto, San Rafael, ...).
    """

    def buscar(self, texto: str) -> list[dict[str, Any]]:
        candidatos = super().buscar(texto)
        return [
            candidato
            for candidato in candidatos
            if _soporte_lexico(texto, candidato)
        ]


def indice_lugares(
    *,
    coleccion: Any | None = None,
    min_similarity: float = 0.45,
) -> ChromaPlaceIndex:
    """Devuelve un índice de lugares listo para ``Geocoder(place_index=...)``.

    Acepta un ``langchain_chroma.Chroma`` o una colección cruda de Chroma y
    siempre entrega a ``ChromaPlaceIndex`` la colección que sabe responder
    ``query``.
    """
    almacen = coleccion if coleccion is not None else obtener_coleccion()
    crudo = getattr(almacen, "_collection", almacen)
    return IndiceLugaresParaRutas(crudo, min_similarity=min_similarity)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cli(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m asistente.lugares",
        description="Colección Chroma y tool del agente de Lugares.",
    )
    parser.add_argument(
        "--reconstruir",
        action="store_true",
        help="reconstruye la colección desde datos_mapa/fichas_puntos_seguros.txt",
    )
    parser.add_argument(
        "--buscar",
        metavar="TEXTO",
        help="consulta la colección y muestra los candidatos con su similitud",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=TOP_K_LUGARES,
        help=f"número de candidatos a recuperar (por defecto {TOP_K_LUGARES})",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.reconstruir and not args.buscar:
        parser.print_help()
        return 0

    if args.reconstruir:
        try:
            reiniciar_cache()
            coleccion = construir_coleccion_lugares(forzar=True)
        except ConfiguracionError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo construir la colección: {exc}", file=sys.stderr)
            return 1
        total = coleccion._collection.count()
        print(
            f"Colección '{COLECCION_LUGARES}' reconstruida con {total} fichas "
            f"en {CHROMA_LUGARES_DIR}."
        )

    if args.buscar:
        try:
            reiniciar_cache()
            coleccion = obtener_coleccion()
            resultado = buscar_lugar_datos(
                args.buscar, k=args.k, coleccion=coleccion
            )
        except ConfiguracionError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo consultar la colección: {exc}", file=sys.stderr)
            return 1

        if not resultado.get("ok"):
            print(resultado.get("mensaje", resultado))
            return 0 if resultado.get("error") == "sin_coincidencias" else 1

        if resultado["necesita_desambiguacion"]:
            print(f"Ambigüedad: {resultado['mensaje']}")
        for candidato in resultado["candidatos"]:
            print(
                f"- [{candidato['similitud']:.4f}] {candidato['cita']} "
                f"({candidato['lat']:.6f}, {candidato['lon']:.6f}, "
                f"capacidad {candidato['capacidad']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


__all__ = [
    "DESCRIPCION_TOOL",
    "FichaLugar",
    "IndiceLugaresParaRutas",
    "SIMILITUD_MINIMA",
    "TOOLS_LUGARES",
    "buscar_lugar",
    "buscar_lugar_datos",
    "buscar_lugar_texto",
    "cargar_fichas",
    "construir_coleccion_lugares",
    "huella_corpus",
    "indice_lugares",
    "obtener_coleccion",
    "reiniciar_cache",
]
