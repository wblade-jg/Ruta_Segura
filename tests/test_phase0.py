"""Pruebas de la Fase 0: configuración, estructura y envoltura de rutas."""

from __future__ import annotations

import pytest

from asistente import config, routes
from asistente.orchestrator import create_orchestrator, new_thread_id, send_message
from ruta_segura import routing


def test_academic_notice_is_mandatory() -> None:
    assert "Ejercicio académico" in config.ACADEMIC_NOTICE
    assert "ECU 911" in config.ACADEMIC_NOTICE


def test_configured_models() -> None:
    assert config.LLM_MODEL == "gemini-3.1-flash-lite"
    assert config.EMBEDDINGS_MODEL == "gemini-embedding-2-preview"
    assert config.LLM_TEMPERATURE == 0.0


def test_routes_wraps_engine_only() -> None:
    assert routes.evacuate_route_tool is routing.evacuate_route_tool
    assert routes.brigade_route_tool is routing.brigade_route_tool
    assert routes.ROUTE_TOOLS == (routing.evacuate_route_tool, routing.brigade_route_tool)


def test_missing_api_key_explains_how_to_configure(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")

    with pytest.raises(config.ConfigurationError) as excinfo:
        config.get_api_key()

    message = str(excinfo.value)
    assert "GOOGLE_API_KEY" in message
    assert ".env" in message
    assert "aistudio.google.com" in message


def test_optional_api_key_does_not_fail(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")

    assert config.get_api_key(required=False) is None


def test_thread_id_is_unique() -> None:
    ids = {new_thread_id() for _ in range(20)}
    assert len(ids) == 20
    assert all(ident.startswith("ruta-segura-") for ident in ids)


def test_orchestrator_maintains_memory_per_thread() -> None:
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    model = FakeListChatModel(responses=["uno", "dos", "tres"])
    agent = create_orchestrator(llm=model, tools=[])
    thread_a = new_thread_id()
    thread_b = new_thread_id()

    first_turn = send_message(agent, "Hola", thread_a)
    second_turn = send_message(agent, "Sigo aquí", thread_a)
    other_thread = send_message(agent, "Otra conversación", thread_b)

    assert len(first_turn["messages"]) == 2
    assert len(second_turn["messages"]) == 4
    assert len(other_thread["messages"]) == 2
