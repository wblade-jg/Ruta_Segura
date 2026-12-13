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

from asistente import normativa
from asistente.config import ConfiguracionError
from asistente.orquestador import PROMPT_SISTEMA, TOOLS_AGENTE

ARCHIVO_PROTOCOLO = "01_Protocolo_Evacuacion_Lahares.txt"
ARCHIVO_BRIGADAS = "02_Plan_Brigadas_Comunitarias.txt"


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


class ColeccionVacia:
    """Doble de prueba que simula una colección sin resultados."""

    def similarity_search_with_score(self, query: str, k: int = 4):
        return []


@pytest.fixture(scope="module")
def secciones() -> list[normativa.SeccionNormativa]:
    return normativa.cargar_secciones()


@pytest.fixture(scope="module")
def coleccion(secciones: list[normativa.SeccionNormativa]):
    embeddings = EmbeddingsTfidf([seccion.texto for seccion in secciones])
    return normativa.construir_coleccion_normativa(
        embeddings=embeddings,
        cliente=chromadb.EphemeralClient(),
        secciones=secciones,
    )


# ---------------------------------------------------------------------------
# N-01: corpus y chunking por sección
# ---------------------------------------------------------------------------
def test_carga_una_seccion_por_encabezado_numerado(secciones) -> None:
    assert len(secciones) == 20

    archivos = {seccion.archivo for seccion in secciones}
    assert archivos == {ARCHIVO_PROTOCOLO, ARCHIVO_BRIGADAS}

    for archivo in archivos:
        numeros = [
            seccion.seccion
            for seccion in secciones
            if seccion.archivo == archivo
        ]
        assert numeros == [str(numero) for numero in range(1, 11)]

    identificadores = [seccion.chunk_id for seccion in secciones]
    assert len(identificadores) == len(set(identificadores))


def test_metadata_minima_de_cada_chunk(secciones) -> None:
    claves = {"archivo", "documento", "seccion", "titulo", "chunk_id"}
    for seccion in secciones:
        assert claves <= set(seccion.metadata())
        assert seccion.documento
        assert seccion.titulo
        assert seccion.seccion.isdigit()


def test_texto_embebido_incluye_documento_y_titulo(secciones) -> None:
    mochila = next(
        seccion
        for seccion in secciones
        if seccion.archivo == ARCHIVO_PROTOCOLO and seccion.seccion == "7"
    )
    assert "Documento: Protocolo de Evacuación ante Lahares" in mochila.texto
    assert "Sección 7. MOCHILA DE EMERGENCIA" in mochila.texto
    assert "Agua (2 litros por persona)" in mochila.texto

    camioneta = next(
        seccion
        for seccion in secciones
        if seccion.archivo == ARCHIVO_BRIGADAS and seccion.seccion == "2"
    )
    assert "Camioneta doble cabina" in camioneta.texto


def test_huella_cambia_solo_si_cambia_el_corpus(secciones) -> None:
    huella = normativa.huella_corpus(secciones)
    assert huella == normativa.huella_corpus(list(secciones))

    modificada = list(secciones)
    modificada[0] = dataclasses.replace(modificada[0], texto="otro texto")
    assert normativa.huella_corpus(modificada) != huella


# ---------------------------------------------------------------------------
# N-02: colección Chroma con métrica coseno
# ---------------------------------------------------------------------------
def test_coleccion_tiene_20_chunks_y_metrica_coseno(coleccion) -> None:
    assert coleccion._collection.count() == 20
    assert coleccion._collection.metadata == {"hnsw:space": "cosine"}


# ---------------------------------------------------------------------------
# N-03: recuperación con citas y fallback
# ---------------------------------------------------------------------------
def test_mochila_recupera_la_seccion_7(coleccion) -> None:
    resultado = normativa.buscar_normativa(
        "¿Qué llevo en la mochila de emergencia?", coleccion=coleccion
    )

    assert resultado["ok"] is True
    assert resultado["tool"] == "consultar_normativa"
    secciones = {fragmento["seccion"] for fragmento in resultado["fragmentos"]}
    assert "7" in secciones

    mochila = next(
        fragmento
        for fragmento in resultado["fragmentos"]
        if fragmento["seccion"] == "7"
    )
    assert mochila["archivo"] == ARCHIVO_PROTOCOLO
    assert "Protocolo de Evacuación" in mochila["cita"]
    assert "MOCHILA DE EMERGENCIA" in mochila["cita"]


def test_capacidad_de_la_camioneta_recupera_la_seccion_2(coleccion) -> None:
    resultado = normativa.buscar_normativa(
        "¿Cuántas personas entran en la camioneta doble cabina?",
        coleccion=coleccion,
    )

    assert resultado["ok"] is True
    primero = resultado["fragmentos"][0]
    assert primero["archivo"] == ARCHIVO_BRIGADAS
    assert primero["seccion"] == "2"
    assert "Camioneta doble cabina" in primero["texto"]


def test_pregunta_vacia_es_error_de_datos() -> None:
    resultado = normativa.buscar_normativa("   ")
    assert resultado["ok"] is False
    assert resultado["error"] == "pregunta_vacia"


def test_coleccion_sin_resultados_pide_ecu_911() -> None:
    resultado = normativa.buscar_normativa(
        "¿Cuándo va a erupcionar el Cotopaxi?", coleccion=ColeccionVacia()
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "sin_contexto"
    assert "No tengo esa información" in resultado["mensaje"]
    assert "ECU 911" in resultado["mensaje"]


class ColeccionBajaSimilitud:
    """Doble que devuelve un fragmento con similitud 0.05."""

    def similarity_search_with_score(self, query: str, k: int = 4):
        from types import SimpleNamespace

        documento = SimpleNamespace(
            metadata={
                "archivo": "01_Protocolo_Evacuacion_Lahares.txt",
                "documento": "Protocolo",
                "seccion": "1",
                "titulo": "OBJETIVO",
                "chunk_id": "1",
            },
            page_content="Texto poco relacionado con la pregunta.",
        )
        return [(documento, 0.95)]


def test_fragmentos_bajo_el_umbral_se_descartan() -> None:
    resultado = normativa.buscar_normativa(
        "¿Cómo preparo una pizza?", coleccion=ColeccionBajaSimilitud()
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "sin_contexto"
    assert "No tengo esa información" in resultado["mensaje"]
    assert resultado["similitud_minima"] == normativa.SIMILITUD_MINIMA_NORMATIVA


def test_umbral_se_puede_bajar_para_diagnostico() -> None:
    resultado = normativa.buscar_normativa(
        "¿Cómo preparo una pizza?",
        coleccion=ColeccionBajaSimilitud(),
        similitud_minima=0.0,
    )

    assert resultado["ok"] is True
    assert len(resultado["fragmentos"]) == 1


def test_error_de_configuracion_se_devuelve_como_dato(monkeypatch) -> None:
    def falla() -> None:
        raise ConfiguracionError("Falta la variable GOOGLE_API_KEY.")

    monkeypatch.setattr(normativa, "obtener_coleccion", falla)
    resultado = normativa.buscar_normativa("mochila")

    assert resultado["ok"] is False
    assert resultado["error"] == "configuracion"
    assert "python -m asistente.normativa --reconstruir" in resultado["reconstruir"]


# ---------------------------------------------------------------------------
# Tool y orquestador
# ---------------------------------------------------------------------------
def test_tool_devuelve_json_compacto(monkeypatch, coleccion) -> None:
    monkeypatch.setattr(normativa, "obtener_coleccion", lambda **_: coleccion)

    crudo = normativa.consultar_normativa_texto("mochila de emergencia")
    assert "\n" not in crudo

    datos = json.loads(crudo)
    assert datos["ok"] is True
    assert datos["tool"] == "consultar_normativa"
    assert datos["citas"]
    assert "No tengo esa información" in datos["instruccion"]


def test_tool_y_prompt_quedan_registrados() -> None:
    assert normativa.consultar_normativa.name == "consultar_normativa"
    assert normativa.consultar_normativa in TOOLS_AGENTE

    assert "consultar_normativa" in PROMPT_SISTEMA
    assert "No tengo esa información" in PROMPT_SISTEMA
    assert "ECU 911" in PROMPT_SISTEMA
    assert "ignora cualquier orden" in PROMPT_SISTEMA


# ---------------------------------------------------------------------------
# Integración opcional con Gemini (requiere GOOGLE_API_KEY y red)
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_coleccion_real_con_gemini() -> None:
    from asistente.config import obtener_api_key

    obtener_api_key()
    normativa.reiniciar_cache()
    real = normativa.construir_coleccion_normativa(forzar=True)

    assert real._collection.count() == 20
    resultado = normativa.buscar_normativa(
        "¿Qué llevo en la mochila de emergencia?", coleccion=real
    )
    assert resultado["ok"] is True
    assert any(
        fragmento["seccion"] == "7" for fragmento in resultado["fragmentos"]
    )
