"""Pruebas offline de cálculo de tokens y costos USD por turno y conversación."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from asistente import config, costos


def test_extraer_tokens_suma_todas_las_llamadas_ai_del_turno() -> None:
    mensajes = [
        HumanMessage(content="Turno anterior"),
        AIMessage(
            content="Respuesta previa",
            usage_metadata={"input_tokens": 500, "output_tokens": 100, "total_tokens": 600},
        ),
        HumanMessage(content="Estoy en el Mercado de Conocoto"),
        AIMessage(
            content="",
            usage_metadata={"input_tokens": 1200, "output_tokens": 50, "total_tokens": 1250},
        ),
        ToolMessage(content='{"ok":true}', tool_call_id="t1"),
        AIMessage(
            content="Evacúa hacia Parque La Moya.",
            usage_metadata={"input_tokens": 1600, "output_tokens": 150, "total_tokens": 1750},
        ),
    ]

    ultimo = costos.extraer_tokens_turno(mensajes, solo_ultimo_turno=True)
    assert ultimo == {
        "llamadas_llm": 2,
        "input_tokens": 2800,
        "output_tokens": 200,
        "total_tokens": 3000,
    }

    todo = costos.extraer_tokens_turno(mensajes, solo_ultimo_turno=False)
    assert todo["llamadas_llm"] == 3
    assert todo["input_tokens"] == 3300
    assert todo["output_tokens"] == 300


def test_calcular_costo_gemini_31_flash_lite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PRECIO_ENTRADA_USD_1M", raising=False)
    monkeypatch.delenv("PRECIO_SALIDA_USD_1M", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", config.BASE_DIR / "_no_existe_env")

    # 1M entrada ($0.25) + 1M salida ($1.50) = $1.75
    usd = costos.calcular_costo_usd(1_000_000, 1_000_000, modelo="gemini-3.1-flash-lite")
    assert usd == pytest.approx(1.75)


def test_modelo_desconocido_sin_override_devuelve_nd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PRECIO_ENTRADA_USD_1M", raising=False)
    monkeypatch.delenv("PRECIO_SALIDA_USD_1M", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", config.BASE_DIR / "_no_existe_env")

    resumen = costos.resumen_costo_turno(
        [
            HumanMessage(content="Hola"),
            AIMessage(
                content="Hola",
                usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            ),
        ],
        modelo="modelo-desconocido-xyz",
    )
    assert resumen["costo_usd"] is None
    assert resumen["costo_texto"] == "n/d"


def test_override_de_precios_por_variables_de_entorno(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PRECIO_ENTRADA_USD_1M", "1.0")
    monkeypatch.setenv("PRECIO_SALIDA_USD_1M", "2.0")

    usd = costos.calcular_costo_usd(500_000, 250_000, modelo="modelo-desconocido")
    assert usd == pytest.approx(1.0)


def test_acumular_costo_mantiene_totales_y_propaga_nd() -> None:
    acum = costos.costo_inicial()
    t1 = {
        "llamadas_llm": 1,
        "input_tokens": 1000,
        "output_tokens": 200,
        "total_tokens": 1200,
        "costo_usd": 0.00055,
    }
    t2 = {
        "llamadas_llm": 2,
        "input_tokens": 2000,
        "output_tokens": 300,
        "total_tokens": 2300,
        "costo_usd": 0.00095,
    }
    acum = costos.acumular_costo(acum, t1)
    acum = costos.acumular_costo(acum, t2)

    assert acum["turnos"] == 2
    assert acum["llamadas_llm"] == 3
    assert acum["input_tokens"] == 3000
    assert acum["output_tokens"] == 500
    assert acum["total_tokens"] == 3500
    assert acum["costo_usd"] == pytest.approx(0.0015)
    assert acum["costo_texto"] == "$0.001500"

    acum_nd = costos.acumular_costo(
        acum,
        {"llamadas_llm": 1, "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "costo_usd": None},
    )
    assert acum_nd["costo_usd"] is None
    assert acum_nd["costo_texto"] == "n/d"
