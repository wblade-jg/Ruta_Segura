"""Construcción y caché compartida de colecciones Chroma persistentes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import create_chroma_client, create_embeddings


@dataclass(frozen=True)
class ChromaSpec:
    """Identidad de una colección persistente y de su manifiesto."""

    collection_name: str
    manifest_filename: str
    chunker_version: int


class CollectionCache:
    """Caché de una colección en memoria, reutilizable por cada agente."""

    def __init__(self) -> None:
        """Inicializa la caché vacía."""
        self._current: Any | None = None

    def get(
        self, builder: Callable[[], Any], *, reload: bool = False
    ) -> Any:
        """Devuelve la colección en caché o la construye si aún no existe."""
        if self._current is None or reload:
            self._current = builder()
        return self._current

    def reset(self) -> None:
        """Limpia la referencia en memoria de la colección."""
        self._current = None


def _get_manifest_path(directory: Path | str, spec: ChromaSpec) -> Path:
    """Devuelve la ruta del archivo de manifiesto para la colección."""
    return Path(directory) / spec.manifest_filename


def _read_manifest(directory: Path | str, spec: ChromaSpec) -> dict[str, Any]:
    """Lee el manifiesto JSON de la colección o devuelve un dict vacío."""
    manifest_path = _get_manifest_path(directory, spec)
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_manifest(
    directory: Path | str,
    spec: ChromaSpec,
    fingerprint: str,
    total: int,
    model_name: str,
) -> None:
    """Guarda el manifiesto con la huella del corpus y el modelo de embeddings."""
    manifest_path = _get_manifest_path(directory, spec)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "chunker_version": spec.chunker_version,
        "fingerprint": fingerprint,
        "total": total,
        "collection": spec.collection_name,
        "metric": "cosine",
        "embeddings_model": model_name,
    }
    manifest_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _get_embeddings_model(embeddings: Any) -> str:
    """Identifica el modelo de embeddings para invalidar colecciones obsoletas."""
    return str(getattr(embeddings, "model", type(embeddings).__name__))


def _open_collection(client: Any, embeddings: Any, spec: ChromaSpec) -> Any:
    """Abre la colección existente (o la crea vacía) con métrica coseno."""
    from langchain_chroma import Chroma

    return Chroma(
        collection_name=spec.collection_name,
        embedding_function=embeddings,
        client=client,
        collection_metadata={"hnsw:space": "cosine"},
    )


def _delete_collection(client: Any, spec: ChromaSpec) -> None:
    """Elimina la colección en Chroma si ya existía."""
    try:
        client.delete_collection(spec.collection_name)
    except Exception:  # no existía: Chroma lanza errores distintos por versión
        pass


def build_collection(
    *,
    spec: ChromaSpec,
    corpus: Sequence[Any],
    ids: Sequence[str],
    documents: Callable[[], list[Any]],
    fingerprint: str,
    empty_message: str,
    force: bool = False,
    embeddings: Any | None = None,
    client: Any | None = None,
    directory: Path | str,
) -> Any:
    """Construye o reutiliza una colección Chroma a partir de un corpus."""
    from langchain_chroma import Chroma

    if not corpus:
        raise ValueError(empty_message)

    if embeddings is None:
        embeddings = create_embeddings()

    owns_client = client is None
    if owns_client:
        client = create_chroma_client(directory)
        manifest = _read_manifest(directory, spec)
        model_name = _get_embeddings_model(embeddings)
        if (
            not force
            and manifest.get("fingerprint") == fingerprint
            and manifest.get("embeddings_model") == model_name
        ):
            existing = _open_collection(client, embeddings, spec)
            if existing._collection.count() == len(corpus):
                return existing

    _delete_collection(client, spec)
    collection = Chroma.from_documents(
        documents=documents(),
        embedding=embeddings,
        ids=list(ids),
        collection_name=spec.collection_name,
        client=client,
        collection_metadata={"hnsw:space": "cosine"},
    )
    if owns_client:
        _save_manifest(
            directory,
            spec,
            fingerprint,
            len(corpus),
            _get_embeddings_model(embeddings),
        )
    return collection
