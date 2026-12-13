"""Telemetría opcional con Arize Phoenix y OpenInference.

Este módulo es estrictamente no bloqueante: si ``PHOENIX_ENABLED`` no está
activo, si faltan las dependencias de ``requirements-observabilidad.txt`` o si
Phoenix no responde, todas las funciones se comportan como no-op sin afectar
la conversación ni los tests offline.
"""

from __future__ import annotations

import logging
import threading
import uuid
from contextlib import ExitStack, contextmanager
from typing import Any, Iterator, Sequence
from urllib.parse import urlparse

from .config import (
    get_phoenix_api_key,
    get_phoenix_endpoint,
    get_phoenix_project,
    is_phoenix_enabled,
)

LOGGER = logging.getLogger(__name__)

_LOCK = threading.Lock()
_INITIALIZED = False
_ACTIVE = False
_WARNING_EMITTED = False


def _warn_once(message: str, *args: Any) -> None:
    """Emite una advertencia de log una única vez por proceso."""
    global _WARNING_EMITTED
    if not _WARNING_EMITTED:
        _WARNING_EMITTED = True
        LOGGER.warning(message, *args)


def normalize_otlp_endpoint(endpoint: str) -> tuple[str, str]:
    """Determina endpoint OTLP y protocolo (``http/protobuf`` o ``grpc``).

    Phoenix expone UI + OTLP HTTP en ``:6006/v1/traces`` y OTLP gRPC en
    ``:4317``. Si el usuario pasa el origen base ``http://localhost:6006``,
    ``phoenix.otel.register`` inferiría gRPC sobre el puerto 6006; aquí lo
    normalizamos a ``/v1/traces`` con ``http/protobuf``.
    """
    clean = (endpoint or "").strip().rstrip("/")
    parsed = urlparse(clean)
    port = parsed.port
    path = parsed.path or ""

    if port == 4317:
        return clean, "grpc"
    if not path or path == "/":
        return f"{clean}/v1/traces", "http/protobuf"
    return clean, "http/protobuf"


def init_phoenix(*, force: bool = False) -> bool:
    """Inicializa la instrumentación OTel/OpenInference de forma idempotente.

    Debe llamarse antes de importar o crear el orquestador para que
    ``openinference-instrumentation-langchain`` envuelva el agente y las tools.

    Returns:
        ``True`` si Phoenix quedó activo; ``False`` si está desactivado o no
        disponible.
    """
    global _INITIALIZED, _ACTIVE

    with _LOCK:
        if _INITIALIZED and not force:
            return _ACTIVE

        if not is_phoenix_enabled():
            _INITIALIZED = True
            _ACTIVE = False
            return False

        try:
            from phoenix.otel import register
        except ImportError as exc:
            _INITIALIZED = True
            _ACTIVE = False
            _warn_once(
                "PHOENIX_ENABLED está activo pero faltan dependencias de "
                "observabilidad (%s). Instala requirements-observabilidad.txt.",
                exc,
            )
            return False

        base_endpoint = get_phoenix_endpoint()
        otlp_endpoint, protocol = normalize_otlp_endpoint(base_endpoint)
        project = get_phoenix_project()
        api_key = get_phoenix_api_key()

        kwargs: dict[str, Any] = {
            "project_name": project,
            "endpoint": otlp_endpoint,
            "protocol": protocol,
            "auto_instrument": True,
            "verbose": False,
        }
        if api_key:
            kwargs["api_key"] = api_key

        try:
            register(**kwargs)
        except Exception as exc:
            _INITIALIZED = True
            _ACTIVE = False
            _warn_once(
                "No se pudo inicializar telemetría de Phoenix (%s): %s. "
                "El asistente continuará sin trazas.",
                otlp_endpoint,
                exc,
            )
            return False

        _INITIALIZED = True
        _ACTIVE = True
        return True


def is_phoenix_active() -> bool:
    """Indica si la telemetría de Phoenix se inicializó correctamente."""
    return _ACTIVE


def new_turn_id() -> str:
    """Genera un identificador corto para correlacionar un turno en Phoenix."""
    return f"turn-{uuid.uuid4().hex[:10]}"


def reset_telemetry_state() -> None:
    """Reinicia el estado interno de inicialización (uso exclusivo en tests)."""
    global _INITIALIZED, _ACTIVE, _WARNING_EMITTED
    with _LOCK:
        _INITIALIZED = False
        _ACTIVE = False
        _WARNING_EMITTED = False


@contextmanager
def trace_context(
    thread_id: str,
    turn_id: str | None = None,
    *,
    metadata: dict[str, Any] | None = None,
    tags: Sequence[str] | None = None,
) -> Iterator[dict[str, Any]]:
    """Asocia ``session_id`` (``thread_id``), ``turn_id`` y tags al turno.

    Es un no-op seguro cuando Phoenix está apagado o faltan los paquetes de
    OpenInference. Devuelve el diccionario de contexto efectivo.
    """
    tid = turn_id or new_turn_id()
    meta: dict[str, Any] = {"turn_id": tid}
    if metadata:
        for key, value in metadata.items():
            if value is not None:
                meta[str(key)] = value
    tag_list = [str(tag) for tag in (tags or ()) if str(tag).strip()]
    summary = {
        "active": _ACTIVE,
        "thread_id": thread_id,
        "turn_id": tid,
        "metadata": meta,
        "tags": tag_list,
    }

    if not _ACTIVE:
        yield summary
        return

    try:
        from openinference.instrumentation import (
            using_metadata,
            using_session,
            using_tags,
        )
    except ImportError:
        yield summary
        return

    with ExitStack() as stack:
        try:
            stack.enter_context(using_session(thread_id))
            stack.enter_context(using_metadata(meta))
            if tag_list:
                stack.enter_context(using_tags(tag_list))
        except Exception as exc:
            _warn_once(
                "No se pudo adjuntar contexto OpenInference al turno: %s", exc
            )
        try:
            from opentelemetry import trace

            tracer = trace.get_tracer("ruta_segura")
            span = stack.enter_context(
                tracer.start_as_current_span("ruta_segura.turn")
            )
            span.set_attribute("openinference.span.kind", "CHAIN")
            span.set_attribute("session.id", thread_id)
            span.set_attribute("ruta_segura.turn_id", tid)
            for key, value in meta.items():
                if isinstance(value, (bool, int, float, str)):
                    span.set_attribute(f"ruta_segura.{key}", value)
        except Exception:
            pass
        yield summary


def record_span_metadata(attributes: dict[str, Any]) -> None:
    """Registra atributos escalares en el span OTel activo (no-op si no hay)."""
    if not _ACTIVE or not attributes:
        return
    try:
        from opentelemetry import trace
    except ImportError:
        return

    try:
        span = trace.get_current_span()
        if span is None or not span.is_recording():
            return
        for key, value in attributes.items():
            if value is None:
                continue
            if isinstance(value, (bool, int, float, str)):
                span.set_attribute(str(key), value)
            else:
                span.set_attribute(str(key), str(value))
    except Exception:
        return


__all__ = [
    "init_phoenix",
    "is_phoenix_active",
    "new_turn_id",
    "normalize_otlp_endpoint",
    "record_span_metadata",
    "reset_telemetry_state",
    "trace_context",
]
