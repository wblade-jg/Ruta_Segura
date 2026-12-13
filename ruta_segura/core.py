"""Núcleo del proyecto: configuración, modelos, amenazas y puntos seguros.

Este módulo reúne las piezas estables que comparten la geocodificación y el
ruteo. Los módulos internos lo importan como ``config`` para conservar la
lectura ``config.WALK_SPEED_KMH``.
"""

from __future__ import annotations

import json
import math
import os
from os import replace as _os_replace
import re
import tempfile
import threading
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

import geopandas as gpd
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.prepared import prep

# ---------------------------------------------------------------------------
# Rutas y límites geográficos
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
MAP_DATA_DIR = BASE_DIR / "datos_mapa"
OUTPUTS_DIR = BASE_DIR / "salidas"

ACADEMIC_NOTICE = (
    "⚠️ Ejercicio académico de simulación. No reemplaza los canales oficiales "
    "(SGR, Municipio de Quito, ECU 911). Ante una emergencia real, sigue las "
    "indicaciones oficiales."
)
GEOCODING_CACHE_PATH = MAP_DATA_DIR / "cache_geocodificacion.json"
PLACE_CATALOG_PATH = MAP_DATA_DIR / "catalogo_lugares_chillos.json"
CAPACITY_STATE_PATH = OUTPUTS_DIR / "estado_cupos.json"

WALK_GRAPH_PATH = MAP_DATA_DIR / "grafo_chillos_walk.graphml"
DRIVE_GRAPH_PATH = MAP_DATA_DIR / "grafo_chillos_drive.graphml"
THREAT_ZONES_PATH = MAP_DATA_DIR / "zonas_amenaza_volcanica.geojson"
SAFE_POINT_SHEETS_PATH = MAP_DATA_DIR / "fichas_puntos_seguros.txt"

MIN_LAT = -0.352936
MAX_LAT = -0.227060
MIN_LON = -78.522940
MAX_LON = -78.397117
VIEWBOX = f"{MIN_LON},{MAX_LAT},{MAX_LON},{MIN_LAT}"

# ---------------------------------------------------------------------------
# Parámetros del protocolo
# ---------------------------------------------------------------------------
WALK_SPEED_KMH = 4.0
REDUCED_WALK_SPEED_KMH = 2.0
VEHICLE_SPEED_KMH = 25.0
HIGHWAY_SPEED_KMH = 40.0
WALK_TIME_LIMIT_MIN = 30.0
WHEELCHAIR_THRESHOLD_KM = 1.0

VEHICLE_CAPACITIES = {
    "camioneta doble cabina": 4,
    "furgoneta adaptada": 6,
}

BRIGADE_BASE_ID = "PS-28"
BRIGADE_BASE_NAME = "Parque la Armenia"
BRIGADE_BASE_LAT = -0.270168
BRIGADE_BASE_LON = -78.470290

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = (
    "RutaSeguraAcademico/1.0 (https://github.com/wblade-jg/Ruta_Segura)"
)
NOMINATIM_MIN_INTERVAL_S = 1.1
NOMINATIM_TIMEOUT_S = 30
AMBIGUITY_METERS = 500.0


def is_within_bbox(lat: float, lon: float) -> bool:
    """True si la coordenada cae dentro del recorte de los grafos."""
    return MIN_LAT <= lat <= MAX_LAT and MIN_LON <= lon <= MAX_LON


def ensure_outputs_dir() -> None:
    """Crea la carpeta de salidas si todavía no existe."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Utilidades compartidas por el motor y los agentes
# ---------------------------------------------------------------------------
def compact_json(payload: dict[str, Any]) -> str:
    """Serializa el payload de una tool como JSON compacto."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def tool_error(
    tool_name: str, code: str, message: str, **extra: Any
) -> dict[str, Any]:
    """Construye el payload estándar de error de una tool."""
    return {
        "ok": False,
        "tool": tool_name,
        "error": code,
        "mensaje": message,
        **extra,
    }


def strip_accents(text: str) -> str:
    """Quita las marcas diacríticas de un texto."""
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize_text(text: str) -> str:
    """Minúsculas, sin acentos, sin signos y con espacios simples."""
    cleaned = strip_accents(text).lower()
    cleaned = re.sub(r"[^a-z0-9ñ]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia haversine aproximada en metros."""
    earth_radius_m = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * earth_radius_m * math.asin(min(1.0, math.sqrt(a)))


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------
@dataclass
class GeocodeResult:
    """Resultado normalizado de una consulta de geocodificación."""

    ok: bool
    lat: Optional[float] = None
    lon: Optional[float] = None
    name: Optional[str] = None
    source: str = ""
    confidence: float = 0.0
    display_name: Optional[str] = None
    sector: Optional[str] = None
    message: str = ""
    needs_disambiguation: bool = False
    candidates: list[dict[str, Any]] = field(default_factory=list)
    within_bbox: bool = True
    within_threat: Optional[bool] = None
    http_status: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        """Serializa el resultado de geocodificación a un diccionario."""
        return {
            "ok": self.ok,
            "lat": self.lat,
            "lon": self.lon,
            "name": self.name,
            "source": self.source,
            "confidence": self.confidence,
            "display_name": self.display_name,
            "sector": self.sector,
            "message": self.message,
            "needs_disambiguation": self.needs_disambiguation,
            "candidates": self.candidates,
            "within_bbox": self.within_bbox,
            "within_threat": self.within_threat,
            "http_status": self.http_status,
        }

    def __str__(self) -> str:
        return self.message or f"{self.name or 'Lugar'} ({self.lat}, {self.lon})"


@dataclass
class SafePoint:
    """Punto seguro oficial cargado desde las fichas."""

    id: str
    name: str
    lat: float
    lon: float
    capacity: int
    address: str = ""
    point_type: str = "punto seguro de concentración"
    # available_capacity es un snapshot usado al construir el objeto.
    # El cupo actualizado siempre viene de SafePointRegistry.available_capacity().
    available_capacity: Optional[int] = None

    @property
    def available(self) -> int:
        """Devuelve el cupo disponible no negativo del punto seguro."""
        if self.available_capacity is None:
            return self.capacity
        return max(0, int(self.available_capacity))


@dataclass
class Person:
    """Persona o parada individual para evacuación en brigada."""

    name: str
    lat: float
    lon: float
    condition: str = "ninguna"
    phone: str = ""
    address: str = ""
    geocoding_source: str = ""
    group: str = ""

    @property
    def uses_wheelchair(self) -> bool:
        """Indica si la condición registrada requiere silla de ruedas."""
        text = (self.condition or "").lower()
        return "silla" in text or "wheelchair" in text or "ruedas" in text

    @property
    def equivalent_slots(self) -> int:
        """Devuelve los cupos equivalentes que ocupa en el vehículo."""
        return 2 if self.uses_wheelchair else 1


@dataclass
class GraphAccess:
    """Nodo seguro y, si aplica, tramo de salida desde la zona de amenaza."""

    node: int
    lat: float
    lon: float
    pre_path: list[int] = field(default_factory=list)
    pre_length: float = 0.0
    inside_threat: bool = False
    snapped_node: Optional[int] = None
    note: str = ""


@dataclass
class TripStop:
    """Parada ordenada de recogida dentro de un viaje de brigada."""

    person: Person
    access: GraphAccess
    order: int


@dataclass
class TripPlan:
    """Plan completo de un viaje de brigada con rutas y tiempos."""

    number: int
    people: list[Person]
    stops: list[TripStop]
    destination: SafePoint
    distance_km: float
    driving_time_min: float
    boarding_time_min: float
    total_time_min: float
    return_to_base_km: float
    remaining_destination_capacity: int = 0
    route_nodes: list[int] = field(default_factory=list)
    segment_routes: list[list[int]] = field(default_factory=list)
    tsp_comparison: dict[str, Any] = field(default_factory=dict)
    pre_segments: list[dict[str, Any]] = field(default_factory=list)

    @property
    def equivalent_occupancy(self) -> int:
        """Suma de cupos equivalentes ocupados en este viaje."""
        return sum(p.equivalent_slots for p in self.people)


# ---------------------------------------------------------------------------
# Zonas de amenaza
# ---------------------------------------------------------------------------
class ThreatZones:
    """Zonas cargadas del GeoJSON; solo Cotopaxi filtra aristas."""

    def __init__(self, gdf: gpd.GeoDataFrame) -> None:
        """Inicializa las zonas de amenaza validando la presencia de Cotopaxi."""
        self.gdf = gdf
        if self.gdf.crs is None:
            self.gdf = self.gdf.set_crs("EPSG:4326")

        cotopaxi = self.gdf[self.gdf["nam"] == "Cotopaxi"]
        if cotopaxi.empty:
            raise ValueError(
                "El GeoJSON no contiene la zona 'Cotopaxi'. "
                "No se puede construir el grafo seguro."
            )
        try:
            self.cotopaxi: BaseGeometry = cotopaxi.geometry.union_all()
        except AttributeError:  # compatibilidad con Shapely < 2
            self.cotopaxi = cotopaxi.geometry.unary_union  # type: ignore[attr-defined]
        self._cotopaxi_prep = prep(self.cotopaxi)

    def contains(self, lat: float, lon: float) -> bool:
        """True si la coordenada cae dentro de la zona de amenaza del Cotopaxi."""
        return bool(self._cotopaxi_prep.intersects(Point(lon, lat)))

    def contains_point(self, point: Point) -> bool:
        """True si el punto Shapely intersecta la zona del Cotopaxi."""
        return bool(self._cotopaxi_prep.intersects(point))

    def distance_m(self, lat: float, lon: float) -> float:
        """Distancia aproximada al borde de Cotopaxi (0 si está dentro)."""
        point = Point(lon, lat)
        if self._cotopaxi_prep.intersects(point):
            return 0.0
        return float(self.cotopaxi.distance(point) * 111_320.0)

    def intersects(self, geometry: BaseGeometry) -> bool:
        """True si una geometría intersecta la zona del Cotopaxi."""
        return bool(self._cotopaxi_prep.intersects(geometry))

    def names(self) -> list[str]:
        """Devuelve la lista ordenada de nombres de volcanes en el GeoJSON."""
        return sorted(str(x) for x in self.gdf["nam"].dropna().unique())


@lru_cache(maxsize=1)
def get_threat_zones() -> ThreatZones:
    """Carga y cachea las zonas de amenaza volcánica desde el GeoJSON."""
    return ThreatZones(gpd.read_file(THREAT_ZONES_PATH))


# ---------------------------------------------------------------------------
# Puntos seguros
# ---------------------------------------------------------------------------
def read_safe_point_sheets(
    file_path: Path | str = SAFE_POINT_SHEETS_PATH,
) -> list[SafePoint]:
    """Lee las fichas separadas por ``---`` y devuelve los puntos seguros."""
    text = Path(file_path).read_text(encoding="utf-8")
    points: list[SafePoint] = []
    blocks = [b for b in text.split("---") if "ID:" in b and "LATITUD:" in b]
    for block in blocks:
        fields: dict[str, str] = {}
        for line in block.strip().splitlines():
            if ": " in line:
                key, value = line.split(": ", 1)
                fields[key.strip()] = value.strip()

        try:
            capacity = int(
                fields.get("Capacidad (personas)", "0")
                .replace(".", "")
                .replace(",", "")
                .strip()
            )
        except ValueError:
            capacity = 0

        points.append(
            SafePoint(
                id=fields.get("ID", ""),
                name=fields.get("Nombre", "Sin nombre"),
                lat=float(fields["LATITUD"]),
                lon=float(fields["LONGITUD"]),
                capacity=capacity,
                address=fields.get("Dirección", ""),
                point_type=fields.get("Tipo", "punto seguro de concentración"),
                available_capacity=capacity,
            )
        )
    return points


class SafePointRegistry:
    """Registro de puntos seguros con cupos persistentes."""

    _singleton: Optional["SafePointRegistry"] = None
    _singleton_lock = threading.Lock()

    def __init__(
        self,
        points: Optional[Iterable[SafePoint]] = None,
        state_path: Path | str = CAPACITY_STATE_PATH,
        threat_zones: Optional[ThreatZones] = None,
    ) -> None:
        """Inicializa el registro cargando fichas y estado persistido."""
        self._threat = threat_zones or get_threat_zones()
        self._points = (
            list(points) if points is not None else read_safe_point_sheets()
        )
        self._by_id = {p.id: p for p in self._points}
        self._state_path = Path(state_path)
        self._lock = threading.RLock()
        self._occupied: dict[str, int] = {}
        self._load_state()

    @classmethod
    def instance(cls) -> "SafePointRegistry":
        """Devuelve la instancia singleton del registro."""
        with cls._singleton_lock:
            if cls._singleton is None:
                cls._singleton = cls()
            return cls._singleton

    @classmethod
    def reset_singleton(cls) -> None:
        """Reinicia la instancia singleton (uso en pruebas)."""
        with cls._singleton_lock:
            cls._singleton = None

    def _load_state(self) -> None:
        """Carga los cupos ocupados desde disco si el archivo existe."""
        if not self._state_path.exists():
            return
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            occupied = data.get("ocupados", {}) if isinstance(data, dict) else {}
            if isinstance(occupied, dict):
                self._occupied = {
                    str(k): max(0, int(v))
                    for k, v in occupied.items()
                    if str(k) in self._by_id and v is not None
                }
        except (TypeError, ValueError, OSError):
            self._occupied = {}

    def _save_state(self) -> None:
        """Persiste atómicamente los cupos ocupados en ``estado_cupos.json``."""
        with self._lock:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            content = json.dumps(
                {"ocupados": self._occupied}, ensure_ascii=False, indent=2
            )
            fd, tmp_name = tempfile.mkstemp(
                prefix=".estado_cupos_", suffix=".tmp", dir=self._state_path.parent
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                _os_replace(tmp_path, self._state_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise

    def occupied_count(self, point_id: str) -> int:
        """Devuelve cuántas personas están registradas en ``point_id``."""
        with self._lock:
            return int(self._occupied.get(point_id, 0))

    def available_capacity(self, point_id: str) -> int:
        """Devuelve el cupo restante para ``point_id``."""
        point = self._by_id.get(point_id)
        if point is None:
            raise KeyError(f"Punto seguro desconocido: {point_id}")
        return max(0, point.capacity - self.occupied_count(point_id))

    def get_point(self, point_id: str) -> SafePoint:
        """Devuelve una copia actualizada del ``SafePoint`` con su cupo actual."""
        base = self._by_id[point_id]
        return SafePoint(
            id=base.id,
            name=base.name,
            lat=base.lat,
            lon=base.lon,
            capacity=base.capacity,
            address=base.address,
            point_type=base.point_type,
            available_capacity=self.available_capacity(base.id),
        )

    def occupy(self, point_id: str, people_count: int = 1) -> bool:
        """Descuenta ``people_count`` cupos si hay disponibilidad y persiste."""
        if point_id not in self._by_id:
            raise KeyError(f"Punto seguro desconocido: {point_id}")
        if people_count <= 0:
            return True
        with self._lock:
            if self.available_capacity(point_id) < people_count:
                return False
            previous = dict(self._occupied)
            self._occupied[point_id] = self.occupied_count(point_id) + people_count
            try:
                self._save_state()
            except OSError:
                self._occupied = previous
                raise
            return True

    def release(self, point_id: str, people_count: int = 1) -> None:
        """Libera ``people_count`` cupos ocupados previamente y persiste."""
        if point_id not in self._by_id:
            raise KeyError(f"Punto seguro desconocido: {point_id}")
        with self._lock:
            previous = dict(self._occupied)
            current = self.occupied_count(point_id)
            self._occupied[point_id] = max(0, current - max(0, people_count))
            try:
                self._save_state()
            except OSError:
                self._occupied = previous
                raise

    def reset_capacities(self) -> None:
        """Reinicia todos los cupos ocupados a cero y persiste el estado."""
        with self._lock:
            previous = dict(self._occupied)
            self._occupied = {}
            try:
                self._save_state()
            except OSError:
                self._occupied = previous
                raise

    def candidates(self, require_capacity: bool = True) -> list[SafePoint]:
        """Puntos dentro del bbox, fuera de Cotopaxi y con cupo."""
        result: list[SafePoint] = []
        for point in self._points:
            if not is_within_bbox(point.lat, point.lon):
                continue
            if self._threat.contains(point.lat, point.lon):
                continue
            available = self.available_capacity(point.id)
            if require_capacity and available <= 0:
                continue
            result.append(
                SafePoint(
                    id=point.id,
                    name=point.name,
                    lat=point.lat,
                    lon=point.lon,
                    capacity=point.capacity,
                    address=point.address,
                    point_type=point.point_type,
                    available_capacity=available,
                )
            )
        return result
