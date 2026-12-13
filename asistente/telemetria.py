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
    phoenix_api_key,
    phoenix_endpoint,
    phoenix_habilitado,
    phoenix_project,
)

LOGGER = logging.getLogger(__name__)

_LOCK = threading.Lock()
_INICIALIZADO = False
_ACTIVO = False
_AVISO_EMITIDO = False


def _advertir_una_vez(mensaje: str, *args: Any) -> None:
    global _AVISO_EMITIDO
    if not _AVISO_EMITIDO:
        _AVISO_EMITIDO = True
        LOGGER.warning(mensaje, *args)


def normalizar_endpoint_otlp(endpoint: str) -> tuple[str, str]:
    """Determina endpoint OTLP y protocolo (``http/protobuf`` o ``grpc``).

    Phoenix expone UI + OTLP HTTP en ``:6006/v1/traces`` y OTLP gRPC en
    ``:4317``. Si el usuario pasa el origen base ``http://localhost:6006``,
    ``phoenix.otel.register`` inferiría gRPC sobre el puerto 6006; aquí lo
    normalizamos a ``/v1/traces`` con ``http/protobuf``.
    """
    limpio = (endpoint or "").strip().rstrip("/")
    parsed = urlparse(limpio)
    puerto = parsed.port
    ruta = parsed.path or ""

    if puerto == 4317:
        return limpio, "grpc"
    if not ruta or ruta == "/":
        return f"{limpio}/v1/traces", "http/protobuf"
    return limpio, "http/protobuf"


def iniciar_phoenix(*, forzar: bool = False) -> bool:
    """Inicializa la instrumentación OTel/OpenInference de forma idempotente.

    Debe llamarse antes de importar o crear el orquestador para que
    ``openinference-instrumentation-langchain`` envuelva el agente y las tools.

    Returns:
        ``True`` si Phoenix quedó activo; ``False`` si está desactivado o no
        disponible.
    """
    global _INICIALIZADO, _ACTIVO

    with _LOCK:
        if _INICIALIZADO and not forzar:
            return _ACTIVO

        if not phoenix_habilitado():
            _INICIALIZADO = True
            _ACTIVO = False
            return False

        try:
            from phoenix.otel import register
        except ImportError as exc:
            _INICIALIZADO = True
            _ACTIVO = False
            _advertir_una_vez(
                "PHOENIX_ENABLED está activo pero faltan dependencias de "
                "observabilidad (%s). Instala requirements-observabilidad.txt.",
                exc,
            )
            return False

        endpoint_base = phoenix_endpoint()
        endpoint_otlp, protocolo = normalizar_endpoint_otlp(endpoint_base)
        proyecto = phoenix_project()
        api_key = phoenix_api_key()

        kwargs: dict[str, Any] = {
            "project_name": proyecto,
            "endpoint": endpoint_otlp,
            "protocol": protocolo,
            "auto_instrument": True,
            "verbose": False,
        }
        if api_key:
            kwargs["api_key"] = api_key

        try:
            register(**kwargs)
        except Exception as exc:
            _INICIALIZADO = True
            _ACTIVO = False
            _advertir_una_vez(
                "No se pudo inicializar telemetría de Phoenix (%s): %s. "
                "El asistente continuará sin trazas.",
                endpoint_otlp,
                exc,
            )
            return False

        _INICIALIZADO = True
        _ACTIVO = True
        return True


def phoenix_activo() -> bool:
    """Indica si la telemetría de Phoenix se inicializó correctamente."""
    return _ACTIVO


def nuevo_turno_id() -> str:
    """Genera un identificador corto para correlacionar un turno en Phoenix."""
    return f"turno-{uuid.uuid4().hex[:10]}"


def reiniciar_estado_telemetria() -> None:
    """Reinicia el estado interno de inicialización (uso exclusivo en tests)."""
    global _INICIALIZADO, _ACTIVO, _AVISO_EMITIDO
    with _LOCK:
        _INICIALIZADO = False
        _ACTIVO = False
        _AVISO_EMITIDO = False


@contextmanager
def contexto_traza(
    thread_id: str,
    turno_id: str | None = None,
    *,
    metadata: dict[str, Any] | None = None,
    tags: Sequence[str] | None = None,
) -> Iterator[dict[str, Any]]:
    """Asocia ``session_id`` (``thread_id``), ``turno_id`` y tags al turno.

    Es un no-op seguro cuando Phoenix está apagado o faltan los paquetes de
    OpenInference. Devuelve el diccionario de contexto efectivo.
    """
    tid = turno_id or nuevo_turno_id()
    meta: dict[str, Any] = {"turno_id": tid}
    if metadata:
        for clave, valor in metadata.items():
            if valor is not None:
                meta[str(clave)] = valor
    lista_tags = [str(t) for t in (tags or ()) if str(t).strip()]
    resumen = {
        "activo": _ACTIVO,
        "thread_id": thread_id,
        "turno_id": tid,
        "metadata": meta,
        "tags": lista_tags,
    }

    if not _ACTIVO:
        yield resumen
        return

    try:
        from openinference.instrumentation import (
            using_metadata,
            using_session,
            using_tags,
        )
    except ImportError:
        yield resumen
        return

    with ExitStack() as stack:
        try:
            stack.enter_context(using_session(thread_id))
            stack.enter_context(using_metadata(meta))
            if lista_tags:
                stack.enter_context(using_tags(lista_tags))
        except Exception as exc:
            _advertir_una_vez(
                "No se pudo adjuntar contexto OpenInference al turno: %s", exc
            )
        try:
            from opentelemetry import trace

            tracer = trace.get_tracer("ruta_segura")
            span = stack.enter_context(
                tracer.start_as_current_span("ruta_segura.turno")
            )
            span.set_attribute("openinference.span.kind", "CHAIN")
            span.set_attribute("session.id", thread_id)
            span.set_attribute("ruta_segura.turno_id", tid)
            for clave, valor in meta.items():
                if isinstance(valor, (bool, int, float, str)):
                    span.set_attribute(f"ruta_segura.{clave}", valor)
        except Exception:
            pass
        yield resumen


def registrar_metadata_span(atributos: dict[str, Any]) -> None:
    """Registra atributos escalares en el span OTel activo (no-op si no hay)."""
    if not _ACTIVO or not atributos:
        return
    try:
        from opentelemetry import trace
    except ImportError:
        return

    try:
        span = trace.get_current_span()
        if span is None or not span.is_recording():
            return
        for clave, valor in atributos.items():
            if valor is None:
                continue
            if isinstance(valor, (bool, int, float, str)):
                span.set_attribute(str(clave), valor)
            else:
                span.set_attribute(str(clave), str(valor))
    except Exception:
        return


__all__ = [
    "contexto_traza",
    "iniciar_phoenix",
    "normalizar_endpoint_otlp",
    "nuevo_turno_id",
    "phoenix_activo",
    "registrar_metadata_span",
    "reiniciar_estado_telemetria",
]
