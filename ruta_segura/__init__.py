"""Ruta Segura — geocodificación y tools de rutas.

Las tools públicas devuelven JSON compacto para el orquestador. La interfaz
Streamlit (``app.py``) y los mapas agregan el aviso académico.
"""

from . import core as config
from .core import (
    GeocodeResult,
    Persona,
    SafePoint,
    SafePointRegistry,
    ThreatZones,
    leer_fichas_puntos_seguros,
)
from .geocoding import (
    CatalogoLugares,
    ChromaPlaceIndex,
    Geocoder,
    NominatimClient,
)
from .graph import get_network
from .routing import configurar_indice_lugares, ruta_brigada, ruta_evacuacion

__all__ = [
    "CatalogoLugares",
    "ChromaPlaceIndex",
    "GeocodeResult",
    "Geocoder",
    "configurar_indice_lugares",
    "NominatimClient",
    "Persona",
    "SafePoint",
    "SafePointRegistry",
    "ThreatZones",
    "config",
    "get_network",
    "leer_fichas_puntos_seguros",
    "ruta_brigada",
    "ruta_evacuacion",
]
