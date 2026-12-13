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
    distancia_m,
    get_threat_zones,
    normalizar,
    sin_acentos,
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
_MULETILLAS = [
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
_SECTORES = {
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


def limpiar_muletillas(texto: str) -> str:
    """Quita descripciones coloquiales antes de consultar Nominatim."""
    limpio = normalizar(texto)
    for patron in _MULETILLAS:
        limpio = re.sub(patron, " ", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip(" ,;")
    # Algunas frases quedan con comas sueltas; se normalizan.
    limpio = re.sub(r"\s*,\s*", ", ", limpio)
    return limpio.strip(" ,;")


def clave(texto: str) -> str:
    """Clave de comparación sin stopwords, preservando el orden."""
    tokens = [t for t in normalizar(texto).split() if t and t not in _STOPWORDS]
    return " ".join(tokens)


def clave_ordenada(texto: str) -> tuple[str, ...]:
    return tuple(sorted(clave(texto).split()))


def _detectar_sector(texto: str) -> Optional[tuple[str, str]]:
    texto_norm = normalizar(texto)
    for alias, datos in _SECTORES.items():
        if re.search(rf"\b{re.escape(alias)}\b", texto_norm):
            return datos
    return None


# ---------------------------------------------------------------------------
# Catálogo local y caché
# ---------------------------------------------------------------------------
@dataclass
class LugarLocal:
    id: str
    nombre: str
    aliases: list[str]
    lat: float
    lon: float
    sector: str = ""
    tipo: str = "referencia"
    fuente: str = "catalogo_local"
    notas: str = ""
    aproximado: bool = False

    def textos(self) -> list[str]:
        return [self.nombre, *self.aliases]


class CatalogoLugares:
    """Catálogo JSON de referencias conocidas + consultas ya resueltas."""

    def __init__(
        self,
        ruta: Path | str = config.CATALOGO_LUGARES,
        cache_path: Path | str = config.CACHE_GEOCODIFICACION,
    ) -> None:
        self.ruta = Path(ruta)
        self.cache_path = Path(cache_path)
        self._lock = threading.RLock()
        self.lugares: list[LugarLocal] = []
        self._cargar()

    def _cargar(self) -> None:
        lugares: list[LugarLocal] = []
        if self.ruta.exists():
            data = json.loads(self.ruta.read_text(encoding="utf-8"))
            for item in data.get("lugares", []):
                lugares.append(
                    LugarLocal(
                        id=str(item.get("id", "")),
                        nombre=str(item.get("nombre", "")),
                        aliases=[str(a) for a in item.get("aliases", [])],
                        lat=float(item["lat"]),
                        lon=float(item["lon"]),
                        sector=str(item.get("sector", "")),
                        tipo=str(item.get("tipo", "referencia")),
                        fuente=str(item.get("fuente", "catalogo_local")),
                        notas=str(item.get("notas", "")),
                        aproximado=bool(item.get("aproximado", False)),
                    )
                )

        # Las consultas resueltas por Nominatim se reutilizan offline.
        if self.cache_path.exists():
            try:
                cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
                for consulta, item in cache.get("consultas", {}).items():
                    lugares.append(
                        LugarLocal(
                            id=f"CACHE-{consulta[:32]}",
                            nombre=str(item.get("nombre") or consulta),
                            aliases=[consulta, str(item.get("consulta_original", ""))],
                            lat=float(item["lat"]),
                            lon=float(item["lon"]),
                            sector=str(item.get("sector", "")),
                            tipo="consulta_previa",
                            fuente="cache_geocodificacion",
                            notas=str(item.get("display_name", "")),
                        )
                    )
            except (ValueError, OSError, KeyError):
                pass

        self.lugares = lugares

    # ------------------------------------------------------------------
    def _score_texto(self, consulta: str, candidato: str) -> float:
        c_key = clave(consulta)
        t_key = clave(candidato)
        if not c_key or not t_key:
            return 0.0
        if c_key == t_key:
            return 1.0
        if clave_ordenada(consulta) == clave_ordenada(candidato):
            return 0.99

        # Contención: "mercado conocoto" dentro de "mercado municipal conocoto".
        # Evitar que un alias genérico de sector ("conocoto") absorba direcciones
        # desconocidas más largas ("calle garcia moreno 450 conocoto").
        tokens_c = set(c_key.split())
        tokens_t = set(t_key.split())
        ratio = min(len(c_key), len(t_key)) / max(len(c_key), len(t_key))
        if c_key in t_key and (len(tokens_c) >= 2 or ratio >= 0.70):
            contencion = 0.90 + 0.10 * ratio
        elif t_key in c_key and ratio >= 0.70:
            contencion = 0.90 + 0.10 * ratio
        else:
            contencion = 0.0

        secuencia = SequenceMatcher(None, c_key, t_key).ratio()
        jaccard = (
            len(tokens_c & tokens_t) / len(tokens_c | tokens_t)
            if tokens_c | tokens_t
            else 0.0
        )
        fuzzy = (
            secuencia
            if (jaccard >= 0.45 or secuencia >= 0.85)
            else (0.5 * secuencia + 0.5 * jaccard)
        )
        return max(contencion, fuzzy, jaccard * 0.92)

    def buscar(self, texto: str, limite: int = 5) -> list[dict[str, Any]]:
        candidatos: list[dict[str, Any]] = []
        for lugar in self.lugares:
            score = max(self._score_texto(texto, t) for t in lugar.textos())
            if score < 0.60:
                continue
            candidatos.append(
                {
                    "id": lugar.id,
                    "nombre": lugar.nombre,
                    "lat": lugar.lat,
                    "lon": lugar.lon,
                    "sector": lugar.sector,
                    "tipo": lugar.tipo,
                    "fuente": lugar.fuente,
                    "proveedor": "catalogo_local",
                    "notas": lugar.notas,
                    "aproximado": lugar.aproximado,
                    "confianza": round(score, 3),
                    "display_name": lugar.nombre,
                }
            )
        candidatos.sort(key=lambda c: c["confianza"], reverse=True)
        return candidatos[:limite]

    def guardar_cache(self, consulta: str, candidato: dict[str, Any]) -> None:
        with self._lock:
            data: dict[str, Any] = {"consultas": {}}
            if self.cache_path.exists():
                try:
                    data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    data = {"consultas": {}}
            data.setdefault("consultas", {})[clave(consulta)] = {
                "consulta_original": consulta,
                "nombre": candidato.get("nombre"),
                "lat": candidato["lat"],
                "lon": candidato["lon"],
                "sector": candidato.get("sector", ""),
                "display_name": candidato.get("display_name", ""),
                "fuente": candidato.get("fuente", "nominatim"),
            }
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            contenido = json.dumps(data, ensure_ascii=False, indent=2)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".cache_geo_", suffix=".tmp", dir=self.cache_path.parent
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(contenido)
                os.replace(tmp_path, self.cache_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            self._cargar()


# ---------------------------------------------------------------------------
# Adaptador Chroma
# ---------------------------------------------------------------------------
class ChromaPlaceIndex:
    """Adaptador para la colección Chroma del Agente de Lugares.

    La colección debe tener en la metadata las claves ``lat``/``lon`` o
    ``LATITUD``/``LONGITUD``. Se consulta con ``query_texts`` y métrica coseno.
    """

    def __init__(self, collection: Any, n_results: int = 5, min_similarity: float = 0.45):
        self.collection = collection
        self.n_results = n_results
        self.min_similarity = min_similarity

    @staticmethod
    def _meta(meta: dict[str, Any], *claves: str) -> Optional[float]:
        for k in claves:
            if k in meta and meta[k] is not None:
                try:
                    return float(meta[k])
                except (TypeError, ValueError):
                    continue
        return None

    def buscar(self, texto: str) -> list[dict[str, Any]]:
        if self.collection is None:
            return []
        metadatas: list[dict[str, Any]] = []
        distances: list[float] = []
        documentos: list[str] = []

        try:
            if hasattr(self.collection, "similarity_search_with_score"):
                resultados = self.collection.similarity_search_with_score(
                    texto, k=self.n_results
                )
                for doc, dist in resultados:
                    metadatas.append(dict(getattr(doc, "metadata", None) or {}))
                    documentos.append(str(getattr(doc, "page_content", "") or ""))
                    distances.append(float(dist))
            else:
                res = self.collection.query(
                    query_texts=[texto],
                    n_results=self.n_results,
                    include=["metadatas", "documents", "distances"],
                )
                metadatas = (res.get("metadatas") or [[]])[0]
                distances = (res.get("distances") or [[]])[0]
                documentos = (res.get("documents") or [[]])[0]
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "ChromaPlaceIndex.buscar falló para %r: %s", texto, exc
            )
            return []

        candidatos: list[dict[str, Any]] = []
        for i, meta in enumerate(metadatas):
            meta = meta or {}
            lat = self._meta(meta, "lat", "LATITUD", "latitud")
            lon = self._meta(meta, "lon", "LONGITUD", "longitud", "lng")
            if lat is None or lon is None:
                continue
            distancia = float(distances[i]) if i < len(distances) else 1.0
            similitud = max(0.0, 1.0 - distancia)
            if similitud < self.min_similarity:
                continue
            nombre = (
                meta.get("nombre")
                or meta.get("Nombre")
                or (documentos[i] if i < len(documentos) else texto)
            )
            candidatos.append(
                {
                    "id": str(meta.get("id", meta.get("ID", f"CHROMA-{i}"))),
                    "nombre": str(nombre),
                    "lat": lat,
                    "lon": lon,
                    "sector": str(meta.get("sector", "")),
                    "tipo": str(meta.get("tipo", "punto_seguro")),
                    "fuente": "chroma_lugares",
                    "proveedor": "chroma_lugares",
                    "notas": "",
                    "aproximado": False,
                    "confianza": round(similitud, 3),
                    "display_name": str(nombre),
                }
            )
        candidatos.sort(key=lambda c: c["confianza"], reverse=True)
        return candidatos


# ---------------------------------------------------------------------------
# Cliente Nominatim
# ---------------------------------------------------------------------------
class NominatimClient:
    """Cliente con User-Agent propio y límite de 1.1 s entre peticiones."""

    _rate_lock = threading.Lock()
    _ultima_peticion = 0.0

    def __init__(
        self,
        url: str = config.NOMINATIM_URL,
        user_agent: str = config.NOMINATIM_USER_AGENT,
        intervalo_s: float = config.NOMINATIM_MIN_INTERVALO_S,
        timeout_s: int = config.NOMINATIM_TIMEOUT_S,
    ) -> None:
        self.url = url
        self.user_agent = user_agent
        self.intervalo_s = intervalo_s
        self.timeout_s = timeout_s
        self.ultimo_error = ""

    @classmethod
    def _esperar_turno(cls, intervalo_s: float) -> None:
        with cls._rate_lock:
            ahora = time.monotonic()
            espera = intervalo_s - (ahora - cls._ultima_peticion)
            if espera > 0:
                time.sleep(espera)
            cls._ultima_peticion = time.monotonic()

    def buscar(self, texto: str, limite: int = 5) -> list[dict[str, Any]]:
        self._esperar_turno(self.intervalo_s)
        params = {
            "q": texto,
            "format": "jsonv2",
            "addressdetails": 1,
            "limit": limite,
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
                return []
            self.ultimo_error = ""
            return data
        except (requests.RequestException, ValueError) as exc:
            self.ultimo_error = f"{type(exc).__name__}: {exc}"
            return []


# ---------------------------------------------------------------------------
# Geocodificador principal
# ---------------------------------------------------------------------------
class Geocoder:
    """Resuelve un texto libre a coordenadas dentro del Valle de los Chillos."""

    _directas_re = re.compile(
        r"^\s*(-?\d+(?:[.,]\d+)?)\s*[,;]\s*(-?\d+(?:[.,]\d+)?)\s*$"
    )

    def __init__(
        self,
        catalogo: Optional[CatalogoLugares] = None,
        nominatim: Optional[NominatimClient] = None,
        place_index: Optional[ChromaPlaceIndex] = None,
        usar_red: bool = True,
        threat: Optional[ThreatZones] = None,
    ) -> None:
        self.catalogo = catalogo or CatalogoLugares()
        self.nominatim = nominatim or NominatimClient()
        self.place_index = place_index
        self.usar_red = usar_red
        self.threat = threat or get_threat_zones()

    # ------------------------------------------------------------------
    def _resultado(
        self,
        candidato: dict[str, Any],
        fuente: Optional[str] = None,
        mensaje: Optional[str] = None,
    ) -> GeocodeResult:
        lat, lon = float(candidato["lat"]), float(candidato["lon"])
        dentro = config.dentro_bbox(lat, lon)
        en_amenaza = self.threat.contiene(lat, lon) if dentro else None
        return GeocodeResult(
            ok=dentro,
            lat=lat,
            lon=lon,
            nombre=candidato.get("nombre"),
            fuente=fuente
            or str(candidato.get("proveedor") or candidato.get("fuente", "")),
            confianza=float(candidato.get("confianza", 0.0)),
            display_name=candidato.get("display_name"),
            sector=candidato.get("sector") or None,
            mensaje=mensaje
            or (
                f"Ubicación resuelta: {candidato.get('nombre')} "
                f"({lat:.6f}, {lon:.6f})."
            ),
            dentro_bbox=dentro,
            dentro_amenaza=en_amenaza,
        )

    def _fuera_bbox(self, lat: float, lon: float) -> GeocodeResult:
        return GeocodeResult(
            ok=False,
            lat=lat,
            lon=lon,
            nombre=None,
            fuente="validacion_espacial",
            mensaje=(
                "La coordenada está fuera del área cubierta por los grafos de "
                f"Los Chillos (LAT {config.MIN_LAT}..{config.MAX_LAT}, "
                f"LON {config.MIN_LON}..{config.MAX_LON}). "
                "Indica un punto dentro del valle; no se inventaron coordenadas."
            ),
            dentro_bbox=False,
        )

    def _elegir_candidato(
        self, candidatos: list[dict[str, Any]], consulta: str
    ) -> GeocodeResult:
        """Resuelve, o pide desambiguación si hay varios lugares lejanos."""
        if not candidatos:
            return GeocodeResult(
                ok=False,
                fuente="sin_resultado",
                mensaje=(
                    f"No pude geocodificar «{consulta}» dentro del Valle de los "
                    "Chillos. Prueba con una referencia más específica "
                    "(sector + calle o un punto conocido). No se inventaron "
                    "coordenadas."
                ),
            )

        # Deduplicar por cercanía (mismo lugar con distinto display_name).
        unicos: list[dict[str, Any]] = []
        for c in candidatos:
            if not config.dentro_bbox(float(c["lat"]), float(c["lon"])):
                continue
            if any(
                distancia_m(c["lat"], c["lon"], u["lat"], u["lon"]) < 50.0
                for u in unicos
            ):
                continue
            unicos.append(c)

        if not unicos:
            return GeocodeResult(
                ok=False,
                fuente="fuera_bbox",
                mensaje=(
                    f"Los resultados de «{consulta}» cayeron fuera del recorte "
                    "de los grafos de Los Chillos. No se usaron."
                ),
                dentro_bbox=False,
            )

        mejor = unicos[0]
        rivales = [
            c
            for c in unicos[1:]
            if float(c.get("confianza", 0)) >= float(mejor.get("confianza", 0)) - 0.04
            and distancia_m(c["lat"], c["lon"], mejor["lat"], mejor["lon"])
            > config.AMBIGUEDAD_METROS
        ]
        if rivales:
            return GeocodeResult(
                ok=False,
                nombre=mejor.get("nombre"),
                fuente="desambiguacion",
                confianza=float(mejor.get("confianza", 0)),
                display_name=mejor.get("display_name"),
                sector=mejor.get("sector") or None,
                necesita_desambiguacion=True,
                candidatos=unicos[:5],
                mensaje=(
                    f"Encontré varios lugares parecidos para «{consulta}». "
                    "¿A cuál te refieres? No se calculó la ruta hasta confirmar."
                ),
            )

        return self._resultado(mejor)

    # ------------------------------------------------------------------
    # Variantes de consulta para Nominatim
    # ------------------------------------------------------------------
    def _variantes_nominatim(self, texto: str) -> list[str]:
        limpio = limpiar_muletillas(texto)
        if not limpio:
            return []

        partes = [p.strip() for p in limpio.split(",") if p.strip()]
        principal = partes[0] if partes else limpio
        sector_info = _detectar_sector(texto)
        sector = sector_info[0] if sector_info else ""
        sector_municipio = sector_info[1] if sector_info else ""

        variantes: list[str] = []

        def agregar(q: str) -> None:
            q = re.sub(r"\s+", " ", q).strip(" ,;")
            if q and q.lower() not in {v.lower() for v in variantes}:
                variantes.append(q)

        if sector:
            if normalizar(principal) != normalizar(sector):
                agregar(f"{principal}, {sector}")
            agregar(f"{principal}, {sector_municipio}")
        agregar(limpio)
        if len(partes) > 1:
            agregar(", ".join(partes[1:]) + f", {principal}")
        agregar(principal)
        if sector:
            agregar(f"{sector}, {sector_municipio}")
            agregar(sector)
        return variantes

    @staticmethod
    def _resultado_en_sector(resultado: dict[str, Any], sector: str) -> bool:
        if not sector:
            return True
        texto = normalizar(str(resultado.get("display_name", "")))
        direccion = resultado.get("address") or {}
        texto += " " + normalizar(" ".join(str(v) for v in direccion.values()))
        return normalizar(sector) in texto

    def _candidatos_nominatim(
        self, resultados: list[dict[str, Any]], consulta: str
    ) -> list[dict[str, Any]]:
        candidatos: list[dict[str, Any]] = []
        for i, r in enumerate(resultados):
            try:
                lat = float(r["lat"])
                lon = float(r["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if not config.dentro_bbox(lat, lon):
                continue
            direccion = r.get("address") or {}
            sector = (
                direccion.get("suburb")
                or direccion.get("neighbourhood")
                or direccion.get("quarter")
                or direccion.get("city_district")
                or direccion.get("town")
                or direccion.get("city")
                or ""
            )
            importancia = float(r.get("importance", 0.0) or 0.0)
            # Puntuación casi plana: el orden desempata, pero dos resultados
            # lejanos con importancia parecida deben activar desambiguación.
            confianza = 0.88 + min(0.10, importancia / 15.0) - i * 0.005
            candidatos.append(
                {
                    "id": f"NOM-{i}",
                    "nombre": str(r.get("name") or r.get("display_name", consulta)),
                    "lat": lat,
                    "lon": lon,
                    "sector": str(sector),
                    "tipo": str(r.get("type", "lugar")),
                    "fuente": "nominatim",
                    "proveedor": "nominatim",
                    "notas": "",
                    "aproximado": False,
                    "confianza": round(min(0.99, confianza), 3),
                    "display_name": str(r.get("display_name", consulta)),
                    "importance": importancia,
                    "_raw": r,
                }
            )
        candidatos.sort(key=lambda c: c["confianza"], reverse=True)
        return candidatos

    def _buscar_nominatim(
        self, texto: str, *, permitir_red: bool
    ) -> GeocodeResult:
        usar_red = permitir_red
        if not usar_red:
            return GeocodeResult(
                ok=False,
                fuente="sin_red",
                mensaje=(
                    f"«{texto}» no está en el catálogo local y la red está "
                    "deshabilitada. No se inventaron coordenadas."
                ),
            )

        variantes = self._variantes_nominatim(texto)
        sector_info = _detectar_sector(texto)
        sector = sector_info[0] if sector_info else ""
        respaldo: list[dict[str, Any]] = []

        for variante in variantes:
            resultados = self.nominatim.buscar(variante)
            candidatos = self._candidatos_nominatim(resultados, texto)
            if not candidatos:
                continue
            top_raw = candidatos[0].get("_raw") or {}
            if sector and not self._resultado_en_sector(top_raw, sector):
                # Guardar como respaldo y probar una variante más general.
                respaldo = respaldo or candidatos
                continue
            resultado = self._elegir_candidato(candidatos, texto)
            if resultado.ok and resultado.fuente == "nominatim":
                candidato = candidatos[0]
                self.catalogo.guardar_cache(texto, candidato)
            return resultado

        if respaldo:
            return GeocodeResult(
                ok=False,
                fuente="desambiguacion",
                mensaje=(
                    f"Los resultados de Nominatim para «{texto}» no coinciden "
                    f"con el sector «{sector}». Confirma cuál ubicación usar "
                    "o da una referencia más específica."
                ),
                necesita_desambiguacion=True,
                candidatos=[
                    {k: v for k, v in c.items() if k != "_raw"}
                    for c in respaldo[:5]
                ],
            )
        return GeocodeResult(
            ok=False,
            fuente="nominatim_sin_resultado",
            mensaje=(
                f"Nominatim no encontró «{texto}» dentro del viewbox del valle. "
                "Indica el sector y una calle o punto de referencia más "
                "conocido. No se inventaron coordenadas."
                + (
                    f" (detalle: {self.nominatim.ultimo_error})"
                    if self.nominatim.ultimo_error
                    else ""
                )
            ),
        )

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def resolver(
        self,
        texto: Optional[str] = None,
        *,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        permitir_red: Optional[bool] = None,
    ) -> GeocodeResult:
        """Resuelve texto o coordenadas directas a un punto del valle."""
        usar_red = self.usar_red if permitir_red is None else permitir_red

        # 1. Coordenadas directas.
        if lat is not None or lon is not None:
            if lat is None or lon is None:
                return GeocodeResult(
                    ok=False,
                    fuente="datos_incompletos",
                    mensaje="Faltan datos: se requiere lat y lon juntos.",
                )
            try:
                lat_f, lon_f = float(lat), float(lon)
            except (TypeError, ValueError):
                return GeocodeResult(
                    ok=False,
                    fuente="datos_invalidos",
                    mensaje="lat y lon deben ser números.",
                )
            if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
                return GeocodeResult(
                    ok=False,
                    fuente="datos_invalidos",
                    mensaje="lat y lon deben ser números finitos.",
                )
            if not config.dentro_bbox(lat_f, lon_f):
                return self._fuera_bbox(lat_f, lon_f)
            return GeocodeResult(
                ok=True,
                lat=lat_f,
                lon=lon_f,
                nombre="Coordenada directa",
                fuente="coordenadas_directas",
                confianza=1.0,
                mensaje=f"Coordenada directa válida ({lat_f:.6f}, {lon_f:.6f}).",
                dentro_bbox=True,
                dentro_amenaza=self.threat.contiene(lat_f, lon_f),
            )

        texto = str(texto or "").strip()
        if not texto:
            return GeocodeResult(
                ok=False,
                fuente="datos_incompletos",
                mensaje="Falta el lugar de origen: indica una dirección o (lat, lon).",
            )

        # 1b. Texto con formato "lat, lon".
        m = self._directas_re.match(texto.replace(";", ","))
        if m:
            try:
                lat_f = float(m.group(1).replace(",", "."))
                lon_f = float(m.group(2).replace(",", "."))
            except ValueError:
                pass
            else:
                if config.dentro_bbox(lat_f, lon_f):
                    return GeocodeResult(
                        ok=True,
                        lat=lat_f,
                        lon=lon_f,
                        nombre="Coordenada directa",
                        fuente="coordenadas_directas",
                        confianza=1.0,
                        mensaje=(
                            f"Coordenada directa válida ({lat_f:.6f}, {lon_f:.6f})."
                        ),
                        dentro_bbox=True,
                        dentro_amenaza=self.threat.contiene(lat_f, lon_f),
                    )
                return self._fuera_bbox(lat_f, lon_f)

        # 2. Chroma (si el orquestador inyectó la colección).
        if self.place_index is not None:
            candidatos = self.place_index.buscar(texto)
            if candidatos:
                resultado = self._elegir_candidato(candidatos, texto)
                if resultado.ok or resultado.necesita_desambiguacion:
                    return resultado

        # 3. Catálogo local + caché de consultas previas.
        candidatos = self.catalogo.buscar(texto)
        if candidatos:
            resultado = self._elegir_candidato(candidatos, texto)
            if resultado.ok or resultado.necesita_desambiguacion:
                return resultado

        # 4. Nominatim acotado al viewbox.
        return self._buscar_nominatim(texto, permitir_red=usar_red)

    def resolver_lote(
        self,
        textos: Iterable[str],
        *,
        permitir_red: Optional[bool] = None,
    ) -> list[GeocodeResult]:
        """Resuelve una lista de textos manteniendo la misma política de red."""
        return [self.resolver(t, permitir_red=permitir_red) for t in textos]
