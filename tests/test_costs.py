"""Pruebas offline de cálculo de tokens y costos USD por turno y conversación."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from asistente import config, costs


def test_extract_turn_tokens_sums_all_ai_calls_in_turn() -> None:
    messages = [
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

    last_turn = costs.extract_turn_tokens(messages, last_turn_only=True)
    assert last_turn == {
        "llm_calls": 2,
        "input_tokens": 2800,
        "output_tokens": 200,
        "total_tokens": 3000,
    }

    all_turns = costs.extract_turn_tokens(messages, last_turn_only=False)
    assert all_turns["llm_calls"] == 3
    assert all_turns["input_tokens"] == 3300
    assert all_turns["output_tokens"] == 300


def test_calculate_cost_gemini_31_flash_lite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INPUT_PRICE_USD_1M", raising=False)
    monkeypatch.delenv("OUTPUT_PRICE_USD_1M", raising=False)
    monkeypatch.delenv("PRECIO_ENTRADA_USD_1M", raising=False)
    monkeypatch.delenv("PRECIO_SALIDA_USD_1M", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", config.BASE_DIR / "_no_existe_env")

    # 1M entrada ($0.25) + 1M salida ($1.50) = $1.75
    usd = costs.calculate_cost_usd(1_000_000, 1_000_000, model="gemini-3.1-flash-lite")
    assert usd == pytest.approx(1.75)


def test_unknown_model_without_override_returns_nd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("INPUT_PRICE_USD_1M", raising=False)
    monkeypatch.delenv("OUTPUT_PRICE_USD_1M", raising=False)
    monkeypatch.delenv("PRECIO_ENTRADA_USD_1M", raising=False)
    monkeypatch.delenv("PRECIO_SALIDA_USD_1M", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", config.BASE_DIR / "_no_existe_env")

    summary = costs.summarize_turn_cost(
        [
            HumanMessage(content="Hola"),
            AIMessage(
                content="Hola",
                usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            ),
        ],
        model="modelo-desconocido-xyz",
    )
    assert summary["cost_usd"] is None
    assert summary["cost_text"] == "n/d"


def test_price_override_via_env_vars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INPUT_PRICE_USD_1M", "1.0")
    monkeypatch.setenv("OUTPUT_PRICE_USD_1M", "2.0")

    usd = costs.calculate_cost_usd(500_000, 250_000, model="modelo-desconocido")
    assert usd == pytest.approx(1.0)


def test_accumulate_cost_keeps_totals_and_propagates_nd() -> None:
    accumulated = costs.initial_cost()
    turn_1 = {
        "llm_calls": 1,
        "input_tokens": 1000,
        "output_tokens": 200,
        "total_tokens": 1200,
        "cost_usd": 0.00055,
    }
    turn_2 = {
        "llm_calls": 2,
        "input_tokens": 2000,
        "output_tokens": 300,
        "total_tokens": 2300,
        "cost_usd": 0.00095,
    }
    accumulated = costs.accumulate_cost(accumulated, turn_1)
    accumulated = costs.accumulate_cost(accumulated, turn_2)

    assert accumulated["turns"] == 2
    assert accumulated["llm_calls"] == 3
    assert accumulated["input_tokens"] == 3000
    assert accumulated["output_tokens"] == 500
    assert accumulated["total_tokens"] == 3500
    assert accumulated["cost_usd"] == pytest.approx(0.0015)
    assert accumulated["cost_text"] == "$0.001500"

    accumulated_nd = costs.accumulate_cost(
        accumulated,
        {"llm_calls": 1, "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "cost_usd": None},
    )
    assert accumulated_nd["cost_usd"] is None
    assert accumulated_nd["cost_text"] == "n/d"
