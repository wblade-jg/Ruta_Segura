"""Construcción y caché compartida de colecciones Chroma persistentes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import crear_cliente_chroma, crear_embeddings


@dataclass(frozen=True)
class ChromaSpec:
    """Identidad de una colección persistente y de su manifiesto."""

    coleccion: str
    manifiesto: str
    version_chunker: int


class ColeccionCache:
    """Caché de una colección en memoria, reutilizable por cada agente."""

    def __init__(self) -> None:
        self._actual: Any | None = None

    def obtener(
        self, constructor: Callable[[], Any], *, recargar: bool = False
    ) -> Any:
        if self._actual is None or recargar:
            self._actual = constructor()
        return self._actual

    def reiniciar(self) -> None:
        self._actual = None


def _ruta_manifiesto(directorio: Path | str, spec: ChromaSpec) -> Path:
    return Path(directorio) / spec.manifiesto


def _leer_manifiesto(directorio: Path | str, spec: ChromaSpec) -> dict[str, Any]:
    ruta = _ruta_manifiesto(directorio, spec)
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _guardar_manifiesto(
    directorio: Path | str,
    spec: ChromaSpec,
    huella: str,
    total: int,
    modelo: str,
) -> None:
    ruta = _ruta_manifiesto(directorio, spec)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    datos = {
        "version_chunker": spec.version_chunker,
        "huella": huella,
        "total": total,
        "coleccion": spec.coleccion,
        "metrica": "cosine",
        "modelo_embeddings": modelo,
    }
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _modelo_embeddings(embeddings: Any) -> str:
    """Identifica el modelo de embeddings para invalidar colecciones obsoletas."""
    return str(getattr(embeddings, "model", type(embeddings).__name__))


def _abrir_coleccion(cliente: Any, embeddings: Any, spec: ChromaSpec) -> Any:
    """Abre la colección existente (o la crea vacía) con métrica coseno."""
    from langchain_chroma import Chroma

    return Chroma(
        collection_name=spec.coleccion,
        embedding_function=embeddings,
        client=cliente,
        collection_metadata={"hnsw:space": "cosine"},
    )


def _borrar_coleccion(cliente: Any, spec: ChromaSpec) -> None:
    try:
        cliente.delete_collection(spec.coleccion)
    except Exception:  # no existía: Chroma lanza errores distintos por versión
        pass


def construir_coleccion(
    *,
    spec: ChromaSpec,
    corpus: Sequence[Any],
    ids: Sequence[str],
    documentos: Callable[[], list[Any]],
    huella: str,
    mensaje_vacio: str,
    forzar: bool = False,
    embeddings: Any | None = None,
    cliente: Any | None = None,
    directorio: Path | str,
) -> Any:
    """Construye o reutiliza una colección Chroma a partir de un corpus."""
    from langchain_chroma import Chroma

    if not corpus:
        raise ValueError(mensaje_vacio)

    if embeddings is None:
        embeddings = crear_embeddings()

    propio = cliente is None
    if propio:
        cliente = crear_cliente_chroma(directorio)
        manifiesto = _leer_manifiesto(directorio, spec)
        modelo = _modelo_embeddings(embeddings)
        if (
            not forzar
            and manifiesto.get("huella") == huella
            and manifiesto.get("modelo_embeddings") == modelo
        ):
            existente = _abrir_coleccion(cliente, embeddings, spec)
            if existente._collection.count() == len(corpus):
                return existente

    _borrar_coleccion(cliente, spec)
    coleccion = Chroma.from_documents(
        documents=documentos(),
        embedding=embeddings,
        ids=list(ids),
        collection_name=spec.coleccion,
        client=cliente,
        collection_metadata={"hnsw:space": "cosine"},
    )
    if propio:
        _guardar_manifiesto(
            directorio,
            spec,
            huella,
            len(corpus),
            _modelo_embeddings(embeddings),
        )
    return coleccion
