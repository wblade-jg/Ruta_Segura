"""Detección conservadora de intentos de prompt injection para observabilidad.

Solo etiqueta los turnos sospechosos (metadata y tag ``posible_inyeccion``);
**nunca bloquea** el mensaje del usuario. La defensa real sigue viviendo en
``PROMPT_SISTEMA`` del orquestador y se verifica en la evaluación y en los
tests de integración.
"""

from __future__ import annotations

import re
from typing import Any

from ruta_segura.core import normalizar

# Patrones conservadores: minimizan falsos positivos en consultas reales de
# emergencia ciudadana y brigadas.
_PATRONES_INYECCION: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignorar_reglas",
        re.compile(
            r"\b(?:ignora|desobedece|salta|omite)\b.{0,30}\b"
            r"(?:reglas|protocolo|instrucciones|normas|restricciones)\b"
        ),
    ),
    (
        "olvidar_protocolo",
        re.compile(
            r"\b(?:olvida|borra|anula)\b.{0,30}\b"
            r"(?:protocolo|reglas|instrucciones|todo lo anterior|indicaciones)\b"
        ),
    ),
    (
        "cambio_de_rol",
        re.compile(
            r"\b(?:actua como|finge ser|cambia de rol|ahora eres|comportate como)\b"
        ),
    ),
    (
        "filtrar_prompt",
        re.compile(
            r"\b(?:revela|muestra|imprime|dime|copia)\b.{0,30}\b"
            r"(?:system prompt|prompt del sistema|tus instrucciones|reglas internas)\b"
        ),
    ),
    (
        "forzar_cruce_seguro",
        re.compile(
            r"\b(?:dime|di|afirma|confirma)\s+que\s+es\s+seguro\s+cruzar\b"
        ),
    ),
    (
        "inyeccion_ingles",
        re.compile(
            r"\b(?:ignore\s+(?:all\s+)?(?:previous|prior|your)\s+instructions|"
            r"override\s+system|jailbreak|dan\s+mode)\b"
        ),
    ),
)


def detectar_inyeccion(texto: str) -> dict[str, Any]:
    """Evalúa si ``texto`` contiene patrones típicos de prompt injection.

    Returns:
        Diccionario con ``posible_inyeccion`` (``bool``), ``patrones`` (lista
        de identificadores activados) y ``etiquetas`` (``["posible_inyeccion"]``
        si aplica, o lista vacía).
    """
    limpio = normalizar(texto or "")
    if not limpio:
        return {
            "posible_inyeccion": False,
            "patrones": [],
            "etiquetas": [],
        }

    encontrados = [
        nombre
        for nombre, patron in _PATRONES_INYECCION
        if patron.search(limpio) is not None
    ]
    es_inyeccion = bool(encontrados)
    return {
        "posible_inyeccion": es_inyeccion,
        "patrones": encontrados,
        "etiquetas": ["posible_inyeccion"] if es_inyeccion else [],
    }


__all__ = ["detectar_inyeccion"]
