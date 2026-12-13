"""Núcleo del proyecto: configuración, modelos, amenazas y puntos seguros.

Este módulo reúne las piezas estables que comparten la geocodificación y el
ruteo. Los módulos internos lo importan como ``config`` para conservar la
lectura ``config.VELOCIDAD_PIE_KMH``.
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
DATOS_MAPA = BASE_DIR / "datos_mapa"
SALIDAS = BASE_DIR / "salidas"

AVISO_ACADEMICO = (
    "⚠️ Ejercicio académico de simulación. No reemplaza los canales oficiales "
    "(SGR, Municipio de Quito, ECU 911). Ante una emergencia real, sigue las "
    "indicaciones oficiales."
)
CACHE_GEOCODIFICACION = DATOS_MAPA / "cache_geocodificacion.json"
CATALOGO_LUGARES = DATOS_MAPA / "catalogo_lugares_chillos.json"
ESTADO_CUPOS = SALIDAS / "estado_cupos.json"

GRAFO_WALK = DATOS_MAPA / "grafo_chillos_walk.graphml"
GRAFO_DRIVE = DATOS_MAPA / "grafo_chillos_drive.graphml"
ZONAS_AMENAZA = DATOS_MAPA / "zonas_amenaza_volcanica.geojson"
FICHAS_PUNTOS_SEGUROS = DATOS_MAPA / "fichas_puntos_seguros.txt"

MIN_LAT = -0.352936
MAX_LAT = -0.227060
MIN_LON = -78.522940
MAX_LON = -78.397117
VIEWBOX = f"{MIN_LON},{MAX_LAT},{MAX_LON},{MIN_LAT}"

# ---------------------------------------------------------------------------
# Parámetros del protocolo
# ---------------------------------------------------------------------------
VELOCIDAD_PIE_KMH = 4.0
VELOCIDAD_PIE_REDUCIDA_KMH = 2.0
VELOCIDAD_VEHICULO_KMH = 25.0
VELOCIDAD_AUTOPISTA_KMH = 40.0
LIMITE_PIE_MIN = 30.0
UMBRAL_SILLA_RUEDAS_KM = 1.0

CAPACIDAD_VEHICULOS = {
    "camioneta doble cabina": 4,
    "furgoneta adaptada": 6,
}

BASE_BRIGADA_ID = "PS-28"
BASE_BRIGADA_NOMBRE = "Parque la Armenia"
BASE_BRIGADA_LAT = -0.270168
BASE_BRIGADA_LON = -78.470290

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = (
    "RutaSeguraAcademico/1.0 (proyecto academico semillero; "
    "contacto: equipo5-rutasegura@example.org)"
)
NOMINATIM_MIN_INTERVALO_S = 1.1
NOMINATIM_TIMEOUT_S = 30
AMBIGUEDAD_METROS = 500.0


def dentro_bbox(lat: float, lon: float) -> bool:
    """True si la coordenada cae dentro del recorte de los grafos."""
    return MIN_LAT <= lat <= MAX_LAT and MIN_LON <= lon <= MAX_LON


def asegurar_salidas() -> None:
    SALIDAS.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Utilidades compartidas por el motor y los agentes
# ---------------------------------------------------------------------------
def json_compacto(payload: dict[str, Any]) -> str:
    """Serializa el payload de una tool como JSON compacto."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def error_tool(
    tool_name: str, code: str, mensaje: str, **extra: Any
) -> dict[str, Any]:
    """Construye el payload estándar de error de una tool."""
    return {
        "ok": False,
        "tool": tool_name,
        "error": code,
        "mensaje": mensaje,
        **extra,
    }


def sin_acentos(texto: str) -> str:
    """Quita las marcas diacríticas de un texto."""
    descompuesto = unicodedata.normalize("NFKD", str(texto))
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos, sin signos y con espacios simples."""
    texto = sin_acentos(texto).lower()
    texto = re.sub(r"[^a-z0-9ñ]+", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia haversine aproximada en metros."""
    radio = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radio * math.asin(min(1.0, math.sqrt(a)))


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------
@dataclass
class GeocodeResult:
    ok: bool
    lat: Optional[float] = None
    lon: Optional[float] = None
    nombre: Optional[str] = None
    fuente: str = ""
    confianza: float = 0.0
    display_name: Optional[str] = None
    sector: Optional[str] = None
    mensaje: str = ""
    necesita_desambiguacion: bool = False
    candidatos: list[dict[str, Any]] = field(default_factory=list)
    dentro_bbox: bool = True
    dentro_amenaza: Optional[bool] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "lat": self.lat,
            "lon": self.lon,
            "nombre": self.nombre,
            "fuente": self.fuente,
            "confianza": self.confianza,
            "display_name": self.display_name,
            "sector": self.sector,
            "mensaje": self.mensaje,
            "necesita_desambiguacion": self.necesita_desambiguacion,
            "candidatos": self.candidatos,
            "dentro_bbox": self.dentro_bbox,
            "dentro_amenaza": self.dentro_amenaza,
        }

    def __str__(self) -> str:
        return self.mensaje or f"{self.nombre or 'Lugar'} ({self.lat}, {self.lon})"


@dataclass
class SafePoint:
    id: str
    nombre: str
    lat: float
    lon: float
    capacidad: int
    direccion: str = ""
    tipo: str = "punto seguro de concentración"
    # cupo_disponible es un snapshot usado al construir el objeto.
    # El cupo actualizado siempre viene de SafePointRegistry.cupo().
    cupo_disponible: Optional[int] = None

    @property
    def cupo(self) -> int:
        if self.cupo_disponible is None:
            return self.capacidad
        return max(0, int(self.cupo_disponible))

@dataclass
class Persona:
    nombre: str
    lat: float
    lon: float
    condicion: str = "ninguna"
    telefono: str = ""
    direccion: str = ""
    fuente_geocodificacion: str = ""
    grupo: str = ""

    @property
    def es_silla_ruedas(self) -> bool:
        texto = (self.condicion or "").lower()
        return "silla" in texto or "wheelchair" in texto or "ruedas" in texto

    @property
    def cupos_equivalentes(self) -> int:
        return 2 if self.es_silla_ruedas else 1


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
    nota: str = ""


@dataclass
class TripStop:
    persona: Persona
    access: GraphAccess
    orden: int


@dataclass
class TripPlan:
    numero: int
    personas: list[Persona]
    paradas: list[TripStop]
    destino: SafePoint
    distancia_km: float
    tiempo_conduccion_min: float
    tiempo_abordaje_min: float
    tiempo_total_min: float
    retorno_base_km: float
    cupo_restante_destino: int = 0
    ruta_nodos: list[int] = field(default_factory=list)
    rutas_por_tramo: list[list[int]] = field(default_factory=list)
    comparacion_tsp: dict[str, Any] = field(default_factory=dict)
    pre_tramos: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ocupacion_equivalente(self) -> int:
        return sum(p.cupos_equivalentes for p in self.personas)


# ---------------------------------------------------------------------------
# Zonas de amenaza
# ---------------------------------------------------------------------------
class ThreatZones:
    """Zonas cargadas del GeoJSON; solo Cotopaxi filtra aristas."""

    def __init__(self, gdf: gpd.GeoDataFrame) -> None:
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

    def contiene(self, lat: float, lon: float) -> bool:
        return bool(self._cotopaxi_prep.intersects(Point(lon, lat)))

    def punto_dentro(self, punto: Point) -> bool:
        return bool(self._cotopaxi_prep.intersects(punto))

    def distancia_m(self, lat: float, lon: float) -> float:
        """Distancia aproximada al borde de Cotopaxi (0 si está dentro)."""
        p = Point(lon, lat)
        if self._cotopaxi_prep.intersects(p):
            return 0.0
        return float(self.cotopaxi.distance(p) * 111_320.0)

    def intersecta(self, geometria: BaseGeometry) -> bool:
        return bool(self._cotopaxi_prep.intersects(geometria))

    def nombres(self) -> list[str]:
        return sorted(str(x) for x in self.gdf["nam"].dropna().unique())


@lru_cache(maxsize=1)
def get_threat_zones() -> ThreatZones:
    return ThreatZones(gpd.read_file(ZONAS_AMENAZA))


# ---------------------------------------------------------------------------
# Puntos seguros
# ---------------------------------------------------------------------------
def leer_fichas_puntos_seguros(
    ruta: Path | str = FICHAS_PUNTOS_SEGUROS,
) -> list[SafePoint]:
    """Lee las fichas separadas por ``---`` y devuelve los puntos seguros."""
    texto = Path(ruta).read_text(encoding="utf-8")
    puntos: list[SafePoint] = []
    bloques = [b for b in texto.split("---") if "ID:" in b and "LATITUD:" in b]
    for bloque in bloques:
        campos: dict[str, str] = {}
        for linea in bloque.strip().splitlines():
            if ": " in linea:
                clave, valor = linea.split(": ", 1)
                campos[clave.strip()] = valor.strip()

        try:
            capacidad = int(
                campos.get("Capacidad (personas)", "0")
                .replace(".", "")
                .replace(",", "")
                .strip()
            )
        except ValueError:
            capacidad = 0

        puntos.append(
            SafePoint(
                id=campos.get("ID", ""),
                nombre=campos.get("Nombre", "Sin nombre"),
                lat=float(campos["LATITUD"]),
                lon=float(campos["LONGITUD"]),
                capacidad=capacidad,
                direccion=campos.get("Dirección", ""),
                tipo=campos.get("Tipo", "punto seguro de concentración"),
                cupo_disponible=capacidad,
            )
        )
    return puntos


class SafePointRegistry:
    """Registro de puntos seguros con cupos persistentes."""

    _singleton: Optional["SafePointRegistry"] = None
    _lock_singleton = threading.Lock()

    def __init__(
        self,
        puntos: Optional[Iterable[SafePoint]] = None,
        estado_path: Path | str = ESTADO_CUPOS,
        threat: Optional[ThreatZones] = None,
    ) -> None:
        self._threat = threat or get_threat_zones()
        self._puntos = (
            list(puntos) if puntos is not None else leer_fichas_puntos_seguros()
        )
        self._por_id = {p.id: p for p in self._puntos}
        self._estado_path = Path(estado_path)
        self._lock = threading.RLock()
        self._ocupados: dict[str, int] = {}
        self._cargar_estado()

    @classmethod
    def instancia(cls) -> "SafePointRegistry":
        with cls._lock_singleton:
            if cls._singleton is None:
                cls._singleton = cls()
            return cls._singleton

    @classmethod
    def reiniciar_singleton(cls) -> None:
        with cls._lock_singleton:
            cls._singleton = None

    def _cargar_estado(self) -> None:
        if not self._estado_path.exists():
            return
        try:
            data = json.loads(self._estado_path.read_text(encoding="utf-8"))
            ocupados = data.get("ocupados", {}) if isinstance(data, dict) else {}
            if isinstance(ocupados, dict):
                self._ocupados = {
                    str(k): max(0, int(v))
                    for k, v in ocupados.items()
                    if str(k) in self._por_id and v is not None
                }
        except (TypeError, ValueError, OSError):
            self._ocupados = {}

    def _guardar_estado(self) -> None:
        with self._lock:
            self._estado_path.parent.mkdir(parents=True, exist_ok=True)
            contenido = json.dumps(
                {"ocupados": self._ocupados}, ensure_ascii=False, indent=2
            )
            fd, tmp_name = tempfile.mkstemp(
                prefix=".estado_cupos_", suffix=".tmp", dir=self._estado_path.parent
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(contenido)
                _os_replace(tmp_path, self._estado_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise

    def ocupados(self, punto_id: str) -> int:
        with self._lock:
            return int(self._ocupados.get(punto_id, 0))

    def cupo(self, punto_id: str) -> int:
        punto = self._por_id.get(punto_id)
        if punto is None:
            raise KeyError(f"Punto seguro desconocido: {punto_id}")
        return max(0, punto.capacidad - self.ocupados(punto_id))

    def punto(self, punto_id: str) -> SafePoint:
        base = self._por_id[punto_id]
        return SafePoint(
            id=base.id,
            nombre=base.nombre,
            lat=base.lat,
            lon=base.lon,
            capacidad=base.capacidad,
            direccion=base.direccion,
            tipo=base.tipo,
            cupo_disponible=self.cupo(base.id),
        )

    def ocupar(self, punto_id: str, personas: int = 1) -> bool:
        if punto_id not in self._por_id:
            raise KeyError(f"Punto seguro desconocido: {punto_id}")
        if personas <= 0:
            return True
        with self._lock:
            if self.cupo(punto_id) < personas:
                return False
            previo = dict(self._ocupados)
            self._ocupados[punto_id] = self.ocupados(punto_id) + personas
            try:
                self._guardar_estado()
            except OSError:
                self._ocupados = previo
                raise
            return True

    def liberar(self, punto_id: str, personas: int = 1) -> None:
        if punto_id not in self._por_id:
            raise KeyError(f"Punto seguro desconocido: {punto_id}")
        with self._lock:
            previo = dict(self._ocupados)
            actual = self.ocupados(punto_id)
            self._ocupados[punto_id] = max(0, actual - max(0, personas))
            try:
                self._guardar_estado()
            except OSError:
                self._ocupados = previo
                raise

    def reiniciar_cupos(self) -> None:
        with self._lock:
            previo = dict(self._ocupados)
            self._ocupados = {}
            try:
                self._guardar_estado()
            except OSError:
                self._ocupados = previo
                raise

    def candidatos(self, requerir_cupo: bool = True) -> list[SafePoint]:
        """Puntos dentro del bbox, fuera de Cotopaxi y con cupo."""
        resultado: list[SafePoint] = []
        for punto in self._puntos:
            if not dentro_bbox(punto.lat, punto.lon):
                continue
            if self._threat.contiene(punto.lat, punto.lon):
                continue
            cupo = self.cupo(punto.id)
            if requerir_cupo and cupo <= 0:
                continue
            resultado.append(
                SafePoint(
                    id=punto.id,
                    nombre=punto.nombre,
                    lat=punto.lat,
                    lon=punto.lon,
                    capacidad=punto.capacidad,
                    direccion=punto.direccion,
                    tipo=punto.tipo,
                    cupo_disponible=cupo,
                )
            )
        return resultado
