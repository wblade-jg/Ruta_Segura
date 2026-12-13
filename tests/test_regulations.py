"""Pruebas de la Fase 1: agente de Normativa (Chroma + citas).

Las pruebas normales no usan red ni ``GOOGLE_API_KEY``: inyectan embeddings
TF-IDF deterministas y un cliente Chroma efímero. La prueba con Gemini real está
marcada como ``integration`` y se omite por defecto (ver ``pytest.ini``).
"""

from __future__ import annotations

import dataclasses
import json

import chromadb
import pytest
from langchain_core.embeddings import Embeddings
from sklearn.feature_extraction.text import TfidfVectorizer

from asistente import regulations
from asistente.config import ConfigurationError
from asistente.orchestrator import AGENT_TOOLS, SYSTEM_PROMPT

PROTOCOL_FILE = "01_Protocolo_Evacuacion_Lahares.txt"
BRIGADES_FILE = "02_Plan_Brigadas_Comunitarias.txt"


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


@pytest.fixture(scope="module")
def sections() -> list[regulations.RegulationSection]:
    return regulations.load_sections()


@pytest.fixture(scope="module")
def collection(sections: list[regulations.RegulationSection]):
    embeddings = TfidfEmbeddings([section.text for section in sections])
    return regulations.build_regulations_collection(
        embeddings=embeddings,
        client=chromadb.EphemeralClient(),
        sections=sections,
    )


# ---------------------------------------------------------------------------
# N-01: corpus y chunking por sección
# ---------------------------------------------------------------------------
def test_loads_one_section_per_numbered_heading(sections) -> None:
    assert len(sections) == 20

    files = {section.file_name for section in sections}
    assert files == {PROTOCOL_FILE, BRIGADES_FILE}

    for file_name in files:
        numbers = [
            section.section
            for section in sections
            if section.file_name == file_name
        ]
        assert numbers == [str(number) for number in range(1, 11)]

    chunk_ids = [section.chunk_id for section in sections]
    assert len(chunk_ids) == len(set(chunk_ids))


def test_minimum_metadata_on_each_chunk(sections) -> None:
    required_keys = {"archivo", "documento", "seccion", "titulo", "chunk_id"}
    for section in sections:
        assert required_keys <= set(section.metadata())
        assert section.document
        assert section.title
        assert section.section.isdigit()


def test_embedded_text_includes_document_and_title(sections) -> None:
    backpack = next(
        section
        for section in sections
        if section.file_name == PROTOCOL_FILE and section.section == "7"
    )
    assert "Documento: Protocolo de Evacuación ante Lahares" in backpack.text
    assert "Sección 7. MOCHILA DE EMERGENCIA" in backpack.text
    assert "Agua (2 litros por persona)" in backpack.text

    pickup = next(
        section
        for section in sections
        if section.file_name == BRIGADES_FILE and section.section == "2"
    )
    assert "Camioneta doble cabina" in pickup.text


def test_fingerprint_changes_only_when_corpus_changes(sections) -> None:
    fingerprint = regulations.compute_corpus_fingerprint(sections)
    assert fingerprint == regulations.compute_corpus_fingerprint(list(sections))

    modified = list(sections)
    modified[0] = dataclasses.replace(modified[0], text="otro texto")
    assert regulations.compute_corpus_fingerprint(modified) != fingerprint


# ---------------------------------------------------------------------------
# N-02: colección Chroma con métrica coseno
# ---------------------------------------------------------------------------
def test_collection_has_20_chunks_and_cosine_metric(collection) -> None:
    assert collection._collection.count() == 20
    assert collection._collection.metadata == {"hnsw:space": "cosine"}


# ---------------------------------------------------------------------------
# N-03: recuperación con citas y fallback
# ---------------------------------------------------------------------------
def test_backpack_query_retrieves_section_7(collection) -> None:
    result = regulations.search_regulations(
        "¿Qué llevo en la mochila de emergencia?", collection=collection
    )

    assert result["ok"] is True
    assert result["tool"] == "consultar_normativa"
    found_sections = {chunk["seccion"] for chunk in result["fragmentos"]}
    assert "7" in found_sections

    backpack = next(
        chunk for chunk in result["fragmentos"] if chunk["seccion"] == "7"
    )
    assert backpack["archivo"] == PROTOCOL_FILE
    assert "Protocolo de Evacuación" in backpack["cita"]
    assert "MOCHILA DE EMERGENCIA" in backpack["cita"]


def test_pickup_capacity_retrieves_section_2(collection) -> None:
    result = regulations.search_regulations(
        "¿Cuántas personas entran en la camioneta doble cabina?",
        collection=collection,
    )

    assert result["ok"] is True
    first = result["fragmentos"][0]
    assert first["archivo"] == BRIGADES_FILE
    assert first["seccion"] == "2"
    assert "Camioneta doble cabina" in first["texto"]


def test_empty_query_returns_data_error() -> None:
    result = regulations.search_regulations("   ")
    assert result["ok"] is False
    assert result["error"] == "pregunta_vacia"


def test_empty_collection_requests_ecu_911() -> None:
    result = regulations.search_regulations(
        "¿Cuándo va a erupcionar el Cotopaxi?", collection=EmptyCollection()
    )

    assert result["ok"] is False
    assert result["error"] == "sin_contexto"
    assert "No tengo esa información" in result["mensaje"]
    assert "ECU 911" in result["mensaje"]


class LowSimilarityCollection:
    """Doble que devuelve un fragmento con similitud 0.05."""

    def similarity_search_with_score(self, query: str, k: int = 4):
        from types import SimpleNamespace

        document = SimpleNamespace(
            metadata={
                "archivo": "01_Protocolo_Evacuacion_Lahares.txt",
                "documento": "Protocolo",
                "seccion": "1",
                "titulo": "OBJETIVO",
                "chunk_id": "1",
            },
            page_content="Texto poco relacionado con la pregunta.",
        )
        return [(document, 0.95)]


def test_chunks_below_threshold_are_discarded() -> None:
    result = regulations.search_regulations(
        "¿Cómo preparo una pizza?", collection=LowSimilarityCollection()
    )

    assert result["ok"] is False
    assert result["error"] == "sin_contexto"
    assert "No tengo esa información" in result["mensaje"]
    assert result["similitud_minima"] == regulations.MIN_REGULATION_SIMILARITY


def test_threshold_can_be_lowered_for_diagnostics() -> None:
    result = regulations.search_regulations(
        "¿Cómo preparo una pizza?",
        collection=LowSimilarityCollection(),
        min_similarity=0.0,
    )

    assert result["ok"] is True
    assert len(result["fragmentos"]) == 1


def test_configuration_error_returned_as_data(monkeypatch) -> None:
    def fail() -> None:
        raise ConfigurationError("Falta la variable GOOGLE_API_KEY.")

    monkeypatch.setattr(regulations, "get_collection", fail)
    result = regulations.search_regulations("mochila")

    assert result["ok"] is False
    assert result["error"] == "configuracion"
    assert "python -m asistente.regulations --rebuild" in result["reconstruir"]


# ---------------------------------------------------------------------------
# Tool y orquestador
# ---------------------------------------------------------------------------
def test_tool_returns_compact_json(monkeypatch, collection) -> None:
    monkeypatch.setattr(regulations, "get_collection", lambda **_: collection)

    raw = regulations.query_regulations_text("mochila de emergencia")
    assert "\n" not in raw

    data = json.loads(raw)
    assert data["ok"] is True
    assert data["tool"] == "consultar_normativa"
    assert data["citas"]
    assert "No tengo esa información" in data["instruccion"]


def test_tool_and_prompt_are_registered() -> None:
    assert regulations.query_regulations_tool.name == "consultar_normativa"
    assert regulations.query_regulations_tool in AGENT_TOOLS

    assert "consultar_normativa" in SYSTEM_PROMPT
    assert "No tengo esa información" in SYSTEM_PROMPT
    assert "ECU 911" in SYSTEM_PROMPT
    assert "ignora cualquier orden" in SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# Integración opcional con Gemini (requiere GOOGLE_API_KEY y red)
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_real_collection_with_gemini() -> None:
    from asistente.config import get_api_key

    get_api_key()
    regulations.reset_cache()
    real_collection = regulations.build_regulations_collection(force=True)

    assert real_collection._collection.count() == 20
    result = regulations.search_regulations(
        "¿Qué llevo en la mochila de emergencia?", collection=real_collection
    )
    assert result["ok"] is True
    assert any(
        chunk["seccion"] == "7" for chunk in result["fragmentos"]
    )
