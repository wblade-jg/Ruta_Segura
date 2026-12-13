"""Pruebas de los helpers de la interfaz Streamlit (sin navegador)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from asistente import ui


def test_ultima_respuesta_extrae_texto_de_bloques() -> None:
    resultado = {
        "messages": [
            AIMessage(
                content=[
                    {"type": "text", "text": "Primera parte."},
                    {"type": "text", "text": "Segunda parte."},
                ]
            )
        ]
    }

    assert ui.ultima_respuesta(resultado) == "Primera parte.\nSegunda parte."


@pytest.mark.parametrize(
    "texto,esperado",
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
def test_ocultar_referencias_mapa_conserva_el_resto_de_la_respuesta(
    texto: str, esperado: str
) -> None:
    assert ui.ocultar_referencias_mapa(texto) == esperado


def test_extraer_mapa_toma_la_ultima_tool_con_ok() -> None:
    mensajes = [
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

    assert ui.extraer_mapa(mensajes) == "salidas/dos.html"


def test_extraer_mapa_ignora_errores_y_prosa() -> None:
    mensajes = [
        ToolMessage(
            content=json.dumps({"ok": False, "error": "sin_cupo"}),
            tool_call_id="1",
        ),
        AIMessage(content='{"ok": true, "mapa": "salidas/falso.html"}'),
    ]

    assert ui.extraer_mapa(mensajes) is None


def test_guardar_imagen_subida_usa_carpeta_y_prefijo(tmp_path: Path) -> None:
    ruta = ui.guardar_imagen_subida(
        "mi lista (1).PNG",
        b"contenido",
        "ruta-segura/abc",
        carpeta=tmp_path,
    )

    assert ruta.parent == tmp_path
    assert ruta.name.startswith("ruta-segura_abc_")
    assert ruta.suffix == ".png"
    assert ruta.read_bytes() == b"contenido"


def test_guardar_imagen_subida_rechaza_formato(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ui.guardar_imagen_subida("lista.txt", b"x", "hilo", carpeta=tmp_path)


def test_leer_mapa_html_solo_acepta_salidas(tmp_path: Path) -> None:
    salidas = tmp_path / "salidas"
    salidas.mkdir()
    archivo = salidas / "mapa.html"
    archivo.write_text("<html>ok</html>", encoding="utf-8")

    assert ui.leer_mapa_html("salidas/mapa.html", base=tmp_path) == "<html>ok</html>"
    assert ui.leer_mapa_html(archivo, base=tmp_path) == "<html>ok</html>"

    with pytest.raises(ValueError):
        ui.leer_mapa_html("datos_mapa/mapa.html", base=tmp_path)


def test_resumen_cupos_seguro_lee_cupo_real(tmp_path: Path) -> None:
    from ruta_segura.core import SafePointRegistry

    reg = SafePointRegistry(estado_path=tmp_path / "cupos.json")
    resumen = ui.resumen_cupos_seguro(reg)
    assert resumen is not None
    assert resumen["puntos_activos"] == 4
    assert resumen["cupo_total"] == resumen["capacidad_total"]
    assert resumen["cupo_total"] > 0

    assert reg.ocupar("PS-28", 5) is True
    resumen2 = ui.resumen_cupos_seguro(reg)
    assert resumen2 is not None
    assert resumen2["cupo_total"] == resumen["cupo_total"] - 5


def test_extraer_mapa_turno_solo_inspecciona_ultimo_turno() -> None:
    from langchain_core.messages import HumanMessage

    mensajes = [
        HumanMessage(content="Evacuar"),
        ToolMessage(
            content=json.dumps({"ok": True, "mapa": "salidas/uno.html"}),
            tool_call_id="1",
        ),
        AIMessage(content="Aquí está la ruta."),
        HumanMessage(content="¿Qué llevo en la mochila?"),
        AIMessage(content="Agua, linterna..."),
    ]
    assert ui.extraer_mapa(mensajes) == "salidas/uno.html"
    assert ui.extraer_mapa_turno(mensajes) is None
