"""Fixtures compartidas por las pruebas de los agentes."""

from __future__ import annotations

import pytest
from langchain_core.embeddings import Embeddings
from sklearn.feature_extraction.text import TfidfVectorizer


class EmbeddingsTfidf(Embeddings):
    """Embeddings léxicos deterministas para probar Chroma sin Gemini."""

    def __init__(self, corpus: list[str]) -> None:
        self._vectorizador = TfidfVectorizer(
            ngram_range=(1, 2), strip_accents="unicode"
        )
        self._matriz = self._vectorizador.fit_transform(corpus)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._vectorizador.transform(texts).toarray().tolist()

    def embed_query(self, text: str) -> list[float]:
        return self._vectorizador.transform([text]).toarray()[0].tolist()


class ColeccionVacia:
    """Doble de prueba que simula una colección sin resultados."""

    def similarity_search_with_score(self, query: str, k: int = 4):
        return []


@pytest.fixture(scope="session")
def embeddings_tfidf():
    """Fábrica de embeddings léxicos deterministas."""
    return EmbeddingsTfidf


@pytest.fixture
def coleccion_vacia():
    """Colección vacía inyectable en las tools de búsqueda."""
    return ColeccionVacia()
