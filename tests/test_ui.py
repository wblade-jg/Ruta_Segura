"""Pruebas de los helpers de la interfaz Streamlit (sin navegador)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from asistente import ui


def test_get_last_response_extracts_text_from_blocks() -> None:
    result = {
        "messages": [
            AIMessage(
                content=[
                    {"type": "text", "text": "Primera parte."},
                    {"type": "text", "text": "Segunda parte."},
                ]
            )
        ]
    }

    assert ui.get_last_response(result) == "Primera parte.\nSegunda parte."


@pytest.mark.parametrize(
    "text,expected",
    [
        (
            "El destino es **Parque La Moya**.\n\n"
            "Puede consultar el mapa de la ruta aquí:\n"
            "[salidas/evacuacion_mercado_de_conocoto.html]"
            "(http://localhost:8501/salidas/evacuacion_mercado_de_conocoto.html)\n\n"
            "¿Desea continuar?",
            "El destino es **Parque La Moya**.\n\n¿Desea continuar?",
        ),
        (
            "El tiempo estimado es de **45.4 minutos**. "
            "Puede visualizar la ruta de la brigada aquí: salidas/brigada_furgoneta_adaptada.html.\n\n"
            "Ejercicio académico.",
            "El tiempo estimado es de **45.4 minutos**.\n\nEjercicio académico.",
        ),
        (
            "[Mapa](salidas/ruta.html)\n\n[Protocolo](https://example.org/salidas/protocolo.html)",
            "[Protocolo](https://example.org/salidas/protocolo.html)",
        ),
    ],
)
def test_hide_map_references_preserves_rest_of_response(
    text: str, expected: str
) -> None:
    assert ui.hide_map_references(text) == expected


def test_extract_map_path_picks_last_ok_tool() -> None:
    messages = [
        ToolMessage(
            content=json.dumps({"ok": True, "mapa": "salidas/uno.html"}),
            tool_call_id="1",
        ),
        AIMessage(content="Listo"),
        ToolMessage(
            content=json.dumps({"ok": True, "mapa": "salidas/dos.html"}),
            tool_call_id="2",
        ),
    ]

    assert ui.extract_map_path(messages) == "salidas/dos.html"


def test_extract_map_path_ignores_errors_and_prose() -> None:
    messages = [
        ToolMessage(
            content=json.dumps({"ok": False, "error": "sin_cupo"}),
            tool_call_id="1",
        ),
        AIMessage(content='{"ok": true, "mapa": "salidas/falso.html"}'),
    ]

    assert ui.extract_map_path(messages) is None


def test_save_uploaded_image_uses_folder_and_prefix(tmp_path: Path) -> None:
    saved_path = ui.save_uploaded_image(
        "mi lista (1).PNG",
        b"contenido",
        "ruta-segura/abc",
        folder=tmp_path,
    )

    assert saved_path.parent == tmp_path
    assert saved_path.name.startswith("ruta-segura_abc_")
    assert saved_path.suffix == ".png"
    assert saved_path.read_bytes() == b"contenido"


def test_save_uploaded_image_rejects_invalid_extension(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ui.save_uploaded_image("lista.txt", b"x", "hilo", folder=tmp_path)


def test_read_map_html_only_allows_outputs_dir(tmp_path: Path) -> None:
    outputs_dir = tmp_path / "salidas"
    outputs_dir.mkdir()
    map_file = outputs_dir / "mapa.html"
    map_file.write_text("<html>ok</html>", encoding="utf-8")

    assert ui.read_map_html("salidas/mapa.html", base_dir=tmp_path) == "<html>ok</html>"
    assert ui.read_map_html(map_file, base_dir=tmp_path) == "<html>ok</html>"

    with pytest.raises(ValueError):
        ui.read_map_html("datos_mapa/mapa.html", base_dir=tmp_path)


def test_get_safe_capacity_summary_reads_real_capacity(tmp_path: Path) -> None:
    from ruta_segura.core import SafePointRegistry

    registry = SafePointRegistry(state_path=tmp_path / "cupos.json")
    summary = ui.get_safe_capacity_summary(registry)
    assert summary is not None
    assert summary["active_points"] == 4
    assert summary["available_capacity"] == summary["total_capacity"]
    assert summary["available_capacity"] > 0

    assert registry.occupy("PS-28", 5) is True
    summary_after = ui.get_safe_capacity_summary(registry)
    assert summary_after is not None
    assert summary_after["available_capacity"] == summary["available_capacity"] - 5


def test_extract_turn_map_path_inspects_only_last_turn() -> None:
    from langchain_core.messages import HumanMessage

    messages = [
        HumanMessage(content="Evacuar"),
        ToolMessage(
            content=json.dumps({"ok": True, "mapa": "salidas/uno.html"}),
            tool_call_id="1",
        ),
        AIMessage(content="Aquí está la ruta."),
        HumanMessage(content="¿Qué llevo en la mochila?"),
        AIMessage(content="Agua, linterna..."),
    ]
    assert ui.extract_map_path(messages) == "salidas/uno.html"
    assert ui.extract_turn_map_path(messages) is None
