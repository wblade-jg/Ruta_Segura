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

from asistente.telemetry import (
    init_phoenix,
    is_phoenix_active,
    new_turn_id,
    record_span_metadata,
    trace_context,
)

# El orden importa: registrar la instrumentación antes de importar el
# orquestador para que OpenInference envuelva el agente y las tools.
init_phoenix()

from asistente.config import (  # noqa: E402
    ACADEMIC_NOTICE,
    ConfigurationError,
    get_api_key,
    get_phoenix_endpoint,
)
from asistente.costs import (  # noqa: E402
    accumulate_cost,
    initial_cost,
    summarize_turn_cost,
)
from asistente.orchestrator import (  # noqa: E402
    create_orchestrator,
    ensure_academic_notice,
    new_thread_id,
    send_message,
)
from asistente.security import detect_injection  # noqa: E402
from asistente.ui import (  # noqa: E402
    clean_chat_html,
    extract_turn_events,
    extract_turn_map_path,
    get_last_response,
    get_safe_capacity_summary,
    hide_map_references,
    read_image_bytes,
    save_uploaded_image,
)
from asistente.ui_components import (  # noqa: E402
    inject_styles,
    render_capacity_summary,
    render_empty_state,
    render_header,
    render_map_panel,
    render_sidebar_identity,
    render_turn_cards,
    render_upload_status,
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
def get_agent() -> Any:
    """Crea el orquestador una sola vez por proceso del servidor."""
    return create_orchestrator()


def _initialize_state() -> None:
    """Inicializa las claves requeridas en ``st.session_state``."""
    st.session_state.setdefault("thread_id", new_thread_id())
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("latest_map_path", None)
    st.session_state.setdefault("attached_image", None)
    st.session_state.setdefault("uploader_key", 0)
    st.session_state.setdefault("total_cost", initial_cost())
    st.session_state.setdefault("last_cost", None)
    st.session_state.setdefault("last_injection", None)


def _reset_conversation() -> None:
    """Reinicia el estado de la conversación actual y genera un nuevo hilo."""
    st.session_state.thread_id = new_thread_id()
    st.session_state.messages = []
    st.session_state.latest_map_path = None
    st.session_state.attached_image = None
    st.session_state.pop("upload_signature", None)
    st.session_state.pop("pending_prompt", None)
    st.session_state.uploader_key = int(st.session_state.get("uploader_key", 0)) + 1
    st.session_state.total_cost = initial_cost()
    st.session_state.last_cost = None
    st.session_state.last_injection = None


# ---------------------------------------------------------------------------
# Turno de conversación
# ---------------------------------------------------------------------------
def _process_turn(agent: Any, text: str) -> None:
    """Procesa un turno del usuario, ejecuta el agente y renderiza la respuesta."""
    clean_text = (text or "").strip()
    if not clean_text:
        return

    st.session_state.messages.append({"role": "user", "content": clean_text})
    with st.chat_message("user"):
        st.markdown(clean_text)

    injection_result = detect_injection(clean_text)
    turn_id = new_turn_id()
    st.session_state.last_injection = injection_result

    with st.chat_message("assistant"):
        with st.spinner("Consultando rutas seguras, normativa y lugares..."):
            with trace_context(
                st.session_state.thread_id,
                turn_id,
                metadata={"possible_injection": injection_result["possible_injection"]},
                tags=injection_result["tags"],
            ):
                try:
                    result = send_message(
                        agent, clean_text, st.session_state.thread_id
                    )
                except Exception as exc:  # red, API o error del proveedor
                    if (
                        st.session_state.messages
                        and st.session_state.messages[-1].get("role") == "user"
                        and st.session_state.messages[-1].get("content") == clean_text
                    ):
                        st.session_state.messages.pop()
                    st.error(
                        "No se pudo consultar al modelo. Revisa tu conexión y tu "
                        f"GOOGLE_API_KEY.\n\nDetalle: {exc}"
                    )
                    return

                messages = (
                    result.get("messages", [])
                    if isinstance(result, dict)
                    else getattr(result, "messages", [])
                )
                turn_cost = summarize_turn_cost(messages, last_turn_only=True)
                record_span_metadata(
                    {
                        "ruta_segura.cost_usd": turn_cost["cost_usd"],
                        "ruta_segura.input_tokens": turn_cost["input_tokens"],
                        "ruta_segura.output_tokens": turn_cost["output_tokens"],
                        "ruta_segura.possible_injection": injection_result["possible_injection"],
                    }
                )

            response_text = ensure_academic_notice(
                get_last_response(result) or "(sin respuesta)"
            )

        st.session_state.last_cost = turn_cost
        st.session_state.total_cost = accumulate_cost(
            st.session_state.get("total_cost"), turn_cost
        )

        events = extract_turn_events(messages)
        map_path = extract_turn_map_path(messages)
        if map_path:
            st.session_state.latest_map_path = map_path

        st.markdown(clean_chat_html(hide_map_references(response_text)))
        msg_idx = len(st.session_state.messages)
        render_turn_cards(
            events,
            msg_idx=msg_idx,
            is_last=True,
        )

    st.session_state.messages.append(
        {
            "role": "assistant",
            "content": response_text,
            "events": events,
        }
    )

    has_registration = any(
        event.get("type") == "registration_confirmed" for event in events
    )
    if map_path or has_registration or len(st.session_state.messages) <= 2:
        st.rerun()


def _render_history() -> None:
    """Renderiza mensajes guardados y tarjetas interactivas de cada turno."""
    messages = st.session_state.messages
    total = len(messages)
    for idx, message in enumerate(messages):
        role = message.get("role", "assistant")
        with st.chat_message(role):
            content = message.get("content", "")
            st.markdown(
                clean_chat_html(hide_map_references(content))
                if role == "assistant"
                else content
            )
            if role == "assistant":
                selected_prompt = render_turn_cards(
                    message.get("events") or [],
                    msg_idx=idx,
                    is_last=(idx == total - 1),
                )
                if selected_prompt:
                    st.session_state.pending_prompt = selected_prompt
                    st.rerun()


def _render_sidebar() -> None:
    """Construye la barra lateral con controles de sesión, carga y cupos."""
    with st.sidebar:
        render_sidebar_identity(st.session_state.thread_id)

        if st.button(
            "Nueva conversación",
            type="primary",
            use_container_width=True,
        ):
            _reset_conversation()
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

        uploaded_file = st.file_uploader(
            "Cargar fotografía de lista de brigada",
            type=sorted(ext.lstrip(".") for ext in (".png", ".jpg", ".jpeg")),
            key=f"uploader_{st.session_state.get('uploader_key', 0)}",
            label_visibility="collapsed",
            help="Formatos permitidos: PNG, JPG o JPEG.",
        )
        if uploaded_file is not None:
            file_hash = hashlib.sha256(uploaded_file.getvalue()).hexdigest()
            if st.session_state.get("upload_signature") != file_hash:
                try:
                    saved_path = save_uploaded_image(
                        uploaded_file.name,
                        uploaded_file.getvalue(),
                        st.session_state.thread_id,
                    )
                except (OSError, ValueError) as exc:
                    st.error(f"No se pudo guardar la imagen: {exc}")
                else:
                    st.session_state.upload_signature = file_hash
                    st.session_state.attached_image = saved_path.name

        image_bytes = (
            read_image_bytes(st.session_state.attached_image)
            if st.session_state.attached_image
            else None
        )
        render_upload_status(st.session_state.attached_image, image_bytes)

        if st.session_state.attached_image:
            if st.button(
                "Analizar esta lista",
                type="primary",
                use_container_width=True,
            ):
                st.session_state.pending_prompt = (
                    "Lee la lista manuscrita "
                    f"'{st.session_state.attached_image}' con leer_lista_brigada y "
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
            registry = SafePointRegistry.instance()
        except Exception:
            registry = None
        render_capacity_summary(get_safe_capacity_summary(registry))

        if st.button("Reiniciar cupos", use_container_width=True):
            SafePointRegistry.instance().reset_capacities()
            st.toast("Cupos reiniciados a la capacidad de las fichas.")
            st.rerun()
        if st.button("Reiniciar asistente", use_container_width=True):
            get_agent.clear()
            _reset_conversation()
            st.rerun()

        # --- Observabilidad (Práctica 7, opcional) ---
        phoenix_active = is_phoenix_active()
        status_tag = "Phoenix activo" if phoenix_active else "Solo local"
        st.markdown(
            f"""
            <div class="rs-side-section">
              <div class="rs-side-label">
                <span>Observabilidad</span>
                <span class="rs-format-tag">{status_tag}</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        accumulated_cost = st.session_state.get("total_cost") or initial_cost()
        last_cost = st.session_state.get("last_cost")
        tokens_col, cost_col = st.columns(2)
        tokens_col.metric("Tokens hilo", f"{accumulated_cost['total_tokens']:,}")
        cost_col.metric("Costo est.", accumulated_cost["cost_text"])
        if last_cost:
            st.caption(
                f"Último turno: {last_cost['input_tokens']:,} in / "
                f"{last_cost['output_tokens']:,} out · {last_cost['cost_text']}"
            )
        if phoenix_active:
            st.caption(f"Trazas en Phoenix: `{get_phoenix_endpoint()}`")


# ---------------------------------------------------------------------------
# Interfaz principal
# ---------------------------------------------------------------------------
_initialize_state()
inject_styles()
_render_sidebar()

config_error: ConfigurationError | None = None
try:
    get_api_key()
except ConfigurationError as exc:
    config_error = exc

if config_error is not None:
    render_header(status="warn", status_label="Configuración pendiente")
else:
    render_header(status="ok", status_label="Asistente operativo · Memoria activa")

st.warning(ACADEMIC_NOTICE)

if config_error is not None:
    st.error(str(config_error))
    st.stop()

with st.spinner("Preparando el asistente..."):
    try:
        agent = get_agent()
    except Exception as exc:
        st.error(f"No se pudo iniciar el asistente: {exc}")
        st.stop()

pending_prompt = st.session_state.pop("pending_prompt", None)

if st.session_state.latest_map_path:
    chat_col, map_col = st.columns([1.22, 1], gap="large")
    with chat_col:
        if not st.session_state.messages:
            suggested_prompt = render_empty_state()
            if suggested_prompt:
                st.session_state.pending_prompt = suggested_prompt
                st.rerun()
        else:
            _render_history()
    with map_col:
        render_map_panel(st.session_state.latest_map_path)
else:
    chat_col = st.container()
    with chat_col:
        if not st.session_state.messages:
            suggested_prompt = render_empty_state()
            if suggested_prompt:
                st.session_state.pending_prompt = suggested_prompt
                st.rerun()
        else:
            _render_history()

user_input = st.chat_input(
    "Escribe tu consulta sobre rutas, puntos seguros, protocolo o registro..."
)
prompt_text = user_input or pending_prompt
if prompt_text:
    with chat_col:
        _process_turn(agent, prompt_text)
