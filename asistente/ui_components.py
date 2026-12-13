"""Componentes visuales y sistema de diseño SaaS para Ruta Segura.

Encapsula el CSS, la identidad gráfica, las tarjetas conversacionales
estructuradas, los controles de desambiguación seleccionables y el panel del
mapa. Todos los textos dinámicos se escapan con ``html.escape`` antes de
renderizarse en HTML.
"""

from __future__ import annotations

import html
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from .ui import read_map_html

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

CUSTOM_CSS = """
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


def _escape_html(value: Any) -> str:
    """Escapa texto dinámico para incrustar de forma segura en HTML."""
    return html.escape("" if value is None else str(value), quote=True)


def inject_styles() -> None:
    """Inyecta el sistema de diseño CSS en la página Streamlit."""
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Cabecera y estado vacío
# ---------------------------------------------------------------------------
def render_header(*, status: str = "ok", status_label: str = "Asistente operativo") -> None:
    """Renderiza el encabezado principal con título nativo y estado discreto."""
    title_col, status_col = st.columns([3.2, 1.3], vertical_alignment="center")
    with title_col:
        st.title("Ruta Segura")
        st.markdown(
            '<p class="rs-subtitle">'
            "Asistente de evacuación, puntos seguros y coordinación comunitaria · "
            "Valle de los Chillos"
            "</p>",
            unsafe_allow_html=True,
        )
    with status_col:
        pill_class = {
            "ok": "rs-status-pill--ok",
            "warn": "rs-status-pill--warn",
            "err": "rs-status-pill--err",
        }.get(status, "")
        dot_class = {
            "ok": "rs-dot--ok",
            "warn": "rs-dot--warn",
            "err": "rs-dot--err",
        }.get(status, "rs-dot--ok")
        st.markdown(
            f'<div class="rs-status-wrap">'
            f'<span class="rs-status-pill {pill_class}">'
            f'<span class="rs-dot {dot_class}"></span>'
            f"{_escape_html(status_label)}"
            f"</span></div>",
            unsafe_allow_html=True,
        )


def render_empty_state() -> str | None:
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

    suggestions = [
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

    selected_prompt: str | None = None
    left_col, right_col = st.columns(2, gap="small")
    for idx, (title, prompt) in enumerate(suggestions):
        column = left_col if idx % 2 == 0 else right_col
        with column:
            if st.button(
                f"{title}",
                key=f"quick_prompt_{idx}",
                help=prompt,
                use_container_width=True,
            ):
                selected_prompt = prompt
    return selected_prompt


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
def render_sidebar_identity(thread_id: str) -> None:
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
          <span class="rs-session-id">{_escape_html(thread_id)}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_upload_status(
    attached_image: str | None,
    image_bytes: bytes | None = None,
) -> None:
    """Muestra el estado actual de la lista manuscrita y su previsualización."""
    if attached_image:
        st.markdown(
            f"""
            <div class="rs-upload-status rs-upload-status--ready">
              <strong>Lista lista para analizar</strong>
              <span class="rs-upload-filename">{_escape_html(attached_image)}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if image_bytes:
            st.image(
                image_bytes,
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


def render_capacity_summary(summary: dict[str, Any] | None) -> None:
    """Renderiza un resumen compacto de cupos si el registro está disponible."""
    if not summary:
        return
    available_capacity = int(summary.get("available_capacity", 0))
    total_capacity = int(summary.get("total_capacity", 0))
    active_points = int(summary.get("active_points", 0))
    st.markdown(
        f"""
        <div class="rs-capacity-box">
          <div class="rs-capacity-row">
            <span>Puntos seguros activos</span>
            <span class="rs-capacity-num">{active_points}</span>
          </div>
          <div class="rs-capacity-row" style="margin-bottom:0;">
            <span>Cupo total disponible</span>
            <span class="rs-capacity-num">{available_capacity:,} / {total_capacity:,}</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Tarjetas conversacionales (renderizado desde salidas reales de tools)
# ---------------------------------------------------------------------------
def _build_evacuation_route_html(event: dict[str, Any]) -> str:
    """Construye la tarjeta HTML para una ruta de evacuación."""
    origin = event.get("origin") or {}
    destination = event.get("destination") or {}
    comparison = event.get("comparison") or {}
    zone_exit = event.get("zone_exit")

    mode = event.get("mode", "pie")
    reduced_mobility = bool(event.get("reduced_mobility"))
    within_limit = event.get("within_30_min_limit")

    if mode == "vehiculo":
        badge_class = "rs-badge--blue"
        badge_text = "En vehículo"
    elif within_limit is True:
        badge_class = "rs-badge--green"
        badge_text = "A pie · < 30 min"
    elif within_limit is False:
        badge_class = "rs-badge--amber"
        badge_text = "Supera 30 min a pie"
    else:
        badge_class = "rs-badge--blue"
        badge_text = "Ruta calculada"

    distance = event.get("distance_km")
    distance_text = f"{distance:.2f} km" if isinstance(distance, (int, float)) else "—"
    time_min = event.get("time_min")
    time_text = f"{time_min:.1f} min" if isinstance(time_min, (int, float)) else "—"
    speed = event.get("speed_kmh")
    mode_note = (
        f"Mov. reducida ({speed:.0f} km/h)"
        if reduced_mobility and isinstance(speed, (int, float))
        else (f"{speed:.0f} km/h" if isinstance(speed, (int, float)) else "Vehículo")
    )

    available = destination.get("cupo_restante")
    capacity = destination.get("capacidad")
    available_text = (
        f"{int(available):,}" if isinstance(available, (int, float)) else "—"
    )
    capacity_text = (
        f"de {int(capacity):,} cap." if isinstance(capacity, (int, float)) else "con cupo"
    )

    detour = comparison.get("desvio_km")
    if isinstance(detour, (int, float)):
        detour_text = f"{detour:+.2f} km" if detour != 0 else "0.00 km"
    else:
        detour_text = "—"
    crosses_threat = comparison.get("completo_cruza_cotopaxi")
    detour_note = (
        "Evita zona Cotopaxi"
        if crosses_threat is True
        else ("Sin cruce Cotopaxi" if crosses_threat is False else "Comparación grafo")
    )

    alerts_html = ""
    if isinstance(zone_exit, dict) and zone_exit.get("dentro_amenaza"):
        segment_m = zone_exit.get("tramo_m")
        segment_text = f" ({segment_m:.0f} m)" if isinstance(segment_m, (int, float)) else ""
        instruction = zone_exit.get("instruccion") or "Sal de la zona de amenaza antes de continuar."
        alerts_html += (
            f'<div class="rs-callout rs-callout--red">'
            f"<strong>Origen dentro de zona Cotopaxi{_escape_html(segment_text)}:</strong> {_escape_html(instruction)}"
            f"</div>"
        )

    if event.get("requires_brigade_vehicle"):
        alerts_html += (
            '<div class="rs-callout rs-callout--amber">'
            "<strong>Regla de movilidad reducida:</strong> La distancia supera 1.0 km con silla de ruedas; "
            "el protocolo indica evacuar en <strong>vehículo de brigada</strong>."
            "</div>"
        )

    destination_title = (
        f"{destination.get('id', '')} — {destination.get('nombre', '')}".strip(" —")
        or "Punto seguro asignado"
    )
    origin_name = origin.get("nombre") or "Origen indicado"
    destination_address = destination.get("direccion") or ""

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">{_escape_html(origin_name)} → {_escape_html(destination_title)}</div>
          <div class="rs-card-sub">{_escape_html(destination_address)}</div>
        </div>
        <span class="rs-badge {badge_class}">{_escape_html(badge_text)}</span>
      </div>
      <div class="rs-kpi-grid">
        <div class="rs-kpi">
          <div class="rs-kpi-label">Distancia</div>
          <div class="rs-kpi-value">{_escape_html(distance_text)}</div>
          <div class="rs-kpi-note">Ruta segura</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Tiempo est.</div>
          <div class="rs-kpi-value">{_escape_html(time_text)}</div>
          <div class="rs-kpi-note">{_escape_html(mode_note)}</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Cupo destino</div>
          <div class="rs-kpi-value">{_escape_html(available_text)}</div>
          <div class="rs-kpi-note">{_escape_html(capacity_text)}</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Desvío seguro</div>
          <div class="rs-kpi-value">{_escape_html(detour_text)}</div>
          <div class="rs-kpi-note">{_escape_html(detour_note)}</div>
        </div>
      </div>
      {alerts_html}
    </div>
    """


def _build_brigade_route_html(event: dict[str, Any]) -> str:
    """Construye la tarjeta HTML para el plan de recogida de brigada."""
    total = event.get("total") or {}
    base = event.get("base") or {}
    trips = event.get("trips") or []
    vehicle = event.get("vehicle") or "Vehículo de brigada"
    capacity = event.get("capacity") or "—"
    base_text = f"{base.get('id', 'PS-28')} — {base.get('nombre', 'Parque la Armenia')}"

    total_distance = total.get("distancia_km")
    distance_text = f"{total_distance:.2f} km" if isinstance(total_distance, (int, float)) else "—"
    total_time = total.get("tiempo_min")
    time_text = f"{total_time:.1f} min" if isinstance(total_time, (int, float)) else "—"

    trips_html = ""
    for trip in trips:
        stops_html = ""
        for stop in trip.get("paradas") or []:
            order = stop.get("orden", "•")
            condition = stop.get("condicion") or "ninguna"
            threat_badge = (
                ' <span class="rs-badge rs-badge--red">En zona Cotopaxi</span>'
                if stop.get("dentro_amenaza")
                else ""
            )
            stops_html += (
                f'<div class="rs-stop">'
                f'<span class="rs-stop-num">{_escape_html(order)}</span>'
                f'<span><strong>{_escape_html(stop.get("nombre", ""))}</strong> · {_escape_html(condition)}</span>'
                f"{threat_badge}"
                f"</div>"
            )
        closing = trip.get("cierre") or {}
        closing_text = (
            f"{closing.get('id', '')} — {closing.get('nombre', '')}".strip(" —")
        )
        trip_dist = trip.get("distancia_km")
        trip_min = trip.get("tiempo_total_min")
        trip_meta = []
        if isinstance(trip_dist, (int, float)):
            trip_meta.append(f"{trip_dist:.2f} km")
        if isinstance(trip_min, (int, float)):
            trip_meta.append(f"{trip_min:.1f} min")

        trips_html += f"""
        <div class="rs-trip">
          <div class="rs-trip-head">
            <span class="rs-card-title">Viaje {_escape_html(trip.get("numero", 1))}</span>
            <span class="rs-badge rs-badge--blue">Ocupación {_escape_html(trip.get("ocupacion", 0))}/{_escape_html(capacity)} · {_escape_html(" · ".join(trip_meta))}</span>
          </div>
          <div class="rs-trip-stops">{stops_html}</div>
          <div class="rs-card-foot">
            <span>Cierre: <strong>{_escape_html(closing_text)}</strong></span>
            <span>Cupo restante: {_escape_html(closing.get("cupo_restante", "—"))}</span>
          </div>
        </div>
        """

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">Plan de recogida · {_escape_html(vehicle.title())}</div>
          <div class="rs-card-sub">Base operativa: {_escape_html(base_text)}</div>
        </div>
        <span class="rs-badge rs-badge--blue">Capacidad {_escape_html(capacity)} eq.</span>
      </div>
      <div class="rs-kpi-grid">
        <div class="rs-kpi">
          <div class="rs-kpi-label">Viajes</div>
          <div class="rs-kpi-value">{_escape_html(total.get("viajes", len(trips)))}</div>
          <div class="rs-kpi-note">Con retorno a base</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Personas</div>
          <div class="rs-kpi-value">{_escape_html(event.get("people_count", 0))}</div>
          <div class="rs-kpi-note">{_escape_html(event.get("wheelchairs_count", 0))} silla(s) (2 eq.)</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Distancia</div>
          <div class="rs-kpi-value">{_escape_html(distance_text)}</div>
          <div class="rs-kpi-note">Recorrido seguro</div>
        </div>
        <div class="rs-kpi">
          <div class="rs-kpi-label">Tiempo total</div>
          <div class="rs-kpi-value">{_escape_html(time_text)}</div>
          <div class="rs-kpi-note">Incluye abordaje</div>
        </div>
      </div>
      {trips_html}
    </div>
    """


def _build_meeting_point_html(event: dict[str, Any]) -> str:
    """Construye la tarjeta HTML de un punto seguro consultado."""
    place = event.get("place") or {}
    capacity = place.get("capacidad")
    capacity_text = f"{int(capacity):,} personas" if isinstance(capacity, (int, float)) else "—"
    lat = place.get("lat")
    lon = place.get("lon")
    coord_text = (
        f"{lat:.5f}, {lon:.5f}"
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float))
        else "—"
    )
    similarity = place.get("similitud")
    similarity_text = f"Coincidencia {similarity:.0%}" if isinstance(similarity, (int, float)) else "Punto seguro"

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">{_escape_html(place.get("id", ""))} — {_escape_html(place.get("nombre", ""))}</div>
          <div class="rs-card-sub">{_escape_html(place.get("direccion") or place.get("tipo", ""))}</div>
        </div>
        <span class="rs-badge rs-badge--green">{_escape_html(similarity_text)}</span>
      </div>
      <div class="rs-card-foot" style="border-top:none;padding-top:0;margin-top:0.2rem;">
        <span>Tipo: <strong>{_escape_html(place.get("tipo", "Punto seguro"))}</strong></span>
        <span>Capacidad: <strong>{_escape_html(capacity_text)}</strong></span>
        <span class="rs-mono">{_escape_html(coord_text)}</span>
      </div>
    </div>
    """


def _build_brigade_list_html(event: dict[str, Any]) -> str:
    """Construye la tabla HTML con los registros leídos de una lista manuscrita."""
    records = event.get("records") or []
    missing = event.get("missing") or []
    requires_review = bool(event.get("requires_review"))
    badge_class = "rs-badge--amber" if requires_review else "rs-badge--green"
    badge_text = "Requiere revisión" if requires_review else "Lectura completa"

    rows_html = ""
    for idx, record in enumerate(records, start=1):
        phone = record.get("telefono")
        phone_html = (
            f'<span class="rs-mono">{_escape_html(phone)}</span>'
            if phone
            else '<span class="rs-badge rs-badge--neutral">Sin teléfono</span>'
        )
        quantity = record.get("cantidad")
        quantity_html = _escape_html(quantity) if quantity is not None else '<span class="rs-badge rs-badge--amber">Pendiente</span>'
        address = record.get("direccion")
        address_html = _escape_html(address) if address else '<span class="rs-badge rs-badge--amber">Pendiente</span>'
        condition = record.get("condicion") or "ninguna"
        wheelchairs = int(record.get("sillas_ruedas") or 0)
        rows_html += (
            "<tr>"
            f"<td>{idx}</td>"
            f"<td><strong>{_escape_html(record.get('nombre') or 'Sin nombre')}</strong></td>"
            f"<td>{address_html}</td>"
            f"<td>{_escape_html(condition)}</td>"
            f"<td>{quantity_html}</td>"
            f"<td>{wheelchairs}</td>"
            f"<td>{phone_html}</td>"
            "</tr>"
        )

    people_count = event.get("detected_people")
    people_text = str(people_count) if people_count is not None else "Por confirmar"
    extra_meta = []
    if event.get("vehicle"):
        extra_meta.append(f"Vehículo: {event['vehicle']}")
    if event.get("base"):
        extra_meta.append(f"Base: {event['base']}")
    meta_text = " · ".join(extra_meta) or "Lista manuscrita procesada"

    missing_alert_html = ""
    if missing:
        required_items = [item for item in missing if item.get("obligatorio")]
        optional_items = [item for item in missing if not item.get("obligatorio")]
        parts = []
        if required_items:
            fields = ", ".join(sorted({str(item.get("etiqueta", "")) for item in required_items}))
            parts.append(f"<strong>Datos obligatorios pendientes:</strong> {_escape_html(fields)}.")
        if optional_items:
            parts.append("Algunos registros no tienen teléfono (dato informativo, no bloquea la ruta).")
        missing_alert_html = (
            f'<div class="rs-callout rs-callout--amber">{" ".join(parts)}</div>'
        )

    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">Registros extraídos ({_escape_html(event.get("detected_rows", len(records)))} filas · {_escape_html(people_text)} pers. · {_escape_html(event.get("detected_wheelchairs", 0))} sillas)</div>
          <div class="rs-card-sub">{_escape_html(meta_text)}</div>
        </div>
        <span class="rs-badge {badge_class}">{_escape_html(badge_text)}</span>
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
          <tbody>{rows_html}</tbody>
        </table>
      </div>
      {missing_alert_html}
    </div>
    """


def _build_confirmed_registration_html(event: dict[str, Any]) -> str:
    """Construye la tarjeta HTML de confirmación de un evacuado registrado."""
    record = event.get("record") or {}
    destination = event.get("destination") or {}
    return f"""
    <div class="rs-card rs-card--highlight">
      <div class="rs-card-head">
        <div>
          <div class="rs-card-title">Evacuado registrado · {_escape_html(record.get("nombre", ""))}</div>
          <div class="rs-card-sub">Destino: {_escape_html(record.get("punto_seguro_destino", ""))}</div>
        </div>
        <span class="rs-badge rs-badge--green">Cupo descontado</span>
      </div>
      <div class="rs-callout rs-callout--green" style="margin-top:0;">
        Recogida: <strong>{_escape_html(record.get("punto_recogida", ""))}</strong> ·
        Condición: <strong>{_escape_html(record.get("condicion", ""))}</strong> ·
        Hora: <strong>{_escape_html(record.get("hora_llegada", ""))}</strong> ·
        Brigadista: <strong>{_escape_html(record.get("brigadista", ""))}</strong>
      </div>
      <div class="rs-card-foot">
        <span>Cupo restante en {_escape_html(destination.get("id", ""))}: <strong>{_escape_html(destination.get("cupo_restante", "—"))}</strong></span>
        <span class="rs-mono">{_escape_html(event.get("file_path", "registro_evacuados.txt"))}</span>
      </div>
    </div>
    """


def _build_missing_registration_html(event: dict[str, Any]) -> str:
    """Construye la lista de verificación HTML cuando faltan campos de registro."""
    missing = set(event.get("missing") or [])
    fields = [
        ("nombre", "Nombre de la persona"),
        ("punto_recogida", "Punto de recogida"),
        ("condicion", "Condición"),
        ("punto_seguro_destino", "Punto seguro de destino"),
        ("hora_llegada", "Hora de llegada"),
        ("brigadista", "Nombre del brigadista"),
    ]
    items_html = ""
    for key, label in fields:
        is_missing = key in missing
        css_class = "rs-check-item--missing" if is_missing else "rs-check-item--ok"
        status_mark = "Falta" if is_missing else "OK"
        items_html += (
            f'<div class="rs-check-item {css_class}">'
            f"<span>{status_mark}</span><span>· {_escape_html(label)}</span>"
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


def _build_regulation_citations_html(event: dict[str, Any]) -> str:
    """Construye las etiquetas HTML con las citas de normativa recuperadas."""
    chips_html = ""
    for citation in event.get("citations") or []:
        chips_html += (
            f'<span class="rs-cite-chip">'
            f"<strong>Sec. {_escape_html(citation.get('section', ''))}</strong> · {_escape_html(citation.get('document', ''))}"
            f"</span>"
        )
    return f'<div class="rs-citations">{chips_html}</div>'


def _build_alert_html(event: dict[str, Any]) -> str:
    """Construye el recuadro HTML para alertas de tool o falta de contexto."""
    event_type = event.get("type")
    error_code = event.get("error", "")
    message = event.get("message", "")
    if event_type == "no_information":
        return (
            '<div class="rs-callout rs-callout--amber">'
            "<strong>Fuera del protocolo entregado:</strong> No se generó respuesta con conocimiento externo. "
            "Ante una emergencia real, comunícate con el <strong>ECU 911</strong>."
            "</div>"
        )
    critical_errors = {"sin_cupo", "sin_ruta", "imagen_borrosa", "sin_registros_legibles"}
    css_class = "rs-callout--red" if error_code in critical_errors else "rs-callout--amber"
    return f'<div class="rs-callout {css_class}">{_escape_html(message)}</div>'


def _render_disambiguation(
    event: dict[str, Any],
    *,
    msg_idx: int,
    event_idx: int,
    is_last: bool,
) -> str | None:
    """Renderiza alternativas de ubicación o punto seguro como tarjetas seleccionables."""
    candidates = event.get("candidates") or []
    if not candidates:
        return None
    event_type = event.get("type")
    is_place = event_type == "place_disambiguation"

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

    selected_prompt: str | None = None
    cols = st.columns(min(len(candidates), 2), gap="small")
    for cand_idx, candidate in enumerate(candidates[:4]):
        col = cols[cand_idx % len(cols)]
        with col:
            if is_place:
                place_id = candidate.get("id", "")
                name = candidate.get("nombre", "")
                title = f"{place_id} — {name}".strip(" —")
                detail_parts = []
                if candidate.get("direccion"):
                    detail_parts.append(str(candidate["direccion"]))
                if candidate.get("capacidad"):
                    detail_parts.append(f"Capacidad: {int(candidate['capacidad']):,}")
                detail = " · ".join(detail_parts) or "Punto seguro oficial"
                prompt_selection = f"Elijo el punto seguro {place_id} — {name}".strip()
                button_label = f"Seleccionar {place_id or name}"
            else:
                name = candidate.get("nombre", "Ubicación")
                title = name
                source = candidate.get("fuente", "")
                lat = candidate.get("lat")
                lon = candidate.get("lon")
                coord = (
                    f"{lat:.5f}, {lon:.5f}"
                    if isinstance(lat, (int, float)) and isinstance(lon, (int, float))
                    else ""
                )
                detail = " · ".join(p for p in (source, coord) if p) or "Ubicación candidata"
                prompt_selection = (
                    f"Confirmo la ubicación: {name} ({lat}, {lon})"
                    if coord
                    else f"Confirmo la ubicación: {name}"
                )
                button_label = f"Elegir: {name[:28]}"

            st.markdown(
                f"""
                <div class="rs-choice-card">
                  <div class="rs-choice-title">{_escape_html(title)}</div>
                  <div class="rs-choice-meta">{_escape_html(detail)}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if is_last:
                if st.button(
                    button_label,
                    key=f"desamb_{msg_idx}_{event_idx}_{cand_idx}",
                    use_container_width=True,
                ):
                    selected_prompt = prompt_selection
    return selected_prompt


def render_turn_cards(
    events: list[dict[str, Any]],
    *,
    msg_idx: int,
    is_last: bool,
) -> str | None:
    """Renderiza todas las tarjetas estructuradas de un turno del asistente."""
    if not events:
        return None
    selected_prompt: str | None = None
    for event_idx, event in enumerate(events):
        event_type = event.get("type")
        if event_type == "evacuation_route":
            st.markdown(_build_evacuation_route_html(event), unsafe_allow_html=True)
        elif event_type == "brigade_route":
            st.html(_build_brigade_route_html(event))
        elif event_type == "meeting_point":
            st.markdown(_build_meeting_point_html(event), unsafe_allow_html=True)
        elif event_type == "brigade_list":
            st.markdown(_build_brigade_list_html(event), unsafe_allow_html=True)
        elif event_type == "registration_confirmed":
            st.markdown(_build_confirmed_registration_html(event), unsafe_allow_html=True)
        elif event_type == "registration_missing":
            st.markdown(_build_missing_registration_html(event), unsafe_allow_html=True)
        elif event_type == "regulation_citations":
            st.markdown(_build_regulation_citations_html(event), unsafe_allow_html=True)
        elif event_type in ("no_information", "tool_alert"):
            st.markdown(_build_alert_html(event), unsafe_allow_html=True)
        elif event_type in ("place_disambiguation", "location_disambiguation"):
            chosen = _render_disambiguation(
                event,
                msg_idx=msg_idx,
                event_idx=event_idx,
                is_last=is_last,
            )
            if chosen:
                selected_prompt = chosen
    return selected_prompt


# ---------------------------------------------------------------------------
# Panel del mapa
# ---------------------------------------------------------------------------
def render_map_panel(map_path: str) -> None:
    """Renderiza el visor de mapa interactivo Folium y su leyenda."""
    st.subheader("Mapa de la última ruta")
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
        map_html = read_map_html(map_path)
    except (OSError, ValueError) as exc:
        st.error(f"No se pudo abrir el mapa: {exc}")
        return

    components.html(map_html, height=580, scrolling=True)


__all__ = [
    "BRAND_SVG",
    "CUSTOM_CSS",
    "inject_styles",
    "render_capacity_summary",
    "render_empty_state",
    "render_header",
    "render_map_panel",
    "render_sidebar_identity",
    "render_turn_cards",
    "render_upload_status",
]
