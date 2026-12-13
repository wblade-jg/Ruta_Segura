"""Ruta Segura — geocodificación y tools de rutas.

Las tools públicas devuelven JSON compacto para el orquestador. La interfaz
Streamlit (``app.py``) y los mapas agregan el aviso académico.
"""

from . import core as config
from .core import (
    GeocodeResult,
    Person,
    SafePoint,
    SafePointRegistry,
    ThreatZones,
    read_safe_point_sheets,
)
from .geocoding import (
    ChromaPlaceIndex,
    Geocoder,
    NominatimClient,
    PlaceCatalog,
)
from .graph import get_network
from .routing import brigade_route_tool, configure_places_index, evacuate_route_tool

__all__ = [
    "ChromaPlaceIndex",
    "Geocoder",
    "GeocodeResult",
    "NominatimClient",
    "Person",
    "PlaceCatalog",
    "SafePoint",
    "SafePointRegistry",
    "ThreatZones",
    "brigade_route_tool",
    "config",
    "configure_places_index",
    "evacuate_route_tool",
    "get_network",
    "read_safe_point_sheets",
]
