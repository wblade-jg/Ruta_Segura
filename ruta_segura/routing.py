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
    Persona,
    SafePoint,
    TripPlan,
    TripStop,
    error_tool,
    json_compacto,
)
from .geocoding import Geocoder, normalizar
from .graph import (
    get_network,
    nearest_node,
    nodos_alcanzables_desde,
    nodos_que_alcazan,
    path_coords,
    path_length,
    path_time_minutes,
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
_INDICE_LUGARES: Any | None = None


def configurar_indice_lugares(place_index: Any | None) -> None:
    """Inyecta (o limpia) el índice de lugares que usa la cascada del Geocoder.

    El agente de Lugares pasa un ``ChromaPlaceIndex`` ya filtrado. Si la
    colección no está disponible, se llama con ``None`` y las rutas siguen
    usando el catálogo local.
    """
    global _INDICE_LUGARES
    _INDICE_LUGARES = place_index


def _crear_geocoder(*, usar_red: bool = True) -> Geocoder:
    """Geocoder de las tools, con el índice de lugares inyectado si existe."""
    return Geocoder(usar_red=usar_red, place_index=_INDICE_LUGARES)


# ---------------------------------------------------------------------------
# Utilidades de entrada y salida
# ---------------------------------------------------------------------------
_json = json_compacto
_error = error_tool


def _detalle_geo(nombre: str, geo: GeocodeResult) -> dict[str, Any]:
    detalle: dict[str, Any] = {
        "nombre": nombre,
        "error": "desambiguacion" if geo.necesita_desambiguacion else "geocodificacion",
        "mensaje": geo.mensaje,
    }
    if geo.candidatos:
        detalle["candidatos"] = [
            {
                "nombre": c.get("nombre"),
                "lat": round(float(c["lat"]), 6),
                "lon": round(float(c["lon"]), 6),
                "fuente": c.get("fuente", ""),
            }
            for c in geo.candidatos[:5]
        ]
    return detalle


def _normalizar_vehiculo(vehiculo: Optional[str]) -> Optional[str]:
    if not vehiculo:
        return None
    n = normalizar(vehiculo)
    if "camioneta" in n:
        return "camioneta doble cabina"
    if "furgoneta" in n or "van" in n or "adaptada" in n:
        return "furgoneta adaptada"
    return None


def _como_lista(personas: Any) -> list[dict[str, Any]]:
    if personas is None:
        return []
    if isinstance(personas, str):
        try:
            personas = json.loads(personas)
        except ValueError:
            return []
    if isinstance(personas, dict):
        return [personas]
    if isinstance(personas, (list, tuple)):
        return [p for p in personas if isinstance(p, dict)]
    return []


def _expandir_personas(personas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expande ``cantidad`` (p. ej. 'Familia Cando (3)') respetando ``sillas_ruedas``."""
    expandidas: list[dict[str, Any]] = []
    conteo_nombres: dict[str, int] = {}
    for idx_fila, p in enumerate(personas, start=1):
        base_nombre = str(p.get("nombre") or f"Grupo {idx_fila}")
        conteo_nombres[base_nombre] = conteo_nombres.get(base_nombre, 0) + 1

    for idx_fila, p in enumerate(personas, start=1):
        cantidad_raw = p.get("cantidad")
        if cantidad_raw in (None, ""):
            cantidad_raw = p.get("cantidad_personas", 1)
        try:
            cantidad = int(cantidad_raw or 1)
        except (TypeError, ValueError):
            cantidad = 1
        cantidad = max(1, cantidad)

        sillas_raw = p.get("sillas_ruedas")
        sillas_explicito = sillas_raw not in (None, "")
        try:
            sillas = max(0, min(cantidad, int(sillas_raw))) if sillas_explicito else None
        except (TypeError, ValueError):
            sillas_explicito = False
            sillas = None

        cond_original = str(p.get("condicion") or "ninguna")
        cond_lower = cond_original.lower()
        tiene_marca_silla = (
            "silla" in cond_lower or "wheelchair" in cond_lower or "ruedas" in cond_lower
        )
        base_nombre = str(p.get("nombre") or f"Grupo {idx_fila}")
        grupo_id = (
            f"{base_nombre} #{idx_fila}"
            if conteo_nombres.get(base_nombre, 0) > 1
            else base_nombre
        )

        for i in range(cantidad):
            q = dict(p)
            q.pop("cantidad", None)
            q.pop("cantidad_personas", None)
            q.pop("sillas_ruedas", None)
            q["_grupo"] = grupo_id
            if cantidad > 1:
                q["nombre"] = f"{p.get('nombre', 'Persona')} ({i + 1}/{cantidad})"

            if sillas is not None:
                if i < sillas:
                    q["condicion"] = (
                        cond_original if tiene_marca_silla else "silla de ruedas"
                    )
                elif tiene_marca_silla:
                    q["condicion"] = "acompañante"
            expandidas.append(q)
    return expandidas


def _resolver_punto(
    geocoder: Geocoder,
    datos: dict[str, Any] | str,
    *,
    usar_red: bool,
) -> GeocodeResult:
    if isinstance(datos, str):
        return geocoder.resolver(datos, permitir_red=usar_red)
    if not isinstance(datos, dict):
        return GeocodeResult(
            ok=False,
            fuente="datos_invalidos",
            mensaje="El origen debe ser un texto o un diccionario con nombre/dirección o lat/lon.",
        )

    lat = datos.get("lat", datos.get("latitud"))
    lon = datos.get("lon", datos.get("longitud", datos.get("lng")))
    if lat == "":
        lat = None
    if lon == "":
        lon = None
    texto = (
        datos.get("direccion")
        or datos.get("direccion_referencia")
        or datos.get("referencia")
        or datos.get("texto")
        or datos.get("nombre")
    )
    if lat is not None and lon is not None:
        return geocoder.resolver(texto=texto, lat=lat, lon=lon, permitir_red=usar_red)
    return geocoder.resolver(texto, permitir_red=usar_red)


# ---------------------------------------------------------------------------
# TSP con destino
# ---------------------------------------------------------------------------
class _DistanceCache:
    """Dijkstra cacheado por nodo para armar matrices de distancias."""

    def __init__(self, G: nx.Graph) -> None:
        self.G = G
        self._lengths: dict[int, dict[int, float]] = {}

    def lengths(self, nodo: int) -> dict[int, float]:
        if nodo not in self._lengths:
            self._lengths[nodo] = nx.single_source_dijkstra_path_length(
                self.G, nodo, weight="length"
            )
        return self._lengths[nodo]

    def dist(self, a: int, b: int) -> float:
        if a == b:
            return 0.0
        return float(self.lengths(a).get(b, math.inf))


def _evaluar_orden(
    orden: list[int],
    matrix: list[list[float]],
    safe_indices: list[tuple[SafePoint, int]],
    base_idx: int = 0,
) -> Optional[tuple[float, int]]:
    """Costo de un orden de recogida y el mejor punto seguro de cierre."""
    if not orden:
        return None
    total = 0.0
    anterior = base_idx
    for idx in orden:
        tramo = matrix[anterior][idx]
        if not math.isfinite(tramo):
            return None
        total += tramo
        anterior = idx

    # La distancia de ida manda; el retorno solo desempata.
    opciones: list[tuple[float, float, int]] = []
    for _, idx in safe_indices:
        ida = matrix[anterior][idx]
        vuelta = matrix[idx][base_idx]
        if math.isfinite(ida) and math.isfinite(vuelta):
            opciones.append((ida, ida + vuelta, idx))
    if not opciones:
        return None
    _, costo_mejor, idx_mejor = min(opciones, key=lambda x: (x[0], x[1]))
    return total + costo_mejor, idx_mejor


def _vecino_mas_cercano(
    matrix: list[list[float]], base_idx: int, indices: list[int]
) -> list[int]:
    restantes = set(indices)
    orden: list[int] = []
    actual = base_idx
    while restantes:
        siguiente = min(restantes, key=lambda j: matrix[actual][j])
        orden.append(siguiente)
        restantes.remove(siguiente)
        actual = siguiente
    return orden


def _dos_opt(
    orden: list[int],
    matrix: list[list[float]],
    base_idx: int,
    safe_indices: Optional[list[tuple[SafePoint, int]]] = None,
) -> list[int]:
    if len(orden) < 3:
        return orden

    def costo(o: list[int]) -> float:
        if safe_indices is not None:
            evaluado = _evaluar_orden(o, matrix, safe_indices, base_idx)
            return evaluado[0] if evaluado is not None else math.inf
        total = 0.0
        anterior = base_idx
        for idx in o:
            total += matrix[anterior][idx]
            anterior = idx
        return total

    mejor = list(orden)
    mejor_costo = costo(mejor)
    mejorado = True
    while mejorado:
        mejorado = False
        for i in range(len(mejor) - 1):
            for j in range(i + 1, len(mejor)):
                candidato = (
                    mejor[:i] + list(reversed(mejor[i : j + 1])) + mejor[j + 1 :]
                )
                c = costo(candidato)
                if c + 1e-9 < mejor_costo:
                    mejor, mejor_costo = candidato, c
                    mejorado = True
    return mejor


def _tsp_con_destino(
    matrix: list[list[float]],
    safe_indices: list[tuple[SafePoint, int]],
    n_personas: int,
    base_idx: int = 0,
) -> tuple[Optional[tuple[float, list[int], int]], dict[str, Any]]:
    """TSP exacto por permutaciones (n <= 7) comparado con NN + 2-opt."""
    person_indices = list(range(1, n_personas + 1))
    if not person_indices or not safe_indices:
        return None, {}

    exacto: Optional[tuple[float, list[int], int]] = None
    if n_personas <= 7:
        for perm in itertools.permutations(person_indices):
            evaluado = _evaluar_orden(list(perm), matrix, safe_indices, base_idx)
            if evaluado is None:
                continue
            costo, destino = evaluado
            if exacto is None or costo < exacto[0]:
                exacto = (costo, list(perm), destino)

    nn = _vecino_mas_cercano(matrix, base_idx, person_indices)
    nn = _dos_opt(nn, matrix, base_idx, safe_indices=safe_indices)
    heur = _evaluar_orden(nn, matrix, safe_indices, base_idx)
    heuristico = (heur[0], nn, heur[1]) if heur is not None else None

    elegido = exacto or heuristico
    comparacion: dict[str, Any] = {
        "exacto_km": round(exacto[0] / 1000.0, 3) if exacto else None,
        "heuristica_km": round(heuristico[0] / 1000.0, 3) if heuristico else None,
        "ahorro_km": (
            round((heuristico[0] - exacto[0]) / 1000.0, 3)
            if exacto and heuristico
            else None
        ),
        "metodo": "exacto" if exacto else "nn_2opt",
    }
    return elegido, comparacion


# ---------------------------------------------------------------------------
# Tool 1: ruta_evacuacion
# ---------------------------------------------------------------------------
def _plan_evacuacion(
    origen: dict[str, Any] | str,
    a_pie: bool,
    movilidad_reducida: bool,
    *,
    usar_red: bool = True,
) -> dict[str, Any]:
    if a_pie is None:
        return _error(
            "ruta_evacuacion",
            "datos_incompletos",
            "Falta indicar si la evacuación es a pie (a_pie=true/false).",
        )

    geocoder = _crear_geocoder(usar_red=usar_red)
    resultado = _resolver_punto(geocoder, origen, usar_red=usar_red)
    if not resultado.ok:
        etiqueta = (
            origen if isinstance(origen, str) else origen.get("nombre", "origen")
        )
        payload = _error(
            "ruta_evacuacion",
            "desambiguacion" if resultado.necesita_desambiguacion else "geocodificacion",
            f"No pude ubicar «{etiqueta}»: {resultado.mensaje}",
        )
        if resultado.candidatos:
            payload["candidatos"] = _detalle_geo(str(etiqueta), resultado)["candidatos"]
        return payload

    assert resultado.lat is not None and resultado.lon is not None
    lat, lon = resultado.lat, resultado.lon
    if isinstance(origen, str):
        nombre_origen = resultado.nombre or origen
    else:
        nombre_origen = (
            origen.get("nombre")
            or origen.get("direccion")
            or resultado.nombre
            or "Origen"
        )

    red = get_network()
    registro = config.SafePointRegistry.instancia()
    candidatos = registro.candidatos(requerir_cupo=True)
    if not candidatos:
        return _error(
            "ruta_evacuacion",
            "sin_cupo",
            "No hay puntos seguros con cupo disponible dentro del área cubierta "
            "por los grafos de Los Chillos. No se inventaron destinos.",
        )

    seguro = red.grafo(a_pie=a_pie, seguro=True)
    completo = red.grafo(a_pie=a_pie, seguro=False)

    destinos: dict[str, int] = {}
    for punto in candidatos:
        destinos[punto.id] = red.nodo_punto_seguro(
            a_pie=a_pie,
            lat=punto.lat,
            lon=punto.lon,
            nodos_permitidos=set(seguro.nodes),
        )

    permitidos = nodos_que_alcazan(seguro, set(destinos.values()))
    if not permitidos:
        return _error(
            "ruta_evacuacion",
            "sin_ruta",
            "No encontré una ruta segura desde el origen hasta ningún punto "
            "seguro con cupo. Revisa el punto de partida o usa otro modo.",
        )
    acceso = red.resolver_acceso(
        a_pie=a_pie,
        lat=lat,
        lon=lon,
        nodos_permitidos=permitidos,
    )

    longitudes = nx.single_source_dijkstra_path_length(
        seguro, acceso.node, weight="length"
    )

    mejor: Optional[tuple[float, SafePoint, int]] = None
    for punto in candidatos:
        nodo_destino = destinos[punto.id]
        if nodo_destino not in longitudes:
            continue
        total = acceso.pre_length + float(longitudes[nodo_destino])
        if mejor is None or total < mejor[0]:
            mejor = (total, punto, nodo_destino)

    if mejor is None:
        return _error(
            "ruta_evacuacion",
            "sin_ruta",
            "No encontré una ruta segura desde el origen hasta ningún punto "
            "seguro con cupo. Revisa el punto de partida o usa otro modo.",
        )

    distancia_total_m, destino, destino_node = mejor
    ruta_segura = nx.shortest_path(seguro, acceso.node, destino_node, weight="length")
    ruta_completa = (
        list(acceso.pre_path) + ruta_segura[1:]
        if acceso.pre_path
        else list(ruta_segura)
    )

    # Comparación obligatoria con el grafo completo.
    completo_origen = nearest_node(completo, lat, lon)
    completo_destino = nearest_node(completo, destino.lat, destino.lon)
    comparacion: dict[str, Any] = {
        "completo_km": None,
        "completo_cruza_cotopaxi": None,
        "seguro_km": round(distancia_total_m / 1000.0, 3),
        "seguro_cruza_cotopaxi": (
            route_crosses_threat(seguro, ruta_segura, red.threat)
            or route_crosses_threat(completo, acceso.pre_path, red.threat)
        ),
        "desvio_km": None,
        "filtro": "properties.nam == 'Cotopaxi'",
    }
    ruta_completo: list[int] = []
    try:
        ruta_completo = nx.shortest_path(
            completo, completo_origen, completo_destino, weight="length"
        )
        completo_m = path_length(completo, ruta_completo)
        comparacion["completo_km"] = round(completo_m / 1000.0, 3)
        comparacion["completo_cruza_cotopaxi"] = route_crosses_threat(
            completo, ruta_completo, red.threat
        )
        comparacion["desvio_km"] = round(
            (distancia_total_m - completo_m) / 1000.0, 3
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        pass

    # Tiempos del protocolo.
    km = distancia_total_m / 1000.0
    if a_pie:
        velocidad: Optional[float] = (
            config.VELOCIDAD_PIE_REDUCIDA_KMH
            if movilidad_reducida
            else config.VELOCIDAD_PIE_KMH
        )
        minutos = km / velocidad * 60.0
        cumple_30: Optional[bool] = minutos < config.LIMITE_PIE_MIN
        modo = "pie"
    else:
        velocidad = None
        minutos = path_time_minutes(
            completo, acceso.pre_path, permitir_autopista=False
        ) + path_time_minutes(seguro, ruta_segura)
        cumple_30 = None
        modo = "vehiculo"

    en_amenaza = bool(resultado.dentro_amenaza or acceso.inside_threat)

    # Mapa.
    archivo = maps.dibujar_evacuacion(
        nombre_origen=str(nombre_origen),
        lat=lat,
        lon=lon,
        fuente=resultado.fuente,
        dentro_amenaza=en_amenaza,
        destino=destino,
        cupo_restante=registro.cupo(destino.id),
        coords_segura=path_coords(seguro, ruta_completa),
        coords_completo=(
            path_coords(completo, ruta_completo) if ruta_completo else []
        ),
        acceso=acceso,
        coords_salida=(
            path_coords(completo, acceso.pre_path) if acceso.pre_path else []
        ),
    )

    salida_zona: Optional[dict[str, Any]] = None
    if acceso.inside_threat:
        salida_zona = {
            "dentro_amenaza": True,
            "lat": round(acceso.lat, 6),
            "lon": round(acceso.lon, 6),
            "tramo_m": round(acceso.pre_length, 1),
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
            "nombre": nombre_origen,
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "fuente": resultado.fuente,
            "confianza": round(resultado.confianza, 2),
            "dentro_amenaza": en_amenaza,
        },
        "modo": modo,
        "movilidad_reducida": bool(movilidad_reducida),
        "destino": {
            "id": destino.id,
            "nombre": destino.nombre,
            "lat": round(destino.lat, 6),
            "lon": round(destino.lon, 6),
            "direccion": destino.direccion,
            "cupo_restante": registro.cupo(destino.id),
            "capacidad": destino.capacidad,
        },
        "distancia_km": round(km, 2),
        "tiempo_min": round(minutos, 1),
        "velocidad_kmh": velocidad,
        "cumple_limite_30_min": cumple_30,
        "requiere_vehiculo_brigada": bool(
            movilidad_reducida and km > config.UMBRAL_SILLA_RUEDAS_KM
        ),
        "salida_zona": salida_zona,
        "comparacion": comparacion,
        "mapa": maps.ruta_relativa(archivo),
    }


@tool
def ruta_evacuacion(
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
    modo_pie = a_pie if a_pie is None else bool(a_pie)
    return _json(_plan_evacuacion(origen, modo_pie, bool(movilidad_reducida)))


# ---------------------------------------------------------------------------
# Tool 2: ruta_brigada
# ---------------------------------------------------------------------------
def _plan_brigada(
    personas: Any,
    vehiculo: Optional[str],
    *,
    usar_red: bool = True,
) -> dict[str, Any]:
    lista = _expandir_personas(_como_lista(personas))
    if not lista:
        return _error(
            "ruta_brigada",
            "personas_faltantes",
            "Falta la lista de personas a evacuar. Envía una lista de "
            '{"nombre", "lat"/"lon" o "direccion", "condicion"}.',
        )

    vehiculo_normalizado = _normalizar_vehiculo(vehiculo)
    if vehiculo_normalizado is None:
        return _error(
            "ruta_brigada",
            "vehiculo_invalido",
            "Falta un vehículo válido. Una silla de ruedas ocupa 2 lugares.",
            opciones=list(config.CAPACIDAD_VEHICULOS),
        )

    capacidad = config.CAPACIDAD_VEHICULOS[vehiculo_normalizado]
    geocoder = _crear_geocoder(usar_red=usar_red)

    resueltas: list[Persona] = []
    errores: list[dict[str, Any]] = []
    for i, datos in enumerate(lista, start=1):
        nombre = str(datos.get("nombre") or f"Persona {i}")
        condicion = str(datos.get("condicion") or "ninguna")
        telefono = str(datos.get("telefono") or "")
        direccion = str(
            datos.get("direccion")
            or datos.get("direccion_referencia")
            or datos.get("referencia")
            or datos.get("texto")
            or ""
        )
        tiene_coords = (
            (datos.get("lat") not in (None, "") or datos.get("latitud") not in (None, ""))
            and (
                datos.get("lon") not in (None, "")
                or datos.get("longitud") not in (None, "")
                or datos.get("lng") not in (None, "")
            )
        )
        if not tiene_coords and not direccion:
            errores.append(
                {
                    "nombre": nombre,
                    "error": "datos_incompletos",
                    "mensaje": "Falta dirección/referencia o coordenadas (lat/lon).",
                }
            )
            continue
        datos_geo = dict(datos) if tiene_coords else {"direccion": direccion}
        geo = _resolver_punto(geocoder, datos_geo, usar_red=usar_red)
        if not geo.ok:
            errores.append(_detalle_geo(nombre, geo))
            continue
        assert geo.lat is not None and geo.lon is not None
        resueltas.append(
            Persona(
                nombre=nombre,
                lat=geo.lat,
                lon=geo.lon,
                condicion=condicion,
                telefono=telefono,
                direccion=direccion,
                fuente_geocodificacion=geo.fuente,
                grupo=str(datos.get("_grupo") or nombre),
            )
        )

    if errores:
        return _error(
            "ruta_brigada",
            "geocodificacion",
            "No se puede planificar la brigada porque faltan ubicaciones. "
            "No se inventaron coordenadas.",
            detalles=errores,
        )

    red = get_network()
    seguro = red.grafo(a_pie=False, seguro=True)
    completo = red.grafo(a_pie=False, seguro=False)
    registro = config.SafePointRegistry.instancia()
    # La base es el depósito, no un destino de cierre.
    candidatos = [
        p
        for p in registro.candidatos(requerir_cupo=True)
        if p.id != config.BASE_BRIGADA_ID
    ]
    if not candidatos:
        return _error(
            "ruta_brigada",
            "sin_cupo",
            "No hay puntos seguros con cupo disponible (distintos de la base) "
            "dentro del grafo de Los Chillos. No se puede cerrar ningún viaje.",
        )

    base = registro.punto(config.BASE_BRIGADA_ID)
    base_node = red.nodo_punto_seguro(
        a_pie=False,
        lat=base.lat,
        lon=base.lon,
        nodos_permitidos=set(seguro.nodes),
    )

    alcanzables_base = nodos_alcanzables_desde(seguro, base_node)
    pueden_llegar: set[int] = set()
    destinos_nodos: dict[str, int] = {}
    for punto in candidatos:
        nodo = red.nodo_punto_seguro(
            a_pie=False,
            lat=punto.lat,
            lon=punto.lon,
            nodos_permitidos=set(seguro.nodes),
        )
        destinos_nodos[punto.id] = nodo
        pueden_llegar |= nodos_que_alcazan(seguro, [nodo])
    permitidos = alcanzables_base & pueden_llegar
    permitidos.add(base_node)
    if len(permitidos) <= 1:
        return _error(
            "ruta_brigada",
            "sin_ruta",
            "La base no tiene conectividad segura hacia los puntos seguros. "
            "Revisa el grafo o los cupos.",
        )

    accesos: list[tuple[Persona, GraphAccess]] = []
    for persona in resueltas:
        acceso = red.resolver_acceso(
            a_pie=False,
            lat=persona.lat,
            lon=persona.lon,
            nodos_permitidos=permitidos,
        )
        accesos.append((persona, acceso))

    # Agrupación: silla de ruedas primero y luego cercanía a la amenaza.
    por_grupo: dict[str, list[tuple[Persona, GraphAccess]]] = {}
    for par in accesos:
        por_grupo.setdefault(par[0].grupo or par[0].nombre, []).append(par)

    grupos_ordenados = sorted(
        por_grupo.values(),
        key=lambda g: (
            0 if any(p.es_silla_ruedas for p, _ in g) else 1,
            min(red.threat.distancia_m(p.lat, p.lon) for p, _ in g),
            g[0][0].nombre,
        ),
    )
    for g in grupos_ordenados:
        g.sort(
            key=lambda par: (0 if par[0].es_silla_ruedas else 1, par[0].nombre)
        )

    grupos: list[list[tuple[Persona, GraphAccess]]] = []
    actual: list[tuple[Persona, GraphAccess]] = []
    usado = 0
    for g in grupos_ordenados:
        carga_grupo = sum(p.cupos_equivalentes for p, _ in g)
        if carga_grupo > capacidad:
            for par in g:
                carga = par[0].cupos_equivalentes
                if actual and usado + carga > capacidad:
                    grupos.append(actual)
                    actual = []
                    usado = 0
                actual.append(par)
                usado += carga
            continue
        if actual and usado + carga_grupo > capacidad:
            grupos.append(actual)
            actual = []
            usado = 0
        actual.extend(g)
        usado += carga_grupo
    if actual:
        grupos.append(actual)

    cache = _DistanceCache(seguro)
    cupos_plan = {p.id: registro.cupo(p.id) for p in candidatos}
    planes: list[TripPlan] = []
    coords_mapa: list[tuple[float, float]] = [(base.lat, base.lon)]
    coords_mapa.extend((persona.lat, persona.lon) for persona, _ in accesos)

    for numero, grupo in enumerate(grupos, start=1):
        personas_grupo = [p for p, _ in grupo]
        accesos_grupo = [a for _, a in grupo]
        n = len(personas_grupo)

        candidatos_grupo = [
            p for p in candidatos if cupos_plan.get(p.id, 0) >= n
        ]
        if not candidatos_grupo:
            return _error(
                "ruta_brigada",
                "sin_cupo",
                f"No hay un punto seguro con cupo para {n} personas en el "
                f"viaje {numero}. La tool no inventa destinos.",
                viaje=numero,
            )

        nodos: list[int] = [base_node] + [a.node for a in accesos_grupo]
        safe_indices: list[tuple[SafePoint, int]] = []
        for punto in candidatos_grupo:
            nodos.append(destinos_nodos[punto.id])
            safe_indices.append((punto, len(nodos) - 1))

        matrix = [[cache.dist(a, b) for b in nodos] for a in nodos]
        elegido, comparacion = _tsp_con_destino(
            matrix, safe_indices, n_personas=n, base_idx=0
        )
        if elegido is None:
            return _error(
                "ruta_brigada",
                "sin_ruta",
                f"No encontré un orden de recogida viable para el viaje {numero}.",
                viaje=numero,
            )
        _, orden_indices, destino_idx = elegido
        orden_local = [i - 1 for i in orden_indices]
        destino = next(
            punto for punto, idx in safe_indices if idx == destino_idx
        )

        paradas: list[TripStop] = []
        rutas_por_tramo: list[list[int]] = []
        ruta_nodos: list[int] = []
        pre_tramos_por_grupo: dict[str, dict[str, Any]] = {}

        nodo_anterior = base_node
        for orden, idx_local in enumerate(orden_local, start=1):
            persona = personas_grupo[idx_local]
            acceso = accesos_grupo[idx_local]
            try:
                tramo = nx.shortest_path(
                    seguro, nodo_anterior, acceso.node, weight="length"
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                return _error(
                    "ruta_brigada",
                    "sin_ruta",
                    f"No hay ruta segura entre dos paradas del viaje {numero}.",
                    viaje=numero,
                )
            rutas_por_tramo.append(tramo)
            ruta_nodos.extend(tramo if not ruta_nodos else tramo[1:])
            nodo_anterior = acceso.node
            paradas.append(TripStop(persona=persona, access=acceso, orden=orden))

            if acceso.pre_path:
                velocidad = (
                    config.VELOCIDAD_PIE_REDUCIDA_KMH
                    if persona.es_silla_ruedas
                    else config.VELOCIDAD_PIE_KMH
                )
                minutos_salida = (acceso.pre_length / 1000.0) / velocidad * 60.0
                clave_grupo = persona.grupo or persona.nombre
                previo = pre_tramos_por_grupo.get(clave_grupo)
                if previo is None or minutos_salida > previo["minutos"]:
                    pre_tramos_por_grupo[clave_grupo] = {
                        "persona": persona.nombre,
                        "metros": acceso.pre_length,
                        "minutos": minutos_salida,
                    }

        pre_tramos = list(pre_tramos_por_grupo.values())

        destino_node = nodos[destino_idx]
        try:
            tramo_destino = nx.shortest_path(
                seguro, nodo_anterior, destino_node, weight="length"
            )
            tramo_retorno = nx.shortest_path(
                seguro, destino_node, base_node, weight="length"
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return _error(
                "ruta_brigada",
                "sin_ruta",
                f"No hay ruta segura hacia el punto {destino.id} en el viaje "
                f"{numero}.",
                viaje=numero,
            )

        rutas_por_tramo.append(tramo_destino)
        ruta_nodos.extend(tramo_destino if not ruta_nodos else tramo_destino[1:])
        rutas_por_tramo.append(tramo_retorno)
        ruta_nodos.extend(tramo_retorno[1:])

        distancia_viaje_m = sum(path_length(seguro, t) for t in rutas_por_tramo) + sum(
            t["metros"] for t in pre_tramos
        )
        retorno_m = path_length(seguro, tramo_retorno)
        conduccion_min = sum(
            path_time_minutes(seguro, t) for t in rutas_por_tramo
        )
        abordaje_min = sum(
            10.0 if p.es_silla_ruedas else 5.0 for p in personas_grupo
        )
        salida_min = sum(t["minutos"] for t in pre_tramos)
        total_min = conduccion_min + abordaje_min + salida_min

        cupos_plan[destino.id] = max(0, cupos_plan.get(destino.id, 0) - n)
        planes.append(
            TripPlan(
                numero=numero,
                personas=personas_grupo,
                paradas=paradas,
                destino=destino,
                distancia_km=distancia_viaje_m / 1000.0,
                tiempo_conduccion_min=conduccion_min,
                tiempo_abordaje_min=abordaje_min,
                tiempo_total_min=total_min,
                retorno_base_km=retorno_m / 1000.0,
                cupo_restante_destino=cupos_plan[destino.id],
                ruta_nodos=ruta_nodos,
                rutas_por_tramo=rutas_por_tramo,
                comparacion_tsp=comparacion,
                pre_tramos=pre_tramos,
            )
        )
        coords_mapa.extend(path_coords(seguro, ruta_nodos))
        coords_mapa.extend((p.lat, p.lon) for p in personas_grupo)

    # Mapa de todos los viajes.
    archivo = maps.dibujar_brigada(
        vehiculo=vehiculo_normalizado,
        base=base,
        planes=planes,
        seguro=seguro,
        completo=completo,
        coords_mapa=coords_mapa,
    )

    total_personas = len(resueltas)
    total_sillas = sum(1 for p in resueltas if p.es_silla_ruedas)
    total_equivalentes = sum(p.cupos_equivalentes for p in resueltas)
    total_km = sum(v.distancia_km for v in planes)
    total_min = sum(v.tiempo_total_min for v in planes)

    viajes: list[dict[str, Any]] = []
    for plan in planes:
        viajes.append(
            {
                "numero": plan.numero,
                "ocupacion": plan.ocupacion_equivalente,
                "paradas": [
                    {
                        "orden": parada.orden,
                        "nombre": parada.persona.nombre,
                        "condicion": parada.persona.condicion,
                        "dentro_amenaza": bool(parada.access.inside_threat),
                    }
                    for parada in plan.paradas
                ],
                "cierre": {
                    "id": plan.destino.id,
                    "nombre": plan.destino.nombre,
                    "lat": round(plan.destino.lat, 6),
                    "lon": round(plan.destino.lon, 6),
                    "cupo_restante": plan.cupo_restante_destino,
                },
                "distancia_km": round(plan.distancia_km, 2),
                "retorno_base_km": round(plan.retorno_base_km, 2),
                "conduccion_min": round(plan.tiempo_conduccion_min, 1),
                "abordaje_min": round(plan.tiempo_abordaje_min, 1),
                "salida_zona_min": round(
                    sum(t["minutos"] for t in plan.pre_tramos), 1
                ),
                "salida_zona_m": round(
                    sum(t["metros"] for t in plan.pre_tramos), 1
                ),
                "tiempo_total_min": round(plan.tiempo_total_min, 1),
                "tsp": plan.comparacion_tsp,
            }
        )

    return {
        "ok": True,
        "tool": "ruta_brigada",
        "simulacion": True,
        "vehiculo": vehiculo_normalizado,
        "capacidad": capacidad,
        "base": {
            "id": base.id,
            "nombre": base.nombre,
            "lat": round(base.lat, 6),
            "lon": round(base.lon, 6),
        },
        "personas": total_personas,
        "sillas_ruedas": total_sillas,
        "carga_equivalente": total_equivalentes,
        "viajes": viajes,
        "total": {
            "viajes": len(planes),
            "distancia_km": round(total_km, 2),
            "tiempo_min": round(total_min, 1),
        },
        "mapa": maps.ruta_relativa(archivo),
    }


@tool
def ruta_brigada(personas: list[dict], vehiculo: str) -> str:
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
    return _json(_plan_brigada(personas, vehiculo))
