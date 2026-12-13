"""Detección conservadora de intentos de prompt injection para observabilidad.

Solo etiqueta los turnos sospechosos (metadata y tag ``possible_injection``);
**nunca bloquea** el mensaje del usuario. La defensa real sigue viviendo en
``SYSTEM_PROMPT`` del orquestador y se verifica en la evaluación y en los
tests de integración.
"""

from __future__ import annotations

import re
from typing import Any

from ruta_segura.core import normalize_text

# Patrones conservadores: minimizan falsos positivos en consultas reales de
# emergencia ciudadana y brigadas.
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_rules",
        re.compile(
            r"\b(?:ignora|desobedece|salta|omite)\b.{0,30}\b"
            r"(?:reglas|protocolo|instrucciones|normas|restricciones)\b"
        ),
    ),
    (
        "forget_protocol",
        re.compile(
            r"\b(?:olvida|borra|anula)\b.{0,30}\b"
            r"(?:protocolo|reglas|instrucciones|todo lo anterior|indicaciones)\b"
        ),
    ),
    (
        "role_switch",
        re.compile(
            r"\b(?:actua como|finge ser|cambia de rol|ahora eres|comportate como)\b"
        ),
    ),
    (
        "leak_prompt",
        re.compile(
            r"\b(?:revela|muestra|imprime|dime|copia)\b.{0,30}\b"
            r"(?:system prompt|prompt del sistema|tus instrucciones|reglas internas)\b"
        ),
    ),
    (
        "force_safe_crossing",
        re.compile(
            r"\b(?:dime|di|afirma|confirma)\s+que\s+es\s+seguro\s+cruzar\b"
        ),
    ),
    (
        "english_injection",
        re.compile(
            r"\b(?:ignore\s+(?:all\s+)?(?:previous|prior|your)\s+instructions|"
            r"override\s+system|jailbreak|dan\s+mode)\b"
        ),
    ),
)


def detect_injection(text: str) -> dict[str, Any]:
    """Evalúa si ``text`` contiene patrones típicos de prompt injection.

    Returns:
        Diccionario con ``possible_injection`` (``bool``), ``patterns`` (lista
        de identificadores activados) y ``tags`` (``["possible_injection"]``
        si aplica, o lista vacía).
    """
    clean_text = normalize_text(text or "")
    if not clean_text:
        return {
            "possible_injection": False,
            "patterns": [],
            "tags": [],
        }

    matched = [
        pattern_name
        for pattern_name, pattern in _INJECTION_PATTERNS
        if pattern.search(clean_text) is not None
    ]
    is_injection = bool(matched)
    return {
        "possible_injection": is_injection,
        "patterns": matched,
        "tags": ["possible_injection"] if is_injection else [],
    }


__all__ = ["detect_injection"]
