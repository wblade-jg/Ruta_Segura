"""Interfaz Streamlit de Ruta Segura.

La interfaz es una capa fina de presentación: el agente, las tools y la
memoria viven en ``asistente/``. Aquí se gestionan la sesión, el cargador de
lista manuscrita, la visualización estructurada de respuestas y el visor del
mapa generado.

Uso::

    streamlit run app.py
"""

from __future__ import annotations

import hashlib
from typing import Any

import streamlit as st

from asistente.telemetria import (
    contexto_traza,
    iniciar_phoenix,
    nuevo_turno_id,
    phoenix_activo,
    registrar_metadata_span,
)

# El orden importa: registrar la instrumentación antes de importar el
# orquestador para que OpenInference envuelva el agente y las tools.
iniciar_phoenix()

from asistente.config import (  # noqa: E402
    AVISO_ACADEMICO,
    ConfiguracionError,
    obtener_api_key,
    phoenix_endpoint,
)
from asistente.costos import (  # noqa: E402
    acumular_costo,
    costo_inicial,
    resumen_costo_turno,
)
from asistente.orquestador import (  # noqa: E402
    crear_orquestador,
    enviar_mensaje,
    garantizar_aviso,
    nuevo_thread_id,
)
from asistente.seguridad import detectar_inyeccion  # noqa: E402
from asistente.ui import (  # noqa: E402
    extraer_eventos_turno,
    extraer_mapa_turno,
    guardar_imagen_subida,
    leer_imagen_bytes,
    ocultar_referencias_mapa,
    resumen_cupos_seguro,
    ultima_respuesta,
)
from asistente.ui_components import (  # noqa: E402
    inyectar_estilos,
    renderizar_cabecera,
    renderizar_estado_carga,
    renderizar_estado_vacio,
    renderizar_identidad_sidebar,
    renderizar_panel_mapa,
    renderizar_resumen_cupos,
    renderizar_tarjetas_turno,
)
from ruta_segura.core import SafePointRegistry  # noqa: E402

st.set_page_config(
    page_title="Ruta Segura",
    page_icon="🛡️",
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
    st.session_state.setdefault("uploader_key", 0)
    st.session_state.setdefault("costo_total", costo_inicial())
    st.session_state.setdefault("ultimo_costo", None)
    st.session_state.setdefault("ultima_inyeccion", None)


def _nueva_conversacion() -> None:
    st.session_state.thread_id = nuevo_thread_id()
    st.session_state.mensajes = []
    st.session_state.ultimo_mapa = None
    st.session_state.imagen_adjunta = None
    st.session_state.pop("upload_firma", None)
    st.session_state.pop("pending_prompt", None)
    st.session_state.uploader_key = int(st.session_state.get("uploader_key", 0)) + 1
    st.session_state.costo_total = costo_inicial()
    st.session_state.ultimo_costo = None
    st.session_state.ultima_inyeccion = None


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

    deteccion = detectar_inyeccion(texto)
    turno_id = nuevo_turno_id()
    st.session_state.ultima_inyeccion = deteccion

    with st.chat_message("assistant"):
        with st.spinner("Consultando rutas seguras, normativa y lugares..."):
            with contexto_traza(
                st.session_state.thread_id,
                turno_id,
                metadata={"posible_inyeccion": deteccion["posible_inyeccion"]},
                tags=deteccion["etiquetas"],
            ):
                try:
                    resultado = enviar_mensaje(
                        agente, texto, st.session_state.thread_id
                    )
                except Exception as exc:  # red, API o error del proveedor
                    if (
                        st.session_state.mensajes
                        and st.session_state.mensajes[-1].get("role") == "user"
                        and st.session_state.mensajes[-1].get("content") == texto
                    ):
                        st.session_state.mensajes.pop()
                    st.error(
                        "No se pudo consultar al modelo. Revisa tu conexión y tu "
                        f"GOOGLE_API_KEY.\n\nDetalle: {exc}"
                    )
                    return

                mensajes = (
                    resultado.get("messages", [])
                    if isinstance(resultado, dict)
                    else getattr(resultado, "messages", [])
                )
                costo_turno = resumen_costo_turno(mensajes, solo_ultimo_turno=True)
                registrar_metadata_span(
                    {
                        "ruta_segura.costo_usd": costo_turno["costo_usd"],
                        "ruta_segura.tokens_entrada": costo_turno["input_tokens"],
                        "ruta_segura.tokens_salida": costo_turno["output_tokens"],
                        "ruta_segura.posible_inyeccion": deteccion["posible_inyeccion"],
                    }
                )

            respuesta = garantizar_aviso(
                ocultar_referencias_mapa(ultima_respuesta(resultado))
                or "(sin respuesta)"
            )

        st.session_state.ultimo_costo = costo_turno
        st.session_state.costo_total = acumular_costo(
            st.session_state.get("costo_total"), costo_turno
        )

        eventos = extraer_eventos_turno(mensajes)
        mapa = extraer_mapa_turno(mensajes)
        if mapa:
            st.session_state.ultimo_mapa = mapa

        st.markdown(respuesta)
        msg_idx = len(st.session_state.mensajes)
        renderizar_tarjetas_turno(
            eventos,
            msg_idx=msg_idx,
            es_ultimo=True,
        )

    st.session_state.mensajes.append(
        {
            "role": "assistant",
            "content": respuesta,
            "eventos": eventos,
        }
    )

    hay_registro = any(e.get("tipo") == "registro_confirmado" for e in eventos)
    if mapa or hay_registro or len(st.session_state.mensajes) <= 2:
        st.rerun()


def _renderizar_historial() -> None:
    """Renderiza mensajes guardados y tarjetas interactivas de cada turno."""
    mensajes = st.session_state.mensajes
    total = len(mensajes)
    for idx, mensaje in enumerate(mensajes):
        rol = mensaje.get("role", "assistant")
        with st.chat_message(rol):
            contenido = mensaje.get("content", "")
            st.markdown(
                ocultar_referencias_mapa(contenido) if rol == "assistant" else contenido
            )
            if rol == "assistant":
                elegido = renderizar_tarjetas_turno(
                    mensaje.get("eventos") or [],
                    msg_idx=idx,
                    es_ultimo=(idx == total - 1),
                )
                if elegido:
                    st.session_state.pending_prompt = elegido
                    st.rerun()


def _renderizar_sidebar() -> None:
    """Construye la barra lateral con jerarquía SaaS."""
    with st.sidebar:
        renderizar_identidad_sidebar(st.session_state.thread_id)

        if st.button(
            "Nueva conversación",
            type="primary",
            use_container_width=True,
        ):
            _nueva_conversacion()
            st.rerun()

        st.markdown(
            """
            <div class="rs-side-section">
              <div class="rs-side-label">
                <span>Lista manuscrita</span>
                <span class="rs-format-tag">PNG · JPG · JPEG</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        subida = st.file_uploader(
            "Cargar fotografía de lista de brigada",
            type=sorted(ext.lstrip(".") for ext in (".png", ".jpg", ".jpeg")),
            key=f"uploader_{st.session_state.get('uploader_key', 0)}",
            label_visibility="collapsed",
            help="Formatos permitidos: PNG, JPG o JPEG.",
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

        imagen_bytes = (
            leer_imagen_bytes(st.session_state.imagen_adjunta)
            if st.session_state.imagen_adjunta
            else None
        )
        renderizar_estado_carga(st.session_state.imagen_adjunta, imagen_bytes)

        if st.session_state.imagen_adjunta:
            if st.button(
                "Analizar esta lista",
                type="primary",
                use_container_width=True,
            ):
                st.session_state.pending_prompt = (
                    "Lee la lista manuscrita "
                    f"'{st.session_state.imagen_adjunta}' con leer_lista_brigada y "
                    "muéstrame los registros detectados. Si la lectura es válida, "
                    "no faltan datos obligatorios y se conoce el vehículo, pásalos "
                    "a ruta_brigada; de lo contrario, indícame qué datos faltan."
                )
                st.rerun()

        st.markdown(
            """
            <div class="rs-side-section">
              <div class="rs-side-label">
                <span>Control del simulacro</span>
                <span class="rs-format-tag">Cupos globales</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        try:
            registro = SafePointRegistry.instancia()
        except Exception:
            registro = None
        renderizar_resumen_cupos(resumen_cupos_seguro(registro))

        if st.button("Reiniciar cupos", use_container_width=True):
            SafePointRegistry.instancia().reiniciar_cupos()
            st.toast("Cupos reiniciados a la capacidad de las fichas.")
            st.rerun()
        if st.button("Reiniciar asistente", use_container_width=True):
            obtener_agente.clear()
            _nueva_conversacion()
            st.rerun()

        # --- Observabilidad (Práctica 7, opcional) ---
        activo_phoenix = phoenix_activo()
        estado_tag = "Phoenix activo" if activo_phoenix else "Solo local"
        st.markdown(
            f"""
            <div class="rs-side-section">
              <div class="rs-side-label">
                <span>Observabilidad</span>
                <span class="rs-format-tag">{estado_tag}</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        acum = st.session_state.get("costo_total") or costo_inicial()
        ultimo = st.session_state.get("ultimo_costo")
        col_tok, col_usd = st.columns(2)
        col_tok.metric("Tokens hilo", f"{acum['total_tokens']:,}")
        col_usd.metric("Costo est.", acum["costo_texto"])
        if ultimo:
            st.caption(
                f"Último turno: {ultimo['input_tokens']:,} in / "
                f"{ultimo['output_tokens']:,} out · {ultimo['costo_texto']}"
            )
        if activo_phoenix:
            st.caption(f"Trazas en Phoenix: `{phoenix_endpoint()}`")


# ---------------------------------------------------------------------------
# Interfaz principal
# ---------------------------------------------------------------------------
_inicializar_estado()
inyectar_estilos()
_renderizar_sidebar()

error_config: ConfiguracionError | None = None
try:
    obtener_api_key()
except ConfiguracionError as exc:
    error_config = exc

if error_config is not None:
    renderizar_cabecera(estado="warn", etiqueta_estado="Configuración pendiente")
else:
    renderizar_cabecera(estado="ok", etiqueta_estado="Asistente operativo · Memoria activa")

st.warning(AVISO_ACADEMICO)

if error_config is not None:
    st.error(str(error_config))
    st.stop()

with st.spinner("Preparando el asistente..."):
    try:
        agente = obtener_agente()
    except Exception as exc:
        st.error(f"No se pudo iniciar el asistente: {exc}")
        st.stop()

pendiente = st.session_state.pop("pending_prompt", None)

if st.session_state.ultimo_mapa:
    col_chat, col_mapa = st.columns([1.22, 1], gap="large")
    with col_chat:
        if not st.session_state.mensajes:
            sugerido = renderizar_estado_vacio()
            if sugerido:
                st.session_state.pending_prompt = sugerido
                st.rerun()
        else:
            _renderizar_historial()
    with col_mapa:
        renderizar_panel_mapa(st.session_state.ultimo_mapa)
else:
    col_chat = st.container()
    with col_chat:
        if not st.session_state.mensajes:
            sugerido = renderizar_estado_vacio()
            if sugerido:
                st.session_state.pending_prompt = sugerido
                st.rerun()
        else:
            _renderizar_historial()

entrada = st.chat_input(
    "Escribe tu consulta sobre rutas, puntos seguros, protocolo o registro..."
)
texto = entrada or pendiente
if texto:
    with col_chat:
        _procesar_turno(agente, texto)
