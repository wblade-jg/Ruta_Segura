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

    python -m asistente.regulations --rebuild
    python -m asistente.regulations --query "¿Qué llevo en la mochila de emergencia?"
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from langchain_core.tools import tool

from ruta_segura.core import compact_json

from .chroma_utils import ChromaSpec, CollectionCache, build_collection
from .config import (
    CHROMA_REGULATIONS_DIR,
    KNOWLEDGE_BASE_DIR,
    REGULATIONS_COLLECTION,
    TOP_K_REGULATIONS,
    ConfigurationError,
)

# ---------------------------------------------------------------------------
# Constantes del corpus
# ---------------------------------------------------------------------------
SECTION_PATTERN = re.compile(r"^\s*(\d+)\.\s+(.+?)\s*$")
CHUNKER_VERSION = 1
MANIFEST_FILENAME = "manifest_normativa.json"

NO_CONTEXT_MESSAGE = (
    "No tengo esa información. Para una emergencia real, comunícate con el "
    "ECU 911."
)
REBUILD_MESSAGE = (
    "Reconstruye la colección con: python -m asistente.regulations --rebuild"
)
MIN_REGULATION_SIMILARITY = 0.15

# Títulos legibles de cada documento (no se modifican los .txt originales).
DOCUMENT_TITLES = {
    "01_Protocolo_Evacuacion_Lahares.txt": "Protocolo de Evacuación ante Lahares",
    "02_Plan_Brigadas_Comunitarias.txt": "Plan de Brigadas Comunitarias",
}

TOOL_DESCRIPTION = (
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
class RegulationSection:
    """Una sección numerada de un documento de ``base_conocimiento``."""

    file_name: str
    document: str
    section: str
    title: str
    text: str
    chunk_id: str

    @property
    def citation(self) -> str:
        """Cita legible para el usuario."""
        return f"{self.document}, sección {self.section} ({self.title})"

    def metadata(self) -> dict[str, str]:
        """Metadata que se guarda en Chroma (sin coordenadas ni datos raros)."""
        return {
            "archivo": self.file_name,
            "documento": self.document,
            "seccion": self.section,
            "titulo": self.title,
            "chunk_id": self.chunk_id,
        }


def _slugify(text: str) -> str:
    """Convierte un nombre de archivo en un identificador corto y estable."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _get_document_title(file_path: Path) -> str:
    """Devuelve el título legible del documento."""
    return DOCUMENT_TITLES.get(file_path.name, file_path.stem.replace("_", " "))


def _parse_file(file_path: Path) -> list[RegulationSection]:
    """Trocea un documento por sus encabezados ``N. TÍTULO``."""
    lines = file_path.read_text(encoding="utf-8").splitlines()
    document = _get_document_title(file_path)
    slug = _slugify(file_path.stem)

    sections: list[RegulationSection] = []
    section_num: str | None = None
    title = ""
    body_lines: list[str] = []

    def close_section() -> None:
        if section_num is None:
            return
        content = "\n".join(body_lines).strip()
        text = (
            f"Documento: {document}\n"
            f"Sección {section_num}. {title}\n\n"
            f"{content}"
        ).strip()
        sections.append(
            RegulationSection(
                file_name=file_path.name,
                document=document,
                section=section_num,
                title=title,
                text=text,
                chunk_id=f"{slug}_s{int(section_num):02d}",
            )
        )

    for line in lines:
        match = SECTION_PATTERN.match(line)
        if match:
            close_section()
            section_num = match.group(1)
            title = match.group(2).strip()
            body_lines = []
        elif section_num is not None:
            body_lines.append(line)
    close_section()
    return sections


def load_sections(base_dir: Path | str = KNOWLEDGE_BASE_DIR) -> list[RegulationSection]:
    """Carga y trocea todos los ``.txt`` de ``base_conocimiento``.

    Es una función pura sobre archivos: no usa red, Chroma ni la API key.
    """
    directory = Path(base_dir)
    sections: list[RegulationSection] = []
    for file_path in sorted(directory.glob("*.txt")):
        sections.extend(_parse_file(file_path))
    return sections


def compute_corpus_fingerprint(sections: Sequence[RegulationSection]) -> str:
    """Huella estable del corpus y del chunker para evitar reconstrucciones."""
    digest = hashlib.sha256(f"v{CHUNKER_VERSION}".encode("utf-8"))
    for section in sections:
        digest.update(section.file_name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(section.text.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _build_documents(sections: Sequence[RegulationSection]) -> list[Any]:
    """Convierte las secciones en ``Document`` de LangChain (import perezoso)."""
    from langchain_core.documents import Document

    return [
        Document(page_content=section.text, metadata=section.metadata())
        for section in sections
    ]


# ---------------------------------------------------------------------------
# Colección Chroma
# ---------------------------------------------------------------------------
_SPEC = ChromaSpec(REGULATIONS_COLLECTION, MANIFEST_FILENAME, CHUNKER_VERSION)
_CACHE = CollectionCache()


def build_regulations_collection(
    *,
    force: bool = False,
    embeddings: Any | None = None,
    client: Any | None = None,
    directory: Path | str = CHROMA_REGULATIONS_DIR,
    sections: Sequence[RegulationSection] | None = None,
) -> Any:
    """Construye (o reutiliza) la colección Chroma de normativa.

    Args:
        force: reconstruye aunque el corpus no haya cambiado.
        embeddings: modelo de embeddings; por defecto Gemini.
        client: cliente Chroma inyectable (``EphemeralClient`` en tests).
        directory: carpeta persistente de la colección.
        sections: corpus ya troceado (útil en tests).

    Returns:
        Un ``langchain_chroma.Chroma`` listo para consultar.
    """
    corpus = list(sections) if sections is not None else load_sections()
    return build_collection(
        spec=_SPEC,
        corpus=corpus,
        ids=[section.chunk_id for section in corpus],
        documents=lambda: _build_documents(corpus),
        fingerprint=compute_corpus_fingerprint(corpus),
        empty_message=(
            "No se encontraron secciones en base_conocimiento/*.txt. "
            "Revisa que los documentos existan."
        ),
        force=force,
        embeddings=embeddings,
        client=client,
        directory=directory,
    )


def get_collection(*, reload: bool = False) -> Any:
    """Devuelve la colección persistente, construyéndola la primera vez."""
    return _CACHE.get(build_regulations_collection, reload=reload)


def reset_cache() -> None:
    """Olvida la colección en memoria (útil para pruebas y reconstrucciones)."""
    _CACHE.reset()


# ---------------------------------------------------------------------------
# Búsqueda y tool
# ---------------------------------------------------------------------------
def search_regulations(
    query: str,
    *,
    k: int | None = None,
    collection: Any | None = None,
    min_similarity: float | None = None,
) -> dict[str, Any]:
    """Recupera fragmentos de normativa con su cita.

    Nunca lanza excepciones por datos de entrada: devuelve un dict con
    ``ok: bool``. La colección se puede inyectar para pruebas.

    ``min_similarity`` descarta fragmentos poco relevantes; si ninguno
    supera el umbral se devuelve ``sin_contexto`` para que el agente use el
    fallback del protocolo en lugar de improvisar.
    """
    text = (query or "").strip()
    if not text:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "pregunta_vacia",
            "mensaje": "Escribe una pregunta sobre el protocolo.",
        }

    try:
        limit = int(k if k is not None else TOP_K_REGULATIONS)
    except (TypeError, ValueError):
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "top_k_invalido",
            "mensaje": "top_k debe ser un entero mayor o igual a 1.",
        }
    if limit < 1:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "top_k_invalido",
            "mensaje": "top_k debe ser un entero mayor o igual a 1.",
        }

    threshold = (
        MIN_REGULATION_SIMILARITY
        if min_similarity is None
        else float(min_similarity)
    )

    try:
        store = collection if collection is not None else get_collection()
        results = store.similarity_search_with_score(text, k=limit)
    except ConfigurationError as exc:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "configuracion",
            "mensaje": str(exc),
            "reconstruir": REBUILD_MESSAGE,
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
            "reconstruir": REBUILD_MESSAGE,
        }

    chunks: list[dict[str, Any]] = []
    for document, distance in results:
        metadata = dict(document.metadata or {})
        similarity = round(max(0.0, min(1.0, 1.0 - float(distance))), 4)
        if similarity < threshold:
            continue
        chunks.append(
            {
                "archivo": metadata.get("archivo", ""),
                "documento": metadata.get("documento", ""),
                "seccion": str(metadata.get("seccion", "")),
                "titulo": metadata.get("titulo", ""),
                "chunk_id": metadata.get("chunk_id", ""),
                "similitud": similarity,
                "cita": (
                    f"{metadata.get('documento', '')}, "
                    f"sección {metadata.get('seccion', '')} "
                    f"({metadata.get('titulo', '')})"
                ),
                "texto": document.page_content,
            }
        )

    if not chunks:
        return {
            "ok": False,
            "tool": "consultar_normativa",
            "error": "sin_contexto",
            "pregunta": text,
            "similitud_minima": threshold,
            "mensaje": NO_CONTEXT_MESSAGE,
        }

    return {
        "ok": True,
        "tool": "consultar_normativa",
        "pregunta": text,
        "top_k": limit,
        "similitud_minima": threshold,
        "fragmentos": chunks,
        "citas": [chunk["cita"] for chunk in chunks],
        "instruccion": (
            "Responde solo con estos fragmentos y cita el documento y la "
            "sección. Si no responden la pregunta, di exactamente: "
            "'No tengo esa información' y recomienda el ECU 911."
        ),
    }


def query_regulations_text(pregunta: str) -> str:
    """Implementación de la tool: siempre devuelve JSON compacto (``str``)."""
    return compact_json(search_regulations(pregunta))


query_regulations_tool = tool("consultar_normativa", description=TOOL_DESCRIPTION)(
    query_regulations_text
)

REGULATION_TOOLS = (query_regulations_tool,)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cli(argv: Iterable[str] | None = None) -> int:
    """Punto de entrada CLI para reconstruir o consultar la colección."""
    parser = argparse.ArgumentParser(
        prog="python -m asistente.regulations",
        description="Colección Chroma y tool del agente de Normativa.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="reconstruye la colección desde base_conocimiento/*.txt",
    )
    parser.add_argument(
        "--query",
        metavar="TEXTO",
        help="consulta la colección y muestra los fragmentos con su cita",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=TOP_K_REGULATIONS,
        help=f"número de fragmentos a recuperar (por defecto {TOP_K_REGULATIONS})",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.rebuild and not args.query:
        parser.print_help()
        return 0

    if args.rebuild:
        try:
            reset_cache()
            collection = build_regulations_collection(force=True)
        except ConfigurationError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo construir la colección: {exc}", file=sys.stderr)
            return 1
        total = collection._collection.count()
        print(
            f"Colección '{REGULATIONS_COLLECTION}' reconstruida con {total} "
            f"fragmentos en {CHROMA_REGULATIONS_DIR}."
        )

    if args.query:
        try:
            reset_cache()
            collection = get_collection()
            result = search_regulations(
                args.query, k=args.k, collection=collection
            )
        except ConfigurationError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"No se pudo consultar la colección: {exc}", file=sys.stderr)
            return 1

        if not result.get("ok"):
            print(result.get("mensaje", result))
            return 0 if result.get("error") == "sin_contexto" else 1
        print(f"Pregunta: {result['pregunta']}")
        for chunk in result["fragmentos"]:
            print(
                f"- [{chunk['similitud']:.4f}] {chunk['cita']} "
                f"({chunk['archivo']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


__all__ = [
    "MIN_REGULATION_SIMILARITY",
    "NO_CONTEXT_MESSAGE",
    "REGULATION_TOOLS",
    "RegulationSection",
    "TOOL_DESCRIPTION",
    "build_regulations_collection",
    "compute_corpus_fingerprint",
    "get_collection",
    "load_sections",
    "query_regulations_text",
    "query_regulations_tool",
    "reset_cache",
    "search_regulations",
]
