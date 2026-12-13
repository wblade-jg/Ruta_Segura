"""Agente 1 — Normativa (RAG con Chroma).

Implementa la Fase 1 del plan de tareas:

- lee ``base_conocimiento/*.txt`` y trocea por sección numerada (no por tamaño
  fijo), conservando documento, sección y título en el texto que se embebe;
- construye la colección persistente ``chroma_db/normativa`` con métrica
  coseno, usando embeddings de Gemini;
- expone la tool ``consultar_normativa(pregunta)`` que devuelve los fragmentos
  recuperados con su cita y el contrato JSON ``ok: bool`` del motor.

Las funciones de carga y búsqueda aceptan dependencias inyectables para poder
probarse sin red ni clave de API. La configuración común vive en
:mod:`asistente.config`.

Uso::

    python -m asistente.normativa --reconstruir
    python -m asistente.normativa --pregunta "¿Qué llevo en la mochila de emergencia?"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from langchain_core.tools import tool

from .config import (
    BASE_CONOCIMIENTO,
    CHROMA_NORMATIVA_DIR,
    COLECCION_NORMATIVA,
    TOP_K_NORMATIVA,
    ConfiguracionError,
    crear_cliente_chroma,
    crear_embeddings,
)

# ---------------------------------------------------------------------------
# Constantes del corpus
# ---------------------------------------------------------------------------
PATRON_SECCION = re.compile(r"^\s*(\d+)\.\s+(.+?)\s*$")
VERSION_CHUNKER = 1
NOMBRE_MANIFIESTO = "manifest_normativa.json"

MENSAJE_SIN_CONTEXTO = (
    "No tengo esa información. Para una emergencia real, comunícate con el "
    "ECU 911."
)
MENSAJE_RECONSTRUIR = (
    "Reconstruye la colección con: python -m asistente.normativa --reconstruir"
)
SIMILITUD_MINIMA_NORMATIVA = 0.15

# Títulos legibles de cada documento (no se modifican los .txt originales).
DOCUMENTOS = {
    "01_Protocolo_Evacuacion_Lahares.txt": "Protocolo de Evacuación ante Lahares",
    "02_Plan_Brigadas_Comunitarias.txt": "Plan de Brigadas Comunitarias",
}

DESCRIPCION_TOOL = (
    "Consulta el protocolo de evacuación y el plan de brigadas de Ruta Segura. "
    "Devuelve los fragmentos recuperados con su cita (documento, sección y "
    "título). Úsala para cualquier regla, cifra o procedimiento del ejercicio; "
    "si no hay contexto suficiente, responde exactamente 'No tengo esa "
    "información' y recomienda el ECU 911."
)


# ---------------------------------------------------------------------------
# Corpus y chunking por sección
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SeccionNormativa:
    """Una sección numerada de un documento de ``base_conocimiento``."""

    archivo: str
    documento: str
    seccion: str
    titulo: str
    texto: str
    chunk_id: str

    @property
    def cita(self) -> str:
        """Cita legible para el usuario."""
        return f"{self.documento}, sección {self.seccion} ({self.titulo})"

    def metadata(self) -> dict[str, str]:
        """Metadata que se guarda en Chroma (sin coordenadas ni datos raros)."""
        return {
            "archivo": self.archivo,
            "documento": self.documento,
            "seccion": self.seccion,
            "titulo": self.titulo,
            "chunk_id": self.chunk_id,
        }


def _slug(texto: str) -> str:
    """Convierte un nombre de archivo en un identificador corto y estable."""
    limpio = re.sub(r"[^a-z0-9]+", "_", texto.lower()).strip("_")
    return limpio


def _documento_de(archivo: Path) -> str:
    """Devuelve el título legible del documento."""
    return DOCUMENTOS.get(archivo.name, archivo.stem.replace("_", " "))


def _parsear_archivo(archivo: Path) -> list[SeccionNormativa]:
    """Trocea un documento por sus encabezados ``N. TÍTULO``."""
    lineas = archivo.read_text(encoding="utf-8").splitlines()
    documento = _documento_de(archivo)
    slug = _slug(archivo.stem)

    secciones: list[SeccionNormativa] = []
    numero: str | None = None
    titulo = ""
    cuerpo: list[str] = []

    def cerrar() -> None:
        if numero is None:
            return
        contenido = "\n".join(cuerpo).strip()
        texto = (
            f"Documento: {documento}\n"
            f"Sección {numero}. {titulo}\n\n"
            f"{contenido}"
        ).strip()
        secciones.append(
            SeccionNormativa(
                archivo=archivo.name,
                documento=documento,
                seccion=numero,
                titulo=titulo,
                texto=texto,
                chunk_id=f"{slug}_s{int(numero):02d}",
            )
        )

    for linea in lineas:
        coincidencia = PATRON_SECCION.match(linea)
        if coincidencia:
            cerrar()
            numero = coincidencia.group(1)
            titulo = coincidencia.group(2).strip()
            cuerpo = []
        elif numero is not None:
            cuerpo.append(linea)
    cerrar()
    return secciones


def cargar_secciones(base: Path | str = BASE_CONOCIMIENTO) -> list[SeccionNormativa]:
    """Carga y trocea todos los ``.txt`` de ``base_conocimiento``.

    Es una función pura sobre archivos: no usa red, Chroma ni la API key.
    """
    directorio = Path(base)
    secciones: list[SeccionNormativa] = []
    for archivo in sorted(directorio.glob("*.txt")):
        secciones.extend(_parsear_archivo(archivo))
    return secciones


def huella_corpus(secciones: Sequence[SeccionNormativa]) -> str:
    """Huella estable del corpus y del chunker para evitar reconstrucciones."""
    digest = hashlib.sha256(f"v{VERSION_CHUNKER}".encode("utf-8"))
    for seccion in secciones:
        digest.update(seccion.archivo.encode("utf-8"))
        digest.update(b"\0")
        digest.update(seccion.texto.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _documentos(secciones: Sequence[SeccionNormativa]) -> list[Any]:
    """Convierte las secciones en ``Document`` de LangChain (import perezoso)."""
    from langchain_core.documents import Document

    return [
        Document(page_content=seccion.texto, metadata=seccion.metadata())
        for seccion in secciones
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
        "coleccion": COLECCION_NORMATIVA,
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
        collection_name=COLECCION_NORMATIVA,
        embedding_function=embeddings,
        client=cliente,
        collection_metadata={"hnsw:space": "cosine"},
    )


def _borrar_coleccion(cliente: Any) -> None:
    try:
        cliente.delete_collection(COLECCION_NORMATIVA)
    except Exception:  # no existía: Chroma lanza errores distintos por versión
        pass


def construir_coleccion_normativa(
    *,
    forzar: bool = False,
    embeddings: Any | None = None,
    cliente: Any | None = None,
    directorio: Path | str = CHROMA_NORMATIVA_DIR,
    secciones: Sequence[SeccionNormativa] | None = None,
) -> Any:
    """Construye (o reutiliza) la colección Chroma de normativa.

    Args:
        forzar: reconstruye aunque el corpus no haya cambiado.
        embeddings: modelo de embeddings; por defecto Gemini.
        cliente: cliente Chroma inyectable (``EphemeralClient`` en tests).
        directorio: carpeta persistente de la colección.
        secciones: corpus ya troceado (útil en tests).

    Returns:
        Un ``langchain_chroma.Chroma`` listo para consultar.
    """
    from langchain_chroma import Chroma

    corpus = list(secciones) if secciones is not None else cargar_secciones()
    if not corpus:
        raise ValueError(
            "No se encontraron secciones en base_conocimiento/*.txt. "
            "Revisa que los documentos existan."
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
    identificadores = [seccion.chunk_id for seccion in corpus]
    coleccion = Chroma.from_documents(
        documents=documentos,
        embedding=embeddings,
        ids=identificadores,
        collection_name=COLECCION_NORMATIVA,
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
        _COLECCION_ACTUAL = construir_coleccion_normativa()
    return _COLECCION_ACTUAL


def reiniciar_cache() -> None:
    """Olvida la colección en memoria (útil para pruebas y reconstrucciones)."""
    global _COLECCION_ACTUAL
    _COLECCION_ACTUAL = None


# ---------------------------------------------------------------------------
# Búsqueda y tool
# ---------------------------------------------------------------------------
def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def buscar_normativa(
    pregunta: str,
    *,
    k: int | None = None,
    coleccion: Any | None = None,
    similitud_minima: float | None = None,
) -> dict[str, Any]:
    """Recupera fragmentos de normativa con su cita.

    Nunca lanza excepciones por datos de entrada: devuelve un dict con
    ``ok: bool``. La colección se puede inyectar para pruebas.

    ``similitud_minima`` descarta fragmentos poco relevantes; si ninguno
    supera el umbral se devuelve ``sin_contexto`` para que el agente use el
    fallback del protocolo en lugar de improvisar.
    """
    texto = (pregunta or "").strip()
    if not texto:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "pregunta_vacia",
            "mensaje": "Escribe una pregunta sobre el protocolo.",
        }

    limite = int(k if k is not None else TOP_K_NORMATIVA)
    if limite < 1:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "top_k_invalido",
            "mensaje": "top_k debe ser un entero mayor o igual a 1.",
        }

    umbral = (
        SIMILITUD_MINIMA_NORMATIVA
        if similitud_minima is None
        else float(similitud_minima)
    )

    try:
        almacen = coleccion if coleccion is not None else obtener_coleccion()
        resultados = almacen.similarity_search_with_score(texto, k=limite)
    except ConfiguracionError as exc:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "configuracion",
            "mensaje": str(exc),
            "reconstruir": MENSAJE_RECONSTRUIR,
        }
    except Exception as exc:  # colección ausente, dimensión distinta, red, etc.
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "coleccion_no_disponible",
            "mensaje": (
                "No pude abrir la colección de normativa. "
                "Verifica tu GOOGLE_API_KEY y reconstruye la colección."
            ),
            "detalle": str(exc),
            "reconstruir": MENSAJE_RECONSTRUIR,
        }

    fragmentos: list[dict[str, Any]] = []
    for documento, distancia in resultados:
        metadata = dict(documento.metadata or {})
        similitud = round(
            max(0.0, min(1.0, 1.0 - float(distancia))), 4
        )
        if similitud < umbral:
            continue
        fragmentos.append(
            {
                "archivo": metadata.get("archivo", ""),
                "documento": metadata.get("documento", ""),
                "seccion": str(metadata.get("seccion", "")),
                "titulo": metadata.get("titulo", ""),
                "chunk_id": metadata.get("chunk_id", ""),
                "similitud": similitud,
                "cita": (
                    f"{metadata.get('documento', '')}, "
                    f"sección {metadata.get('seccion', '')} "
                    f"({metadata.get('titulo', '')})"
                ),
                "texto": documento.page_content,
            }
        )

    if not fragmentos:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "sin_contexto",
            "pregunta": texto,
            "similitud_minima": umbral,
            "mensaje": MENSAJE_SIN_CONTEXTO,
        }

    return {
        "ok": True,
        "tool": "consultar_normativa",
        "pregunta": texto,
        "top_k": limite,
        "similitud_minima": umbral,
        "fragmentos": fragmentos,
        "citas": [fragmento["cita"] for fragmento in fragmentos],
        "instruccion": (
            "Responde solo con estos fragmentos y cita el documento y la "
            "sección. Si no responden la pregunta, di exactamente: "
            "'No tengo esa información' y recomienda el ECU 911."
        ),
    }


def consultar_normativa_texto(pregunta: str) -> str:
    """Implementación de la tool: siempre devuelve JSON compacto (``str``)."""
    return _json(buscar_normativa(pregunta))


consultar_normativa = tool("consultar_normativa", description=DESCRIPCION_TOOL)(
    consultar_normativa_texto
)

TOOLS_NORMATIVA = (consultar_normativa,)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cli(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m asistente.normativa",
        description="Colección Chroma y tool del agente de Normativa.",
    )
    parser.add_argument(
        "--reconstruir",
        action="store_true",
        help="reconstruye la colección desde base_conocimiento/*.txt",
    )
    parser.add_argument(
        "--pregunta",
        metavar="TEXTO",
        help="consulta la colección y muestra los fragmentos con su cita",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=TOP_K_NORMATIVA,
        help=f"número de fragmentos a recuperar (por defecto {TOP_K_NORMATIVA})",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.reconstruir and not args.pregunta:
        parser.print_help()
        return 0

    if args.reconstruir:
        try:
            reiniciar_cache()
            coleccion = construir_coleccion_normativa(forzar=True)
        except ConfiguracionError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo construir la colección: {exc}", file=sys.stderr)
            return 1
        total = coleccion._collection.count()
        print(
            f"Colección '{COLECCION_NORMATIVA}' reconstruida con {total} "
            f"fragmentos en {CHROMA_NORMATIVA_DIR}."
        )

    if args.pregunta:
        try:
            reiniciar_cache()
            coleccion = obtener_coleccion()
            resultado = buscar_normativa(
                args.pregunta, k=args.k, coleccion=coleccion
            )
        except ConfiguracionError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo consultar la colección: {exc}", file=sys.stderr)
            return 1

        if not resultado.get("ok"):
            print(resultado.get("mensaje", resultado))
            return 0 if resultado.get("error") == "sin_contexto" else 1
        print(f"Pregunta: {resultado['pregunta']}")
        for fragmento in resultado["fragmentos"]:
            print(
                f"- [{fragmento['similitud']:.4f}] {fragmento['cita']} "
                f"({fragmento['archivo']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


__all__ = [
    "DESCRIPCION_TOOL",
    "MENSAJE_SIN_CONTEXTO",
    "SIMILITUD_MINIMA_NORMATIVA",
    "TOOLS_NORMATIVA",
    "SeccionNormativa",
    "buscar_normativa",
    "cargar_secciones",
    "construir_coleccion_normativa",
    "consultar_normativa",
    "consultar_normativa_texto",
    "huella_corpus",
    "obtener_coleccion",
    "reiniciar_cache",
]
