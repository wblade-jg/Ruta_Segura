"""Pruebas de la Fase 2: agente de Lugares (30 fichas, Chroma y desambiguación).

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

from asistente import places
from asistente.config import ConfigurationError
from asistente.orchestrator import AGENT_TOOLS, SYSTEM_PROMPT
from ruta_segura import Geocoder, routing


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


class FakeCollection:
    """Colección cruda mínima que responde como Chroma."""

    def __init__(self, candidates: list[dict]) -> None:
        self.candidates = candidates

    def query(self, query_texts, n_results, include):
        return {
            "metadatas": [[dict(c) for c in self.candidates]],
            "distances": [[0.10 for _ in self.candidates]],
            "documents": [["" for _ in self.candidates]],
        }


class EmptyCollection:
    """Doble de prueba que simula una colección sin resultados."""

    def similarity_search_with_score(self, query: str, k: int = 5):
        return []


@pytest.fixture(scope="module")
def sheets() -> list[places.PlaceSheet]:
    return places.load_place_sheets()


@pytest.fixture(scope="module")
def collection(sheets: list[places.PlaceSheet]):
    embeddings = TfidfEmbeddings([sheet.text for sheet in sheets])
    return places.build_places_collection(
        embeddings=embeddings,
        client=chromadb.EphemeralClient(),
        sheets=sheets,
    )


# ---------------------------------------------------------------------------
# L-01: una ficha por chunk, coordenadas solo en metadata
# ---------------------------------------------------------------------------
def test_loads_all_30_sheets(sheets) -> None:
    assert len(sheets) == 30
    ids = [sheet.id for sheet in sheets]
    assert len(ids) == len(set(ids))
    assert all(sheet.id.startswith("PS-") for sheet in sheets)


def test_ps28_is_parque_la_armenia(sheets) -> None:
    ps28 = next(sheet for sheet in sheets if sheet.id == "PS-28")
    assert "armenia" in places.normalize_text(ps28.name)
    assert ps28.capacity == 50000
    assert ps28.lat == pytest.approx(-0.270168)
    assert ps28.lon == pytest.approx(-78.470290)


def test_embedded_text_excludes_coordinates(sheets) -> None:
    ps11 = next(sheet for sheet in sheets if sheet.id == "PS-11")
    assert "Parque La Moya" in ps11.text
    assert "Conocoto" in ps11.text
    assert "LATITUD" not in ps11.text
    assert "LONGITUD" not in ps11.text
    assert "-0.300532" not in ps11.text
    assert "-78.472477" not in ps11.text


def test_metadata_has_coordinates_and_minimum_fields(sheets) -> None:
    required_keys = {
        "id",
        "nombre",
        "direccion",
        "capacidad",
        "tipo",
        "lat",
        "lon",
        "archivo",
    }
    for sheet in sheets:
        metadata = sheet.metadata()
        assert required_keys <= set(metadata)
        assert metadata["lat"] == pytest.approx(sheet.lat)
        assert metadata["lon"] == pytest.approx(sheet.lon)
        assert metadata["archivo"] == "fichas_puntos_seguros.txt"


def test_fingerprint_changes_only_when_corpus_changes(sheets) -> None:
    fingerprint = places.compute_corpus_fingerprint(sheets)
    assert fingerprint == places.compute_corpus_fingerprint(list(sheets))

    modified = list(sheets)
    modified[0] = dataclasses.replace(modified[0], name="Otro lugar")
    assert places.compute_corpus_fingerprint(modified) != fingerprint


def test_collection_has_30_sheets_and_cosine_metric(collection) -> None:
    assert collection._collection.count() == 30
    assert collection._collection.metadata == {"hnsw:space": "cosine"}


# ---------------------------------------------------------------------------
# L-02: búsqueda y desambiguación
# ---------------------------------------------------------------------------
def test_parque_la_moya_returns_ps11(collection) -> None:
    result = places.search_place_data("Parque La Moya", collection=collection)

    assert result["ok"] is True
    assert result["tool"] == "buscar_lugar"
    assert result["necesita_desambiguacion"] is False
    place = result["lugar"]
    assert place["id"] == "PS-11"
    assert place["lat"] == pytest.approx(-0.300532)
    assert place["lon"] == pytest.approx(-78.472477)
    assert "Moya" in place["cita"]


def test_safe_point_in_conocoto_returns_address_and_capacity(collection) -> None:
    result = places.search_place_data(
        "punto seguro en Conocoto", collection=collection
    )

    assert result["ok"] is True
    assert result["candidatos"]
    assert any(
        "Conocoto" in candidate["direccion"]
        for candidate in result["candidatos"]
    )
    for candidate in result["candidatos"]:
        assert candidate["direccion"]
        assert candidate["capacidad"] > 0


def test_disambiguation_with_two_nearly_equal_sheets() -> None:
    """Dos fichas con el mismo nombre y lejos entre sí piden confirmación."""
    from langchain_core.documents import Document

    class CloseCollection:
        def similarity_search_with_score(self, query: str, k: int = 5):
            common = {
                "capacidad": 1000,
                "tipo": "punto seguro de concentración",
            }
            return [
                (
                    Document(
                        page_content="Ficha PS-A",
                        metadata={
                            "id": "PS-A",
                            "nombre": "Isla Floreana",
                            "direccion": "Conocoto",
                            "lat": -0.30052,
                            "lon": -78.459239,
                            **common,
                        },
                    ),
                    0.10,
                ),
                (
                    Document(
                        page_content="Ficha PS-B",
                        metadata={
                            "id": "PS-B",
                            "nombre": "Isla Floreana",
                            "direccion": "Quito norte",
                            "lat": -0.252598,
                            "lon": -78.477809,
                            **common,
                        },
                    ),
                    0.11,
                ),
            ]

    result = places.search_place_data(
        "Isla Floreana", collection=CloseCollection()
    )
    assert result["ok"] is True
    assert result["necesita_desambiguacion"] is True
    assert result["lugar"] is None
    assert len(result["candidatos"]) == 2


def test_empty_text_returns_data_error() -> None:
    result = places.search_place_data("   ")
    assert result["ok"] is False
    assert result["error"] == "texto_vacio"


def test_collection_without_matches_does_not_invent(collection) -> None:
    result = places.search_place_data(
        "zebra cuántica", collection=collection
    )
    assert result["ok"] is False
    assert result["error"] == "sin_coincidencias"


def test_configuration_error_returned_as_data(monkeypatch) -> None:
    def fail() -> None:
        raise ConfigurationError("Falta la variable GOOGLE_API_KEY.")

    monkeypatch.setattr(places, "get_collection", fail)
    result = places.search_place_data("Parque La Moya")

    assert result["ok"] is False
    assert result["error"] == "configuracion"
    assert "python -m asistente.places --rebuild" in result["reconstruir"]


def test_empty_collection_returned_as_data() -> None:
    result = places.search_place_data(
        "Parque La Moya", collection=EmptyCollection()
    )
    assert result["ok"] is False
    assert result["error"] == "sin_coincidencias"


# ---------------------------------------------------------------------------
# Índice conservador y cascada del Geocoder
# ---------------------------------------------------------------------------
def test_index_rejects_market_without_lexical_support() -> None:
    raw = FakeCollection(
        [
            {
                "id": "PS-11",
                "nombre": "Parque La Moya",
                "direccion": "Julio Moreno y Mideros, Conocoto",
                "capacidad": 17000,
                "tipo": "punto seguro de concentración",
                "lat": -0.300532,
                "lon": -78.472477,
            }
        ]
    )
    index = places.RoutesPlaceIndex(raw)

    assert index.search("Mercado de Conocoto") == []
    assert index.search("Parque La Moya")[0]["id"] == "PS-11"


def test_geocoder_uses_chroma_for_safe_points_and_catalog_for_market() -> None:
    raw = FakeCollection(
        [
            {
                "id": "PS-11",
                "nombre": "Parque La Moya",
                "direccion": "Julio Moreno y Mideros, Conocoto",
                "capacidad": 17000,
                "tipo": "punto seguro de concentración",
                "lat": -0.300532,
                "lon": -78.472477,
            }
        ]
    )
    geocoder = Geocoder(
        place_index=places.RoutesPlaceIndex(raw),
        use_network=False,
    )

    moya = geocoder.resolve("Parque La Moya")
    assert moya.ok is True
    assert moya.source == "chroma_lugares"
    assert moya.lat == pytest.approx(-0.300532)

    market = geocoder.resolve("Mercado de Conocoto")
    assert market.ok is True
    assert market.source == "catalogo_local"


def test_get_places_index_unwraps_langchain_collection() -> None:
    raw = FakeCollection([])

    class Wrapper:
        _collection = raw

    index = places.get_places_index(collection=Wrapper())
    assert index.collection is raw


def test_get_places_index_works_with_real_langchain_collection(collection) -> None:
    index = places.get_places_index(collection=collection, min_similarity=0.1)
    assert index.collection is collection
    results = index.search("Parque La Moya")
    assert results
    assert results[0]["id"] == "PS-11"
    assert index.search("Mercado de Conocoto") == []


def test_routing_allows_injecting_and_clearing_index() -> None:
    fake = object()
    try:
        routing.configure_places_index(fake)
        assert routing._create_geocoder(use_network=False).place_index is fake
    finally:
        routing.configure_places_index(None)

    assert routing._create_geocoder(use_network=False).place_index is None


# ---------------------------------------------------------------------------
# Tool y orquestador
# ---------------------------------------------------------------------------
def test_tool_returns_compact_json(monkeypatch, collection) -> None:
    monkeypatch.setattr(places, "get_collection", lambda **_: collection)

    raw = places.search_place_text("Parque La Moya")
    assert "\n" not in raw

    data = json.loads(raw)
    assert data["ok"] is True
    assert data["tool"] == "buscar_lugar"
    assert data["lugar"]["id"] == "PS-11"
    assert data["instruccion"]


def test_tool_and_prompt_are_registered() -> None:
    assert places.search_place_tool.name == "buscar_lugar"
    assert places.search_place_tool in AGENT_TOOLS

    assert "buscar_lugar" in SYSTEM_PROMPT
    assert "necesita_desambiguacion" in SYSTEM_PROMPT
    assert "no inventes coordenadas" in SYSTEM_PROMPT.lower()


# ---------------------------------------------------------------------------
# Integración opcional con Gemini (requiere GOOGLE_API_KEY y red)
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_real_collection_with_gemini() -> None:
    from asistente.config import get_api_key

    get_api_key()
    places.reset_cache()
    real_collection = places.build_places_collection(force=True)

    assert real_collection._collection.count() == 30
    result = places.search_place_data("Parque La Moya", collection=real_collection)
    assert result["ok"] is True
    assert result["lugar"]["id"] == "PS-11"
