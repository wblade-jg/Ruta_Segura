"""Smoke tests y pruebas de componente de la interfaz Streamlit sin API key ni red."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("streamlit")

import streamlit as st  # noqa: E402
from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from asistente import config, orchestrator  # noqa: E402
from ruta_segura.core import BASE_DIR, SafePointRegistry  # noqa: E402

APP = Path(__file__).resolve().parent.parent / "app.py"


@pytest.fixture(autouse=True)
def _limpiar_cache_streamlit() -> Any:
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def _preparar_entorno_fake(
    monkeypatch: pytest.MonkeyPatch,
    respuesta_fn: Any = None,
) -> list[tuple[str, str]]:
    """Configura API key, orquestador y enviar_mensaje falsos para AppTest."""
    llamadas: list[tuple[str, str]] = []
    monkeypatch.setattr(config, "get_api_key", lambda: "fake-key")
    monkeypatch.setattr(orchestrator, "create_orchestrator", lambda **_: object())

    def _fake_send(agent: Any, text: str, thread_id: str) -> dict[str, Any]:
        llamadas.append((text, thread_id))
        if respuesta_fn is not None:
            return respuesta_fn(agent, text, thread_id)
        return {"messages": [AIMessage(content=f"Respuesta a: {text}")]}

    monkeypatch.setattr(orchestrator, "send_message", _fake_send)
    return llamadas


def test_app_muestra_aviso_y_pide_api_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")

    at = AppTest.from_file(str(APP)).run(timeout=120)

    assert not at.exception
    assert at.title[0].value == "Ruta Segura"
    assert any("Ejercicio académico" in w.value for w in at.warning)
    assert any("GOOGLE_API_KEY" in e.value for e in at.error)
    assert any("streamlit run app.py" in e.value for e in at.error)


def test_app_inicia_con_api_key_y_muestra_controles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _preparar_entorno_fake(monkeypatch)

    at = AppTest.from_file(str(APP)).run(timeout=120)

    assert not at.exception
    assert at.title[0].value == "Ruta Segura"
    assert any("Ejercicio académico" in w.value for w in at.warning)
    etiquetas_botones = [b.label for b in at.sidebar.button]
    assert "Nueva conversación" in etiquetas_botones
    assert "Reiniciar cupos" in etiquetas_botones
    assert "Reiniciar asistente" in etiquetas_botones
    assert len(at.chat_input) == 1


def test_app_chat_muestra_respuesta_y_garantiza_aviso(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llamadas = _preparar_entorno_fake(monkeypatch)

    at = AppTest.from_file(str(APP)).run(timeout=120)
    at.chat_input[0].set_value("¿Qué llevo en la mochila?").run(timeout=120)

    assert not at.exception
    assert len(llamadas) == 1
    assert llamadas[0][0] == "¿Qué llevo en la mochila?"
    messages = at.session_state["messages"]
    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[1]["role"] == "assistant"
    assert "Respuesta a: ¿Qué llevo en la mochila?" in messages[1]["content"]
    assert "Ejercicio académico" in messages[1]["content"]
    assert "ECU 911" in messages[1]["content"]


def test_app_guarda_respuesta_cruda_y_limpia_el_html_al_renderizar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _con_html(_agente: Any, _texto: str, _thread: str) -> dict[str, Any]:
        return {"messages": [AIMessage(content="Total:<br><b>8</b> personas.")]}

    _preparar_entorno_fake(monkeypatch, respuesta_fn=_con_html)
    at = AppTest.from_file(str(APP)).run(timeout=120)
    at.chat_input[0].set_value("¿Cuántas personas?").run(timeout=120)

    assert not at.exception
    contenido = at.session_state["messages"][1]["content"]
    assert "<br><b>8</b>" in contenido
    assert "Ejercicio académico" in contenido
    assert any("Total:\n8 personas." in m.value for m in at.markdown)


def test_app_renderiza_mapa_en_panel_lateral(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    salidas_dir = BASE_DIR / "salidas"
    salidas_dir.mkdir(parents=True, exist_ok=True)
    mapa_prueba = salidas_dir / "_test_apptest_mapa.html"
    mapa_prueba.write_text("<html><body>Mapa de prueba</body></html>", encoding="utf-8")

    try:
        def _con_mapa(_agente: Any, _texto: str, _thread: str) -> dict[str, Any]:
            return {
                "messages": [
                    ToolMessage(
                        content=json.dumps(
                            {"ok": True, "mapa": f"salidas/{mapa_prueba.name}"}
                        ),
                        tool_call_id="tool-1",
                    ),
                    AIMessage(content="Ruta calculada correctamente."),
                ]
            }

        _preparar_entorno_fake(monkeypatch, respuesta_fn=_con_mapa)
        at = AppTest.from_file(str(APP)).run(timeout=120)
        at.chat_input[0].set_value("Evacuar desde Mercado de Conocoto").run(timeout=120)

        assert not at.exception
        assert at.session_state["latest_map_path"] == f"salidas/{mapa_prueba.name}"
        assert any(s.value == "Mapa de la última ruta" for s in at.subheader)
        assert any("Mapa de prueba" in marco.proto.srcdoc for marco in at.get("iframe"))
        assert not at.get("download_button")
    finally:
        mapa_prueba.unlink(missing_ok=True)


def test_app_maneja_error_de_modelo_sin_caer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _falla(_agente: Any, _texto: str, _thread: str) -> dict[str, Any]:
        raise RuntimeError("Cuota agotada")

    _preparar_entorno_fake(monkeypatch, respuesta_fn=_falla)
    at = AppTest.from_file(str(APP)).run(timeout=120)
    at.chat_input[0].set_value("Hola").run(timeout=120)

    assert not at.exception
    assert any("No se pudo consultar al modelo" in e.value for e in at.error)
    assert any("Cuota agotada" in e.value for e in at.error)


def test_app_nueva_conversacion_reinicia_estado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _preparar_entorno_fake(monkeypatch)
    at = AppTest.from_file(str(APP)).run(timeout=120)
    thread_inicial = at.session_state["thread_id"]

    at.chat_input[0].set_value("Primer mensaje").run(timeout=120)
    assert len(at.session_state["messages"]) == 2

    btn_nueva = next(b for b in at.sidebar.button if b.label == "Nueva conversación")
    btn_nueva.click().run(timeout=120)

    assert not at.exception
    assert at.session_state["thread_id"] != thread_inicial
    assert at.session_state["messages"] == []
    assert at.session_state["latest_map_path"] is None
    assert at.session_state["attached_image"] is None
    assert "upload_signature" not in at.session_state
    assert at.session_state["uploader_key"] == 1


def test_app_reiniciar_cupos_muestra_toast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _preparar_entorno_fake(monkeypatch)
    reiniciado = {"ok": False}

    class _FakeRegistry:
        def reset_capacities(self) -> None:
            reiniciado["ok"] = True

    monkeypatch.setattr(SafePointRegistry, "instance", classmethod(lambda cls: _FakeRegistry()))
    at = AppTest.from_file(str(APP)).run(timeout=120)

    btn_cupos = next(b for b in at.sidebar.button if b.label == "Reiniciar cupos")
    btn_cupos.click().run(timeout=120)

    assert not at.exception
    assert reiniciado["ok"] is True
    assert any("Cupos reiniciados" in t.value for t in at.toast)


def test_app_analizar_lista_usa_pending_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llamadas = _preparar_entorno_fake(monkeypatch)
    at = AppTest.from_file(str(APP)).run(timeout=120)
    at.session_state["attached_image"] = "sesion_lista_brigada_conocoto.png"
    at.run(timeout=120)

    btn_analizar = next(
        b for b in at.sidebar.button if b.label == "Analizar esta lista"
    )
    btn_analizar.click().run(timeout=120)

    assert not at.exception
    assert len(llamadas) == 1
    assert "leer_lista_brigada" in llamadas[0][0]
    assert "sesion_lista_brigada_conocoto.png" in llamadas[0][0]
    assert "ruta_brigada" in llamadas[0][0]


def test_app_acumula_costo_y_lo_reinicia_en_nueva_conversacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _con_usage(_agente: Any, texto: str, _thread: str) -> dict[str, Any]:
        return {
            "messages": [
                AIMessage(
                    content=f"Respuesta a: {texto}",
                    usage_metadata={
                        "input_tokens": 1000,
                        "output_tokens": 200,
                        "total_tokens": 1200,
                    },
                )
            ]
        }

    _preparar_entorno_fake(monkeypatch, respuesta_fn=_con_usage)
    at = AppTest.from_file(str(APP)).run(timeout=120)
    at.chat_input[0].set_value("¿Qué llevo en la mochila?").run(timeout=120)

    assert not at.exception
    assert at.session_state["total_cost"]["total_tokens"] == 1200
    assert at.session_state["total_cost"]["cost_usd"] > 0

    btn_nueva = next(b for b in at.sidebar.button if b.label == "Nueva conversación")
    btn_nueva.click().run(timeout=120)
    assert at.session_state["total_cost"]["total_tokens"] == 0
