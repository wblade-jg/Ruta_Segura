"""Carga de grafos, construcción de ``G_seguro`` y snapping al grafo.

El filtrado de aristas usa únicamente la zona ``Cotopaxi`` (sección 4.1 de la
especificación). Los grafos completos se conservan para la comparación
obligatoria y para el caso de un origen dentro de la zona de amenaza.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Iterable, Optional

import networkx as nx
import numpy as np
import osmnx as ox
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

from . import core as config
from .core import GraphAccess, ThreatZones, get_threat_zones

try:  # scipy viene con osmnx, pero se deja un fallback por robustez.
    from scipy.spatial import cKDTree
except ImportError:  # pragma: no cover
    cKDTree = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Utilidades de aristas
# ---------------------------------------------------------------------------
def edge_geometry(G: nx.Graph, u: int, v: int, data: Optional[dict] = None) -> BaseGeometry:
    """Geometría de una arista; si no existe, usa la recta entre nodos."""
    if data is None:
        data = best_edge(G, u, v) or {}
    geom = data.get("geometry")
    if geom is not None:
        return geom
    return LineString(
        [
            (G.nodes[u]["x"], G.nodes[u]["y"]),
            (G.nodes[v]["x"], G.nodes[v]["y"]),
        ]
    )


def best_edge(G: nx.Graph, u: int, v: int) -> Optional[dict]:
    """Arista de menor longitud entre u y v (maneja MultiDiGraph)."""
    data = G.get_edge_data(u, v)
    if not data:
        return None
    if "length" in data:  # DiGraph simple
        return data
    try:
        return min(data.values(), key=lambda d: float(d.get("length", math.inf)))
    except (TypeError, ValueError):
        return next(iter(data.values()))


def path_length(G: nx.Graph, path: Iterable[int]) -> float:
    """Longitud en metros de una secuencia de nodos."""
    nodos = list(path)
    total = 0.0
    for u, v in zip(nodos, nodos[1:]):
        data = best_edge(G, u, v)
        if data is not None:
            total += float(data.get("length", 0.0))
    return total


def path_coords(G: nx.Graph, path: Iterable[int]) -> list[tuple[float, float]]:
    """Convierte nodos en [(lat, lon), ...] para folium."""
    return [(G.nodes[n]["y"], G.nodes[n]["x"]) for n in path]


def _normalizar(texto: str) -> str:
    import unicodedata

    texto = unicodedata.normalize("NFKD", str(texto))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.lower()


def velocidad_arista_kmh(data: dict) -> float:
    """25 km/h en calles del valle; 40 km/h en la Autopista Rumiñahui."""
    nombre = data.get("name", "")
    nombres = nombre if isinstance(nombre, (list, tuple)) else [nombre]
    for n in nombres:
        n_norm = _normalizar(n or "")
        if "autopista" in n_norm and "ruminahui" in n_norm:
            return config.VELOCIDAD_AUTOPISTA_KMH
    return config.VELOCIDAD_VEHICULO_KMH


def path_time_minutes(
    G: nx.Graph,
    path: Iterable[int],
    velocidad_por_defecto: float = config.VELOCIDAD_VEHICULO_KMH,
) -> float:
    """Tiempo de conducción de un camino, respetando la velocidad por arista."""
    nodos = list(path)
    segundos = 0.0
    for u, v in zip(nodos, nodos[1:]):
        data = G.get_edge_data(u, v)
        if not data:
            continue
        if "length" in data:
            aristas = [data]
        else:
            aristas = list(data.values())

        mejor = math.inf
        for d in aristas:
            largo_m = float(d.get("length", 0.0))
            if not largo_m:
                continue
            velocidad = velocidad_arista_kmh(d)
            if velocidad <= 0:
                velocidad = velocidad_por_defecto
            t = largo_m / (velocidad / 3.6)
            mejor = min(mejor, t)
        if math.isfinite(mejor):
            segundos += mejor
    return segundos / 60.0


def route_crosses_threat(
    G: nx.Graph, path: Iterable[int], threat: ThreatZones
) -> bool:
    """True si alguna arista de la ruta toca la zona Cotopaxi."""
    nodos = list(path)
    for u, v in zip(nodos, nodos[1:]):
        data = best_edge(G, u, v)
        if data is None:
            continue
        if threat.intersecta(edge_geometry(G, u, v, data)):
            return True
    return False


# ---------------------------------------------------------------------------
# Snapping
# ---------------------------------------------------------------------------
def nearest_node(G: nx.Graph, lat: float, lon: float) -> int:
    """``nearest_nodes`` de OSMnx con X=lon, Y=lat (orden obligatorio)."""
    try:
        return int(ox.distance.nearest_nodes(G, X=lon, Y=lat))
    except (ImportError, AttributeError):
        # Fallback propio si scikit-learn no está disponible.
        return nearest_allowed_node(G, lat, lon, G.nodes)


def nearest_allowed_node(
    G: nx.Graph, lat: float, lon: float, allowed: Iterable[int]
) -> int:
    """Nodo más cercano dentro de un subconjunto (para evitar fragmentos)."""
    nodos = [n for n in allowed if n in G]
    if not nodos:
        raise ValueError("No hay nodos permitidos para hacer snapping.")
    if len(nodos) == 1:
        return int(nodos[0])

    coords = np.array([[G.nodes[n]["x"], G.nodes[n]["y"]] for n in nodos], dtype=float)
    if cKDTree is not None:
        _, idx = cKDTree(coords).query([lon, lat], k=1)
        return int(nodos[int(idx)])

    # Búsqueda vectorizada de respaldo (distancias euclidianas en grados).
    d2 = (coords[:, 0] - lon) ** 2 + (coords[:, 1] - lat) ** 2
    return int(nodos[int(np.argmin(d2))])


def nodos_que_alcazan(G: nx.Graph, destinos: Iterable[int]) -> set[int]:
    """Nodos desde los que existe un camino dirigido a algún destino."""
    permitidos: set[int] = set()
    for d in destinos:
        if d in G:
            permitidos |= nx.ancestors(G, d)
            permitidos.add(d)
    return permitidos


def nodos_alcanzables_desde(G: nx.Graph, origen: int) -> set[int]:
    return nx.descendants(G, origen) | {origen}


def nodos_en_componente(G: nx.Graph, nodo: int) -> set[int]:
    UG = G.to_undirected(as_view=True)
    return nx.node_connected_component(UG, nodo)


# ---------------------------------------------------------------------------
# Construcción de G_seguro
# ---------------------------------------------------------------------------
def _filtrar_grafo(
    G_completo: nx.MultiDiGraph, threat: ThreatZones
) -> tuple[nx.MultiDiGraph, int]:
    """Copia el grafo y elimina las aristas que tocan la zona Cotopaxi."""
    G = G_completo.copy()
    eliminadas = 0
    for u, v, k, data in list(G.edges(keys=True, data=True)):
        geom = edge_geometry(G, u, v, data)
        if threat.intersecta(geom):
            G.remove_edge(u, v, k)
            eliminadas += 1
    return G, eliminadas


class NetworkData:
    """Grafos completos y seguros de peatones y vehículos."""

    def __init__(
        self,
        walk_complete: nx.MultiDiGraph,
        drive_complete: nx.MultiDiGraph,
        walk_safe: nx.MultiDiGraph,
        drive_safe: nx.MultiDiGraph,
        threat: ThreatZones,
        eliminadas_walk: int,
        eliminadas_drive: int,
    ) -> None:
        self.completo = {"walk": walk_complete, "drive": drive_complete}
        self.seguro = {"walk": walk_safe, "drive": drive_safe}
        self.threat = threat
        self.eliminadas = {"walk": eliminadas_walk, "drive": eliminadas_drive}

    def grafo(self, a_pie: bool = True, seguro: bool = True) -> nx.MultiDiGraph:
        nombre = "walk" if a_pie else "drive"
        return self.seguro[nombre] if seguro else self.completo[nombre]

    # ------------------------------------------------------------------
    # Acceso desde un origen (incluye caso dentro de la amenaza)
    # ------------------------------------------------------------------
    def resolver_acceso(
        self,
        *,
        a_pie: bool,
        lat: float,
        lon: float,
        nodos_permitidos: set[int],
        dentro_amenaza: Optional[bool] = None,
    ) -> GraphAccess:
        """Devuelve el nodo seguro y, si hace falta, el tramo de salida.

        ``nodos_permitidos`` son nodos de ``G_seguro`` que pertenecen a un
        componente con ruta válida hacia al menos un destino. Si el origen cae
        en un fragmento aislado por el recorte, se engancha al nodo permitido
        más cercano.
        """
        seguro = self.grafo(a_pie=a_pie, seguro=True)
        completo = self.grafo(a_pie=a_pie, seguro=False)
        amenaza = self.threat

        punto_dentro = (
            amenaza.contiene(lat, lon)
            if dentro_amenaza is None
            else dentro_amenaza
        )
        # Cuando el punto está dentro de la amenaza NO se hace snapping sobre
        # G_seguro: se usa G_completo y se busca la salida (regla 4.3).
        snap_completo = nearest_node(completo, lat, lon)
        snap_seguro: Optional[int] = None
        nodo_seguro_dentro = True
        if not punto_dentro:
            snap_seguro = nearest_node(seguro, lat, lon)
            nodo_seguro_dentro = amenaza.punto_dentro(
                Point(seguro.nodes[snap_seguro]["x"], seguro.nodes[snap_seguro]["y"])
            )
            if not nodo_seguro_dentro and snap_seguro in nodos_permitidos:
                return GraphAccess(
                    node=snap_seguro,
                    lat=seguro.nodes[snap_seguro]["y"],
                    lon=seguro.nodes[snap_seguro]["x"],
                    pre_path=[],
                    pre_length=0.0,
                    inside_threat=False,
                    snapped_node=snap_seguro,
                    nota="Origen fuera de la zona de amenaza.",
                )

        # Caso dentro de la zona (o nodo más cercano dentro): salir primero.
        if punto_dentro or nodo_seguro_dentro:
            # Si el nodo completo ya está fuera y conecta, no hay tramo previo.
            nodo_completo_dentro = amenaza.punto_dentro(
                Point(
                    completo.nodes[snap_completo]["x"],
                    completo.nodes[snap_completo]["y"],
                )
            )
            if snap_completo in nodos_permitidos and not nodo_completo_dentro:
                return GraphAccess(
                    node=snap_completo,
                    lat=completo.nodes[snap_completo]["y"],
                    lon=completo.nodes[snap_completo]["x"],
                    pre_path=[snap_completo],
                    pre_length=0.0,
                    inside_threat=True,
                    snapped_node=snap_completo,
                    nota=(
                        "El punto está en la zona de amenaza, pero el nodo "
                        "más cercano del grafo completo ya está fuera de ella."
                    ),
                )

            salidas = {
                n
                for n in nodos_permitidos
                if n in seguro
                and not amenaza.punto_dentro(
                    Point(seguro.nodes[n]["x"], seguro.nodes[n]["y"])
                )
            }

            if salidas:
                longitudes = nx.single_source_dijkstra_path_length(
                    completo, snap_completo, weight="length"
                )
                salida = min(
                    (n for n in salidas if n in longitudes),
                    key=lambda n: longitudes[n],
                    default=None,
                )
                if salida is not None:
                    pre_path = nx.shortest_path(
                        completo, snap_completo, salida, weight="length"
                    )
                    pre_len = path_length(completo, pre_path)
                    return GraphAccess(
                        node=salida,
                        lat=seguro.nodes[salida]["y"],
                        lon=seguro.nodes[salida]["x"],
                        pre_path=pre_path,
                        pre_length=pre_len,
                        inside_threat=True,
                        snapped_node=snap_completo,
                        nota=(
                            "El origen está dentro de la zona de amenaza "
                            "Cotopaxi. La primera instrucción es salir de ella."
                        ),
                    )

        # Origen fuera, pero cayó en un fragmento aislado: enganchar al nodo
        # permitido más cercano.
        nodo = nearest_allowed_node(seguro, lat, lon, nodos_permitidos)
        return GraphAccess(
            node=nodo,
            lat=seguro.nodes[nodo]["y"],
            lon=seguro.nodes[nodo]["x"],
            pre_path=[],
            pre_length=0.0,
            inside_threat=punto_dentro,
            snapped_node=snap_seguro if snap_seguro is not None else snap_completo,
            nota=(
                "El nodo más cercano quedó aislado por el recorte de aristas; "
                "se enganchó al nodo alcanzable más cercano."
            ),
        )

    def nodo_punto_seguro(
        self,
        *,
        a_pie: bool,
        lat: float,
        lon: float,
        nodos_permitidos: set[int],
    ) -> int:
        """Snapping de un punto seguro, evitando nodos dentro de la amenaza."""
        seguro = self.grafo(a_pie=a_pie, seguro=True)
        nodo = nearest_node(seguro, lat, lon)
        dentro = self.threat.punto_dentro(
            Point(seguro.nodes[nodo]["x"], seguro.nodes[nodo]["y"])
        )
        if nodo in nodos_permitidos and not dentro:
            return nodo
        candidatos = {
            n
            for n in nodos_permitidos
            if not self.threat.punto_dentro(
                Point(seguro.nodes[n]["x"], seguro.nodes[n]["y"])
            )
        }
        return nearest_allowed_node(seguro, lat, lon, candidatos or nodos_permitidos)


@lru_cache(maxsize=1)
def get_network() -> NetworkData:
    """Carga perezosa de los cuatro grafos y del polígono Cotopaxi.

    El resultado se cachea en memoria durante toda la sesión para no volver a
    leer los ``.graphml`` en cada turno.
    """
    threat = get_threat_zones()
    walk_complete = ox.load_graphml(str(config.GRAFO_WALK))
    drive_complete = ox.load_graphml(str(config.GRAFO_DRIVE))
    walk_safe, elim_walk = _filtrar_grafo(walk_complete, threat)
    drive_safe, elim_drive = _filtrar_grafo(drive_complete, threat)
    return NetworkData(
        walk_complete=walk_complete,
        drive_complete=drive_complete,
        walk_safe=walk_safe,
        drive_safe=drive_safe,
        threat=threat,
        eliminadas_walk=elim_walk,
        eliminadas_drive=elim_drive,
    )


def reiniciar_redes() -> None:
    """Limpia la caché de grafos (útil para pruebas)."""
    get_network.cache_clear()
