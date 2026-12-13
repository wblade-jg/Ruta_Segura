"""Interfaz Streamlit de Ruta Segura.

La interfaz es una capa fina: el agente, las tools y la memoria viven en
``asistente/``. Aquí solo se gestionan la sesión, el uploader de la lista
manuscrita y la presentación del mapa.

Uso::

    streamlit run app.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from asistente.config import AVISO_ACADEMICO, ConfiguracionError, obtener_api_key
from asistente.orquestador import (
    crear_orquestador,
    enviar_mensaje,
    garantizar_aviso,
    nuevo_thread_id,
)
from asistente.ui import (
    extraer_mapa,
    guardar_imagen_subida,
    leer_mapa_html,
    ultima_respuesta,
)
from ruta_segura.core import SafePointRegistry

st.set_page_config(
    page_title="Ruta Segura",
    page_icon="🚨",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ---------------------------------------------------------------------------
# Recursos y estado
# ---------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def obtener_agente() -> Any:
    """Crea el orquestador una sola vez por proceso del servidor."""
    return crear_orquestador()


def _inicializar_estado() -> None:
    st.session_state.setdefault("thread_id", nuevo_thread_id())
    st.session_state.setdefault("mensajes", [])
    st.session_state.setdefault("ultimo_mapa", None)
    st.session_state.setdefault("imagen_adjunta", None)


def _nueva_conversacion() -> None:
    st.session_state.thread_id = nuevo_thread_id()
    st.session_state.mensajes = []
    st.session_state.ultimo_mapa = None
    st.session_state.imagen_adjunta = None
    st.session_state.pop("pending_prompt", None)


# ---------------------------------------------------------------------------
# Turno de conversación
# ---------------------------------------------------------------------------
def _procesar_turno(agente: Any, texto: str) -> None:
    texto = (texto or "").strip()
    if not texto:
        return

    st.session_state.mensajes.append({"role": "user", "content": texto})
    with st.chat_message("user"):
        st.markdown(texto)

    with st.chat_message("assistant"):
        with st.spinner("Consultando rutas, normativa y lugares..."):
            try:
                resultado = enviar_mensaje(
                    agente, texto, st.session_state.thread_id
                )
            except Exception as exc:  # red, API o error del proveedor
                st.error(
                    "No se pudo consultar al modelo. Revisa tu conexión y tu "
                    f"GOOGLE_API_KEY.\n\nDetalle: {exc}"
                )
                return

            respuesta = garantizar_aviso(
                ultima_respuesta(resultado) or "(sin respuesta)"
            )

        st.markdown(respuesta)

        mensajes = (
            resultado.get("messages", [])
            if isinstance(resultado, dict)
            else getattr(resultado, "messages", [])
        )
        mapa = extraer_mapa(mensajes)
        if mapa:
            st.session_state.ultimo_mapa = mapa

    st.session_state.mensajes.append(
        {"role": "assistant", "content": respuesta}
    )


# ---------------------------------------------------------------------------
# Interfaz
# ---------------------------------------------------------------------------
_inicializar_estado()

st.title("Ruta Segura")
st.caption(
    "Asistente del centro de coordinación comunitaria del Valle de los Chillos"
)
st.warning(AVISO_ACADEMICO)

with st.sidebar:
    st.header("Sesión")
    st.caption(f"`{st.session_state.thread_id}`")
    if st.button("Nueva conversación", use_container_width=True):
        _nueva_conversacion()
        st.rerun()

    st.divider()
    st.subheader("Lista manuscrita")
    subida = st.file_uploader(
        "Sube una foto PNG o JPG de la lista de brigada",
        type=sorted(ext.lstrip(".") for ext in (".png", ".jpg", ".jpeg")),
    )
    if subida is not None:
        firma = hashlib.sha256(subida.getvalue()).hexdigest()
        if st.session_state.get("upload_firma") != firma:
            try:
                ruta = guardar_imagen_subida(
                    subida.name,
                    subida.getvalue(),
                    st.session_state.thread_id,
                )
            except (OSError, ValueError) as exc:
                st.error(f"No se pudo guardar la imagen: {exc}")
            else:
                st.session_state.upload_firma = firma
                st.session_state.imagen_adjunta = ruta.name
                st.success(f"Imagen lista: `{ruta.name}`")

    if st.session_state.imagen_adjunta:
        st.info(f"Adjunta: `{st.session_state.imagen_adjunta}`")
        if st.button("Analizar esta lista", use_container_width=True):
            st.session_state.pending_prompt = (
                "Lee la lista manuscrita "
                f"'{st.session_state.imagen_adjunta}' con leer_lista_brigada, "
                "muéstrame los registros detectados y pásalos a ruta_brigada."
            )
            st.rerun()

    st.divider()
    st.subheader("Cupos")
    st.caption(
        "Los cupos son compartidos por todas las sesiones y persisten en "
        "`salidas/estado_cupos.json`."
    )
    if st.button("Reiniciar cupos", use_container_width=True):
        SafePointRegistry.instancia().reiniciar_cupos()
        st.toast("Cupos reiniciados a la capacidad de las fichas.")
    if st.button("Reiniciar asistente", use_container_width=True):
        obtener_agente.clear()
        _nueva_conversacion()
        st.rerun()

try:
    obtener_api_key()
except ConfiguracionError as exc:
    st.error(str(exc))
    st.stop()

with st.spinner("Preparando el asistente..."):
    try:
        agente = obtener_agente()
    except Exception as exc:
        st.error(f"No se pudo iniciar el asistente: {exc}")
        st.stop()

for mensaje in st.session_state.mensajes:
    with st.chat_message(mensaje["role"]):
        st.markdown(mensaje["content"])

pendiente = st.session_state.pop("pending_prompt", None)
entrada = st.chat_input("Escribe tu consulta...")
texto = entrada or pendiente
if texto:
    _procesar_turno(agente, texto)

if st.session_state.ultimo_mapa:
    st.divider()
    st.subheader("Mapa de la última ruta")
    st.caption(f"`{st.session_state.ultimo_mapa}`")
    try:
        html = leer_mapa_html(st.session_state.ultimo_mapa)
    except (OSError, ValueError) as exc:
        st.error(f"No se pudo abrir el mapa: {exc}")
    else:
        components.html(html, height=640, scrolling=True)
        st.download_button(
            "Descargar mapa HTML",
            data=html,
            file_name=Path(st.session_state.ultimo_mapa).name,
            mime="text/html",
        )
