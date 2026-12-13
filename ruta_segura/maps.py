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

PALETA_VIAJES = [
    "#1d4ed8",
    "#0891b2",
    "#7c3aed",
    "#db2777",
    "#ea580c",
    "#16a34a",
    "#ca8a04",
    "#475569",
]


def _fmt_km(metros: float) -> str:
    return f"{metros / 1000.0:.2f} km"


def slug(texto: str, max_len: int = 48) -> str:
    texto = unicodedata.normalize("NFKD", str(texto))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.lower()
    texto = re.sub(r"[^a-z0-9]+", "_", texto).strip("_")
    return (texto[:max_len] or "ruta").strip("_")


def _agregar_aviso(mapa: folium.Map) -> None:
    """Muestra un aviso plegable fuera del área de los controles del mapa."""
    raiz = mapa.get_root()
    raiz.header.add_child(folium.Element("""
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
    raiz.html.add_child(folium.Element(
        '<details class="rs-aviso-mapa" open '
        """ontoggle="window.dispatchEvent(new Event('resize'))">"""
        '<summary>⚠️ Aviso del simulacro</summary>'
        f"<p>{_html.escape(config.AVISO_ACADEMICO)}</p>"
        "</details>"
    ))


def crear_mapa(
    centro: Optional[tuple[float, float]] = None, zoom_start: int = 14
) -> folium.Map:
    mapa = folium.Map(
        location=list(centro or (-0.295, -78.465)),
        zoom_start=zoom_start,
        tiles="OpenStreetMap",
        control_scale=True,
    )
    _agregar_aviso(mapa)
    return mapa


def agregar_zonas(mapa: folium.Map) -> None:
    if not config.ZONAS_AMENAZA.exists():
        return

    def estilo(feature: dict) -> dict:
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
        str(config.ZONAS_AMENAZA),
        name="Zonas de amenaza volcánica",
        style_function=estilo,
        tooltip=folium.GeoJsonTooltip(
            fields=["nam", "taz", "nvl_az"],
            aliases=["Volcán", "Tipo de amenaza", "Nivel"],
            localize=True,
        ),
    ).add_to(mapa)


def agregar_ruta(
    mapa: folium.Map,
    coords: Iterable[tuple[float, float]],
    *,
    nombre: str,
    color: str = "#2563eb",
    weight: int = 5,
    dash_array: Optional[str] = None,
    opacity: float = 0.9,
    grupo: Optional[FeatureGroup] = None,
) -> None:
    coords = [tuple(c) for c in coords]
    if len(coords) < 2:
        return
    capa = folium.PolyLine(
        locations=coords,
        color=color,
        weight=weight,
        opacity=opacity,
        dash_array=dash_array,
        tooltip=nombre,
    )
    capa.add_to(grupo if grupo is not None else mapa)


def agregar_marcador(
    mapa: folium.Map,
    lat: float,
    lon: float,
    etiqueta: str,
    *,
    color: str = "#1d4ed8",
    tooltip: str = "",
    popup: str = "",
    grupo: Optional[FeatureGroup] = None,
) -> None:
    etiqueta_segura = _html.escape(str(etiqueta), quote=True)
    color_seguro = _html.escape(str(color), quote=True)
    html = (
        f"<div style='background:{color_seguro};color:white;border:2px solid white;"
        "border-radius:50%;width:26px;height:26px;display:flex;align-items:center;"
        "justify-content:center;font-weight:700;font-size:12px;"
        "box-shadow:0 1px 4px rgba(0,0,0,.45)'>"
        f"{etiqueta_segura}</div>"
    )
    marcador = folium.Marker(
        location=[lat, lon],
        tooltip=tooltip or etiqueta,
        popup=popup or None,
        icon=folium.DivIcon(html=html, icon_size=(26, 26), icon_anchor=(13, 13)),
    )
    marcador.add_to(grupo if grupo is not None else mapa)


def ajustar_limites(
    mapa: folium.Map, coords: Iterable[tuple[float, float]]
) -> None:
    coords = [tuple(c) for c in coords]
    if not coords:
        return
    lats = [c[0] for c in coords]
    lons = [c[1] for c in coords]
    margen = 0.006
    mapa.fit_bounds(
        [
            [min(lats) - margen, min(lons) - margen],
            [max(lats) + margen, max(lons) + margen],
        ]
    )


def guardar_mapa(mapa: folium.Map, nombre: str) -> Path:
    config.asegurar_salidas()
    if not nombre.endswith(".html"):
        nombre = f"{nombre}.html"
    ruta = config.SALIDAS / nombre
    mapa.save(str(ruta))
    return ruta


def nombre_archivo(prefijo: str, etiqueta: str) -> str:
    return f"{prefijo}_{slug(etiqueta)}.html"


def ruta_relativa(ruta: Path | str) -> str:
    ruta = Path(ruta)
    try:
        return str(ruta.relative_to(config.BASE_DIR))
    except ValueError:
        return str(ruta)


# ---------------------------------------------------------------------------
# Mapas de las tools
# ---------------------------------------------------------------------------
def dibujar_evacuacion(
    *,
    nombre_origen: str,
    lat: float,
    lon: float,
    fuente: str,
    dentro_amenaza: bool,
    destino: SafePoint,
    cupo_restante: int,
    coords_segura: list[tuple[float, float]],
    coords_completo: list[tuple[float, float]],
    acceso: GraphAccess,
    coords_salida: list[tuple[float, float]],
) -> Path:
    centro = (
        ((lat + destino.lat) / 2.0, (lon + destino.lon) / 2.0)
        if coords_segura
        else (lat, lon)
    )
    mapa = crear_mapa(centro=centro)
    agregar_zonas(mapa)
    agregar_ruta(
        mapa,
        coords_completo,
        nombre="Ruta sin filtro (G_completo)",
        color="#f97316",
        weight=4,
        dash_array="8 8",
        opacity=0.85,
    )
    agregar_ruta(
        mapa,
        coords_segura,
        nombre="Ruta segura (G_seguro, sin Cotopaxi)",
        color="#16a34a",
        weight=6,
        opacity=0.95,
    )

    if (
        not acceso.inside_threat
        and acceso.snapped_node is not None
        and acceso.snapped_node != acceso.node
    ):
        agregar_ruta(
            mapa,
            [(lat, lon), (acceso.lat, acceso.lon)],
            nombre="Enlace al nodo alcanzable más cercano",
            color="#64748b",
            weight=3,
            dash_array="3 6",
            opacity=0.8,
        )

    if acceso.inside_threat and coords_salida:
        agregar_ruta(
            mapa,
            coords_salida,
            nombre="Salida de la zona de amenaza (tramo inicial)",
            color="#dc2626",
            weight=6,
            opacity=0.95,
        )
        agregar_marcador(
            mapa,
            acceso.lat,
            acceso.lon,
            "S",
            color="#dc2626",
            tooltip="Salida de la zona Cotopaxi",
            popup=(
                "Nodo de salida de la zona de amenaza.<br>"
                f"Tramo inicial: {_fmt_km(acceso.pre_length)}"
            ),
        )

    agregar_marcador(
        mapa,
        lat,
        lon,
        "O",
        color="#1d4ed8",
        tooltip="Origen",
        popup=(
            f"<b>{_html.escape(str(nombre_origen), quote=True)}</b><br>"
            f"Origen: {lat:.6f}, {lon:.6f}<br>"
            f"Fuente: {_html.escape(str(fuente), quote=True)}<br>"
            f"Dentro de Cotopaxi: {'sí' if dentro_amenaza else 'no'}"
        ),
    )
    agregar_marcador(
        mapa,
        destino.lat,
        destino.lon,
        "PS",
        color="#15803d",
        tooltip=destino.nombre,
        popup=(
            f"<b>{_html.escape(str(destino.id), quote=True)} — "
            f"{_html.escape(str(destino.nombre), quote=True)}</b><br>"
            f"Cupo restante: {cupo_restante}<br>"
            f"{_html.escape(str(destino.direccion), quote=True)}"
        ),
    )
    ajustar_limites(mapa, coords_segura + coords_completo)
    # LayerControl debe agregarse al final para que Folium defina primero todas las capas JS.
    LayerControl(collapsed=False).add_to(mapa)
    return guardar_mapa(mapa, nombre_archivo("evacuacion", str(nombre_origen)))


def dibujar_brigada(
    *,
    vehiculo: str,
    base: SafePoint,
    planes: list[TripPlan],
    seguro,
    completo,
    coords_mapa: list[tuple[float, float]],
) -> Path:
    mapa = crear_mapa(centro=(base.lat, base.lon))
    agregar_zonas(mapa)
    agregar_marcador(
        mapa,
        base.lat,
        base.lon,
        "B",
        color="#111827",
        tooltip=f"Base {base.id} — {base.nombre}",
        popup=f"<b>Base de brigadas</b><br>{base.nombre}<br>{base.direccion}",
    )

    for plan in planes:
        color = PALETA_VIAJES[(plan.numero - 1) % len(PALETA_VIAJES)]
        grupo = FeatureGroup(name=f"Viaje {plan.numero}", show=True)
        grupo.add_to(mapa)

        for tramo in plan.rutas_por_tramo:
            agregar_ruta(
                mapa,
                path_coords(seguro, tramo),
                nombre=f"Viaje {plan.numero} — ruta segura",
                color=color,
                weight=5,
                grupo=grupo,
            )

        for parada in plan.paradas:
            persona = parada.persona
            popup = (
                f"<b>{plan.numero}.{parada.orden} "
                f"{_html.escape(str(persona.nombre), quote=True)}</b><br>"
                f"Condición: {_html.escape(str(persona.condicion), quote=True)}<br>"
                f"Dirección/referencia: "
                f"{_html.escape(str(persona.direccion or '—'), quote=True)}"
            )
            if parada.access.inside_threat:
                popup += (
                    "<br><b>Dentro de la zona Cotopaxi:</b> sale por el tramo inicial."
                )
            agregar_marcador(
                mapa,
                persona.lat,
                persona.lon,
                f"{plan.numero}.{parada.orden}",
                color=color,
                tooltip=persona.nombre,
                popup=popup,
                grupo=grupo,
            )
            if parada.access.pre_path:
                agregar_ruta(
                    mapa,
                    path_coords(completo, parada.access.pre_path),
                    nombre=f"Salida de zona de {persona.nombre}",
                    color="#dc2626",
                    weight=5,
                    dash_array="4 6",
                    grupo=grupo,
                )

        agregar_marcador(
            mapa,
            plan.destino.lat,
            plan.destino.lon,
            f"P{plan.numero}",
            color="#15803d",
            tooltip=plan.destino.nombre,
            popup=(
                f"<b>Cierre viaje {plan.numero}: {plan.destino.id} — "
                f"{plan.destino.nombre}</b><br>"
                f"Cupo planificado restante: {plan.cupo_restante_destino}"
            ),
            grupo=grupo,
        )

    ajustar_limites(mapa, coords_mapa)
    # LayerControl debe agregarse al final para que Folium defina primero todas las capas JS.
    LayerControl(collapsed=False).add_to(mapa)
    return guardar_mapa(mapa, nombre_archivo("brigada", vehiculo))
