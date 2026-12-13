"""Mapas HTML de evacuación y brigada.

Este módulo es el adaptador de salida visual: recibe rutas ya calculadas y
escribe un ``.html`` en ``salidas/``. No decide rutas ni cupos.
"""

from __future__ import annotations

import html as _html
import re
import unicodedata
from pathlib import Path
from typing import Iterable, Optional

import folium
from folium import FeatureGroup, LayerControl

from . import core as config
from .core import GraphAccess, SafePoint, TripPlan
from .graph import path_coords

TRIP_PALETTE = [
    "#1d4ed8",
    "#0891b2",
    "#7c3aed",
    "#db2777",
    "#ea580c",
    "#16a34a",
    "#ca8a04",
    "#475569",
]


def _format_km(meters: float) -> str:
    """Formatea una distancia en metros como kilómetros con 2 decimales."""
    return f"{meters / 1000.0:.2f} km"


def slugify(text: str, max_len: int = 48) -> str:
    """Normaliza un texto para usarlo como nombre de archivo seguro."""
    cleaned = unicodedata.normalize("NFKD", str(text))
    cleaned = "".join(c for c in cleaned if not unicodedata.combining(c))
    cleaned = cleaned.lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return (cleaned[:max_len] or "ruta").strip("_")


def _add_academic_notice(map_obj: folium.Map) -> None:
    """Muestra un aviso plegable fuera del área de los controles del mapa."""
    root = map_obj.get_root()
    root.header.add_child(folium.Element("""
        <style>
            body {
                display: flex;
                flex-direction: column;
            }
            body > .folium-map {
                flex: 1 1 0;
                min-height: 0;
            }
            .rs-aviso-mapa {
                flex: 0 0 auto;
                margin: 8px 10px;
                padding: 6px 10px;
                background: #fef3c7;
                border: 1px solid #b45309;
                border-radius: 6px;
                color: #78350f;
                font: 12px/1.35 Arial, sans-serif;
            }
            .rs-aviso-mapa summary {
                cursor: pointer;
                font-weight: 600;
            }
            .rs-aviso-mapa summary::after {
                content: "Ver aviso";
                float: right;
                margin-left: 8px;
                font-weight: 400;
            }
            .rs-aviso-mapa[open] summary::after {
                content: "Minimizar";
            }
            .rs-aviso-mapa p {
                margin: 4px 0 0;
            }
        </style>
    """))
    # Leaflet debe actualizar el tamaño del visor al plegar el aviso.
    root.html.add_child(folium.Element(
        '<details class="rs-aviso-mapa" open '
        """ontoggle="window.dispatchEvent(new Event('resize'))">"""
        '<summary>⚠️ Aviso del simulacro</summary>'
        f"<p>{_html.escape(config.ACADEMIC_NOTICE)}</p>"
        "</details>"
    ))


def create_map(
    center: Optional[tuple[float, float]] = None, zoom_start: int = 14
) -> folium.Map:
    """Crea un mapa Folium centrado en el Valle de los Chillos con el aviso."""
    map_obj = folium.Map(
        location=list(center or (-0.295, -78.465)),
        zoom_start=zoom_start,
        tiles="OpenStreetMap",
        control_scale=True,
    )
    _add_academic_notice(map_obj)
    return map_obj


def add_threat_zones(map_obj: folium.Map) -> None:
    """Dibuja las zonas de amenaza volcánica destacando Cotopaxi."""
    if not config.THREAT_ZONES_PATH.exists():
        return

    def style_fn(feature: dict) -> dict:
        props = feature.get("properties", {}) or {}
        if props.get("nam") == "Cotopaxi":
            return {
                "color": "#991b1b",
                "weight": 2,
                "fillColor": "#dc2626",
                "fillOpacity": 0.30,
            }
        return {
            "color": "#9ca3af",
            "weight": 1,
            "fillColor": "#f97316",
            "fillOpacity": 0.08,
        }

    folium.GeoJson(
        str(config.THREAT_ZONES_PATH),
        name="Zonas de amenaza volcánica",
        style_function=style_fn,
        tooltip=folium.GeoJsonTooltip(
            fields=["nam", "taz", "nvl_az"],
            aliases=["Volcán", "Tipo de amenaza", "Nivel"],
            localize=True,
        ),
    ).add_to(map_obj)


def add_route_layer(
    map_obj: folium.Map,
    coords: Iterable[tuple[float, float]],
    *,
    name: str,
    color: str = "#2563eb",
    weight: int = 5,
    dash_array: Optional[str] = None,
    opacity: float = 0.9,
    group: Optional[FeatureGroup] = None,
) -> None:
    """Agrega una polilínea de ruta al mapa o a un grupo de capas."""
    coord_list = [tuple(c) for c in coords]
    if len(coord_list) < 2:
        return
    polyline = folium.PolyLine(
        locations=coord_list,
        color=color,
        weight=weight,
        opacity=opacity,
        dash_array=dash_array,
        tooltip=name,
    )
    polyline.add_to(group if group is not None else map_obj)


def add_marker(
    map_obj: folium.Map,
    lat: float,
    lon: float,
    label: str,
    *,
    color: str = "#1d4ed8",
    tooltip: str = "",
    popup: str = "",
    group: Optional[FeatureGroup] = None,
) -> None:
    """Agrega un marcador circular numerado o etiquetado al mapa."""
    safe_label = _html.escape(str(label), quote=True)
    safe_color = _html.escape(str(color), quote=True)
    html = (
        f"<div style='background:{safe_color};color:white;border:2px solid white;"
        "border-radius:50%;width:26px;height:26px;display:flex;align-items:center;"
        "justify-content:center;font-weight:700;font-size:12px;"
        "box-shadow:0 1px 4px rgba(0,0,0,.45)'>"
        f"{safe_label}</div>"
    )
    marker = folium.Marker(
        location=[lat, lon],
        tooltip=tooltip or label,
        popup=popup or None,
        icon=folium.DivIcon(html=html, icon_size=(26, 26), icon_anchor=(13, 13)),
    )
    marker.add_to(group if group is not None else map_obj)


def fit_map_bounds(
    map_obj: folium.Map, coords: Iterable[tuple[float, float]]
) -> None:
    """Ajusta los límites del mapa para encuadrar todas las coordenadas."""
    coord_list = [tuple(c) for c in coords]
    if not coord_list:
        return
    lats = [c[0] for c in coord_list]
    lons = [c[1] for c in coord_list]
    margin = 0.006
    map_obj.fit_bounds(
        [
            [min(lats) - margin, min(lons) - margin],
            [max(lats) + margin, max(lons) + margin],
        ]
    )


def save_map(map_obj: folium.Map, filename: str) -> Path:
    """Guarda el mapa HTML en la carpeta de salidas."""
    config.ensure_outputs_dir()
    if not filename.endswith(".html"):
        filename = f"{filename}.html"
    output_path = config.OUTPUTS_DIR / filename
    map_obj.save(str(output_path))
    return output_path


def build_map_filename(prefix: str, label: str) -> str:
    """Genera el nombre de archivo HTML para un mapa de ruta."""
    return f"{prefix}_{slugify(label)}.html"


def to_relative_path(path: Path | str) -> str:
    """Convierte una ruta de salida a relativa respecto a ``BASE_DIR``."""
    target = Path(path)
    try:
        return str(target.relative_to(config.BASE_DIR))
    except ValueError:
        return str(target)


# ---------------------------------------------------------------------------
# Mapas de las tools
# ---------------------------------------------------------------------------
def draw_evacuation_map(
    *,
    origin_name: str,
    lat: float,
    lon: float,
    source: str,
    within_threat: bool,
    destination: SafePoint,
    remaining_capacity: int,
    safe_coords: list[tuple[float, float]],
    complete_coords: list[tuple[float, float]],
    access: GraphAccess,
    exit_coords: list[tuple[float, float]],
) -> Path:
    """Genera y guarda el mapa HTML de una ruta de evacuación individual."""
    center = (
        ((lat + destination.lat) / 2.0, (lon + destination.lon) / 2.0)
        if safe_coords
        else (lat, lon)
    )
    map_obj = create_map(center=center)
    add_threat_zones(map_obj)
    add_route_layer(
        map_obj,
        complete_coords,
        name="Ruta sin filtro (G_completo)",
        color="#f97316",
        weight=4,
        dash_array="8 8",
        opacity=0.85,
    )
    add_route_layer(
        map_obj,
        safe_coords,
        name="Ruta segura (G_seguro, sin Cotopaxi)",
        color="#16a34a",
        weight=6,
        opacity=0.95,
    )

    if (
        not access.inside_threat
        and access.snapped_node is not None
        and access.snapped_node != access.node
    ):
        add_route_layer(
            map_obj,
            [(lat, lon), (access.lat, access.lon)],
            name="Enlace al nodo alcanzable más cercano",
            color="#64748b",
            weight=3,
            dash_array="3 6",
            opacity=0.8,
        )

    if access.inside_threat and exit_coords:
        add_route_layer(
            map_obj,
            exit_coords,
            name="Salida de la zona de amenaza (tramo inicial)",
            color="#dc2626",
            weight=6,
            opacity=0.95,
        )
        add_marker(
            map_obj,
            access.lat,
            access.lon,
            "S",
            color="#dc2626",
            tooltip="Salida de la zona Cotopaxi",
            popup=(
                "Nodo de salida de la zona de amenaza.<br>"
                f"Tramo inicial: {_format_km(access.pre_length)}"
            ),
        )

    add_marker(
        map_obj,
        lat,
        lon,
        "O",
        color="#1d4ed8",
        tooltip="Origen",
        popup=(
            f"<b>{_html.escape(str(origin_name), quote=True)}</b><br>"
            f"Origen: {lat:.6f}, {lon:.6f}<br>"
            f"Fuente: {_html.escape(str(source), quote=True)}<br>"
            f"Dentro de Cotopaxi: {'sí' if within_threat else 'no'}"
        ),
    )
    add_marker(
        map_obj,
        destination.lat,
        destination.lon,
        "PS",
        color="#15803d",
        tooltip=destination.name,
        popup=(
            f"<b>{_html.escape(str(destination.id), quote=True)} — "
            f"{_html.escape(str(destination.name), quote=True)}</b><br>"
            f"Cupo restante: {remaining_capacity}<br>"
            f"{_html.escape(str(destination.address), quote=True)}"
        ),
    )
    fit_map_bounds(map_obj, safe_coords + complete_coords)
    # LayerControl debe agregarse al final para que Folium defina primero todas las capas JS.
    LayerControl(collapsed=False).add_to(map_obj)
    return save_map(map_obj, build_map_filename("evacuacion", str(origin_name)))


def draw_brigade_map(
    *,
    vehicle: str,
    base: SafePoint,
    plans: list[TripPlan],
    safe_graph,
    complete_graph,
    map_coords: list[tuple[float, float]],
) -> Path:
    """Genera y guarda el mapa HTML con todos los viajes de una brigada."""
    map_obj = create_map(center=(base.lat, base.lon))
    add_threat_zones(map_obj)
    add_marker(
        map_obj,
        base.lat,
        base.lon,
        "B",
        color="#111827",
        tooltip=f"Base {base.id} — {base.name}",
        popup=f"<b>Base de brigadas</b><br>{base.name}<br>{base.address}",
    )

    for plan in plans:
        color = TRIP_PALETTE[(plan.number - 1) % len(TRIP_PALETTE)]
        group = FeatureGroup(name=f"Viaje {plan.number}", show=True)
        group.add_to(map_obj)

        for segment in plan.segment_routes:
            add_route_layer(
                map_obj,
                path_coords(safe_graph, segment),
                name=f"Viaje {plan.number} — ruta segura",
                color=color,
                weight=5,
                group=group,
            )

        for stop in plan.stops:
            person = stop.person
            popup = (
                f"<b>{plan.number}.{stop.order} "
                f"{_html.escape(str(person.name), quote=True)}</b><br>"
                f"Condición: {_html.escape(str(person.condition), quote=True)}<br>"
                f"Dirección/referencia: "
                f"{_html.escape(str(person.address or '—'), quote=True)}"
            )
            if stop.access.inside_threat:
                popup += (
                    "<br><b>Dentro de la zona Cotopaxi:</b> sale por el tramo inicial."
                )
            add_marker(
                map_obj,
                person.lat,
                person.lon,
                f"{plan.number}.{stop.order}",
                color=color,
                tooltip=person.name,
                popup=popup,
                group=group,
            )
            if stop.access.pre_path:
                add_route_layer(
                    map_obj,
                    path_coords(complete_graph, stop.access.pre_path),
                    name=f"Salida de zona de {person.name}",
                    color="#dc2626",
                    weight=5,
                    dash_array="4 6",
                    group=group,
                )

        add_marker(
            map_obj,
            plan.destination.lat,
            plan.destination.lon,
            f"P{plan.number}",
            color="#15803d",
            tooltip=plan.destination.name,
            popup=(
                f"<b>Cierre viaje {plan.number}: {plan.destination.id} — "
                f"{plan.destination.name}</b><br>"
                f"Cupo planificado restante: {plan.remaining_destination_capacity}"
            ),
            group=group,
        )

    fit_map_bounds(map_obj, map_coords)
    # LayerControl debe agregarse al final para que Folium defina primero todas las capas JS.
    LayerControl(collapsed=False).add_to(map_obj)
    return save_map(map_obj, build_map_filename("brigada", vehicle))
