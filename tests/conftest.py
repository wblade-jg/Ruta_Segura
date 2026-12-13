"""Fixtures compartidas por las pruebas de los agentes."""

from __future__ import annotations

import pytest
from langchain_core.embeddings import Embeddings
from sklearn.feature_extraction.text import TfidfVectorizer


class TfidfEmbeddings(Embeddings):
    """Embeddings léxicos deterministas para probar Chroma sin Gemini."""

    def __init__(self, corpus: list[str]) -> None:
        self._vectorizer = TfidfVectorizer(
            ngram_range=(1, 2), strip_accents="unicode"
        )
        self._matrix = self._vectorizer.fit_transform(corpus)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._matrix.toarray().tolist()

    def embed_query(self, text: str) -> list[float]:
        return self._vectorizer.transform([text]).toarray()[0].tolist()


class EmptyCollection:
    """Doble de prueba que simula una colección sin resultados."""

    def similarity_search_with_score(self, query: str, k: int = 4):
        return []


@pytest.fixture(scope="session")
def tfidf_embeddings():
    """Fábrica de embeddings léxicos deterministas."""
    return TfidfEmbeddings


@pytest.fixture
def empty_collection():
    """Colección vacía inyectable en las tools de búsqueda."""
    return EmptyCollection()
