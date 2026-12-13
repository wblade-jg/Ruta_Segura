"""Capa de agentes de Ruta Segura.

El paquete agrupa el orquestador y los agentes de normativa, lugares, rutas,
multimodal y acción. La configuración común vive en :mod:`asistente.config`.
"""

from __future__ import annotations

from .config import AVISO_ACADEMICO, ConfiguracionError

__all__ = ["AVISO_ACADEMICO", "ConfiguracionError"]
