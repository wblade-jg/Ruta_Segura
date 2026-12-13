"""Envoltura de las tools de rutas de ``ruta_segura``.

Este módulo **no reimplementa** geocodificación, Dijkstra ni TSP: expone las
mismas tools que ya prueba el motor para que el orquestador las registre.
"""

from __future__ import annotations

from ruta_segura.routing import brigade_route_tool, evacuate_route_tool

ROUTE_TOOLS = (evacuate_route_tool, brigade_route_tool)

__all__ = ["ROUTE_TOOLS", "brigade_route_tool", "evacuate_route_tool"]
