"""Componentes visuales y sistema de diseño SaaS para Ruta Segura.

Encapsula el CSS, la identidad gráfica, las tarjetas conversacionales
estructuradas, los controles de desambiguación seleccionables y el panel del
mapa. Todos los textos dinámicos se escapan con ``html.escape`` antes de
renderizarse en HTML.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from .ui import leer_mapa_html

# ---------------------------------------------------------------------------
# Identidad visual y tokens CSS
# ---------------------------------------------------------------------------
BRAND_SVG = """
<svg width="30" height="30" viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
  <rect width="32" height="32" rx="9" fill="#0F172A"/>
  <path d="M16 5.5L24.5 9.1V15.4C24.5 20.6 20.9 25.1 16 26.5C11.1 25.1 7.5 20.6 7.5 15.4V9.1L16 5.5Z" stroke="#3B82F6" stroke-width="1.75" fill="#1E293B"/>
  <path d="M11.5 19.5L15.2 14.2L17.8 16.8L20.8 12.2" stroke="#FFFFFF" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="20.8" cy="12.2" r="2" fill="#10B981"/>
</svg>
""".strip()

ESTILOS_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');

:root {
    --rs-navy: #0F172A;
    --rs-navy-mid: #1E293B;
    --rs-blue: #2563EB;
    --rs-blue-hover: #1D4ED8;
    --rs-blue-soft: #EFF6FF;
    --rs-blue-border: #BFDBFE;
    --rs-bg: #F8FAFC;
    --rs-surface: #FFFFFF;
    --rs-surface-muted: #F1F5F9;
    --rs-border: #E2E8F0;
    --rs-border-strong: #CBD5E1;
    --rs-text: #0F172A;
    --rs-text-muted: #475569;
    --rs-text-subtle: #64748B;
    --rs-green: #059669;
    --rs-green-soft: #ECFDF5;
    --rs-green-border: #A7F3D0;
    --rs-amber: #D97706;
    --rs-amber-soft: #FFFBEB;
    --rs-amber-border: #FDE68A;
    --rs-red: #DC2626;
    --rs-red-soft: #FEF2F2;
    --rs-red-border: #FECACA;
    --rs-shadow-xs: 0 1px 2px rgba(15, 23, 42, 0.04);
    --rs-shadow-sm: 0 2px 6px rgba(15, 23, 42, 0.05);
    --rs-radius: 12px;
    --rs-radius-sm: 8px;
}

html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    color: var(--rs-text);
    -webkit-font-smoothing: antialiased;
}

code, pre, .rs-mono {
    font-family: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
}

/* Chrome limpio tipo Linear / Vercel */
[data-testid="stDecoration"] {
    display: none;
}

[data-testid="stHeader"] {
    background: rgba(248, 250, 252, 0.86);
    backdrop-filter: blur(8px);
    border-bottom: 1px solid rgba(226, 232, 240, 0.6);
}

.main .block-container {
    padding-top: 1.5rem;
    padding-bottom: 2.5rem;
    max-width: 1320px;
}

/* Título principal */
.main h1 {
    font-size: 1.65rem !important;
    font-weight: 700 !important;
    letter-spacing: -0.028em !important;
    color: var(--rs-navy) !important;
    margin: 0 !important;
    padding: 0 !important;
    line-height: 1.2 !important;
}

.main h2, .main h3 {
    font-weight: 600 !important;
    letter-spacing: -0.02em !important;
    color: var(--rs-navy) !important;
}

.rs-subtitle {
    margin: 0.25rem 0 0 0;
    font-size: 0.9rem;
    color: var(--rs-text-muted);
    line-height: 1.45;
}

/* Indicador de estado */
.rs-status-wrap {
    display: flex;
    justify-content: flex-end;
    align-items: center;
}

.rs-status-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.45rem;
    padding: 0.34rem 0.72rem;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 500;
    border: 1px solid var(--rs-border);
    background: var(--rs-surface);
    color: var(--rs-text-muted);
    box-shadow: var(--rs-shadow-xs);
    white-space: nowrap;
}

.rs-status-pill--ok {
    border-color: var(--rs-green-border);
    background: var(--rs-green-soft);
    color: #065F46;
}

.rs-status-pill--warn {
    border-color: var(--rs-amber-border);
    background: var(--rs-amber-soft);
    color: #92400E;
}

.rs-status-pill--err {
    border-color: var(--rs-red-border);
    background: var(--rs-red-soft);
    color: #991B1B;
}

.rs-dot {
    width: 7px;
    height: 7px;
    border-radius: 999px;
    display: inline-block;
    flex-shrink: 0;
}

.rs-dot--ok {
    background: var(--rs-green);
    box-shadow: 0 0 0 3px rgba(5, 150, 105, 0.16);
}

.rs-dot--warn {
    background: var(--rs-amber);
}

.rs-dot--err {
    background: var(--rs-red);
}

/* Aviso académico discreto pero siempre visible (solo alertas de advertencia) */
[data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) {
    border-radius: var(--rs-radius-sm) !important;
    border: 1px solid var(--rs-amber-border) !important;
    border-left: 3px solid var(--rs-amber) !important;
    background-color: var(--rs-amber-soft) !important;
    padding: 0.6rem 0.9rem !important;
    margin-top: 0.4rem !important;
    margin-bottom: 0.9rem !important;
}

[data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) p {
    font-size: 0.83rem !important;
    line-height: 1.45 !important;
    color: #78350F !important;
}

/* Sidebar profesional */
[data-testid="stSidebar"] {
    background-color: var(--rs-surface-muted) !important;
    border-right: 1px solid var(--rs-border) !important;
}

[data-testid="stSidebar"] > div:first-child {
    padding-top: 1.15rem;
}

.rs-brand {
    display: flex;
    align-items: center;
    gap: 0.72rem;
    padding: 0.2rem 0 0.65rem 0;
    border-bottom: 1px solid var(--rs-border);
    margin-bottom: 0.35rem;
}

.rs-brand-name {
    font-size: 1rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--rs-navy);
    line-height: 1.15;
}

.rs-brand-tag {
    font-size: 0.74rem;
    color: var(--rs-text-subtle);
    margin-top: 0.12rem;
}

.rs-session-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    padding: 0.42rem 0.65rem;
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    font-size: 0.74rem;
    color: var(--rs-text-subtle);
}

.rs-session-id {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.71rem;
    color: var(--rs-text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.rs-side-section {
    margin-top: 0.4rem;
    padding-top: 0.65rem;
    border-top: 1px solid var(--rs-border);
}

.rs-side-label {
    font-size: 0.72rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--rs-text-subtle);
    margin-bottom: 0.35rem;
    display: flex;
    align-items: center;
    justify-content: space-between;
}

.rs-format-tag {
    font-size: 0.68rem;
    font-weight: 500;
    text-transform: none;
    letter-spacing: 0;
    padding: 0.1rem 0.42rem;
    border-radius: 999px;
    background: var(--rs-surface);
    border: 1px solid var(--rs-border);
    color: var(--rs-text-muted);
}

.rs-upload-status {
    padding: 0.55rem 0.72rem;
    border-radius: var(--rs-radius-sm);
    font-size: 0.79rem;
    line-height: 1.4;
    border: 1px solid var(--rs-border);
    background: var(--rs-surface);
    color: var(--rs-text-muted);
}

.rs-upload-status--ready {
    border-color: var(--rs-green-border);
    background: var(--rs-green-soft);
    color: #065F46;
}

.rs-upload-filename {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.73rem;
    display: block;
    margin-top: 0.2rem;
    word-break: break-all;
    color: inherit;
}

[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {
    background: var(--rs-surface);
    border: 1.5px dashed var(--rs-border-strong);
    border-radius: var(--rs-radius-sm);
    padding: 0.75rem 0.65rem;
    transition: border-color 150ms ease, background-color 150ms ease;
}

[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"]:hover {
    border-color: var(--rs-blue);
    background: var(--rs-blue-soft);
}

.rs-capacity-box {
    background: var(--rs-surface);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    padding: 0.6rem 0.72rem;
    font-size: 0.78rem;
    color: var(--rs-text-muted);
}

.rs-capacity-row {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    margin-bottom: 0.22rem;
}

.rs-capacity-num {
    font-weight: 600;
    color: var(--rs-navy);
    font-variant-numeric: tabular-nums;
}

/* Botones refinados */
.stButton > button {
    border-radius: var(--rs-radius-sm) !important;
    font-weight: 500 !important;
    font-size: 0.86rem !important;
    transition: all 150ms ease !important;
    box-shadow: var(--rs-shadow-xs) !important;
}

.stButton > button[kind="primary"] {
    background-color: var(--rs-navy) !important;
    border-color: var(--rs-navy) !important;
    color: #FFFFFF !important;
}

.stButton > button[kind="primary"]:hover {
    background-color: var(--rs-blue) !important;
    border-color: var(--rs-blue) !important;
}

.stButton > button[kind="secondary"]:hover {
    border-color: var(--rs-blue) !important;
    color: var(--rs-blue) !important;
    background-color: var(--rs-blue-soft) !important;
}

/* Mensajes de chat diferenciados */
[data-testid="stChatMessage"] {
    border-radius: var(--rs-radius) !important;
    padding: 0.9rem 1.05rem !important;
    margin-bottom: 0.65rem !important;
    transition: border-color 150ms ease;
}

[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
    background: var(--rs-blue-soft) !important;
    border: 1px solid var(--rs-blue-border) !important;
}

[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarAssistant"]) {
    background: var(--rs-surface) !important;
    border: 1px solid var(--rs-border) !important;
    box-shadow: var(--rs-shadow-xs);
}

[data-testid="stChatMessage"] p {
    font-size: 0.93rem;
    line-height: 1.58;
}

/* Chat input */
[data-testid="stChatInput"] > div {
    border-radius: var(--rs-radius) !important;
    border: 1px solid var(--rs-border-strong) !important;
    background: var(--rs-surface) !important;
    box-shadow: var(--rs-shadow-sm) !important;
}

[data-testid="stChatInput"] > div:focus-within {
    border-color: var(--rs-blue) !important;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.14) !important;
}

/* Estado vacío / bienvenida */
.rs-empty-hero {
    background: var(--rs-surface);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius);
    padding: 1.35rem 1.4rem;
    box-shadow: var(--rs-shadow-xs);
    margin-bottom: 0.9rem;
}

.rs-empty-kicker {
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
    font-size: 0.72rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--rs-blue);
    margin-bottom: 0.45rem;
}

.rs-empty-title {
    font-size: 1.15rem;
    font-weight: 600;
    letter-spacing: -0.015em;
    color: var(--rs-navy);
    margin: 0 0 0.35rem 0;
}

.rs-empty-desc {
    font-size: 0.89rem;
    color: var(--rs-text-muted);
    line-height: 1.52;
    margin: 0;
}

/* Tarjetas estructuradas dentro del chat */
.rs-card {
    background: var(--rs-bg);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    padding: 0.85rem 0.95rem;
    margin-top: 0.65rem;
}

.rs-card--highlight {
    background: #FFFFFF;
    border-color: var(--rs-blue-border);
}

.rs-card-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    margin-bottom: 0.65rem;
}

.rs-card-title {
    font-size: 0.87rem;
    font-weight: 600;
    color: var(--rs-navy);
    line-height: 1.3;
}

.rs-card-sub {
    font-size: 0.77rem;
    color: var(--rs-text-subtle);
    margin-top: 0.12rem;
}

.rs-badge {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    padding: 0.18rem 0.55rem;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 600;
    line-height: 1.3;
    white-space: nowrap;
}

.rs-badge--green {
    background: var(--rs-green-soft);
    color: #065F46;
    border: 1px solid var(--rs-green-border);
}

.rs-badge--blue {
    background: var(--rs-blue-soft);
    color: #1E40AF;
    border: 1px solid var(--rs-blue-border);
}

.rs-badge--amber {
    background: var(--rs-amber-soft);
    color: #92400E;
    border: 1px solid var(--rs-amber-border);
}

.rs-badge--red {
    background: var(--rs-red-soft);
    color: #991B1B;
    border: 1px solid var(--rs-red-border);
}

.rs-badge--neutral {
    background: var(--rs-surface);
    color: var(--rs-text-muted);
    border: 1px solid var(--rs-border);
}

.rs-kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 0.5rem;
    margin-bottom: 0.55rem;
}

.rs-kpi {
    background: var(--rs-surface);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    padding: 0.5rem 0.6rem;
}

.rs-kpi-label {
    font-size: 0.69rem;
    font-weight: 500;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--rs-text-subtle);
    margin-bottom: 0.18rem;
}

.rs-kpi-value {
    font-size: 0.94rem;
    font-weight: 700;
    color: var(--rs-navy);
    font-variant-numeric: tabular-nums;
}

.rs-kpi-note {
    font-size: 0.71rem;
    color: var(--rs-text-subtle);
    margin-top: 0.08rem;
}

.rs-callout {
    border-radius: var(--rs-radius-sm);
    padding: 0.55rem 0.72rem;
    font-size: 0.8rem;
    line-height: 1.45;
    margin-top: 0.45rem;
}

.rs-callout--red {
    background: var(--rs-red-soft);
    border: 1px solid var(--rs-red-border);
    color: #7F1D1D;
}

.rs-callout--amber {
    background: var(--rs-amber-soft);
    border: 1px solid var(--rs-amber-border);
    color: #78350F;
}

.rs-callout--blue {
    background: var(--rs-blue-soft);
    border: 1px solid var(--rs-blue-border);
    color: #1E3A8A;
}

.rs-callout--green {
    background: var(--rs-green-soft);
    border: 1px solid var(--rs-green-border);
    color: #064E3B;
}

.rs-card-foot {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 0.4rem;
    margin-top: 0.5rem;
    padding-top: 0.45rem;
    border-top: 1px solid var(--rs-border);
    font-size: 0.76rem;
    color: var(--rs-text-subtle);
}

/* Viajes de brigada */
.rs-trip {
    background: var(--rs-surface);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    padding: 0.65rem 0.75rem;
    margin-top: 0.45rem;
}

.rs-trip-head {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 0.4rem;
    margin-bottom: 0.42rem;
}

.rs-trip-stops {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    margin: 0.35rem 0;
}

.rs-stop {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    font-size: 0.81rem;
    color: var(--rs-text);
}

.rs-stop-num {
    width: 19px;
    height: 19px;
    border-radius: 999px;
    background: var(--rs-navy);
    color: #FFFFFF;
    font-size: 0.7rem;
    font-weight: 600;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}

/* Tabla limpia para lista de brigada */
.rs-table-wrap {
    overflow-x: auto;
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    background: var(--rs-surface);
}

.rs-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.79rem;
}

.rs-table th {
    text-align: left;
    padding: 0.46rem 0.6rem;
    background: var(--rs-surface-muted);
    color: var(--rs-text-subtle);
    font-weight: 600;
    font-size: 0.71rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    border-bottom: 1px solid var(--rs-border);
}

.rs-table td {
    padding: 0.46rem 0.6rem;
    border-bottom: 1px solid var(--rs-border);
    color: var(--rs-text);
    vertical-align: top;
}

.rs-table tr:last-child td {
    border-bottom: none;
}

/* Checklist de 6 campos obligatorios */
.rs-checklist {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.38rem;
    margin-top: 0.5rem;
}

.rs-check-item {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    padding: 0.38rem 0.55rem;
    border-radius: 6px;
    font-size: 0.78rem;
    border: 1px solid var(--rs-border);
    background: var(--rs-surface);
}

.rs-check-item--missing {
    border-color: var(--rs-amber-border);
    background: var(--rs-amber-soft);
    color: #92400E;
    font-weight: 600;
}

.rs-check-item--ok {
    border-color: var(--rs-green-border);
    background: var(--rs-green-soft);
    color: #065F46;
}

/* Chips de citas normativas */
.rs-citations {
    display: flex;
    flex-wrap: wrap;
    gap: 0.38rem;
    margin-top: 0.55rem;
}

.rs-cite-chip {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    padding: 0.22rem 0.55rem;
    border-radius: 999px;
    background: var(--rs-surface-muted);
    border: 1px solid var(--rs-border);
    font-size: 0.73rem;
    color: var(--rs-text-muted);
}

/* Tarjeta candidata para desambiguación */
.rs-choice-card {
    background: var(--rs-surface);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    padding: 0.65rem 0.75rem;
    margin-bottom: 0.35rem;
}

.rs-choice-title {
    font-size: 0.85rem;
    font-weight: 600;
    color: var(--rs-navy);
}

.rs-choice-meta {
    font-size: 0.76rem;
    color: var(--rs-text-muted);
    margin-top: 0.16rem;
    line-height: 1.38;
}

/* Panel de mapa */
.rs-map-legend {
    display: flex;
    flex-wrap: wrap;
    gap: 0.65rem;
    padding: 0.48rem 0.72rem;
    background: var(--rs-surface);
    border: 1px solid var(--rs-border);
    border-radius: var(--rs-radius-sm);
    font-size: 0.74rem;
    color: var(--rs-text-muted);
    margin-bottom: 0.5rem;
}

.rs-legend-item {
    display: inline-flex;
    align-items: center;
    gap: 0.32rem;
}

.rs-swatch {
    width: 10px;
    height: 10px;
    border-radius: 3px;
    display: inline-block;
}

@media (max-width: 768px) {
    .main .block-container {
        padding-top: 1rem;
        padding-left: 0.85rem;
        padding-right: 0.85rem;
    }
    .rs-status-wrap {
        justify-content: flex-start;
        margin-top: 0.35rem;
    }
    .rs-kpi-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .rs-checklist {
        grid-template-columns: 1fr;
    }
}
</style>
""".strip()


def _e(valor: Any) -> str:
    """Escapa texto dinámico para incrustar de forma segura en HTML."""
    return html.escape("" if valor is None else str(valor), quote=True)


def inyectar_estilos() -> None:
    """Inyecta el sistema de diseño CSS en la página Streamlit."""
    st.markdown(ESTILOS_CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Cabecera y estado vacío
# ---------------------------------------------------------------------------
def renderizar_cabecera(*, estado: str = "ok", etiqueta_estado: str = "Asistente operativo") -> None:
    """Renderiza el encabezado principal con título nativo y estado discreto."""
    col_titulo, col_estado = st.columns([3.2, 1.3], vertical_alignment="center")
    with col_titulo:
        st.title("Ruta Segura")
        st.markdown(
            '<p class="rs-subtitle">'
            "Asistente de evacuación, puntos seguros y coordinación comunitaria · "
            "Valle de los Chillos"
            "</p>",
            unsafe_allow_html=True,
        )
    with col_estado:
        clase = {
            "ok": "rs-status-pill--ok",
            "warn": "rs-status-pill--warn",
            "err": "rs-status-pill--err",
        }.get(estado, "")
        punto = {
            "ok": "rs-dot--ok",
            "warn": "rs-dot--warn",
            "err": "rs-dot--err",
        }.get(estado, "rs-dot--ok")
        st.markdown(
            f'<div class="rs-status-wrap">'
            f'<span class="rs-status-pill {clase}">'
            f'<span class="rs-dot {punto}"></span>'
            f"{_e(etiqueta_estado)}"
            f"</span></div>",
            unsafe_allow_html=True,
        )


def renderizar_estado_vacio() -> str | None:
    """Muestra orientación inicial y escenarios rápidos cuando no hay mensajes."""
    st.markdown(
        """
        <div class="rs-empty-hero">
          <div class="rs-empty-kicker">Simulacro Cotopaxi · Centro de Coordinación</div>
          <div class="rs-empty-title">¿En qué te puedo ayudar durante este simulacro?</div>
          <p class="rs-empty-desc">
            Indica tu ubicación para calcular una ruta segura fuera de la zona de amenaza,
            consulta puntos de encuentro con cupo disponible, revisa el protocolo oficial o
            analiza una lista manuscrita de brigada desde la barra lateral.
          </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    sugerencias = [
        (
            "Calcular ruta de evacuación",
            "Estoy en el Mercado de Conocoto con mi abuela en silla de ruedas, ¿a dónde vamos?",
        ),
        (
            "Buscar puntos seguros",
            "¿Cuáles son los puntos seguros cercanos a Conocoto?",
        ),
        (
            "Revisar mochila de emergencia",
            "¿Qué tengo que llevar en la mochila de emergencia?",
        ),
        (
            "Registrar persona evacuada",
            "Quiero registrar a una persona evacuada en un punto seguro",
        ),
    ]

    seleccion: str | None = None
    col_izq, col_der = st.columns(2, gap="small")
    for idx, (titulo, prompt) in enumerate(sugerencias):
        columna = col_izq if idx % 2 == 0 else col_der
        with columna:
            if st.button(
                f"{titulo}",
                key=f"quick_prompt_{idx}",
                help=prompt,
                use_container_width=True,
            ):
                seleccion = prompt
    return seleccion


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
def renderizar_identidad_sidebar(thread_id: str) -> None:
    """Renderiza la marca Ruta Segura y el identificador discreto de sesión."""
    st.markdown(
        f"""
        <div class="rs-brand">
          {BRAND_SVG}
          <div>
            <div class="rs-brand-name">Ruta Segura</div>
            <div class="rs-brand-tag">Valle de los Chillos</div>
          </div>
        </div>
        <div class="rs-session-meta" title="Identificador de memoria de esta conversación">
          <span>Sesión activa</span>
          <span class="rs-session-id">{_e(thread_id)}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def renderizar_estado_carga(
    imagen_adjunta: str | None,
    imagen_bytes: bytes | None = None,
) -> None:
    """Muestra el estado actual de la lista manuscrita y su previsualización."""
    if imagen_adjunta:
        st.markdown(
            f"""
            <div class="rs-upload-status rs-upload-status--ready">
              <strong>Lista lista para analizar</strong>
              <span class="rs-upload-filename">{_e(imagen_adjunta)}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if imagen_bytes:
            st.image(
                imagen_bytes,
                caption="Vista previa cargada",
                use_container_width=True,
            )
    else:
        st.markdown(
            """
            <div class="rs-upload-status">
              Sin archivo adjunto. Sube una fotografía nítida y bien iluminada de la hoja manuscrita.
            </div>
            """,
            unsafe_allow_html=True,
        )


def renderizar_resumen_cupos(resumen: dict[str, Any] | None) -> None:
    """Renderiza un resumen compacto de cupos si el registro está disponible."""
    if not resumen:
        return
    cupo_total = int(resumen.get("cupo_total", 0))
    capacidad_total = int(resumen.get("capacidad_total", 0))
    puntos_activos = int(resumen.get("puntos_activos", 0))
    st.markdown(
        f"""
        <div class="rs-capacity-box">
          <div class="rs-capacity-row">
            <span>Puntos seguros activos</span>
            <span class="rs-capacity-num">{puntos_activos}</span>
          </div>
          <div class="rs-capacity-row" style="margin-bottom:0;">
            <span>Cupo total disponible</span>
            <span class="rs-capacity-num">{cupo_total:,} / {capacidad_total:,}</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Tarjetas conversacionales (renderizado desde salidas reales de tools)
# ---------------------------------------------------------------------------
def _html_ruta_evacuacion(ev: dict[str, Any]) -> str:
    origen = ev.get("origen") or {}
    destino = ev.get("destino") or {}
    comp = ev.get("comparacion") or {}
    salida = ev.get("salida_zona")

    modo = ev.get("modo", "pie")
    mov_red = bool(ev.get("movilidad_reducida"))
    cumple = ev.get("cumple_limite_30_min")

    if modo == "vehiculo":
        badge_clase = "rs-badge--blue"
        badge_txt = "En vehículo"
    elif cumple is True:
        badge_clase = "rs-badge--green"
        badge_txt = "A pie · < 30 min"
    elif cumple is False:
        badge_clase = "rs-badge--amber"
        badge_txt = "Supera 30 min a pie"
    else:
        badge_clase = "rs-badge--blue"
        badge_txt = "Ruta calculada"

    dist = ev.get("distancia_km")
    dist_txt = f"{dist:.2f} km" if isinstance(dist, (int, float)) else "—"
    tiempo = ev.get("tiempo_min")
    tiempo_txt = f"{tiempo:.1f} min" if isinstance(tiempo, (int, float)) else "—"
    vel = ev.get("velocidad_kmh")
    modo_nota = (
        f"Mov. reducida ({vel:.0f} km/h)"
        if mov_red and isinstance(vel, (int, float))
        else (f"{vel:.0f} km/h" if isinstance(vel, (int, float)) else "Vehículo")
    )

    cupo = destino.get("cupo_restante")
    cap = destino.get("capacidad")
    cupo_txt = (
        f"{int(cupo):,}" if isinstance(cupo, (int, float)) else "—"
    )
    cap_txt = (
        f"de {int(cap):,} cap." if isinstance(cap, (int, float)) else "con cupo"
    )

    desvio = comp.get("desvio_km")
    if isinstance(desvio, (int, float)):
        desvio_txt = f"{desvio:+.2f} km" if desvio != 0 else "0.00 km"
    else:
        desvio_txt = "—"
    cruza_comp = comp.get("completo_cruza_cotopaxi")
    desvio_nota = (
        "Evita zona Cotopaxi"
        if cruza_comp is True
        else ("Sin cruce Cotopaxi" if cruza_comp is False else "Comparación grafo")
    )

    alertas = ""
    if isinstance(salida, dict) and salida.get("dentro_amenaza"):
        tramo_m = salida.get("tramo_m")
        tramo_txt = f" ({tramo_m:.0f} m)" if isinstance(tramo_m, (int, float)) else ""
        instr = salida.get("instruccion") or "Sal de la zona de amenaza antes de continuar."
        alertas += (
            f'<div class="rs-callout rs-callout--red">'
            f"<strong>Origen dentro de zona Cotopaxi{_e(tramo_txt)}:</strong> {_e(instr)}"
            f"</div>"
        )

    if ev.get("requiere_vehiculo_brigada"):
        alertas += (
            '<div class="rs-callout rs-callout--amber">'
            "<strong>Regla de movilidad reducida:</strong> La distancia supera 1.0 km con silla de ruedas; "
            "el protocolo indica evacuar en <strong>vehículo de brigada</strong>."
            "</div>"
        )

    destino_titulo = (
        f"{destino.get('id', '')} — {destino.get('nombre', '')}".strip(" —")
        or "Punto seguro asignado"
    )
    origen_nombre = origen.get("nombre") or "Origen indicado"
    dir_destino = destino.get("direccion") or ""

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">{_e(origen_nombre)} → {_e(destino_titulo)}</div>
          <div class="rs-card-sub">{_e(dir_destino)}</div>
        </div>
        <span class="rs-badge {badge_clase}">{_e(badge_txt)}</span>
      </div>
      <div class="rs-kpi-grid">
        <div class="rs-kpi">
          <div class="rs-kpi-label">Distancia</div>
          <div class="rs-kpi-value">{_e(dist_txt)}</div>
          <div class="rs-kpi-note">Ruta segura</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Tiempo est.</div>
          <div class="rs-kpi-value">{_e(tiempo_txt)}</div>
          <div class="rs-kpi-note">{_e(modo_nota)}</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Cupo destino</div>
          <div class="rs-kpi-value">{_e(cupo_txt)}</div>
          <div class="rs-kpi-note">{_e(cap_txt)}</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Desvío seguro</div>
          <div class="rs-kpi-value">{_e(desvio_txt)}</div>
          <div class="rs-kpi-note">{_e(desvio_nota)}</div>
        </div>
      </div>
      {alertas}
    </div>
    """


def _html_ruta_brigada(ev: dict[str, Any]) -> str:
    total = ev.get("total") or {}
    base = ev.get("base") or {}
    viajes = ev.get("viajes") or []
    vehiculo = ev.get("vehiculo") or "Vehículo de brigada"
    capacidad = ev.get("capacidad") or "—"
    base_txt = f"{base.get('id', 'PS-28')} — {base.get('nombre', 'Parque la Armenia')}"

    dist_total = total.get("distancia_km")
    dist_txt = f"{dist_total:.2f} km" if isinstance(dist_total, (int, float)) else "—"
    tiempo_total = total.get("tiempo_min")
    tiempo_txt = f"{tiempo_total:.1f} min" if isinstance(tiempo_total, (int, float)) else "—"

    viajes_html = ""
    for viaje in viajes:
        paradas_html = ""
        for p in viaje.get("paradas") or []:
            orden = p.get("orden", "•")
            cond = p.get("condicion") or "ninguna"
            alerta_amenaza = (
                ' <span class="rs-badge rs-badge--red">En zona Cotopaxi</span>'
                if p.get("dentro_amenaza")
                else ""
            )
            paradas_html += (
                f'<div class="rs-stop">'
                f'<span class="rs-stop-num">{_e(orden)}</span>'
                f'<span><strong>{_e(p.get("nombre", ""))}</strong> · {_e(cond)}</span>'
                f"{alerta_amenaza}"
                f"</div>"
            )
        cierre = viaje.get("cierre") or {}
        cierre_txt = (
            f"{cierre.get('id', '')} — {cierre.get('nombre', '')}".strip(" —")
        )
        v_dist = viaje.get("distancia_km")
        v_min = viaje.get("tiempo_total_min")
        v_meta = []
        if isinstance(v_dist, (int, float)):
            v_meta.append(f"{v_dist:.2f} km")
        if isinstance(v_min, (int, float)):
            v_meta.append(f"{v_min:.1f} min")

        viajes_html += f"""
        <div class="rs-trip">
          <div class="rs-trip-head">
            <span class="rs-card-title">Viaje {_e(viaje.get("numero", 1))}</span>
            <span class="rs-badge rs-badge--blue">Ocupación {_e(viaje.get("ocupacion", 0))}/{_e(capacidad)} · {_e(" · ".join(v_meta))}</span>
          </div>
          <div class="rs-trip-stops">{paradas_html}</div>
          <div class="rs-card-foot">
            <span>Cierre: <strong>{_e(cierre_txt)}</strong></span>
            <span>Cupo restante: {_e(cierre.get("cupo_restante", "—"))}</span>
          </div>
        </div>
        """

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">Plan de recogida · {_e(vehiculo.title())}</div>
          <div class="rs-card-sub">Base operativa: {_e(base_txt)}</div>
        </div>
        <span class="rs-badge rs-badge--blue">Capacidad {_e(capacidad)} eq.</span>
      </div>
      <div class="rs-kpi-grid">
        <div class="rs-kpi">
          <div class="rs-kpi-label">Viajes</div>
          <div class="rs-kpi-value">{_e(total.get("viajes", len(viajes)))}</div>
          <div class="rs-kpi-note">Con retorno a base</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Personas</div>
          <div class="rs-kpi-value">{_e(ev.get("personas", 0))}</div>
          <div class="rs-kpi-note">{_e(ev.get("sillas_ruedas", 0))} silla(s) (2 eq.)</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Distancia</div>
          <div class="rs-kpi-value">{_e(dist_txt)}</div>
          <div class="rs-kpi-note">Recorrido seguro</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Tiempo total</div>
          <div class="rs-kpi-value">{_e(tiempo_txt)}</div>
          <div class="rs-kpi-note">Incluye abordaje</div>
        </div>
      </div>
      {viajes_html}
    </div>
    """


def _html_punto_encuentro(ev: dict[str, Any]) -> str:
    lugar = ev.get("lugar") or {}
    cap = lugar.get("capacidad")
    cap_txt = f"{int(cap):,} personas" if isinstance(cap, (int, float)) else "—"
    lat = lugar.get("lat")
    lon = lugar.get("lon")
    coord_txt = (
        f"{lat:.5f}, {lon:.5f}"
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float))
        else "—"
    )
    sim = lugar.get("similitud")
    sim_txt = f"Coincidencia {sim:.0%}" if isinstance(sim, (int, float)) else "Punto seguro"

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">{_e(lugar.get("id", ""))} — {_e(lugar.get("nombre", ""))}</div>
          <div class="rs-card-sub">{_e(lugar.get("direccion") or lugar.get("tipo", ""))}</div>
        </div>
        <span class="rs-badge rs-badge--green">{_e(sim_txt)}</span>
      </div>
      <div class="rs-card-foot" style="border-top:none;padding-top:0;margin-top:0.2rem;">
        <span>Tipo: <strong>{_e(lugar.get("tipo", "Punto seguro"))}</strong></span>
        <span>Capacidad: <strong>{_e(cap_txt)}</strong></span>
        <span class="rs-mono">{_e(coord_txt)}</span>
      </div>
    </div>
    """


def _html_lista_brigada(ev: dict[str, Any]) -> str:
    registros = ev.get("registros") or []
    faltantes = ev.get("faltantes") or []
    requiere_rev = bool(ev.get("requiere_revision"))
    badge_cls = "rs-badge--amber" if requiere_rev else "rs-badge--green"
    badge_txt = "Requiere revisión" if requiere_rev else "Lectura completa"

    filas_html = ""
    for i, reg in enumerate(registros, start=1):
        tel = reg.get("telefono")
        tel_html = (
            f'<span class="rs-mono">{_e(tel)}</span>'
            if tel
            else '<span class="rs-badge rs-badge--neutral">Sin teléfono</span>'
        )
        cant = reg.get("cantidad")
        cant_html = _e(cant) if cant is not None else '<span class="rs-badge rs-badge--amber">Pendiente</span>'
        direccion = reg.get("direccion")
        dir_html = _e(direccion) if direccion else '<span class="rs-badge rs-badge--amber">Pendiente</span>'
        cond = reg.get("condicion") or "ninguna"
        sillas = int(reg.get("sillas_ruedas") or 0)
        filas_html += (
            "<tr>"
            f"<td>{i}</td>"
            f"<td><strong>{_e(reg.get('nombre') or 'Sin nombre')}</strong></td>"
            f"<td>{dir_html}</td>"
            f"<td>{_e(cond)}</td>"
            f"<td>{cant_html}</td>"
            f"<td>{sillas}</td>"
            f"<td>{tel_html}</td>"
            "</tr>"
        )

    personas = ev.get("personas_en_filas_detectadas")
    personas_txt = str(personas) if personas is not None else "Por confirmar"
    extra_meta = []
    if ev.get("vehiculo"):
        extra_meta.append(f"Vehículo: {ev['vehiculo']}")
    if ev.get("base"):
        extra_meta.append(f"Base: {ev['base']}")
    meta_txt = " · ".join(extra_meta) or "Lista manuscrita procesada"

    aviso_faltantes = ""
    if faltantes:
        oblig = [f for f in faltantes if f.get("obligatorio")]
        opt = [f for f in faltantes if not f.get("obligatorio")]
        partes = []
        if oblig:
            campos = ", ".join(sorted({str(f.get("etiqueta", "")) for f in oblig}))
            partes.append(f"<strong>Datos obligatorios pendientes:</strong> {_e(campos)}.")
        if opt:
            partes.append("Algunos registros no tienen teléfono (dato informativo, no bloquea la ruta).")
        aviso_faltantes = (
            f'<div class="rs-callout rs-callout--amber">{" ".join(partes)}</div>'
        )

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">Registros extraídos ({_e(ev.get("filas_detectadas", len(registros)))} filas · {_e(personas_txt)} pers. · {_e(ev.get("sillas_ruedas_en_filas_detectadas", 0))} sillas)</div>
          <div class="rs-card-sub">{_e(meta_txt)}</div>
        </div>
        <span class="rs-badge {badge_cls}">{_e(badge_txt)}</span>
      </div>
      <div class="rs-table-wrap">
        <table class="rs-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Nombre</th>
              <th>Dirección / Ref.</th>
              <th>Condición</th>
              <th>Pers.</th>
              <th>Sillas</th>
              <th>Teléfono</th>
            </tr>
          </thead>
          <tbody>{filas_html}</tbody>
        </table>
      </div>
      {aviso_faltantes}
    </div>
    """


def _html_registro_confirmado(ev: dict[str, Any]) -> str:
    reg = ev.get("registro") or {}
    dest = ev.get("destino") or {}
    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">Evacuado registrado · {_e(reg.get("nombre", ""))}</div>
          <div class="rs-card-sub">Destino: {_e(reg.get("punto_seguro_destino", ""))}</div>
        </div>
        <span class="rs-badge rs-badge--green">Cupo descontado</span>
      </div>
      <div class="rs-callout rs-callout--green" style="margin-top:0;">
        Recogida: <strong>{_e(reg.get("punto_recogida", ""))}</strong> ·
        Condición: <strong>{_e(reg.get("condicion", ""))}</strong> ·
        Hora: <strong>{_e(reg.get("hora_llegada", ""))}</strong> ·
        Brigadista: <strong>{_e(reg.get("brigadista", ""))}</strong>
      </div>
      <div class="rs-card-foot">
        <span>Cupo restante en {_e(dest.get("id", ""))}: <strong>{_e(dest.get("cupo_restante", "—"))}</strong></span>
        <span class="rs-mono">{_e(ev.get("archivo", "registro_evacuados.txt"))}</span>
      </div>
    </div>
    """


def _html_registro_faltantes(ev: dict[str, Any]) -> str:
    faltan = set(ev.get("faltan") or [])
    campos = [
        ("nombre", "Nombre de la persona"),
        ("punto_recogida", "Punto de recogida"),
        ("condicion", "Condición"),
        ("punto_seguro_destino", "Punto seguro de destino"),
        ("hora_llegada", "Hora de llegada"),
        ("brigadista", "Nombre del brigadista"),
    ]
    items_html = ""
    for clave, etiqueta in campos:
        falta = clave in faltan
        cls = "rs-check-item--missing" if falta else "rs-check-item--ok"
        marca = "Falta" if falta else "OK"
        items_html += (
            f'<div class="rs-check-item {cls}">'
            f"<span>{marca}</span><span>· {_e(etiqueta)}</span>"
            f"</div>"
        )
    return f"""
    <div class="rs-card">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">Datos requeridos para completar el registro</div>
          <div class="rs-card-sub">Sección 8 del Plan de Brigadas (no se guardó ni descontó cupo)</div>
        </div>
        <span class="rs-badge rs-badge--amber">Registro pendiente</span>
      </div>
      <div class="rs-checklist">{items_html}</div>
    </div>
    """


def _html_citas_normativa(ev: dict[str, Any]) -> str:
    chips = ""
    for cita in ev.get("citas") or []:
        chips += (
            f'<span class="rs-cite-chip">'
            f"<strong>Sec. {_e(cita.get('seccion', ''))}</strong> · {_e(cita.get('documento', ''))}"
            f"</span>"
        )
    return f'<div class="rs-citations">{chips}</div>'


def _html_alerta(ev: dict[str, Any]) -> str:
    tipo = ev.get("tipo")
    error = ev.get("error", "")
    mensaje = ev.get("mensaje", "")
    if tipo == "sin_informacion":
        return (
            '<div class="rs-callout rs-callout--amber">'
            "<strong>Fuera del protocolo entregado:</strong> No se generó respuesta con conocimiento externo. "
            "Ante una emergencia real, comunícate con el <strong>ECU 911</strong>."
            "</div>"
        )
    criticos = {"sin_cupo", "sin_ruta", "imagen_borrosa", "sin_registros_legibles"}
    cls = "rs-callout--red" if error in criticos else "rs-callout--amber"
    return f'<div class="rs-callout {cls}">{_e(mensaje)}</div>'


def _renderizar_desambiguacion(
    ev: dict[str, Any],
    *,
    msg_idx: int,
    ev_idx: int,
    es_ultimo: bool,
) -> str | None:
    """Renderiza alternativas de ubicación o punto seguro como tarjetas seleccionables."""
    candidatos = ev.get("candidatos") or []
    if not candidatos:
        return None
    tipo = ev.get("tipo")
    es_lugar = tipo == "desambiguacion_lugar"

    st.markdown(
        """
        <div class="rs-card">
          <div class="rs-card-head" style="margin-bottom:0.25rem;">
            <div>
              <div class="rs-card-title">Confirma la ubicación exacta</div>
              <div class="rs-card-sub">Selecciona una alternativa para continuar con el cálculo</div>
            </div>
            <span class="rs-badge rs-badge--blue">Confirmación requerida</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    elegido: str | None = None
    cols = st.columns(min(len(candidatos), 2), gap="small")
    for c_idx, cand in enumerate(candidatos[:4]):
        col = cols[c_idx % len(cols)]
        with col:
            if es_lugar:
                cid = cand.get("id", "")
                nombre = cand.get("nombre", "")
                titulo = f"{cid} — {nombre}".strip(" —")
                detalle_partes = []
                if cand.get("direccion"):
                    detalle_partes.append(str(cand["direccion"]))
                if cand.get("capacidad"):
                    detalle_partes.append(f"Capacidad: {int(cand['capacidad']):,}")
                detalle = " · ".join(detalle_partes) or "Punto seguro oficial"
                prompt_sel = f"Elijo el punto seguro {cid} — {nombre}".strip()
                etiqueta_btn = f"Seleccionar {cid or nombre}"
            else:
                nombre = cand.get("nombre", "Ubicación")
                titulo = nombre
                fuente = cand.get("fuente", "")
                lat = cand.get("lat")
                lon = cand.get("lon")
                coord = (
                    f"{lat:.5f}, {lon:.5f}"
                    if isinstance(lat, (int, float)) and isinstance(lon, (int, float))
                    else ""
                )
                detalle = " · ".join(p for p in (fuente, coord) if p) or "Ubicación candidata"
                prompt_sel = (
                    f"Confirmo la ubicación: {nombre} ({lat}, {lon})"
                    if coord
                    else f"Confirmo la ubicación: {nombre}"
                )
                etiqueta_btn = f"Elegir: {nombre[:28]}"

            st.markdown(
                f"""
                <div class="rs-choice-card">
                  <div class="rs-choice-title">{_e(titulo)}</div>
                  <div class="rs-choice-meta">{_e(detalle)}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if es_ultimo:
                if st.button(
                    etiqueta_btn,
                    key=f"desamb_{msg_idx}_{ev_idx}_{c_idx}",
                    use_container_width=True,
                ):
                    elegido = prompt_sel
    return elegido


def renderizar_tarjetas_turno(
    eventos: list[dict[str, Any]],
    *,
    msg_idx: int,
    es_ultimo: bool,
) -> str | None:
    """Renderiza todas las tarjetas estructuradas de un turno del asistente."""
    if not eventos:
        return None
    prompt_seleccionado: str | None = None
    for ev_idx, ev in enumerate(eventos):
        tipo = ev.get("tipo")
        if tipo == "ruta_evacuacion":
            st.markdown(_html_ruta_evacuacion(ev), unsafe_allow_html=True)
        elif tipo == "ruta_brigada":
            st.markdown(_html_ruta_brigada(ev), unsafe_allow_html=True)
        elif tipo == "punto_encuentro":
            st.markdown(_html_punto_encuentro(ev), unsafe_allow_html=True)
        elif tipo == "lista_brigada":
            st.markdown(_html_lista_brigada(ev), unsafe_allow_html=True)
        elif tipo == "registro_confirmado":
            st.markdown(_html_registro_confirmado(ev), unsafe_allow_html=True)
        elif tipo == "registro_faltantes":
            st.markdown(_html_registro_faltantes(ev), unsafe_allow_html=True)
        elif tipo == "citas_normativa":
            st.markdown(_html_citas_normativa(ev), unsafe_allow_html=True)
        elif tipo in ("sin_informacion", "alerta_tool"):
            st.markdown(_html_alerta(ev), unsafe_allow_html=True)
        elif tipo in ("desambiguacion_lugar", "desambiguacion_ubicacion"):
            elegido = _renderizar_desambiguacion(
                ev,
                msg_idx=msg_idx,
                ev_idx=ev_idx,
                es_ultimo=es_ultimo,
            )
            if elegido:
                prompt_seleccionado = elegido
    return prompt_seleccionado


# ---------------------------------------------------------------------------
# Panel del mapa
# ---------------------------------------------------------------------------
def renderizar_panel_mapa(ruta_mapa: str) -> None:
    """Renderiza el visor de mapa interactivo Folium con leyenda y descarga."""
    st.subheader("Mapa de la última ruta")
    st.caption(f"`{ruta_mapa}`")
    st.markdown(
        """
        <div class="rs-map-legend">
          <span class="rs-legend-item"><span class="rs-swatch" style="background:#10B981;"></span>Ruta segura</span>
          <span class="rs-legend-item"><span class="rs-swatch" style="background:#64748B;"></span>Comparación sin filtro</span>
          <span class="rs-legend-item"><span class="rs-swatch" style="background:#EF4444;"></span>Amenaza Cotopaxi</span>
          <span class="rs-legend-item"><span class="rs-swatch" style="background:#2563EB;"></span>Puntos seguros</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
    try:
        html_mapa = leer_mapa_html(ruta_mapa)
    except (OSError, ValueError) as exc:
        st.error(f"No se pudo abrir el mapa: {exc}")
        return

    components.html(html_mapa, height=580, scrolling=True)
    st.download_button(
        "Descargar mapa HTML",
        data=html_mapa,
        file_name=Path(ruta_mapa).name,
        mime="text/html",
        use_container_width=True,
    )


__all__ = [
    "BRAND_SVG",
    "ESTILOS_CSS",
    "inyectar_estilos",
    "renderizar_cabecera",
    "renderizar_estado_carga",
    "renderizar_estado_vacio",
    "renderizar_identidad_sidebar",
    "renderizar_panel_mapa",
    "renderizar_resumen_cupos",
    "renderizar_tarjetas_turno",
]
