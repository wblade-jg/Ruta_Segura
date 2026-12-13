"""Pruebas de la Fase 0: configuración, estructura y envoltura de rutas."""

from __future__ import annotations

import pytest

from asistente import config, rutas
from asistente.orquestador import crear_orquestador, enviar_mensaje, nuevo_thread_id
from ruta_segura import routing


def test_aviso_academico_es_obligatorio() -> None:
    assert "Ejercicio académico" in config.AVISO_ACADEMICO
    assert "ECU 911" in config.AVISO_ACADEMICO


def test_modelos_configurados() -> None:
    assert config.MODELO_LLM == "gemini-3.1-flash-lite"
    assert config.MODELO_EMBEDDINGS == "gemini-embedding-2-preview"
    assert config.TEMPERATURA_LLM == 0.0


def test_rutas_solo_envuelve_el_motor() -> None:
    assert rutas.ruta_evacuacion is routing.ruta_evacuacion
    assert rutas.ruta_brigada is routing.ruta_brigada
    assert rutas.TOOLS_RUTAS == (routing.ruta_evacuacion, routing.ruta_brigada)


def test_api_key_faltante_explica_como_configurarla(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")

    with pytest.raises(config.ConfiguracionError) as excinfo:
        config.obtener_api_key()

    mensaje = str(excinfo.value)
    assert "GOOGLE_API_KEY" in mensaje
    assert ".env" in mensaje
    assert "aistudio.google.com" in mensaje


def test_api_key_opcional_no_falla(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")

    assert config.obtener_api_key(obligatoria=False) is None


def test_thread_id_es_unico() -> None:
    ids = {nuevo_thread_id() for _ in range(20)}
    assert len(ids) == 20
    assert all(ident.startswith("ruta-segura-") for ident in ids)


def test_orquestador_mantiene_memoria_por_thread() -> None:
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    modelo = FakeListChatModel(responses=["uno", "dos", "tres"])
    agente = crear_orquestador(llm=modelo, tools=[])
    thread_a = nuevo_thread_id()
    thread_b = nuevo_thread_id()

    primer_turno = enviar_mensaje(agente, "Hola", thread_a)
    segundo_turno = enviar_mensaje(agente, "Sigo aquí", thread_a)
    otro_thread = enviar_mensaje(agente, "Otra conversación", thread_b)

    assert len(primer_turno["messages"]) == 2
    assert len(segundo_turno["messages"]) == 4
    assert len(otro_thread["messages"]) == 2
