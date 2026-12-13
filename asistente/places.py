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

    python -m asistente.places --rebuild
    python -m asistente.places --search "Parque La Moya"
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from langchain_core.tools import tool

from ruta_segura.core import (
    AMBIGUITY_METERS,
    compact_json,
    haversine_distance_m,
    normalize_text,
    read_safe_point_sheets,
    tool_error,
)
from ruta_segura.geocoding import ChromaPlaceIndex

from .chroma_utils import ChromaSpec, CollectionCache, build_collection
from .config import (
    CHROMA_PLACES_DIR,
    PLACES_COLLECTION,
    SAFE_POINT_SHEETS_PATH,
    TOP_K_PLACES,
    ConfigurationError,
)

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
CHUNKER_VERSION = 1
MANIFEST_FILENAME = "manifest_lugares.json"
MIN_SIMILARITY = 0.20
TIE_THRESHOLD = 0.04

REBUILD_MESSAGE = (
    "Reconstruye la colección con: python -m asistente.places --rebuild"
)

TOOL_DESCRIPTION = (
    "Busca puntos seguros y albergues del Valle de los Chillos en la colección "
    "de fichas oficiales (no sirve para geocodificar direcciones o puntos de "
    "partida del usuario; para eso usa ruta_evacuacion). Devuelve el ID, "
    "nombre, dirección, capacidad, latitud, longitud y similitud de cada "
    "candidato. Si dos resultados son parecidos, devuelve "
    "necesita_desambiguacion=true y debes preguntar al usuario cuál elige; nunca "
    "inventes un lugar ni sus coordenadas."
)

# Artículos y palabras de relleno que no distinguen un lugar de otro.
_GENERIC_WORDS = frozenset(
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
class PlaceSheet:
    """Una ficha de punto seguro, sin coordenadas en el texto embebido."""

    id: str
    name: str
    place_type: str
    address: str
    capacity: int
    lat: float
    lon: float
    file_name: str

    @property
    def text(self) -> str:
        """Texto que se embebe: identificador, nombre, tipo y dirección."""
        lines = [
            f"Ficha {self.id}",
            f"Nombre: {self.name}",
            f"Tipo: {self.place_type}",
            f"Dirección: {self.address}",
            f"Capacidad (personas): {self.capacity}",
        ]
        return "\n".join(lines)

    @property
    def citation(self) -> str:
        """Cita corta y legible para el usuario."""
        if self.address:
            return f"{self.id} — {self.name} ({self.address})"
        return f"{self.id} — {self.name}"

    def metadata(self) -> dict[str, Any]:
        """Metadata de Chroma; aquí sí viven las coordenadas."""
        return {
            "id": self.id,
            "nombre": self.name,
            "direccion": self.address,
            "capacidad": int(self.capacity),
            "tipo": self.place_type,
            "lat": float(self.lat),
            "lon": float(self.lon),
            "archivo": self.file_name,
        }


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------
def load_place_sheets(
    file_path: Path | str = SAFE_POINT_SHEETS_PATH,
) -> list[PlaceSheet]:
    """Carga las fichas de puntos seguros como una lista de :class:`PlaceSheet`.

    Reutiliza :func:`ruta_segura.core.leer_fichas_puntos_seguros` para no
    duplicar el parser del motor. Es una función pura sobre archivos: no usa
    red, Chroma ni la API key.
    """
    source_path = Path(file_path)
    points = read_safe_point_sheets(source_path)
    return [
        PlaceSheet(
            id=point.id,
            name=point.name,
            place_type=point.point_type,
            address=point.address,
            capacity=int(point.capacity),
            lat=float(point.lat),
            lon=float(point.lon),
            file_name=source_path.name,
        )
        for point in points
    ]


def compute_corpus_fingerprint(sheets: Sequence[PlaceSheet]) -> str:
    """Huella estable del corpus y del chunker para evitar reconstrucciones."""
    digest = hashlib.sha256(f"v{CHUNKER_VERSION}".encode("utf-8"))
    for sheet in sheets:
        digest.update(sheet.id.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sheet.text.encode("utf-8"))
        digest.update(b"\0")
        digest.update(f"{sheet.lat:.6f},{sheet.lon:.6f}".encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _build_documents(sheets: Sequence[PlaceSheet]) -> list[Any]:
    """Convierte las fichas en ``Document`` de LangChain (import perezoso)."""
    from langchain_core.documents import Document

    return [
        Document(page_content=sheet.text, metadata=sheet.metadata())
        for sheet in sheets
    ]


# ---------------------------------------------------------------------------
# Colección Chroma
# ---------------------------------------------------------------------------
_SPEC = ChromaSpec(PLACES_COLLECTION, MANIFEST_FILENAME, CHUNKER_VERSION)
_CACHE = CollectionCache()


def build_places_collection(
    *,
    force: bool = False,
    embeddings: Any | None = None,
    client: Any | None = None,
    directory: Path | str = CHROMA_PLACES_DIR,
    sheets: Sequence[PlaceSheet] | None = None,
) -> Any:
    """Construye (o reutiliza) la colección Chroma de lugares.

    Args:
        force: reconstruye aunque el corpus no haya cambiado.
        embeddings: modelo de embeddings; por defecto Gemini.
        client: cliente Chroma inyectable (``EphemeralClient`` en tests).
        directory: carpeta persistente de la colección.
        sheets: corpus ya cargado (útil en pruebas).

    Returns:
        Un ``langchain_chroma.Chroma`` listo para consultar.
    """
    corpus = list(sheets) if sheets is not None else load_place_sheets()
    return build_collection(
        spec=_SPEC,
        corpus=corpus,
        ids=[sheet.id for sheet in corpus],
        documents=lambda: _build_documents(corpus),
        fingerprint=compute_corpus_fingerprint(corpus),
        empty_message=(
            "No se encontraron fichas en datos_mapa/fichas_puntos_seguros.txt. "
            "Revisa que el archivo exista."
        ),
        force=force,
        embeddings=embeddings,
        client=client,
        directory=directory,
    )


def get_collection(*, reload: bool = False) -> Any:
    """Devuelve la colección persistente, construyéndola la primera vez."""
    return _CACHE.get(build_places_collection, reload=reload)


def reset_cache() -> None:
    """Olvida la colección en memoria (útil para pruebas y reconstrucciones)."""
    _CACHE.reset()


# ---------------------------------------------------------------------------
# Búsqueda y desambiguación
# ---------------------------------------------------------------------------
def _tool_error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    """Construye un payload de error estándar para la tool de lugares."""
    return tool_error("buscar_lugar", code, message, **extra)


def _format_candidate(document: Any, distance: float) -> dict[str, Any]:
    """Convierte un resultado de Chroma en diccionario de candidato."""
    metadata = dict(document.metadata or {})
    similarity = round(max(0.0, min(1.0, 1.0 - float(distance))), 4)
    return {
        "id": str(metadata.get("id", "")),
        "nombre": str(metadata.get("nombre", "")),
        "direccion": str(metadata.get("direccion", "")),
        "capacidad": int(metadata.get("capacidad", 0) or 0),
        "tipo": str(metadata.get("tipo", "")),
        "lat": float(metadata.get("lat", 0.0) or 0.0),
        "lon": float(metadata.get("lon", 0.0) or 0.0),
        "similitud": similarity,
    }


def _needs_disambiguation(candidates: Sequence[dict[str, Any]]) -> bool:
    """True si los dos mejores candidatos empatan y están lejos entre sí."""
    if len(candidates) < 2:
        return False
    first, second = candidates[0], candidates[1]
    if first["similitud"] - second["similitud"] > TIE_THRESHOLD:
        return False
    return (
        haversine_distance_m(first["lat"], first["lon"], second["lat"], second["lon"])
        > AMBIGUITY_METERS
    )


def search_place_data(
    query: str,
    *,
    k: int | None = None,
    collection: Any | None = None,
    min_similarity: float = MIN_SIMILARITY,
) -> dict[str, Any]:
    """Recupera lugares con su similitud y detecta ambigüedad.

    Nunca lanza excepciones por datos de entrada: devuelve un dict con
    ``ok: bool``. La colección se puede inyectar para pruebas.
    """
    clean_query = (query or "").strip()
    if not clean_query:
        return _tool_error(
            "texto_vacio",
            "Indica el nombre o la dirección del lugar que buscas.",
        )

    try:
        limit = int(k if k is not None else TOP_K_PLACES)
    except (TypeError, ValueError):
        return _tool_error(
            "top_k_invalido",
            "top_k debe ser un entero mayor o igual a 1.",
        )
    if limit < 1:
        return _tool_error(
            "top_k_invalido",
            "top_k debe ser un entero mayor o igual a 1.",
        )

    try:
        store = collection if collection is not None else get_collection()
        results = store.similarity_search_with_score(clean_query, k=limit)
    except ConfigurationError as exc:
        return _tool_error(
            "configuracion",
            str(exc),
            reconstruir=REBUILD_MESSAGE,
        )
    except Exception as exc:  # colección ausente, dimensión distinta, red, etc.
        return _tool_error(
            "coleccion_no_disponible",
            "No pude abrir la colección de lugares. Verifica tu GOOGLE_API_KEY "
            "y reconstruye la colección.",
            detalle=str(exc),
            reconstruir=REBUILD_MESSAGE,
        )

    candidates = [
        _format_candidate(document, distance) for document, distance in results
    ]
    candidates.sort(key=lambda candidate: candidate["similitud"], reverse=True)
    candidates = [
        candidate
        for candidate in candidates
        if candidate["similitud"] >= float(min_similarity)
    ]

    if not candidates:
        return _tool_error(
            "sin_coincidencias",
            "No encontré un lugar suficientemente parecido a "
            f"«{clean_query}». Pide una referencia más específica; no se "
            "inventaron coordenadas.",
            consulta=clean_query,
        )

    for candidate in candidates:
        candidate["cita"] = (
            f"{candidate['id']} — {candidate['nombre']} "
            f"({candidate['direccion']})"
            if candidate["direccion"]
            else f"{candidate['id']} — {candidate['nombre']}"
        )

    needs_disambiguation = _needs_disambiguation(candidates)
    if needs_disambiguation:
        message = (
            f"Encontré varios lugares parecidos para «{clean_query}». "
            "¿A cuál te refieres? No se calculó ninguna ruta hasta confirmar."
        )
    else:
        message = (
            f"Mejor coincidencia: {candidates[0]['id']} — "
            f"{candidates[0]['nombre']}."
        )

    return {
        "ok": True,
        "tool": "buscar_lugar",
        "consulta": clean_query,
        "top_k": limit,
        "necesita_desambiguacion": needs_disambiguation,
        "lugar": None if needs_disambiguation else candidates[0],
        "candidatos": candidates,
        "mensaje": message,
        "instruccion": (
            "Usa solo estos datos. Si necesita_desambiguacion es true, pide al "
            "usuario que elija entre los candidatos. No inventes lugares ni "
            "coordenadas."
        ),
    }


def search_place_text(texto: str) -> str:
    """Implementación de la tool: siempre devuelve JSON compacto (``str``)."""
    return compact_json(search_place_data(texto))


search_place_tool = tool("buscar_lugar", description=TOOL_DESCRIPTION)(
    search_place_text
)

PLACE_TOOLS = (search_place_tool,)


# ---------------------------------------------------------------------------
# Índice conservador para la cascada del Geocoder
# ---------------------------------------------------------------------------
def _distinctive_tokens(text: str) -> set[str]:
    """Tokens que sirven para confirmar que un lugar es el buscado."""
    return {
        token
        for token in normalize_text(text).split()
        if len(token) >= 3 and token not in _GENERIC_WORDS
    }


def _has_lexical_support(text: str, candidate: dict[str, Any]) -> bool:
    """Confirma que el nombre del candidato contiene los tokens de la consulta.

    Evita que una consulta como ``Mercado de Conocoto`` se resuelva como
    ``Parque La Moya`` solo porque comparten el sector. Si la consulta no tiene
    tokens distintivos, se acepta el candidato semántico.
    """
    tokens = _distinctive_tokens(text)
    if not tokens:
        return True
    candidate_name_tokens = set(
        normalize_text(str(candidate.get("nombre", ""))).split()
    )
    return tokens <= candidate_name_tokens


class RoutesPlaceIndex(ChromaPlaceIndex):
    """``ChromaPlaceIndex`` que exige respaldo léxico en el nombre.

    La cascada del ``Geocoder`` consulta este índice antes del catálogo local.
    El filtro conservador mantiene el catálogo como fuente para direcciones de
    partida que no son puntos seguros (Mercado de Conocoto, San Rafael, ...).
    """

    def search(self, text: str) -> list[dict[str, Any]]:
        """Filtra los candidatos de Chroma exigiendo respaldo léxico."""
        candidates = super().search(text)
        return [
            candidate
            for candidate in candidates
            if _has_lexical_support(text, candidate)
        ]


def get_places_index(
    *,
    collection: Any | None = None,
    min_similarity: float = 0.45,
) -> ChromaPlaceIndex:
    """Devuelve un índice de lugares listo para ``Geocoder(place_index=...)``.

    Conserva el objeto ``langchain_chroma.Chroma`` (cuando tiene
    ``similarity_search_with_score``) para usar los mismos embeddings Gemini con
    los que se construyó la colección; también acepta colecciones crudas de
    Chroma o mocks con ``query()``.
    """
    store = collection if collection is not None else get_collection()
    if hasattr(store, "similarity_search_with_score"):
        return RoutesPlaceIndex(store, min_similarity=min_similarity)
    raw_collection = getattr(store, "_collection", store)
    return RoutesPlaceIndex(raw_collection, min_similarity=min_similarity)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cli(argv: Iterable[str] | None = None) -> int:
    """Punto de entrada CLI para reconstruir o consultar lugares."""
    parser = argparse.ArgumentParser(
        prog="python -m asistente.places",
        description="Colección Chroma y tool del agente de Lugares.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="reconstruye la colección desde datos_mapa/fichas_puntos_seguros.txt",
    )
    parser.add_argument(
        "--search",
        metavar="TEXTO",
        help="consulta la colección y muestra los candidatos con su similitud",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=TOP_K_PLACES,
        help=f"número de candidatos a recuperar (por defecto {TOP_K_PLACES})",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.rebuild and not args.search:
        parser.print_help()
        return 0

    if args.rebuild:
        try:
            reset_cache()
            collection = build_places_collection(force=True)
        except ConfigurationError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo construir la colección: {exc}", file=sys.stderr)
            return 1
        total = collection._collection.count()
        print(
            f"Colección '{PLACES_COLLECTION}' reconstruida con {total} fichas "
            f"en {CHROMA_PLACES_DIR}."
        )

    if args.search:
        try:
            reset_cache()
            collection = get_collection()
            result = search_place_data(
                args.search, k=args.k, collection=collection
            )
        except ConfigurationError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo consultar la colección: {exc}", file=sys.stderr)
            return 1

        if not result.get("ok"):
            print(result.get("mensaje", result))
            return 0 if result.get("error") == "sin_coincidencias" else 1

        if result["necesita_desambiguacion"]:
            print(f"Ambigüedad: {result['mensaje']}")
        for candidate in result["candidatos"]:
            print(
                f"- [{candidate['similitud']:.4f}] {candidate['cita']} "
                f"({candidate['lat']:.6f}, {candidate['lon']:.6f}, "
                f"capacidad {candidate['capacidad']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


__all__ = [
    "MIN_SIMILARITY",
    "PLACE_TOOLS",
    "PlaceSheet",
    "RoutesPlaceIndex",
    "TOOL_DESCRIPTION",
    "build_places_collection",
    "compute_corpus_fingerprint",
    "get_collection",
    "get_places_index",
    "load_place_sheets",
    "reset_cache",
    "search_place_data",
    "search_place_text",
    "search_place_tool",
]
