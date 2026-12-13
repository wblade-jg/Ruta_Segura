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

from asistente import lugares
from asistente.config import ConfiguracionError
from asistente.orquestador import PROMPT_SISTEMA, TOOLS_AGENTE
from ruta_segura import Geocoder
from ruta_segura import routing


class EmbeddingsTfidf(Embeddings):
    """Embeddings léxicos deterministas para probar Chroma sin Gemini."""

    def __init__(self, corpus: list[str]) -> None:
        self._vectorizador = TfidfVectorizer(
            ngram_range=(1, 2), strip_accents="unicode"
        )
        self._matriz = self._vectorizador.fit_transform(corpus)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._matriz.toarray().tolist()

    def embed_query(self, text: str) -> list[float]:
        return self._vectorizador.transform([text]).toarray()[0].tolist()


class ColeccionFalsa:
    """Colección cruda mínima que responde como Chroma."""

    def __init__(self, candidatos: list[dict]) -> None:
        self.candidatos = candidatos

    def query(self, query_texts, n_results, include):
        return {
            "metadatas": [[dict(c) for c in self.candidatos]],
            "distances": [[0.10 for _ in self.candidatos]],
            "documents": [["" for _ in self.candidatos]],
        }


class ColeccionVacia:
    """Doble de prueba que simula una colección sin resultados."""

    def similarity_search_with_score(self, query: str, k: int = 5):
        return []


@pytest.fixture(scope="module")
def fichas() -> list[lugares.FichaLugar]:
    return lugares.cargar_fichas()


@pytest.fixture(scope="module")
def coleccion(fichas: list[lugares.FichaLugar]):
    embeddings = EmbeddingsTfidf([ficha.texto for ficha in fichas])
    return lugares.construir_coleccion_lugares(
        embeddings=embeddings,
        cliente=chromadb.EphemeralClient(),
        fichas=fichas,
    )


# ---------------------------------------------------------------------------
# L-01: una ficha por chunk, coordenadas solo en metadata
# ---------------------------------------------------------------------------
def test_carga_las_30_fichas(fichas) -> None:
    assert len(fichas) == 30
    ids = [ficha.id for ficha in fichas]
    assert len(ids) == len(set(ids))
    assert all(ficha.id.startswith("PS-") for ficha in fichas)


def test_ps28_es_parque_la_armenia(fichas) -> None:
    ps28 = next(ficha for ficha in fichas if ficha.id == "PS-28")
    assert "armenia" in lugares.normalizar(ps28.nombre)
    assert ps28.capacidad == 50000
    assert ps28.lat == pytest.approx(-0.270168)
    assert ps28.lon == pytest.approx(-78.470290)


def test_texto_embebido_no_incluye_coordenadas(fichas) -> None:
    ps11 = next(ficha for ficha in fichas if ficha.id == "PS-11")
    assert "Parque La Moya" in ps11.texto
    assert "Conocoto" in ps11.texto
    assert "LATITUD" not in ps11.texto
    assert "LONGITUD" not in ps11.texto
    assert "-0.300532" not in ps11.texto
    assert "-78.472477" not in ps11.texto


def test_metadata_tiene_coordenadas_y_campos_minimos(fichas) -> None:
    claves = {
        "id",
        "nombre",
        "direccion",
        "capacidad",
        "tipo",
        "lat",
        "lon",
        "archivo",
    }
    for ficha in fichas:
        metadata = ficha.metadata()
        assert claves <= set(metadata)
        assert metadata["lat"] == pytest.approx(ficha.lat)
        assert metadata["lon"] == pytest.approx(ficha.lon)
        assert metadata["archivo"] == "fichas_puntos_seguros.txt"


def test_huella_cambia_solo_si_cambia_el_corpus(fichas) -> None:
    huella = lugares.huella_corpus(fichas)
    assert huella == lugares.huella_corpus(list(fichas))

    modificada = list(fichas)
    modificada[0] = dataclasses.replace(modificada[0], nombre="Otro lugar")
    assert lugares.huella_corpus(modificada) != huella


def test_coleccion_tiene_30_fichas_y_metrica_coseno(coleccion) -> None:
    assert coleccion._collection.count() == 30
    assert coleccion._collection.metadata == {"hnsw:space": "cosine"}


# ---------------------------------------------------------------------------
# L-02: búsqueda y desambiguación
# ---------------------------------------------------------------------------
def test_parque_la_moya_devuelve_ps11(coleccion) -> None:
    resultado = lugares.buscar_lugar_datos("Parque La Moya", coleccion=coleccion)

    assert resultado["ok"] is True
    assert resultado["tool"] == "buscar_lugar"
    assert resultado["necesita_desambiguacion"] is False
    lugar = resultado["lugar"]
    assert lugar["id"] == "PS-11"
    assert lugar["lat"] == pytest.approx(-0.300532)
    assert lugar["lon"] == pytest.approx(-78.472477)
    assert "Moya" in lugar["cita"]


def test_punto_seguro_en_conocoto_devuelve_direccion_y_capacidad(coleccion) -> None:
    resultado = lugares.buscar_lugar_datos(
        "punto seguro en Conocoto", coleccion=coleccion
    )

    assert resultado["ok"] is True
    assert resultado["candidatos"]
    assert any(
        "Conocoto" in candidato["direccion"]
        for candidato in resultado["candidatos"]
    )
    for candidato in resultado["candidatos"]:
        assert candidato["direccion"]
        assert candidato["capacidad"] > 0


def test_desambiguacion_con_dos_fichas_casi_iguales() -> None:
    """Dos fichas con el mismo nombre y lejos entre sí piden confirmación."""
    from langchain_core.documents import Document

    class ColeccionCercana:
        def similarity_search_with_score(self, query: str, k: int = 5):
            comunes = {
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
                            **comunes,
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
                            **comunes,
                        },
                    ),
                    0.11,
                ),
            ]

    resultado = lugares.buscar_lugar_datos(
        "Isla Floreana", coleccion=ColeccionCercana()
    )
    assert resultado["ok"] is True
    assert resultado["necesita_desambiguacion"] is True
    assert resultado["lugar"] is None
    assert len(resultado["candidatos"]) == 2


def test_texto_vacio_es_error_de_datos() -> None:
    resultado = lugares.buscar_lugar_datos("   ")
    assert resultado["ok"] is False
    assert resultado["error"] == "texto_vacio"


def test_coleccion_sin_resultados_no_inventa(coleccion) -> None:
    resultado = lugares.buscar_lugar_datos(
        "zebra cuántica", coleccion=coleccion
    )
    assert resultado["ok"] is False
    assert resultado["error"] == "sin_coincidencias"


def test_error_de_configuracion_se_devuelve_como_dato(monkeypatch) -> None:
    def falla() -> None:
        raise ConfiguracionError("Falta la variable GOOGLE_API_KEY.")

    monkeypatch.setattr(lugares, "obtener_coleccion", falla)
    resultado = lugares.buscar_lugar_datos("Parque La Moya")

    assert resultado["ok"] is False
    assert resultado["error"] == "configuracion"
    assert "python -m asistente.lugares --reconstruir" in resultado["reconstruir"]


def test_coleccion_vacia_se_devuelve_como_dato() -> None:
    resultado = lugares.buscar_lugar_datos(
        "Parque La Moya", coleccion=ColeccionVacia()
    )
    assert resultado["ok"] is False
    assert resultado["error"] == "sin_coincidencias"


# ---------------------------------------------------------------------------
# Índice conservador y cascada del Geocoder
# ---------------------------------------------------------------------------
def test_indice_rechaza_mercado_sin_respaldo_lexico() -> None:
    crudo = ColeccionFalsa(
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
    indice = lugares.IndiceLugaresParaRutas(crudo)

    assert indice.buscar("Mercado de Conocoto") == []
    assert indice.buscar("Parque La Moya")[0]["id"] == "PS-11"


def test_geocoder_usa_chroma_para_puntos_seguros_y_catalogo_para_mercado() -> None:
    crudo = ColeccionFalsa(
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
        place_index=lugares.IndiceLugaresParaRutas(crudo),
        usar_red=False,
    )

    moya = geocoder.resolver("Parque La Moya")
    assert moya.ok is True
    assert moya.fuente == "chroma_lugares"
    assert moya.lat == pytest.approx(-0.300532)

    mercado = geocoder.resolver("Mercado de Conocoto")
    assert mercado.ok is True
    assert mercado.fuente == "catalogo_local"


def test_indice_lugares_desenvuelve_la_coleccion_de_langchain() -> None:
    crudo = ColeccionFalsa([])

    class Envoltorio:
        _collection = crudo

    indice = lugares.indice_lugares(coleccion=Envoltorio())
    assert indice.collection is crudo


def test_indice_lugares_funciona_con_coleccion_langchain_real(coleccion) -> None:
    indice = lugares.indice_lugares(coleccion=coleccion, min_similarity=0.1)
    assert indice.collection is coleccion
    resultados = indice.buscar("Parque La Moya")
    assert resultados
    assert resultados[0]["id"] == "PS-11"
    assert indice.buscar("Mercado de Conocoto") == []


def test_routing_permite_inyectar_y_limpiar_el_indice() -> None:
    fake = object()
    try:
        routing.configurar_indice_lugares(fake)
        assert routing._crear_geocoder(usar_red=False).place_index is fake
    finally:
        routing.configurar_indice_lugares(None)

    assert routing._crear_geocoder(usar_red=False).place_index is None


# ---------------------------------------------------------------------------
# Tool y orquestador
# ---------------------------------------------------------------------------
def test_tool_devuelve_json_compacto(monkeypatch, coleccion) -> None:
    monkeypatch.setattr(lugares, "obtener_coleccion", lambda **_: coleccion)

    crudo = lugares.buscar_lugar_texto("Parque La Moya")
    assert "\n" not in crudo

    datos = json.loads(crudo)
    assert datos["ok"] is True
    assert datos["tool"] == "buscar_lugar"
    assert datos["lugar"]["id"] == "PS-11"
    assert datos["instruccion"]


def test_tool_y_prompt_quedan_registrados() -> None:
    assert lugares.buscar_lugar.name == "buscar_lugar"
    assert lugares.buscar_lugar in TOOLS_AGENTE

    assert "buscar_lugar" in PROMPT_SISTEMA
    assert "necesita_desambiguacion" in PROMPT_SISTEMA
    assert "no inventes coordenadas" in PROMPT_SISTEMA.lower()


# ---------------------------------------------------------------------------
# Integración opcional con Gemini (requiere GOOGLE_API_KEY y red)
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_coleccion_real_con_gemini() -> None:
    from asistente.config import obtener_api_key

    obtener_api_key()
    lugares.reiniciar_cache()
    real = lugares.construir_coleccion_lugares(forzar=True)

    assert real._collection.count() == 30
    resultado = lugares.buscar_lugar_datos("Parque La Moya", coleccion=real)
    assert resultado["ok"] is True
    assert resultado["lugar"]["id"] == "PS-11"
