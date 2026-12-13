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
from .core import GraphAccess, ThreatZones, get_threat_zones, normalize_text

try:  # scipy viene con osmnx, pero se deja un fallback por robustez.
    from scipy.spatial import cKDTree
except ImportError:  # pragma: no cover
    cKDTree = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Utilidades de aristas
# ---------------------------------------------------------------------------
def edge_geometry(
    graph: nx.Graph, u: int, v: int, data: Optional[dict] = None
) -> BaseGeometry:
    """Geometría de una arista; si no existe, usa la recta entre nodos."""
    if data is None:
        data = best_edge(graph, u, v) or {}
    geom = data.get("geometry")
    if geom is not None:
        return geom
    return LineString(
        [
            (graph.nodes[u]["x"], graph.nodes[u]["y"]),
            (graph.nodes[v]["x"], graph.nodes[v]["y"]),
        ]
    )


def best_edge(graph: nx.Graph, u: int, v: int) -> Optional[dict]:
    """Arista de menor longitud entre u y v (maneja MultiDiGraph)."""
    data = graph.get_edge_data(u, v)
    if not data:
        return None
    if "length" in data:  # DiGraph simple
        return data
    try:
        return min(data.values(), key=lambda d: float(d.get("length", math.inf)))
    except (TypeError, ValueError):
        return next(iter(data.values()))


def path_length(graph: nx.Graph, path: Iterable[int]) -> float:
    """Longitud en metros de una secuencia de nodos."""
    nodes = list(path)
    total = 0.0
    for u, v in zip(nodes, nodes[1:]):
        data = best_edge(graph, u, v)
        if data is not None:
            total += float(data.get("length", 0.0))
    return total


def path_coords(graph: nx.Graph, path: Iterable[int]) -> list[tuple[float, float]]:
    """Convierte nodos en [(lat, lon), ...] para folium."""
    return [(graph.nodes[n]["y"], graph.nodes[n]["x"]) for n in path]


def edge_speed_kmh(
    data: dict,
    default_speed: float = config.VEHICLE_SPEED_KMH,
    *,
    allow_highway: bool = True,
) -> float:
    """25 km/h en calles del valle; 40 km/h en la Autopista Rumiñahui fuera de amenaza."""
    if allow_highway:
        raw_name = data.get("name", "")
        names = raw_name if isinstance(raw_name, (list, tuple)) else [raw_name]
        for name in names:
            normalized_name = normalize_text(name or "")
            if "autopista" in normalized_name and "ruminahui" in normalized_name:
                return config.HIGHWAY_SPEED_KMH
    return default_speed


def path_time_minutes(
    graph: nx.Graph,
    path: Iterable[int],
    default_speed: float = config.VEHICLE_SPEED_KMH,
    *,
    allow_highway: bool = True,
) -> float:
    """Tiempo de conducción de un camino, respetando la velocidad por arista."""
    nodes = list(path)
    seconds = 0.0
    for u, v in zip(nodes, nodes[1:]):
        data = best_edge(graph, u, v)
        if data is None:
            continue
        length_m = float(data.get("length", 0.0))
        if not length_m:
            continue
        speed = edge_speed_kmh(
            data,
            default_speed=default_speed,
            allow_highway=allow_highway,
        )
        if speed <= 0:
            speed = config.VEHICLE_SPEED_KMH
        seconds += length_m / (speed / 3.6)
    return seconds / 60.0


def route_crosses_threat(
    graph: nx.Graph, path: Iterable[int], threat: ThreatZones
) -> bool:
    """True si alguna arista de la ruta toca la zona Cotopaxi."""
    nodes = list(path)
    for u, v in zip(nodes, nodes[1:]):
        data = best_edge(graph, u, v)
        if data is None:
            continue
        if threat.intersects(edge_geometry(graph, u, v, data)):
            return True
    return False


# ---------------------------------------------------------------------------
# Snapping
# ---------------------------------------------------------------------------
def nearest_node(graph: nx.Graph, lat: float, lon: float) -> int:
    """``nearest_nodes`` de OSMnx con X=lon, Y=lat (orden obligatorio)."""
    try:
        return int(ox.distance.nearest_nodes(graph, X=lon, Y=lat))
    except (ImportError, AttributeError):
        # Fallback propio si scikit-learn no está disponible.
        return nearest_allowed_node(graph, lat, lon, graph.nodes)


def nearest_allowed_node(
    graph: nx.Graph, lat: float, lon: float, allowed: Iterable[int]
) -> int:
    """Nodo más cercano dentro de un subconjunto (para evitar fragmentos)."""
    nodes = [n for n in allowed if n in graph]
    if not nodes:
        raise ValueError("No hay nodos permitidos para hacer snapping.")
    if len(nodes) == 1:
        return int(nodes[0])

    coords = np.array([[graph.nodes[n]["x"], graph.nodes[n]["y"]] for n in nodes], dtype=float)
    if cKDTree is not None:
        _, idx = cKDTree(coords).query([lon, lat], k=1)
        return int(nodes[int(idx)])

    # Búsqueda vectorizada de respaldo (distancias euclidianas en grados).
    dist_sq = (coords[:, 0] - lon) ** 2 + (coords[:, 1] - lat) ** 2
    return int(nodes[int(np.argmin(dist_sq))])


def nodes_reaching_targets(graph: nx.Graph, targets: Iterable[int]) -> set[int]:
    """Nodos desde los que existe un camino dirigido a algún destino."""
    allowed: set[int] = set()
    for target in targets:
        if target in graph:
            allowed |= nx.ancestors(graph, target)
            allowed.add(target)
    return allowed


def reachable_nodes_from(graph: nx.Graph, origin: int) -> set[int]:
    """Nodos alcanzables desde ``origin`` en el grafo dirigido."""
    if origin not in graph:
        return set()
    return nx.descendants(graph, origin) | {origin}


# ---------------------------------------------------------------------------
# Construcción de G_seguro
# ---------------------------------------------------------------------------
def _filter_graph(
    complete_graph: nx.MultiDiGraph, threat: ThreatZones
) -> tuple[nx.MultiDiGraph, int]:
    """Copia el grafo y elimina las aristas que tocan la zona Cotopaxi."""
    filtered = complete_graph.copy()
    removed_count = 0
    for u, v, k, data in list(filtered.edges(keys=True, data=True)):
        geom = edge_geometry(filtered, u, v, data)
        if threat.intersects(geom):
            filtered.remove_edge(u, v, k)
            removed_count += 1
    return filtered, removed_count


class NetworkData:
    """Grafos completos y seguros de peatones y vehículos."""

    def __init__(
        self,
        walk_complete: nx.MultiDiGraph,
        drive_complete: nx.MultiDiGraph,
        walk_safe: nx.MultiDiGraph,
        drive_safe: nx.MultiDiGraph,
        threat: ThreatZones,
        removed_walk: int,
        removed_drive: int,
    ) -> None:
        """Almacena los grafos completos y seguros junto con estadísticas de recorte."""
        self.complete = {"walk": walk_complete, "drive": drive_complete}
        self.safe = {"walk": walk_safe, "drive": drive_safe}
        self.threat = threat
        self.removed_edges = {"walk": removed_walk, "drive": removed_drive}

    def get_graph(self, on_foot: bool = True, safe: bool = True) -> nx.MultiDiGraph:
        """Devuelve el grafo peatonal o vehicular, seguro o completo."""
        mode = "walk" if on_foot else "drive"
        return self.safe[mode] if safe else self.complete[mode]

    # ------------------------------------------------------------------
    # Acceso desde un origen (incluye caso dentro de la amenaza)
    # ------------------------------------------------------------------
    def resolve_access(
        self,
        *,
        on_foot: bool,
        lat: float,
        lon: float,
        allowed_nodes: set[int],
        within_threat: Optional[bool] = None,
    ) -> GraphAccess:
        """Devuelve el nodo seguro y, si hace falta, el tramo de salida.

        ``allowed_nodes`` son nodos de ``G_seguro`` que pertenecen a un
        componente con ruta válida hacia al menos un destino. Si el origen cae
        en un fragmento aislado por el recorte, se engancha al nodo permitido
        más cercano.
        """
        safe_graph = self.get_graph(on_foot=on_foot, safe=True)
        complete_graph = self.get_graph(on_foot=on_foot, safe=False)
        threat = self.threat

        point_inside = (
            threat.contains(lat, lon)
            if within_threat is None
            else within_threat
        )
        # Cuando el punto está dentro de la amenaza NO se hace snapping sobre
        # G_seguro: se usa G_completo y se busca la salida (regla 4.3).
        snap_complete = nearest_node(complete_graph, lat, lon)
        snap_safe: Optional[int] = None
        safe_node_inside = True
        if not point_inside:
            snap_safe = nearest_node(safe_graph, lat, lon)
            safe_node_inside = threat.contains_point(
                Point(safe_graph.nodes[snap_safe]["x"], safe_graph.nodes[snap_safe]["y"])
            )
            if not safe_node_inside and snap_safe in allowed_nodes:
                return GraphAccess(
                    node=snap_safe,
                    lat=safe_graph.nodes[snap_safe]["y"],
                    lon=safe_graph.nodes[snap_safe]["x"],
                    pre_path=[],
                    pre_length=0.0,
                    inside_threat=False,
                    snapped_node=snap_safe,
                    note="Origen fuera de la zona de amenaza.",
                )

        # Caso dentro de la zona (o nodo más cercano dentro): salir primero.
        if point_inside or safe_node_inside:
            # Si el nodo completo ya está fuera y conecta, no hay tramo previo.
            complete_node_inside = threat.contains_point(
                Point(
                    complete_graph.nodes[snap_complete]["x"],
                    complete_graph.nodes[snap_complete]["y"],
                )
            )
            if snap_complete in allowed_nodes and not complete_node_inside:
                return GraphAccess(
                    node=snap_complete,
                    lat=complete_graph.nodes[snap_complete]["y"],
                    lon=complete_graph.nodes[snap_complete]["x"],
                    pre_path=[snap_complete],
                    pre_length=0.0,
                    inside_threat=True,
                    snapped_node=snap_complete,
                    note=(
                        "El punto está en la zona de amenaza, pero el nodo "
                        "más cercano del grafo completo ya está fuera de ella."
                    ),
                )

            exit_nodes = {
                n
                for n in allowed_nodes
                if n in safe_graph
                and not threat.contains_point(
                    Point(safe_graph.nodes[n]["x"], safe_graph.nodes[n]["y"])
                )
            }

            if exit_nodes:
                lengths = nx.single_source_dijkstra_path_length(
                    complete_graph, snap_complete, weight="length"
                )
                exit_node = min(
                    (n for n in exit_nodes if n in lengths),
                    key=lambda n: lengths[n],
                    default=None,
                )
                if exit_node is not None:
                    pre_path = nx.shortest_path(
                        complete_graph, snap_complete, exit_node, weight="length"
                    )
                    pre_len = path_length(complete_graph, pre_path)
                    return GraphAccess(
                        node=exit_node,
                        lat=safe_graph.nodes[exit_node]["y"],
                        lon=safe_graph.nodes[exit_node]["x"],
                        pre_path=pre_path,
                        pre_length=pre_len,
                        inside_threat=True,
                        snapped_node=snap_complete,
                        note=(
                            "El origen está dentro de la zona de amenaza "
                            "Cotopaxi. La primera instrucción es salir de ella."
                        ),
                    )

        # Origen fuera, pero cayó en un fragmento aislado: enganchar al nodo
        # permitido más cercano.
        node = nearest_allowed_node(safe_graph, lat, lon, allowed_nodes)
        return GraphAccess(
            node=node,
            lat=safe_graph.nodes[node]["y"],
            lon=safe_graph.nodes[node]["x"],
            pre_path=[],
            pre_length=0.0,
            inside_threat=point_inside,
            snapped_node=snap_safe if snap_safe is not None else snap_complete,
            note=(
                "El nodo más cercano quedó aislado por el recorte de aristas; "
                "se enganchó al nodo alcanzable más cercano."
            ),
        )

    def safe_point_node(
        self,
        *,
        on_foot: bool,
        lat: float,
        lon: float,
        allowed_nodes: set[int],
    ) -> int:
        """Snapping de un punto seguro, evitando nodos dentro de la amenaza."""
        safe_graph = self.get_graph(on_foot=on_foot, safe=True)
        node = nearest_node(safe_graph, lat, lon)
        inside = self.threat.contains_point(
            Point(safe_graph.nodes[node]["x"], safe_graph.nodes[node]["y"])
        )
        if node in allowed_nodes and not inside:
            return node
        candidates = {
            n
            for n in allowed_nodes
            if not self.threat.contains_point(
                Point(safe_graph.nodes[n]["x"], safe_graph.nodes[n]["y"])
            )
        }
        return nearest_allowed_node(safe_graph, lat, lon, candidates or allowed_nodes)


@lru_cache(maxsize=1)
def get_network() -> NetworkData:
    """Carga perezosa de los cuatro grafos y del polígono Cotopaxi.

    El resultado se cachea en memoria durante toda la sesión para no volver a
    leer los ``.graphml`` en cada turno.
    """
    threat = get_threat_zones()
    walk_complete = ox.load_graphml(str(config.WALK_GRAPH_PATH))
    drive_complete = ox.load_graphml(str(config.DRIVE_GRAPH_PATH))
    walk_safe, removed_walk = _filter_graph(walk_complete, threat)
    drive_safe, removed_drive = _filter_graph(drive_complete, threat)
    return NetworkData(
        walk_complete=walk_complete,
        drive_complete=drive_complete,
        walk_safe=walk_safe,
        drive_safe=drive_safe,
        threat=threat,
        removed_walk=removed_walk,
        removed_drive=removed_drive,
    )


def reset_networks() -> None:
    """Limpia la caché de grafos y zonas de amenaza (útil en pruebas)."""
    get_network.cache_clear()
    get_threat_zones.cache_clear()
