"""Tubería de geocodificación para el punto de partida.

Orden de la cascada (sección 3 de la especificación):

1. Coordenadas directas.
2. Colección Chroma de lugares (si el orquestador la inyecta).
3. Catálogo local/caché JSON (funciona sin internet).
4. Nominatim acotado al ``viewbox`` del grafo, con normalización previa.

Nominatim no reemplaza a Chroma: es el respaldo para direcciones libres.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable, Optional

import requests

from . import core as config
from .core import (
    GeocodeResult,
    ThreatZones,
    get_threat_zones,
    haversine_distance_m,
    normalize_text,
)

# ---------------------------------------------------------------------------
# Normalización de texto
# ---------------------------------------------------------------------------
_STOPWORDS = {
    "de",
    "del",
    "la",
    "el",
    "los",
    "las",
    "un",
    "una",
    "y",
    "e",
    "en",
    "al",
    "a",
    "por",
    "para",
    "con",
    "sin",
    "the",
}

# Muletillas y descripciones coloquiales que hacen fallar a Nominatim.
_COLLOQUIAL_FILLERS = [
    r"\bjunto\s+a\s+la\b",
    r"\bjunto\s+al\b",
    r"\bjunto\s+a\b",
    r"\bcerca\s+del\s+puente\b",
    r"\bcerca\s+de\s+la\s+quebrada\b",
    r"\bcerca\s+del\b",
    r"\bcerca\s+de\b",
    r"\bal\s+lado\s+de\b",
    r"\bfrente\s+a\b",
    r"\bproximo\s+a\b",
    r"\bproxima\s+a\b",
    r"\bdetras\s+de\b",
    r"\ba\s+la\s+altura\s+de\b",
    r"\ben\s+el\s+sector\s+de\b",
    r"\bpor\s+el\s+sector\s+de\b",
    r"\bbarrio\b",
    r"\bcallejon\b",
    r"\bcalle\b",
    r"\bavenida\b",
    r"\bav\b\.?",
    r"\bpasaje\b",
    r"\bquebrada\b",
    r"\bdiagonal\b",
    r"\btransversal\b",
]

# Sectores del valle y su municipio de referencia para fallback.
_SECTORS = {
    "conocoto": ("Conocoto", "Conocoto"),
    "sangolqui": ("Sangolquí", "Sangolquí"),
    "san rafael": ("San Rafael", "Sangolquí"),
    "capelo": ("Capelo", "Sangolquí"),
    "el triangulo": ("El Triángulo", "Sangolquí"),
    "selva alegre": ("Selva Alegre", "Sangolquí"),
    "ruminahui": ("Rumiñahui", "Sangolquí"),
    "valle de los chillos": ("Valle de los Chillos", "Sangolquí"),
    "la moya": ("La Moya", "Conocoto"),
    "la armenia": ("La Armenia", "Conocoto"),
}


def clean_colloquial_fillers(text: str) -> str:
    """Quita descripciones coloquiales antes de consultar Nominatim."""
    cleaned = normalize_text(text)
    for pattern in _COLLOQUIAL_FILLERS:
        cleaned = re.sub(pattern, " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;")
    # Algunas frases quedan con comas sueltas; se normalizan.
    cleaned = re.sub(r"\s*,\s*", ", ", cleaned)
    return cleaned.strip(" ,;")


def comparison_key(text: str) -> str:
    """Clave de comparación sin stopwords, preservando el orden."""
    tokens = [t for t in normalize_text(text).split() if t and t not in _STOPWORDS]
    return " ".join(tokens)


def sorted_comparison_key(text: str) -> tuple[str, ...]:
    """Clave de comparación con tokens ordenados alfabéticamente."""
    return tuple(sorted(comparison_key(text).split()))


def _detect_sector(text: str) -> Optional[tuple[str, str]]:
    """Detecta el sector conocido mencionado en ``text``."""
    normalized = normalize_text(text)
    for alias, data in _SECTORS.items():
        if re.search(rf"\b{re.escape(alias)}\b", normalized):
            return data
    return None


# ---------------------------------------------------------------------------
# Catálogo local y caché
# ---------------------------------------------------------------------------
@dataclass
class LocalPlace:
    """Entrada del catálogo local o caché de geocodificación."""

    id: str
    name: str
    aliases: list[str]
    lat: float
    lon: float
    sector: str = ""
    place_type: str = "referencia"
    source: str = "catalogo_local"
    notes: str = ""
    approximate: bool = False

    def texts(self) -> list[str]:
        """Devuelve el nombre principal seguido de todos sus alias."""
        return [self.name, *self.aliases]


class PlaceCatalog:
    """Catálogo JSON de referencias conocidas + consultas ya resueltas."""

    def __init__(
        self,
        catalog_path: Path | str = config.PLACE_CATALOG_PATH,
        cache_path: Path | str = config.GEOCODING_CACHE_PATH,
    ) -> None:
        """Carga el catálogo local y la caché de consultas previas."""
        self.catalog_path = Path(catalog_path)
        self.cache_path = Path(cache_path)
        self._lock = threading.RLock()
        self.places: list[LocalPlace] = []
        self._load()

    def _load(self) -> None:
        """Lee el catálogo JSON y la caché de geocodificación desde disco."""
        places: list[LocalPlace] = []
        if self.catalog_path.exists():
            data = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            for item in data.get("lugares", []):
                places.append(
                    LocalPlace(
                        id=str(item.get("id", "")),
                        name=str(item.get("nombre", "")),
                        aliases=[str(a) for a in item.get("aliases", [])],
                        lat=float(item["lat"]),
                        lon=float(item["lon"]),
                        sector=str(item.get("sector", "")),
                        place_type=str(item.get("tipo", "referencia")),
                        source=str(item.get("fuente", "catalogo_local")),
                        notes=str(item.get("notas", "")),
                        approximate=bool(item.get("aproximado", False)),
                    )
                )

        # Las consultas resueltas por Nominatim se reutilizan offline.
        if self.cache_path.exists():
            try:
                cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
                for query, item in cache.get("consultas", {}).items():
                    places.append(
                        LocalPlace(
                            id=f"CACHE-{query[:32]}",
                            name=str(item.get("nombre") or query),
                            aliases=[query, str(item.get("consulta_original", ""))],
                            lat=float(item["lat"]),
                            lon=float(item["lon"]),
                            sector=str(item.get("sector", "")),
                            place_type="consulta_previa",
                            source="cache_geocodificacion",
                            notes=str(item.get("display_name", "")),
                        )
                    )
            except (ValueError, OSError, KeyError):
                pass

        self.places = places

    # ------------------------------------------------------------------
    def _text_score(self, query: str, candidate: str) -> float:
        """Calcula la similitud léxica entre consulta y candidato."""
        q_key = comparison_key(query)
        c_key = comparison_key(candidate)
        if not q_key or not c_key:
            return 0.0
        if q_key == c_key:
            return 1.0
        if sorted_comparison_key(query) == sorted_comparison_key(candidate):
            return 0.99

        # Contención: "mercado conocoto" dentro de "mercado municipal conocoto".
        # Evitar que un alias genérico de sector ("conocoto") absorba direcciones
        # desconocidas más largas ("calle garcia moreno 450 conocoto").
        tokens_q = set(q_key.split())
        tokens_c = set(c_key.split())
        ratio = min(len(q_key), len(c_key)) / max(len(q_key), len(c_key))
        if q_key in c_key and (len(tokens_q) >= 2 or ratio >= 0.70):
            containment = 0.90 + 0.10 * ratio
        elif c_key in q_key and ratio >= 0.70:
            containment = 0.90 + 0.10 * ratio
        else:
            containment = 0.0

        sequence = SequenceMatcher(None, q_key, c_key).ratio()
        jaccard = (
            len(tokens_q & tokens_c) / len(tokens_q | tokens_c)
            if tokens_q | tokens_c
            else 0.0
        )
        fuzzy = (
            sequence
            if (jaccard >= 0.45 or sequence >= 0.85)
            else (0.5 * sequence + 0.5 * jaccard)
        )
        return max(containment, fuzzy, jaccard * 0.92)

    def search(self, text: str, limit: int = 5) -> list[dict[str, Any]]:
        """Busca los lugares más parecidos en el catálogo local y caché."""
        candidates: list[dict[str, Any]] = []
        for place in self.places:
            score = max(self._text_score(text, t) for t in place.texts())
            if score < 0.60:
                continue
            candidates.append(
                {
                    "id": place.id,
                    "nombre": place.name,
                    "lat": place.lat,
                    "lon": place.lon,
                    "sector": place.sector,
                    "tipo": place.place_type,
                    "fuente": place.source,
                    "proveedor": "catalogo_local",
                    "notas": place.notes,
                    "aproximado": place.approximate,
                    "confianza": round(score, 3),
                    "display_name": place.name,
                }
            )
        candidates.sort(key=lambda c: c["confianza"], reverse=True)
        return candidates[:limit]

    def save_cache(self, query: str, candidate: dict[str, Any]) -> None:
        """Guarda una consulta resuelta en la caché JSON local."""
        with self._lock:
            data: dict[str, Any] = {"consultas": {}}
            if self.cache_path.exists():
                try:
                    data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    data = {"consultas": {}}
            data.setdefault("consultas", {})[comparison_key(query)] = {
                "consulta_original": query,
                "nombre": candidate.get("nombre"),
                "lat": candidate["lat"],
                "lon": candidate["lon"],
                "sector": candidate.get("sector", ""),
                "display_name": candidate.get("display_name", ""),
                "fuente": candidate.get("fuente", "nominatim"),
            }
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            content = json.dumps(data, ensure_ascii=False, indent=2)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".cache_geo_", suffix=".tmp", dir=self.cache_path.parent
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                os.replace(tmp_path, self.cache_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            self._load()


# ---------------------------------------------------------------------------
# Adaptador Chroma
# ---------------------------------------------------------------------------
class ChromaPlaceIndex:
    """Adaptador para la colección Chroma del Agente de Lugares.

    La colección debe tener en la metadata las claves ``lat``/``lon`` o
    ``LATITUD``/``LONGITUD``. Se consulta con ``query_texts`` y métrica coseno.
    """

    def __init__(self, collection: Any, n_results: int = 5, min_similarity: float = 0.45):
        """Inicializa el adaptador sobre una colección Chroma."""
        self.collection = collection
        self.n_results = n_results
        self.min_similarity = min_similarity

    @staticmethod
    def _meta_float(meta: dict[str, Any], *keys: str) -> Optional[float]:
        """Extrae el primer valor numérico disponible entre varias claves."""
        for key in keys:
            if key in meta and meta[key] is not None:
                try:
                    return float(meta[key])
                except (TypeError, ValueError):
                    continue
        return None

    def search(self, text: str) -> list[dict[str, Any]]:
        """Consulta la colección Chroma y devuelve candidatos normalizados."""
        if self.collection is None:
            return []
        metadatas: list[dict[str, Any]] = []
        distances: list[float] = []
        documents: list[str] = []

        try:
            if hasattr(self.collection, "similarity_search_with_score"):
                results = self.collection.similarity_search_with_score(
                    text, k=self.n_results
                )
                for doc, dist in results:
                    metadatas.append(dict(getattr(doc, "metadata", None) or {}))
                    documents.append(str(getattr(doc, "page_content", "") or ""))
                    distances.append(float(dist))
            else:
                res = self.collection.query(
                    query_texts=[text],
                    n_results=self.n_results,
                    include=["metadatas", "documents", "distances"],
                )
                metadatas = (res.get("metadatas") or [[]])[0]
                distances = (res.get("distances") or [[]])[0]
                documents = (res.get("documents") or [[]])[0]
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "ChromaPlaceIndex.search falló para %r: %s", text, exc
            )
            return []

        candidates: list[dict[str, Any]] = []
        for i, meta in enumerate(metadatas):
            meta = meta or {}
            lat = self._meta_float(meta, "lat", "LATITUD", "latitud")
            lon = self._meta_float(meta, "lon", "LONGITUD", "longitud", "lng")
            if lat is None or lon is None:
                continue
            distance = float(distances[i]) if i < len(distances) else 1.0
            similarity = max(0.0, 1.0 - distance)
            if similarity < self.min_similarity:
                continue
            name = (
                meta.get("nombre")
                or meta.get("Nombre")
                or (documents[i] if i < len(documents) else text)
            )
            candidates.append(
                {
                    "id": str(meta.get("id", meta.get("ID", f"CHROMA-{i}"))),
                    "nombre": str(name),
                    "lat": lat,
                    "lon": lon,
                    "sector": str(meta.get("sector", "")),
                    "tipo": str(meta.get("tipo", "punto_seguro")),
                    "fuente": "chroma_lugares",
                    "proveedor": "chroma_lugares",
                    "notas": "",
                    "aproximado": False,
                    "confianza": round(similarity, 3),
                    "display_name": str(name),
                }
            )
        candidates.sort(key=lambda c: c["confianza"], reverse=True)
        return candidates


# ---------------------------------------------------------------------------
# Cliente Nominatim
# ---------------------------------------------------------------------------
class NominatimClient:
    """Cliente con User-Agent propio y límite de 1.1 s entre peticiones."""

    _rate_lock = threading.Lock()
    _last_request_ts = 0.0

    def __init__(
        self,
        url: str = config.NOMINATIM_URL,
        user_agent: str = config.NOMINATIM_USER_AGENT,
        interval_s: float = config.NOMINATIM_MIN_INTERVAL_S,
        timeout_s: int = config.NOMINATIM_TIMEOUT_S,
    ) -> None:
        """Configura el cliente HTTP de Nominatim acotado al valle."""
        self.url = url
        self.user_agent = user_agent
        self.interval_s = interval_s
        self.timeout_s = timeout_s
        self.last_error = ""
        self.last_http_status: Optional[int] = None

    @classmethod
    def _wait_turn(cls, interval_s: float) -> None:
        """Respeta el intervalo mínimo entre consultas a Nominatim."""
        with cls._rate_lock:
            now = time.monotonic()
            wait_s = interval_s - (now - cls._last_request_ts)
            if wait_s > 0:
                time.sleep(wait_s)
            cls._last_request_ts = time.monotonic()

    def search(self, text: str, limit: int = 5) -> list[dict[str, Any]]:
        """Consulta Nominatim acotado al ``viewbox`` de Los Chillos."""
        self.last_error = ""
        self.last_http_status = None
        self._wait_turn(self.interval_s)
        params = {
            "q": text,
            "format": "jsonv2",
            "addressdetails": 1,
            "limit": limit,
            "countrycodes": "ec",
            "viewbox": config.VIEWBOX,
            "bounded": 1,
            "accept-language": "es",
        }
        try:
            resp = requests.get(
                self.url,
                params=params,
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, list):
                self.last_error = "Formato inesperado en la respuesta de Nominatim."
                return []
            return data
        except (requests.RequestException, ValueError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                self.last_http_status = exc.response.status_code
            return []


# ---------------------------------------------------------------------------
# Geocodificador principal
# ---------------------------------------------------------------------------
class Geocoder:
    """Resuelve un texto libre a coordenadas dentro del Valle de los Chillos."""

    _direct_coords_re = re.compile(
        r"^\s*(-?\d+(?:[.,]\d+)?)\s*[,;]\s*(-?\d+(?:[.,]\d+)?)\s*$"
    )

    def __init__(
        self,
        catalog: Optional[PlaceCatalog] = None,
        nominatim: Optional[NominatimClient] = None,
        place_index: Optional[ChromaPlaceIndex] = None,
        use_network: bool = True,
        threat_zones: Optional[ThreatZones] = None,
    ) -> None:
        """Inicializa la cascada de geocodificación."""
        self.catalog = catalog or PlaceCatalog()
        self.nominatim = nominatim or NominatimClient()
        self.place_index = place_index
        self.use_network = use_network
        self.threat = threat_zones or get_threat_zones()

    # ------------------------------------------------------------------
    def _build_result(
        self,
        candidate: dict[str, Any],
        source: Optional[str] = None,
        message: Optional[str] = None,
    ) -> GeocodeResult:
        """Construye un ``GeocodeResult`` validando bbox y zona de amenaza."""
        lat, lon = float(candidate["lat"]), float(candidate["lon"])
        inside_bbox = config.is_within_bbox(lat, lon)
        inside_threat = self.threat.contains(lat, lon) if inside_bbox else None
        return GeocodeResult(
            ok=inside_bbox,
            lat=lat,
            lon=lon,
            name=candidate.get("nombre"),
            source=source
            or str(candidate.get("proveedor") or candidate.get("fuente", "")),
            confidence=float(candidate.get("confianza", 0.0)),
            display_name=candidate.get("display_name"),
            sector=candidate.get("sector") or None,
            message=message
            or (
                f"Ubicación resuelta: {candidate.get('nombre')} "
                f"({lat:.6f}, {lon:.6f})."
            ),
            within_bbox=inside_bbox,
            within_threat=inside_threat,
        )

    def _out_of_bbox(self, lat: float, lon: float) -> GeocodeResult:
        """Devuelve error estructurado cuando la coordenada cae fuera del área."""
        return GeocodeResult(
            ok=False,
            lat=lat,
            lon=lon,
            name=None,
            source="validacion_espacial",
            message=(
                "La coordenada está fuera del área cubierta por los grafos de "
                f"Los Chillos (LAT {config.MIN_LAT}..{config.MAX_LAT}, "
                f"LON {config.MIN_LON}..{config.MAX_LON}). "
                "Indica un punto dentro del valle; no se inventaron coordenadas."
            ),
            within_bbox=False,
        )

    def _choose_candidate(
        self, candidates: list[dict[str, Any]], query: str
    ) -> GeocodeResult:
        """Resuelve, o pide desambiguación si hay varios lugares lejanos."""
        if not candidates:
            return GeocodeResult(
                ok=False,
                source="sin_resultado",
                message=(
                    f"No pude geocodificar «{query}» dentro del Valle de los "
                    "Chillos. Prueba con una referencia más específica "
                    "(sector + calle o un punto conocido). No se inventaron "
                    "coordenadas."
                ),
            )

        # Deduplicar por cercanía (mismo lugar con distinto display_name).
        unique: list[dict[str, Any]] = []
        for c in candidates:
            if not config.is_within_bbox(float(c["lat"]), float(c["lon"])):
                continue
            if any(
                haversine_distance_m(c["lat"], c["lon"], u["lat"], u["lon"]) < 50.0
                for u in unique
            ):
                continue
            unique.append(c)

        if not unique:
            return GeocodeResult(
                ok=False,
                source="fuera_bbox",
                message=(
                    f"Los resultados de «{query}» cayeron fuera del recorte "
                    "de los grafos de Los Chillos. No se usaron."
                ),
                within_bbox=False,
            )

        best = unique[0]
        rivals = [
            c
            for c in unique[1:]
            if float(c.get("confianza", 0)) >= float(best.get("confianza", 0)) - 0.04
            and haversine_distance_m(c["lat"], c["lon"], best["lat"], best["lon"])
            > config.AMBIGUITY_METERS
        ]
        if rivals:
            return GeocodeResult(
                ok=False,
                name=best.get("nombre"),
                source="desambiguacion",
                confidence=float(best.get("confianza", 0)),
                display_name=best.get("display_name"),
                sector=best.get("sector") or None,
                needs_disambiguation=True,
                candidates=unique[:5],
                message=(
                    f"Encontré varios lugares parecidos para «{query}». "
                    "¿A cuál te refieres? No se calculó la ruta hasta confirmar."
                ),
            )

        return self._build_result(best)

    # ------------------------------------------------------------------
    # Variantes de consulta para Nominatim
    # ------------------------------------------------------------------
    def _nominatim_variants(self, text: str) -> list[str]:
        """Genera variantes de consulta ordenadas de más específica a general."""
        cleaned = clean_colloquial_fillers(text)
        if not cleaned:
            return []

        parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        primary = parts[0] if parts else cleaned
        sector_info = _detect_sector(text)
        sector = sector_info[0] if sector_info else ""
        municipality = sector_info[1] if sector_info else ""

        variants: list[str] = []

        def add_variant(q: str) -> None:
            q = re.sub(r"\s+", " ", q).strip(" ,;")
            if q and q.lower() not in {v.lower() for v in variants}:
                variants.append(q)

        if sector:
            if normalize_text(primary) != normalize_text(sector):
                add_variant(f"{primary}, {sector}")
            add_variant(f"{primary}, {municipality}")
        add_variant(cleaned)
        if len(parts) > 1:
            add_variant(", ".join(parts[1:]) + f", {primary}")
        add_variant(primary)
        if sector:
            add_variant(f"{sector}, {municipality}")
            add_variant(sector)
        return variants

    @staticmethod
    def _result_in_sector(result: dict[str, Any], sector: str) -> bool:
        """Verifica si la dirección devuelta por Nominatim pertenece al sector."""
        if not sector:
            return True
        text = normalize_text(str(result.get("display_name", "")))
        address = result.get("address") or {}
        text += " " + normalize_text(" ".join(str(v) for v in address.values()))
        return normalize_text(sector) in text

    def _nominatim_candidates(
        self, results: list[dict[str, Any]], query: str
    ) -> list[dict[str, Any]]:
        """Convierte resultados de Nominatim en candidatos dentro del bbox."""
        candidates: list[dict[str, Any]] = []
        for i, r in enumerate(results):
            try:
                lat = float(r["lat"])
                lon = float(r["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if not config.is_within_bbox(lat, lon):
                continue
            address = r.get("address") or {}
            sector = (
                address.get("suburb")
                or address.get("neighbourhood")
                or address.get("quarter")
                or address.get("city_district")
                or address.get("town")
                or address.get("city")
                or ""
            )
            importance = float(r.get("importance", 0.0) or 0.0)
            # Puntuación casi plana: el orden desempata, pero dos resultados
            # lejanos con importancia parecida deben activar desambiguación.
            confidence = 0.88 + min(0.10, importance / 15.0) - i * 0.005
            candidates.append(
                {
                    "id": f"NOM-{i}",
                    "nombre": str(r.get("name") or r.get("display_name", query)),
                    "lat": lat,
                    "lon": lon,
                    "sector": str(sector),
                    "tipo": str(r.get("type", "lugar")),
                    "fuente": "nominatim",
                    "proveedor": "nominatim",
                    "notas": "",
                    "aproximado": False,
                    "confianza": round(min(0.99, confidence), 3),
                    "display_name": str(r.get("display_name", query)),
                    "importance": importance,
                    "_raw": r,
                }
            )
        candidates.sort(key=lambda c: c["confianza"], reverse=True)
        return candidates

    def _search_nominatim(
        self, text: str, *, allow_network: bool
    ) -> GeocodeResult:
        """Consulta Nominatim con variantes y guarda el resultado en caché."""
        if not allow_network:
            return GeocodeResult(
                ok=False,
                source="sin_red",
                message=(
                    f"«{text}» no está en el catálogo local y la red está "
                    "deshabilitada. No se inventaron coordenadas."
                ),
            )

        variants = self._nominatim_variants(text)
        sector_info = _detect_sector(text)
        sector = sector_info[0] if sector_info else ""
        fallback_candidates: list[dict[str, Any]] = []

        for variant in variants:
            results = self.nominatim.search(variant)
            if self.nominatim.last_error:
                return GeocodeResult(
                    ok=False,
                    source="nominatim_no_disponible",
                    message="El servicio de ubicación no está disponible en este momento.",
                    http_status=self.nominatim.last_http_status,
                )
            candidates = self._nominatim_candidates(results, text)
            if not candidates:
                continue
            top_raw = candidates[0].get("_raw") or {}
            if sector and not self._result_in_sector(top_raw, sector):
                # Guardar como respaldo y probar una variante más general.
                fallback_candidates = fallback_candidates or candidates
                continue
            result = self._choose_candidate(candidates, text)
            if result.ok and result.source == "nominatim":
                candidate = candidates[0]
                self.catalog.save_cache(text, candidate)
            return result

        if fallback_candidates:
            return GeocodeResult(
                ok=False,
                source="desambiguacion",
                message=(
                    f"Los resultados de Nominatim para «{text}» no coinciden "
                    f"con el sector «{sector}». Confirma cuál ubicación usar "
                    "o da una referencia más específica."
                ),
                needs_disambiguation=True,
                candidates=[
                    {k: v for k, v in c.items() if k != "_raw"}
                    for c in fallback_candidates[:5]
                ],
            )
        return GeocodeResult(
            ok=False,
            source="nominatim_sin_resultado",
            message=(
                f"No encontré «{text}» en la zona del ejercicio. "
                "Indica el sector y una calle o punto de referencia más "
                "conocido. No se inventaron coordenadas."
            ),
        )

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def resolve(
        self,
        text: Optional[str] = None,
        *,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        allow_network: Optional[bool] = None,
    ) -> GeocodeResult:
        """Resuelve texto o coordenadas directas a un punto del valle."""
        use_network = self.use_network if allow_network is None else allow_network

        # 1. Coordenadas directas.
        if lat is not None or lon is not None:
            if lat is None or lon is None:
                return GeocodeResult(
                    ok=False,
                    source="datos_incompletos",
                    message="Faltan datos: se requiere lat y lon juntos.",
                )
            try:
                lat_f, lon_f = float(lat), float(lon)
            except (TypeError, ValueError):
                return GeocodeResult(
                    ok=False,
                    source="datos_invalidos",
                    message="lat y lon deben ser números.",
                )
            if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
                return GeocodeResult(
                    ok=False,
                    source="datos_invalidos",
                    message="lat y lon deben ser números finitos.",
                )
            if not config.is_within_bbox(lat_f, lon_f):
                return self._out_of_bbox(lat_f, lon_f)
            return GeocodeResult(
                ok=True,
                lat=lat_f,
                lon=lon_f,
                name="Coordenada directa",
                source="coordenadas_directas",
                confidence=1.0,
                message=f"Coordenada directa válida ({lat_f:.6f}, {lon_f:.6f}).",
                within_bbox=True,
                within_threat=self.threat.contains(lat_f, lon_f),
            )

        clean_text = str(text or "").strip()
        if not clean_text:
            return GeocodeResult(
                ok=False,
                source="datos_incompletos",
                message="Falta el lugar de origen: indica una dirección o (lat, lon).",
            )

        # 1b. Texto con formato "lat, lon".
        match = self._direct_coords_re.match(clean_text.replace(";", ","))
        if match:
            try:
                lat_f = float(match.group(1).replace(",", "."))
                lon_f = float(match.group(2).replace(",", "."))
            except ValueError:
                pass
            else:
                if config.is_within_bbox(lat_f, lon_f):
                    return GeocodeResult(
                        ok=True,
                        lat=lat_f,
                        lon=lon_f,
                        name="Coordenada directa",
                        source="coordenadas_directas",
                        confidence=1.0,
                        message=(
                            f"Coordenada directa válida ({lat_f:.6f}, {lon_f:.6f})."
                        ),
                        within_bbox=True,
                        within_threat=self.threat.contains(lat_f, lon_f),
                    )
                return self._out_of_bbox(lat_f, lon_f)

        # 2. Chroma (si el orquestador inyectó la colección).
        if self.place_index is not None:
            candidates = self.place_index.search(clean_text)
            if candidates:
                result = self._choose_candidate(candidates, clean_text)
                if result.ok or result.needs_disambiguation:
                    return result

        # 3. Catálogo local + caché de consultas previas.
        candidates = self.catalog.search(clean_text)
        if candidates:
            result = self._choose_candidate(candidates, clean_text)
            if result.ok or result.needs_disambiguation:
                return result

        # 4. Nominatim acotado al viewbox.
        return self._search_nominatim(clean_text, allow_network=use_network)

    def resolve_batch(
        self,
        texts: Iterable[str],
        *,
        allow_network: Optional[bool] = None,
    ) -> list[GeocodeResult]:
        """Resuelve una lista de textos manteniendo la misma política de red."""
        return [self.resolve(t, allow_network=allow_network) for t in texts]
