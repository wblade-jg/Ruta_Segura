"""Tools de rutas: evacuación ciudadana y brigada con capacidad.

Las funciones públicas devuelven un **JSON compacto** pensado para el
orquestador. La interfaz Streamlit y los mapas agregan el aviso académico.
Cada ejecución exitosa guarda además un mapa HTML en ``salidas/``.

Esquema de ``ruta_evacuacion`` (éxito)::

    {ok, tool, simulacion, origen, modo, movilidad_reducida, destino,
     distancia_km, tiempo_min, velocidad_kmh, cumple_limite_30_min,
     requiere_vehiculo_brigada, salida_zona, comparacion, mapa}

Esquema de ``ruta_brigada`` (éxito)::

    {ok, tool, simulacion, vehiculo, capacidad, base, personas,
     sillas_ruedas, carga_equivalente, viajes, total, mapa}

En error: ``{ok: false, tool, error, mensaje}`` con ``candidatos`` o
``detalles`` cuando hacen falta para desambiguar o corregir la entrada.
"""

from __future__ import annotations

import itertools
import json
import math
from typing import Any, Optional

import networkx as nx

from . import core as config
from . import maps
from .core import (
    GeocodeResult,
    GraphAccess,
    Person,
    SafePoint,
    TripPlan,
    TripStop,
    compact_json,
    normalize_text,
    tool_error,
)
from .geocoding import Geocoder
from .graph import (
    get_network,
    nearest_node,
    nodes_reaching_targets,
    path_coords,
    path_length,
    path_time_minutes,
    reachable_nodes_from,
    route_crosses_threat,
)

try:  # LangChain 1.x
    from langchain_core.tools import tool
except ImportError:  # pragma: no cover - permite usar las tools sin LangChain

    def tool(func):  # type: ignore[misc]
        return func


# ---------------------------------------------------------------------------
# Índice de lugares inyectable (agente de Lugares)
# ---------------------------------------------------------------------------
_PLACES_INDEX: Any | None = None


def configure_places_index(place_index: Any | None) -> None:
    """Inyecta (o limpia) el índice de lugares que usa la cascada del Geocoder.

    El agente de Lugares pasa un ``ChromaPlaceIndex`` ya filtrado. Si la
    colección no está disponible, se llama con ``None`` y las rutas siguen
    usando el catálogo local.
    """
    global _PLACES_INDEX
    _PLACES_INDEX = place_index


def _create_geocoder(*, use_network: bool = True) -> Geocoder:
    """Geocoder de las tools, con el índice de lugares inyectado si existe."""
    return Geocoder(use_network=use_network, place_index=_PLACES_INDEX)


# ---------------------------------------------------------------------------
# Utilidades de entrada y salida
# ---------------------------------------------------------------------------
def _geocode_error_detail(name: str, geo: GeocodeResult) -> dict[str, Any]:
    """Construye el detalle estructurado de un error de geocodificación."""
    code = "desambiguacion" if geo.needs_disambiguation else "geocodificacion"
    if geo.source == "nominatim_no_disponible":
        code = geo.source
    detail: dict[str, Any] = {
        "nombre": name,
        "error": code,
        "mensaje": geo.message,
    }
    if geo.http_status is not None:
        detail["estado_http"] = geo.http_status
    if geo.candidates:
        detail["candidatos"] = [
            {
                "nombre": c.get("nombre"),
                "lat": round(float(c["lat"]), 6),
                "lon": round(float(c["lon"]), 6),
                "fuente": c.get("fuente", ""),
            }
            for c in geo.candidates[:5]
        ]
    return detail


def _normalize_vehicle(vehicle: Optional[str]) -> Optional[str]:
    """Normaliza el tipo de vehículo de brigada al catálogo permitido."""
    if not vehicle:
        return None
    normalized = normalize_text(vehicle)
    if "camioneta" in normalized:
        return "camioneta doble cabina"
    if "furgoneta" in normalized or "van" in normalized or "adaptada" in normalized:
        return "furgoneta adaptada"
    return None


def _as_person_list(people: Any) -> list[dict[str, Any]]:
    """Convierte la entrada de personas (str JSON, dict o lista) en lista de dicts."""
    if people is None:
        return []
    if isinstance(people, str):
        try:
            people = json.loads(people)
        except ValueError:
            return []
    if isinstance(people, dict):
        return [people]
    if isinstance(people, (list, tuple)):
        return [p for p in people if isinstance(p, dict)]
    return []


def expand_people(people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expande ``cantidad`` (p. ej. 'Familia Cando (3)') respetando ``sillas_ruedas``."""
    expanded: list[dict[str, Any]] = []
    name_counts: dict[str, int] = {}
    for row_idx, item in enumerate(people, start=1):
        base_name = str(item.get("nombre") or f"Grupo {row_idx}")
        name_counts[base_name] = name_counts.get(base_name, 0) + 1

    for row_idx, item in enumerate(people, start=1):
        raw_qty = item.get("cantidad")
        if raw_qty in (None, ""):
            raw_qty = item.get("cantidad_personas", 1)
        try:
            quantity = int(raw_qty or 1)
        except (TypeError, ValueError):
            quantity = 1
        quantity = max(1, quantity)

        raw_wheelchairs = item.get("sillas_ruedas")
        has_explicit_wheelchairs = raw_wheelchairs not in (None, "")
        try:
            wheelchairs = (
                max(0, min(quantity, int(raw_wheelchairs)))
                if has_explicit_wheelchairs
                else None
            )
        except (TypeError, ValueError):
            has_explicit_wheelchairs = False
            wheelchairs = None

        original_condition = str(item.get("condicion") or "ninguna")
        condition_lower = original_condition.lower()
        has_wheelchair_marker = (
            "silla" in condition_lower
            or "wheelchair" in condition_lower
            or "ruedas" in condition_lower
        )
        base_name = str(item.get("nombre") or f"Grupo {row_idx}")
        group_id = (
            f"{base_name} #{row_idx}"
            if name_counts.get(base_name, 0) > 1
            else base_name
        )

        for i in range(quantity):
            expanded_item = dict(item)
            expanded_item.pop("cantidad", None)
            expanded_item.pop("cantidad_personas", None)
            expanded_item.pop("sillas_ruedas", None)
            expanded_item["_group"] = group_id
            if quantity > 1:
                expanded_item["nombre"] = f"{item.get('nombre', 'Persona')} ({i + 1}/{quantity})"

            if wheelchairs is not None:
                if i < wheelchairs:
                    expanded_item["condicion"] = (
                        original_condition if has_wheelchair_marker else "silla de ruedas"
                    )
                elif has_wheelchair_marker:
                    expanded_item["condicion"] = "acompañante"
            expanded.append(expanded_item)
    return expanded


def _resolve_point(
    geocoder: Geocoder,
    data: dict[str, Any] | str,
    *,
    use_network: bool,
) -> GeocodeResult:
    """Resuelve un punto de entrada (texto o dict con dirección/coordenadas)."""
    if isinstance(data, str):
        return geocoder.resolve(data, allow_network=use_network)
    if not isinstance(data, dict):
        return GeocodeResult(
            ok=False,
            source="datos_invalidos",
            message="El origen debe ser un texto o un diccionario con nombre/dirección o lat/lon.",
        )

    lat = data.get("lat", data.get("latitud"))
    lon = data.get("lon", data.get("longitud", data.get("lng")))
    if lat == "":
        lat = None
    if lon == "":
        lon = None
    text = (
        data.get("direccion")
        or data.get("direccion_referencia")
        or data.get("referencia")
        or data.get("texto")
        or data.get("nombre")
    )
    if lat is not None and lon is not None:
        return geocoder.resolve(
            text=text, lat=lat, lon=lon, allow_network=use_network
        )
    return geocoder.resolve(text, allow_network=use_network)


# ---------------------------------------------------------------------------
# TSP con destino
# ---------------------------------------------------------------------------
class _DistanceCache:
    """Dijkstra cacheado por nodo para armar matrices de distancias."""

    def __init__(self, graph: nx.Graph) -> None:
        """Inicializa la caché de distancias sobre ``graph``."""
        self.graph = graph
        self._lengths: dict[int, dict[int, float]] = {}

    def lengths(self, node: int) -> dict[int, float]:
        """Devuelve el diccionario de distancias mínimas desde ``node``."""
        if node not in self._lengths:
            self._lengths[node] = nx.single_source_dijkstra_path_length(
                self.graph, node, weight="length"
            )
        return self._lengths[node]

    def dist(self, a: int, b: int) -> float:
        """Distancia en metros entre los nodos ``a`` y ``b``."""
        if a == b:
            return 0.0
        return float(self.lengths(a).get(b, math.inf))


def _evaluate_order(
    order: list[int],
    matrix: list[list[float]],
    safe_indices: list[tuple[SafePoint, int]],
    base_idx: int = 0,
) -> Optional[tuple[float, int]]:
    """Costo de un orden de recogida y el mejor punto seguro de cierre."""
    if not order:
        return None
    total = 0.0
    previous = base_idx
    for idx in order:
        segment = matrix[previous][idx]
        if not math.isfinite(segment):
            return None
        total += segment
        previous = idx

    # La distancia de ida manda; el retorno solo desempata.
    options: list[tuple[float, float, int]] = []
    for _, idx in safe_indices:
        outbound = matrix[previous][idx]
        inbound = matrix[idx][base_idx]
        if math.isfinite(outbound) and math.isfinite(inbound):
            options.append((outbound, outbound + inbound, idx))
    if not options:
        return None
    _, best_cost, best_idx = min(options, key=lambda x: (x[0], x[1]))
    return total + best_cost, best_idx


def _nearest_neighbor(
    matrix: list[list[float]], base_idx: int, indices: list[int]
) -> list[int]:
    """Heurística constructiva del vecino más cercano."""
    remaining = set(indices)
    order: list[int] = []
    current = base_idx
    while remaining:
        next_idx = min(remaining, key=lambda j: matrix[current][j])
        order.append(next_idx)
        remaining.remove(next_idx)
        current = next_idx
    return order


def _two_opt(
    order: list[int],
    matrix: list[list[float]],
    base_idx: int,
    safe_indices: Optional[list[tuple[SafePoint, int]]] = None,
) -> list[int]:
    """Mejora local 2-opt sobre un orden de recogida."""
    if len(order) < 3:
        return order

    def order_cost(candidate_order: list[int]) -> float:
        if safe_indices is not None:
            evaluated = _evaluate_order(candidate_order, matrix, safe_indices, base_idx)
            return evaluated[0] if evaluated is not None else math.inf
        total = 0.0
        previous = base_idx
        for idx in candidate_order:
            total += matrix[previous][idx]
            previous = idx
        return total

    best = list(order)
    best_cost = order_cost(best)
    improved = True
    while improved:
        improved = False
        for i in range(len(best) - 1):
            for j in range(i + 1, len(best)):
                candidate = (
                    best[:i] + list(reversed(best[i : j + 1])) + best[j + 1 :]
                )
                c = order_cost(candidate)
                if c + 1e-9 < best_cost:
                    best, best_cost = candidate, c
                    improved = True
    return best


def _tsp_with_destination(
    matrix: list[list[float]],
    safe_indices: list[tuple[SafePoint, int]],
    num_people: int,
    base_idx: int = 0,
) -> tuple[Optional[tuple[float, list[int], int]], dict[str, Any]]:
    """TSP exacto por permutaciones (n <= 7) comparado con NN + 2-opt."""
    person_indices = list(range(1, num_people + 1))
    if not person_indices or not safe_indices:
        return None, {}

    exact: Optional[tuple[float, list[int], int]] = None
    if num_people <= 7:
        for perm in itertools.permutations(person_indices):
            evaluated = _evaluate_order(list(perm), matrix, safe_indices, base_idx)
            if evaluated is None:
                continue
            cost, dest_idx = evaluated
            if exact is None or cost < exact[0]:
                exact = (cost, list(perm), dest_idx)

    nn = _nearest_neighbor(matrix, base_idx, person_indices)
    nn = _two_opt(nn, matrix, base_idx, safe_indices=safe_indices)
    heur = _evaluate_order(nn, matrix, safe_indices, base_idx)
    heuristic = (heur[0], nn, heur[1]) if heur is not None else None

    chosen = exact or heuristic
    comparison: dict[str, Any] = {
        "exacto_km": round(exact[0] / 1000.0, 3) if exact else None,
        "heuristica_km": round(heuristic[0] / 1000.0, 3) if heuristic else None,
        "ahorro_km": (
            round((heuristic[0] - exact[0]) / 1000.0, 3)
            if exact and heuristic
            else None
        ),
        "metodo": "exacto" if exact else "nn_2opt",
    }
    return chosen, comparison


# ---------------------------------------------------------------------------
# Tool 1: ruta_evacuacion
# ---------------------------------------------------------------------------
def plan_evacuation(
    origin: dict[str, Any] | str,
    on_foot: Optional[bool],
    reduced_mobility: bool,
    *,
    use_network: bool = True,
) -> dict[str, Any]:
    """Calcula la ruta de evacuación segura al punto con cupo más cercano."""
    if on_foot is None:
        return tool_error(
            "ruta_evacuacion",
            "datos_incompletos",
            "Falta indicar si la evacuación es a pie (a_pie=true/false).",
        )

    geocoder = _create_geocoder(use_network=use_network)
    geo_result = _resolve_point(geocoder, origin, use_network=use_network)
    if not geo_result.ok:
        label = (
            origin if isinstance(origin, str) else origin.get("nombre", "origen")
        )
        detail = _geocode_error_detail(str(label), geo_result)
        if detail["error"] == "nominatim_no_disponible":
            return tool_error(
                "ruta_evacuacion", detail["error"], detail["mensaje"], detalles=[detail]
            )
        payload = tool_error(
            "ruta_evacuacion",
            detail["error"],
            f"No pude ubicar «{label}»: {geo_result.message}",
        )
        if "candidatos" in detail:
            payload["candidatos"] = detail["candidatos"]
        return payload

    assert geo_result.lat is not None and geo_result.lon is not None
    lat, lon = geo_result.lat, geo_result.lon
    if isinstance(origin, str):
        origin_name = geo_result.name or origin
    else:
        origin_name = (
            origin.get("nombre")
            or origin.get("direccion")
            or geo_result.name
            or "Origen"
        )

    network = get_network()
    registry = config.SafePointRegistry.instance()
    candidates = registry.candidates(require_capacity=True)
    if not candidates:
        return tool_error(
            "ruta_evacuacion",
            "sin_cupo",
            "No hay puntos seguros con cupo disponible dentro del área cubierta "
            "por los grafos de Los Chillos. No se inventaron destinos.",
        )

    safe_graph = network.get_graph(on_foot=bool(on_foot), safe=True)
    complete_graph = network.get_graph(on_foot=bool(on_foot), safe=False)

    destination_nodes: dict[str, int] = {}
    for point in candidates:
        destination_nodes[point.id] = network.safe_point_node(
            on_foot=bool(on_foot),
            lat=point.lat,
            lon=point.lon,
            allowed_nodes=set(safe_graph.nodes),
        )

    allowed_nodes = nodes_reaching_targets(safe_graph, set(destination_nodes.values()))
    if not allowed_nodes:
        return tool_error(
            "ruta_evacuacion",
            "sin_ruta",
            "No encontré una ruta segura desde el origen hasta ningún punto "
            "seguro con cupo. Revisa el punto de partida o usa otro modo.",
        )
    access = network.resolve_access(
        on_foot=bool(on_foot),
        lat=lat,
        lon=lon,
        allowed_nodes=allowed_nodes,
    )

    lengths = nx.single_source_dijkstra_path_length(
        safe_graph, access.node, weight="length"
    )

    best: Optional[tuple[float, SafePoint, int]] = None
    for point in candidates:
        dest_node = destination_nodes[point.id]
        if dest_node not in lengths:
            continue
        total_dist = access.pre_length + float(lengths[dest_node])
        if best is None or total_dist < best[0]:
            best = (total_dist, point, dest_node)

    if best is None:
        return tool_error(
            "ruta_evacuacion",
            "sin_ruta",
            "No encontré una ruta segura desde el origen hasta ningún punto "
            "seguro con cupo. Revisa el punto de partida o usa otro modo.",
        )

    total_distance_m, destination, destination_node = best
    safe_route = nx.shortest_path(safe_graph, access.node, destination_node, weight="length")
    full_route = (
        list(access.pre_path) + safe_route[1:]
        if access.pre_path
        else list(safe_route)
    )

    # Comparación obligatoria con el grafo completo.
    complete_origin = nearest_node(complete_graph, lat, lon)
    complete_dest = nearest_node(complete_graph, destination.lat, destination.lon)
    comparison: dict[str, Any] = {
        "completo_km": None,
        "completo_cruza_cotopaxi": None,
        "seguro_km": round(total_distance_m / 1000.0, 3),
        "seguro_cruza_cotopaxi": (
            route_crosses_threat(safe_graph, safe_route, network.threat)
            or route_crosses_threat(complete_graph, access.pre_path, network.threat)
        ),
        "desvio_km": None,
        "filtro": "properties.nam == 'Cotopaxi'",
    }
    complete_route: list[int] = []
    try:
        complete_route = nx.shortest_path(
            complete_graph, complete_origin, complete_dest, weight="length"
        )
        complete_m = path_length(complete_graph, complete_route)
        comparison["completo_km"] = round(complete_m / 1000.0, 3)
        comparison["completo_cruza_cotopaxi"] = route_crosses_threat(
            complete_graph, complete_route, network.threat
        )
        comparison["desvio_km"] = round(
            (total_distance_m - complete_m) / 1000.0, 3
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        pass

    # Tiempos del protocolo.
    distance_km = total_distance_m / 1000.0
    if on_foot:
        speed_kmh: Optional[float] = (
            config.REDUCED_WALK_SPEED_KMH
            if reduced_mobility
            else config.WALK_SPEED_KMH
        )
        minutes = distance_km / speed_kmh * 60.0
        within_30_min: Optional[bool] = minutes < config.WALK_TIME_LIMIT_MIN
        mode = "pie"
    else:
        speed_kmh = None
        minutes = path_time_minutes(
            complete_graph, access.pre_path, allow_highway=False
        ) + path_time_minutes(safe_graph, safe_route)
        within_30_min = None
        mode = "vehiculo"

    inside_threat = bool(geo_result.within_threat or access.inside_threat)

    # Mapa.
    map_file = maps.draw_evacuation_map(
        origin_name=str(origin_name),
        lat=lat,
        lon=lon,
        source=geo_result.source,
        within_threat=inside_threat,
        destination=destination,
        remaining_capacity=registry.available_capacity(destination.id),
        safe_coords=path_coords(safe_graph, full_route),
        complete_coords=(
            path_coords(complete_graph, complete_route) if complete_route else []
        ),
        access=access,
        exit_coords=(
            path_coords(complete_graph, access.pre_path) if access.pre_path else []
        ),
    )

    zone_exit: Optional[dict[str, Any]] = None
    if access.inside_threat:
        zone_exit = {
            "dentro_amenaza": True,
            "lat": round(access.lat, 6),
            "lon": round(access.lon, 6),
            "tramo_m": round(access.pre_length, 1),
            "instruccion": (
                "Salir de la zona de amenaza Cotopaxi por el tramo inicial "
                "y continuar por la ruta segura."
            ),
        }

    return {
        "ok": True,
        "tool": "ruta_evacuacion",
        "simulacion": True,
        "origen": {
            "nombre": origin_name,
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "fuente": geo_result.source,
            "confianza": round(geo_result.confidence, 2),
            "dentro_amenaza": inside_threat,
        },
        "modo": mode,
        "movilidad_reducida": bool(reduced_mobility),
        "destino": {
            "id": destination.id,
            "nombre": destination.name,
            "lat": round(destination.lat, 6),
            "lon": round(destination.lon, 6),
            "direccion": destination.address,
            "cupo_restante": registry.available_capacity(destination.id),
            "capacidad": destination.capacity,
        },
        "distancia_km": round(distance_km, 2),
        "tiempo_min": round(minutes, 1),
        "velocidad_kmh": speed_kmh,
        "cumple_limite_30_min": within_30_min,
        "requiere_vehiculo_brigada": bool(
            reduced_mobility and distance_km > config.WHEELCHAIR_THRESHOLD_KM
        ),
        "salida_zona": zone_exit,
        "comparacion": comparison,
        "mapa": maps.to_relative_path(map_file),
    }


@tool("ruta_evacuacion")
def evacuate_route_tool(
    origen: dict,
    a_pie: Optional[bool] = True,
    movilidad_reducida: bool = False,
) -> str:
    """Ruta segura al punto de evacuación con cupo más cercano.

    Devuelve JSON compacto. Campos clave: ``destino``, ``distancia_km``,
    ``tiempo_min``, ``cumple_limite_30_min``, ``requiere_vehiculo_brigada``,
    ``salida_zona`` (si el origen está dentro de Cotopaxi), ``comparacion``
    (ruta sin filtro vs. ruta segura) y ``mapa`` (HTML generado).

    Args:
        origen: ``{"nombre": str, "lat": float, "lon": float}``. Si faltan
            lat/lon, se geocodifica ``nombre`` o ``direccion``.
        a_pie: True para grafo peatonal; False para grafo vehicular.
        movilidad_reducida: True si usa silla de ruedas o requiere
            acompañamiento (activa 2 km/h y la regla de 1 km).
    """
    walk_mode = a_pie if a_pie is None else bool(a_pie)
    return compact_json(plan_evacuation(origen, walk_mode, bool(movilidad_reducida)))


# ---------------------------------------------------------------------------
# Tool 2: ruta_brigada
# ---------------------------------------------------------------------------
def plan_brigade(
    people: Any,
    vehicle: Optional[str],
    *,
    use_network: bool = True,
) -> dict[str, Any]:
    """Planifica viajes de recogida de brigada con capacidad, prioridad y TSP."""
    person_rows = expand_people(_as_person_list(people))
    if not person_rows:
        return tool_error(
            "ruta_brigada",
            "personas_faltantes",
            "Falta la lista de personas a evacuar. Envía una lista de "
            '{"nombre", "lat"/"lon" o "direccion", "condicion"}.',
        )

    normalized_vehicle = _normalize_vehicle(vehicle)
    if normalized_vehicle is None:
        return tool_error(
            "ruta_brigada",
            "vehiculo_invalido",
            "Falta un vehículo válido. Una silla de ruedas ocupa 2 lugares.",
            opciones=list(config.VEHICLE_CAPACITIES),
        )

    capacity = config.VEHICLE_CAPACITIES[normalized_vehicle]
    geocoder = _create_geocoder(use_network=use_network)

    resolved_people: list[Person] = []
    errors: list[dict[str, Any]] = []
    for i, data in enumerate(person_rows, start=1):
        name = str(data.get("nombre") or f"Persona {i}")
        condition = str(data.get("condicion") or "ninguna")
        phone = str(data.get("telefono") or "")
        address = str(
            data.get("direccion")
            or data.get("direccion_referencia")
            or data.get("referencia")
            or data.get("texto")
            or ""
        )
        has_coords = (
            (data.get("lat") not in (None, "") or data.get("latitud") not in (None, ""))
            and (
                data.get("lon") not in (None, "")
                or data.get("longitud") not in (None, "")
                or data.get("lng") not in (None, "")
            )
        )
        if not has_coords and not address:
            errors.append(
                {
                    "nombre": name,
                    "error": "datos_incompletos",
                    "mensaje": "Falta dirección/referencia o coordenadas (lat/lon).",
                }
            )
            continue
        geo_input = dict(data) if has_coords else {"direccion": address}
        geo = _resolve_point(geocoder, geo_input, use_network=use_network)
        if not geo.ok:
            detail = _geocode_error_detail(name, geo)
            errors.append(detail)
            if detail["error"] == "nominatim_no_disponible":
                return tool_error(
                    "ruta_brigada", detail["error"], detail["mensaje"], detalles=errors
                )
            continue
        assert geo.lat is not None and geo.lon is not None
        resolved_people.append(
            Person(
                name=name,
                lat=geo.lat,
                lon=geo.lon,
                condition=condition,
                phone=phone,
                address=address,
                geocoding_source=geo.source,
                group=str(data.get("_group") or name),
            )
        )

    if errors:
        return tool_error(
            "ruta_brigada",
            "geocodificacion",
            "No se puede planificar la brigada porque faltan ubicaciones. "
            "No se inventaron coordenadas.",
            detalles=errors,
        )

    network = get_network()
    safe_graph = network.get_graph(on_foot=False, safe=True)
    complete_graph = network.get_graph(on_foot=False, safe=False)
    registry = config.SafePointRegistry.instance()
    # La base es el depósito, no un destino de cierre.
    candidates = [
        p
        for p in registry.candidates(require_capacity=True)
        if p.id != config.BRIGADE_BASE_ID
    ]
    if not candidates:
        return tool_error(
            "ruta_brigada",
            "sin_cupo",
            "No hay puntos seguros con cupo disponible (distintos de la base) "
            "dentro del grafo de Los Chillos. No se puede cerrar ningún viaje.",
        )

    base = registry.get_point(config.BRIGADE_BASE_ID)
    base_node = network.safe_point_node(
        on_foot=False,
        lat=base.lat,
        lon=base.lon,
        allowed_nodes=set(safe_graph.nodes),
    )

    reachable_from_base = reachable_nodes_from(safe_graph, base_node)
    can_reach_safe_point: set[int] = set()
    dest_nodes: dict[str, int] = {}
    for point in candidates:
        node = network.safe_point_node(
            on_foot=False,
            lat=point.lat,
            lon=point.lon,
            allowed_nodes=set(safe_graph.nodes),
        )
        dest_nodes[point.id] = node
        can_reach_safe_point |= nodes_reaching_targets(safe_graph, [node])
    allowed_nodes = reachable_from_base & can_reach_safe_point
    allowed_nodes.add(base_node)
    if len(allowed_nodes) <= 1:
        return tool_error(
            "ruta_brigada",
            "sin_ruta",
            "La base no tiene conectividad segura hacia los puntos seguros. "
            "Revisa el grafo o los cupos.",
        )

    accesses: list[tuple[Person, GraphAccess]] = []
    for person in resolved_people:
        access = network.resolve_access(
            on_foot=False,
            lat=person.lat,
            lon=person.lon,
            allowed_nodes=allowed_nodes,
        )
        accesses.append((person, access))

    # Agrupación: silla de ruedas primero y luego cercanía a la amenaza.
    by_group: dict[str, list[tuple[Person, GraphAccess]]] = {}
    for pair in accesses:
        by_group.setdefault(pair[0].group or pair[0].name, []).append(pair)

    ordered_groups = sorted(
        by_group.values(),
        key=lambda g: (
            0 if any(p.uses_wheelchair for p, _ in g) else 1,
            min(network.threat.distance_m(p.lat, p.lon) for p, _ in g),
            g[0][0].name,
        ),
    )
    for g in ordered_groups:
        g.sort(
            key=lambda pair: (0 if pair[0].uses_wheelchair else 1, pair[0].name)
        )

    trips_groups: list[list[tuple[Person, GraphAccess]]] = []
    current_group: list[tuple[Person, GraphAccess]] = []
    used_capacity = 0
    for g in ordered_groups:
        group_load = sum(p.equivalent_slots for p, _ in g)
        if group_load > capacity:
            for pair in g:
                load = pair[0].equivalent_slots
                if current_group and used_capacity + load > capacity:
                    trips_groups.append(current_group)
                    current_group = []
                    used_capacity = 0
                current_group.append(pair)
                used_capacity += load
            continue
        if current_group and used_capacity + group_load > capacity:
            trips_groups.append(current_group)
            current_group = []
            used_capacity = 0
        current_group.extend(g)
        used_capacity += group_load
    if current_group:
        trips_groups.append(current_group)

    dist_cache = _DistanceCache(safe_graph)
    planned_capacities = {p.id: registry.available_capacity(p.id) for p in candidates}
    plans: list[TripPlan] = []
    map_coords: list[tuple[float, float]] = [(base.lat, base.lon)]
    map_coords.extend((person.lat, person.lon) for person, _ in accesses)

    for trip_number, group in enumerate(trips_groups, start=1):
        group_people = [p for p, _ in group]
        group_accesses = [a for _, a in group]
        num_people = len(group_people)

        group_candidates = [
            p for p in candidates if planned_capacities.get(p.id, 0) >= num_people
        ]
        if not group_candidates:
            return tool_error(
                "ruta_brigada",
                "sin_cupo",
                f"No hay un punto seguro con cupo para {num_people} personas en el "
                f"viaje {trip_number}. La tool no inventa destinos.",
                viaje=trip_number,
            )

        nodes: list[int] = [base_node] + [a.node for a in group_accesses]
        safe_indices: list[tuple[SafePoint, int]] = []
        for point in group_candidates:
            nodes.append(dest_nodes[point.id])
            safe_indices.append((point, len(nodes) - 1))

        matrix = [[dist_cache.dist(a, b) for b in nodes] for a in nodes]
        chosen, comparison = _tsp_with_destination(
            matrix, safe_indices, num_people=num_people, base_idx=0
        )
        if chosen is None:
            return tool_error(
                "ruta_brigada",
                "sin_ruta",
                f"No encontré un orden de recogida viable para el viaje {trip_number}.",
                viaje=trip_number,
            )
        _, order_indices, dest_idx = chosen
        local_order = [i - 1 for i in order_indices]
        destination = next(
            point for point, idx in safe_indices if idx == dest_idx
        )

        stops: list[TripStop] = []
        segment_routes: list[list[int]] = []
        route_nodes: list[int] = []
        pre_segments_by_group: dict[str, dict[str, Any]] = {}

        prev_node = base_node
        for stop_order, local_idx in enumerate(local_order, start=1):
            person = group_people[local_idx]
            access = group_accesses[local_idx]
            try:
                segment = nx.shortest_path(
                    safe_graph, prev_node, access.node, weight="length"
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                return tool_error(
                    "ruta_brigada",
                    "sin_ruta",
                    f"No hay ruta segura entre dos paradas del viaje {trip_number}.",
                    viaje=trip_number,
                )
            segment_routes.append(segment)
            route_nodes.extend(segment if not route_nodes else segment[1:])
            prev_node = access.node
            stops.append(TripStop(person=person, access=access, order=stop_order))

            if access.pre_path:
                walk_speed = (
                    config.REDUCED_WALK_SPEED_KMH
                    if person.uses_wheelchair
                    else config.WALK_SPEED_KMH
                )
                exit_minutes = (access.pre_length / 1000.0) / walk_speed * 60.0
                group_key = person.group or person.name
                prev_entry = pre_segments_by_group.get(group_key)
                if prev_entry is None or exit_minutes > prev_entry["minutes"]:
                    pre_segments_by_group[group_key] = {
                        "person": person.name,
                        "meters": access.pre_length,
                        "minutes": exit_minutes,
                    }

        pre_segments = list(pre_segments_by_group.values())

        dest_node = nodes[dest_idx]
        try:
            dest_segment = nx.shortest_path(
                safe_graph, prev_node, dest_node, weight="length"
            )
            return_segment = nx.shortest_path(
                safe_graph, dest_node, base_node, weight="length"
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return tool_error(
                "ruta_brigada",
                "sin_ruta",
                f"No hay ruta segura hacia el punto {destination.id} en el viaje "
                f"{trip_number}.",
                viaje=trip_number,
            )

        segment_routes.append(dest_segment)
        route_nodes.extend(dest_segment if not route_nodes else dest_segment[1:])
        segment_routes.append(return_segment)
        route_nodes.extend(return_segment[1:])

        trip_distance_m = sum(path_length(safe_graph, seg) for seg in segment_routes) + sum(
            seg["meters"] for seg in pre_segments
        )
        return_m = path_length(safe_graph, return_segment)
        driving_min = sum(
            path_time_minutes(safe_graph, seg) for seg in segment_routes
        )
        boarding_min = sum(
            10.0 if p.uses_wheelchair else 5.0 for p in group_people
        )
        exit_min = sum(seg["minutes"] for seg in pre_segments)
        total_min = driving_min + boarding_min + exit_min

        planned_capacities[destination.id] = max(
            0, planned_capacities.get(destination.id, 0) - num_people
        )
        plans.append(
            TripPlan(
                number=trip_number,
                people=group_people,
                stops=stops,
                destination=destination,
                distance_km=trip_distance_m / 1000.0,
                driving_time_min=driving_min,
                boarding_time_min=boarding_min,
                total_time_min=total_min,
                return_to_base_km=return_m / 1000.0,
                remaining_destination_capacity=planned_capacities[destination.id],
                route_nodes=route_nodes,
                segment_routes=segment_routes,
                tsp_comparison=comparison,
                pre_segments=pre_segments,
            )
        )
        map_coords.extend(path_coords(safe_graph, route_nodes))
        map_coords.extend((p.lat, p.lon) for p in group_people)

    # Mapa de todos los viajes.
    map_file = maps.draw_brigade_map(
        vehicle=normalized_vehicle,
        base=base,
        plans=plans,
        safe_graph=safe_graph,
        complete_graph=complete_graph,
        map_coords=map_coords,
    )

    total_people = len(resolved_people)
    total_wheelchairs = sum(1 for p in resolved_people if p.uses_wheelchair)
    total_equivalents = sum(p.equivalent_slots for p in resolved_people)
    total_km = sum(p.distance_km for p in plans)
    total_min = sum(p.total_time_min for p in plans)

    trips_payload: list[dict[str, Any]] = []
    for plan in plans:
        trips_payload.append(
            {
                "numero": plan.number,
                "ocupacion": plan.equivalent_occupancy,
                "paradas": [
                    {
                        "orden": stop.order,
                        "nombre": stop.person.name,
                        "condicion": stop.person.condition,
                        "dentro_amenaza": bool(stop.access.inside_threat),
                    }
                    for stop in plan.stops
                ],
                "cierre": {
                    "id": plan.destination.id,
                    "nombre": plan.destination.name,
                    "lat": round(plan.destination.lat, 6),
                    "lon": round(plan.destination.lon, 6),
                    "cupo_restante": plan.remaining_destination_capacity,
                },
                "distancia_km": round(plan.distance_km, 2),
                "retorno_base_km": round(plan.return_to_base_km, 2),
                "conduccion_min": round(plan.driving_time_min, 1),
                "abordaje_min": round(plan.boarding_time_min, 1),
                "salida_zona_min": round(
                    sum(seg["minutes"] for seg in plan.pre_segments), 1
                ),
                "salida_zona_m": round(
                    sum(seg["meters"] for seg in plan.pre_segments), 1
                ),
                "tiempo_total_min": round(plan.total_time_min, 1),
                "tsp": plan.tsp_comparison,
            }
        )

    return {
        "ok": True,
        "tool": "ruta_brigada",
        "simulacion": True,
        "vehiculo": normalized_vehicle,
        "capacidad": capacity,
        "base": {
            "id": base.id,
            "nombre": base.name,
            "lat": round(base.lat, 6),
            "lon": round(base.lon, 6),
        },
        "personas": total_people,
        "sillas_ruedas": total_wheelchairs,
        "carga_equivalente": total_equivalents,
        "viajes": trips_payload,
        "total": {
            "viajes": len(plans),
            "distancia_km": round(total_km, 2),
            "tiempo_min": round(total_min, 1),
        },
        "mapa": maps.to_relative_path(map_file),
    }


@tool("ruta_brigada")
def brigade_route_tool(personas: list[dict], vehiculo: str) -> str:
    """Planifica la recogida de personas con capacidad y varios viajes.

    Devuelve JSON compacto. Campos clave: ``viajes`` (cada uno con ``paradas``,
    ``cierre``, ``distancia_km``, ``tiempo_total_min`` y ``tsp``), ``total`` y
    ``mapa`` (HTML generado).

    Args:
        personas: lista de ``{"nombre", "lat", "lon", "condicion"}``. Si falta
            lat/lon, se usa ``direccion``. ``"silla de ruedas"`` ocupa 2 lugares.
        vehiculo: ``"camioneta doble cabina"`` (4 equivalentes) o
            ``"furgoneta adaptada"`` (6 equivalentes).
    """
    return compact_json(plan_brigade(personas, vehiculo))
