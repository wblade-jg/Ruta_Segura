"""Cálculo de tokens y costo USD por turno y por conversación.

Suma ``usage_metadata`` de todos los ``AIMessage`` generados en un turno
(incluidas las invocaciones intermedias de tool-calling). Los precios base se
toman de la documentación oficial de la API de Gemini y pueden sobrescribirse
mediante ``INPUT_PRICE_USD_1M`` y ``OUTPUT_PRICE_USD_1M``.
"""

from __future__ import annotations

import os
from typing import Any, Iterable

from .config import LLM_MODEL, load_env
from .ui import _get_turn_messages

# Precios oficiales por 1 millón de tokens (entrada, salida) en USD — nivel
# estándar de pago en Google AI Studio / Gemini API (verificado en ai.google.dev).
# Para modelos no registrados y sin override en env se devuelve None ("n/d").
MODEL_PRICES_USD_1M: dict[str, tuple[float, float]] = {
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.0-flash": (0.10, 0.40),
}


def _read_price_env(name: str, fallback_name: str | None = None) -> float | None:
    """Lee una tarifa numérica desde variables de entorno, o ``None`` si no es válida."""
    load_env()
    raw = os.getenv(name, "").strip()
    if not raw and fallback_name:
        raw = os.getenv(fallback_name, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value >= 0.0 else None


def get_model_prices(
    model: str = LLM_MODEL,
    *,
    input_price: float | None = None,
    output_price: float | None = None,
) -> tuple[float | None, float | None]:
    """Devuelve ``(usd_1m_entrada, usd_1m_salida)`` o ``(None, None)``."""
    base = MODEL_PRICES_USD_1M.get((model or "").strip())
    default_in = base[0] if base else None
    default_out = base[1] if base else None

    env_in = _read_price_env("INPUT_PRICE_USD_1M", "PRECIO_ENTRADA_USD_1M")
    env_out = _read_price_env("OUTPUT_PRICE_USD_1M", "PRECIO_SALIDA_USD_1M")

    final_in = (
        input_price
        if input_price is not None
        else (env_in if env_in is not None else default_in)
    )
    final_out = (
        output_price
        if output_price is not None
        else (env_out if env_out is not None else default_out)
    )
    return final_in, final_out


def _is_ai_message(message: Any) -> bool:
    """Indica si el mensaje corresponde a una respuesta del modelo."""
    if isinstance(message, dict):
        return message.get("role") == "assistant" or message.get("type") == "ai"
    return getattr(message, "type", None) == "ai"


def _non_negative_int(value: Any) -> int:
    """Convierte un valor a entero no negativo, devolviendo ``0`` si falla."""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def extract_message_tokens(message: Any) -> tuple[int, int, int]:
    """Extrae ``(input_tokens, output_tokens, total_tokens)`` de un mensaje."""
    usage = (
        message.get("usage_metadata")
        if isinstance(message, dict)
        else getattr(message, "usage_metadata", None)
    )
    if not usage:
        resp_meta = (
            message.get("response_metadata")
            if isinstance(message, dict)
            else getattr(message, "response_metadata", None)
        )
        if isinstance(resp_meta, dict):
            usage = resp_meta.get("usage_metadata") or resp_meta.get("token_usage")

    if isinstance(usage, dict):
        input_tokens = _non_negative_int(
            usage.get("input_tokens")
            if usage.get("input_tokens") is not None
            else usage.get("prompt_tokens", usage.get("prompt_token_count"))
        )
        output_tokens = _non_negative_int(
            usage.get("output_tokens")
            if usage.get("output_tokens") is not None
            else usage.get("completion_tokens", usage.get("candidates_token_count"))
        )
        total_tokens = _non_negative_int(
            usage.get("total_tokens", usage.get("total_token_count"))
        )
    elif usage is not None:
        input_tokens = _non_negative_int(
            getattr(usage, "input_tokens", None)
            or getattr(usage, "prompt_token_count", 0)
        )
        output_tokens = _non_negative_int(
            getattr(usage, "output_tokens", None)
            or getattr(usage, "candidates_token_count", 0)
        )
        total_tokens = _non_negative_int(
            getattr(usage, "total_tokens", None)
            or getattr(usage, "total_token_count", 0)
        )
    else:
        return (0, 0, 0)

    if total_tokens == 0 and (input_tokens or output_tokens):
        total_tokens = input_tokens + output_tokens
    return (input_tokens, output_tokens, total_tokens)


def extract_turn_tokens(
    messages: Iterable[Any], *, last_turn_only: bool = True
) -> dict[str, int]:
    """Suma tokens de todos los ``AIMessage`` del turno (incluye tool-calling)."""
    scope = _get_turn_messages(messages) if last_turn_only else list(messages or [])
    input_total = 0
    output_total = 0
    tokens_total = 0
    calls = 0

    for msg in scope:
        if not _is_ai_message(msg):
            continue
        calls += 1
        input_tokens, output_tokens, total_tokens = extract_message_tokens(msg)
        input_total += input_tokens
        output_total += output_tokens
        tokens_total += total_tokens

    if tokens_total == 0 and (input_total or output_total):
        tokens_total = input_total + output_total

    return {
        "llm_calls": calls,
        "input_tokens": input_total,
        "output_tokens": output_total,
        "total_tokens": tokens_total,
    }


def calculate_cost_usd(
    input_tokens: int,
    output_tokens: int,
    *,
    model: str = LLM_MODEL,
    input_price: float | None = None,
    output_price: float | None = None,
) -> float | None:
    """Calcula el costo en USD o devuelve ``None`` si no hay tarifa conocida."""
    price_in, price_out = get_model_prices(
        model, input_price=input_price, output_price=output_price
    )
    if price_in is None or price_out is None:
        return None
    clean_in = max(0, int(input_tokens))
    clean_out = max(0, int(output_tokens))
    return (clean_in * price_in + clean_out * price_out) / 1_000_000.0


def format_cost_usd(cost: float | None) -> str:
    """Formatea un costo en USD para UI/consola o ``'n/d'`` si es ``None``."""
    if cost is None:
        return "n/d"
    if cost == 0.0:
        return "$0.0000"
    if cost < 0.01:
        return f"${cost:.6f}"
    return f"${cost:.4f}"


def summarize_turn_cost(
    messages: Iterable[Any],
    *,
    model: str = LLM_MODEL,
    last_turn_only: bool = True,
    input_price: float | None = None,
    output_price: float | None = None,
) -> dict[str, Any]:
    """Devuelve métricas completas de tokens y costo de un turno."""
    tokens = extract_turn_tokens(messages, last_turn_only=last_turn_only)
    price_in, price_out = get_model_prices(
        model, input_price=input_price, output_price=output_price
    )
    cost = calculate_cost_usd(
        tokens["input_tokens"],
        tokens["output_tokens"],
        model=model,
        input_price=price_in,
        output_price=price_out,
    )
    return {
        "model": model,
        "llm_calls": tokens["llm_calls"],
        "input_tokens": tokens["input_tokens"],
        "output_tokens": tokens["output_tokens"],
        "total_tokens": tokens["total_tokens"],
        "input_price_1m": price_in,
        "output_price_1m": price_out,
        "cost_usd": cost,
        "cost_text": format_cost_usd(cost),
    }


def initial_cost() -> dict[str, Any]:
    """Estructura vacía para el acumulado de conversación."""
    return {
        "turns": 0,
        "llm_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "cost_usd": 0.0,
        "cost_available": True,
        "cost_text": "$0.0000",
    }


def accumulate_cost(
    accumulated: dict[str, Any] | None, turn: dict[str, Any]
) -> dict[str, Any]:
    """Acumula las métricas de ``turn`` sobre el total de la conversación."""
    base = dict(accumulated) if accumulated else initial_cost()
    turns = int(base.get("turns", 0)) + 1
    calls = int(base.get("llm_calls", 0)) + int(turn.get("llm_calls", 0))
    input_tokens = int(base.get("input_tokens", 0)) + int(turn.get("input_tokens", 0))
    output_tokens = int(base.get("output_tokens", 0)) + int(turn.get("output_tokens", 0))
    total_tokens = int(base.get("total_tokens", 0)) + int(turn.get("total_tokens", 0))

    prev_available = bool(base.get("cost_available", base.get("cost_usd") is not None))
    turn_cost = turn.get("cost_usd")
    if prev_available and turn_cost is not None:
        total_cost: float | None = float(base.get("cost_usd") or 0.0) + float(turn_cost)
        available = True
    else:
        total_cost = None
        available = False

    return {
        "turns": turns,
        "llm_calls": calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cost_usd": total_cost,
        "cost_available": available,
        "cost_text": format_cost_usd(total_cost),
    }


__all__ = [
    "MODEL_PRICES_USD_1M",
    "accumulate_cost",
    "calculate_cost_usd",
    "extract_message_tokens",
    "extract_turn_tokens",
    "format_cost_usd",
    "get_model_prices",
    "initial_cost",
    "summarize_turn_cost",
]
