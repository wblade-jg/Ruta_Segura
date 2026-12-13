"""Cálculo de tokens y costo USD por turno y por conversación.

Suma ``usage_metadata`` de todos los ``AIMessage`` generados en un turno
(incluidas las invocaciones intermedias de tool-calling). Los precios base se
toman de la documentación oficial de la API de Gemini y pueden sobrescribirse
mediante ``PRECIO_ENTRADA_USD_1M`` y ``PRECIO_SALIDA_USD_1M``.
"""

from __future__ import annotations

import os
from typing import Any, Iterable

from .config import MODELO_LLM, cargar_entorno
from .ui import _mensajes_del_turno

# Precios oficiales por 1 millón de tokens (entrada, salida) en USD — nivel
# estándar de pago en Google AI Studio / Gemini API (verificado en ai.google.dev).
# Para modelos no registrados y sin override en env se devuelve None ("n/d").
PRECIOS_MODELOS_USD_1M: dict[str, tuple[float, float]] = {
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.0-flash": (0.10, 0.40),
}


def _leer_precio_env(nombre: str) -> float | None:
    cargar_entorno()
    crudo = os.getenv(nombre, "").strip()
    if not crudo:
        return None
    try:
        valor = float(crudo)
    except ValueError:
        return None
    return valor if valor >= 0.0 else None


def obtener_precios_modelo(
    modelo: str = MODELO_LLM,
    *,
    precio_entrada: float | None = None,
    precio_salida: float | None = None,
) -> tuple[float | None, float | None]:
    """Devuelve ``(usd_1m_entrada, usd_1m_salida)`` o ``(None, None)``."""
    base = PRECIOS_MODELOS_USD_1M.get((modelo or "").strip())
    default_in = base[0] if base else None
    default_out = base[1] if base else None

    env_in = _leer_precio_env("PRECIO_ENTRADA_USD_1M")
    env_out = _leer_precio_env("PRECIO_SALIDA_USD_1M")

    final_in = (
        precio_entrada
        if precio_entrada is not None
        else (env_in if env_in is not None else default_in)
    )
    final_out = (
        precio_salida
        if precio_salida is not None
        else (env_out if env_out is not None else default_out)
    )
    return final_in, final_out


def _es_mensaje_ai(mensaje: Any) -> bool:
    if isinstance(mensaje, dict):
        return mensaje.get("role") == "assistant" or mensaje.get("type") == "ai"
    return getattr(mensaje, "type", None) == "ai"


def _entero_no_negativo(valor: Any) -> int:
    try:
        return max(0, int(valor or 0))
    except (TypeError, ValueError):
        return 0


def extraer_tokens_mensaje(mensaje: Any) -> tuple[int, int, int]:
    """Extrae ``(input_tokens, output_tokens, total_tokens)`` de un mensaje."""
    usage = (
        mensaje.get("usage_metadata")
        if isinstance(mensaje, dict)
        else getattr(mensaje, "usage_metadata", None)
    )
    if not usage:
        resp_meta = (
            mensaje.get("response_metadata")
            if isinstance(mensaje, dict)
            else getattr(mensaje, "response_metadata", None)
        )
        if isinstance(resp_meta, dict):
            usage = resp_meta.get("usage_metadata") or resp_meta.get("token_usage")

    if isinstance(usage, dict):
        entrada = _entero_no_negativo(
            usage.get("input_tokens")
            if usage.get("input_tokens") is not None
            else usage.get("prompt_tokens", usage.get("prompt_token_count"))
        )
        salida = _entero_no_negativo(
            usage.get("output_tokens")
            if usage.get("output_tokens") is not None
            else usage.get("completion_tokens", usage.get("candidates_token_count"))
        )
        total = _entero_no_negativo(
            usage.get("total_tokens", usage.get("total_token_count"))
        )
    elif usage is not None:
        entrada = _entero_no_negativo(
            getattr(usage, "input_tokens", None)
            or getattr(usage, "prompt_token_count", 0)
        )
        salida = _entero_no_negativo(
            getattr(usage, "output_tokens", None)
            or getattr(usage, "candidates_token_count", 0)
        )
        total = _entero_no_negativo(
            getattr(usage, "total_tokens", None)
            or getattr(usage, "total_token_count", 0)
        )
    else:
        return (0, 0, 0)

    if total == 0 and (entrada or salida):
        total = entrada + salida
    return (entrada, salida, total)


def extraer_tokens_turno(
    mensajes: Iterable[Any], *, solo_ultimo_turno: bool = True
) -> dict[str, int]:
    """Suma tokens de todos los ``AIMessage`` del turno (incluye tool-calling)."""
    alcance = (
        _mensajes_del_turno(mensajes) if solo_ultimo_turno else list(mensajes or [])
    )
    input_total = 0
    output_total = 0
    tokens_total = 0
    llamadas = 0

    for msg in alcance:
        if not _es_mensaje_ai(msg):
            continue
        llamadas += 1
        entrada, salida, total = extraer_tokens_mensaje(msg)
        input_total += entrada
        output_total += salida
        tokens_total += total

    if tokens_total == 0 and (input_total or output_total):
        tokens_total = input_total + output_total

    return {
        "llamadas_llm": llamadas,
        "input_tokens": input_total,
        "output_tokens": output_total,
        "total_tokens": tokens_total,
    }


def calcular_costo_usd(
    input_tokens: int,
    output_tokens: int,
    *,
    modelo: str = MODELO_LLM,
    precio_entrada: float | None = None,
    precio_salida: float | None = None,
) -> float | None:
    """Calcula el costo en USD o devuelve ``None`` si no hay tarifa conocida."""
    p_in, p_out = obtener_precios_modelo(
        modelo, precio_entrada=precio_entrada, precio_salida=precio_salida
    )
    if p_in is None or p_out is None:
        return None
    entrada = max(0, int(input_tokens))
    salida = max(0, int(output_tokens))
    return (entrada * p_in + salida * p_out) / 1_000_000.0


def formatear_costo_usd(costo: float | None) -> str:
    """Formatea un costo en USD para UI/consola o ``'n/d'`` si es ``None``."""
    if costo is None:
        return "n/d"
    if costo == 0.0:
        return "$0.0000"
    if costo < 0.01:
        return f"${costo:.6f}"
    return f"${costo:.4f}"


def resumen_costo_turno(
    mensajes: Iterable[Any],
    *,
    modelo: str = MODELO_LLM,
    solo_ultimo_turno: bool = True,
    precio_entrada: float | None = None,
    precio_salida: float | None = None,
) -> dict[str, Any]:
    """Devuelve métricas completas de tokens y costo de un turno."""
    tokens = extraer_tokens_turno(mensajes, solo_ultimo_turno=solo_ultimo_turno)
    p_in, p_out = obtener_precios_modelo(
        modelo, precio_entrada=precio_entrada, precio_salida=precio_salida
    )
    costo = calcular_costo_usd(
        tokens["input_tokens"],
        tokens["output_tokens"],
        modelo=modelo,
        precio_entrada=p_in,
        precio_salida=p_out,
    )
    return {
        "modelo": modelo,
        "llamadas_llm": tokens["llamadas_llm"],
        "input_tokens": tokens["input_tokens"],
        "output_tokens": tokens["output_tokens"],
        "total_tokens": tokens["total_tokens"],
        "precio_entrada_1m": p_in,
        "precio_salida_1m": p_out,
        "costo_usd": costo,
        "costo_texto": formatear_costo_usd(costo),
    }


def costo_inicial() -> dict[str, Any]:
    """Estructura vacía para el acumulado de conversación."""
    return {
        "turnos": 0,
        "llamadas_llm": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "costo_usd": 0.0,
        "costo_disponible": True,
        "costo_texto": "$0.0000",
    }


def acumular_costo(
    acumulado: dict[str, Any] | None, turno: dict[str, Any]
) -> dict[str, Any]:
    """Acumula las métricas de ``turno`` sobre el total de la conversación."""
    base = dict(acumulado) if acumulado else costo_inicial()
    turnos = int(base.get("turnos", 0)) + 1
    llamadas = int(base.get("llamadas_llm", 0)) + int(turno.get("llamadas_llm", 0))
    entrada = int(base.get("input_tokens", 0)) + int(turno.get("input_tokens", 0))
    salida = int(base.get("output_tokens", 0)) + int(turno.get("output_tokens", 0))
    total = int(base.get("total_tokens", 0)) + int(turno.get("total_tokens", 0))

    disponible = bool(base.get("costo_disponible", True)) and (
        turno.get("costo_usd") is not None
    )
    if disponible:
        costo_usd: float | None = float(base.get("costo_usd") or 0.0) + float(
            turno["costo_usd"]
        )
    else:
        costo_usd = None

    return {
        "turnos": turnos,
        "llamadas_llm": llamadas,
        "input_tokens": entrada,
        "output_tokens": salida,
        "total_tokens": total,
        "costo_usd": costo_usd,
        "costo_disponible": disponible,
        "costo_texto": formatear_costo_usd(costo_usd),
    }


__all__ = [
    "PRECIOS_MODELOS_USD_1M",
    "acumular_costo",
    "calcular_costo_usd",
    "costo_inicial",
    "extraer_tokens_mensaje",
    "extraer_tokens_turno",
    "formatear_costo_usd",
    "obtener_precios_modelo",
    "resumen_costo_turno",
]
