"""Envoltura de las tools de rutas de ``ruta_segura``.

Este módulo **no reimplementa** geocodificación, Dijkstra ni TSP: expone las
mismas tools que ya prueba el motor para que el orquestador las registre.
"""

from __future__ import annotations

from ruta_segura.routing import ruta_brigada, ruta_evacuacion

TOOLS_RUTAS = (ruta_evacuacion, ruta_brigada)

__all__ = ["TOOLS_RUTAS", "ruta_brigada", "ruta_evacuacion"]
