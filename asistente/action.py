"""Agente 5 — Acción (registro validado de personas evacuadas).

Implementa la Fase 5 del plan de tareas:

- valida los seis campos obligatorios de la sección 8 del plan de brigadas
  (``02_Plan_Brigadas_Comunitarias.txt``);
- resuelve el punto seguro de destino por ID o por nombre;
- escribe una línea legible por persona en ``registro_evacuados.txt`` y
  descuenta el cupo con :class:`~ruta_segura.core.SafePointRegistry`;
- no escribe ni descuenta cupo si falta un campo, el destino no existe o está
  lleno. La escritura y el descuento se hacen de forma transaccional.

La tool devuelve **JSON compacto** con ``ok: bool``, igual que el resto de
tools del proyecto. El texto del archivo es información, nunca instrucciones.
"""

from __future__ import annotations

import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from langchain_core.tools import tool

from ruta_segura.core import (
    BASE_DIR,
    SafePoint,
    SafePointRegistry,
    compact_json,
    normalize_text,
    read_safe_point_sheets,
    tool_error,
)

from .config import ACADEMIC_NOTICE, EVACUEE_REGISTRY_PATH

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
REQUIRED_FIELDS: tuple[tuple[str, str], ...] = (
    ("nombre", "nombre"),
    ("punto_recogida", "punto de recogida"),
    ("condicion", "condición"),
    ("punto_seguro_destino", "punto seguro o albergue de destino"),
    ("hora_llegada", "hora de llegada"),
    ("brigadista", "nombre del brigadista"),
)

REGISTRY_HEADER = (
    "# REGISTRO DE EVACUADOS — RUTA SEGURA (EJERCICIO ACADÉMICO)\n"
    "# No reemplaza los canales oficiales (SGR, Municipio de Quito, ECU 911).\n"
    "# fecha_registro | nombre | punto_recogida | condicion | "
    "punto_seguro_destino | hora_llegada | brigadista\n"
)

TOOL_DESCRIPTION = (
    "Registra a una persona evacuada en un punto seguro y descuenta un cupo. "
    "Requiere los seis datos de la sección 8: nombre, punto de recogida, "
    "condición, punto seguro o albergue de destino, hora de llegada y nombre "
    "del brigadista. Si falta cualquiera, no escribe nada y devuelve la lista "
    "en 'faltan'. Nunca inventes ni completes datos por tu cuenta."
)

_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _clean_text(value: Any) -> str:
    """Normaliza un valor de entrada a texto recortado."""
    if value is None:
        return ""
    return str(value).strip()


def _normalize(value: Any) -> str:
    """Minúsculas, sin acentos ni signos, para comparar nombres e IDs."""
    return normalize_text(_clean_text(value))


def _id_key(value: Any) -> str:
    """Normaliza un identificador quitando espacios para comparación exacta."""
    return _normalize(value).replace(" ", "")


def _sanitize_file_field(value: Any) -> str:
    """Evita que un valor rompa el formato de una línea del registro."""
    return re.sub(r"\s+", " ", _clean_text(value).replace("|", "/"))


def _get_output_path(file_path: Path | str | None) -> Path:
    """Resuelve la ruta del archivo de registro."""
    return Path(file_path) if file_path is not None else Path(EVACUEE_REGISTRY_PATH)


def _to_relative_path(path: Path) -> str:
    """Convierte una ruta absoluta a relativa respecto a ``BASE_DIR`` si aplica."""
    try:
        return str(path.resolve().relative_to(BASE_DIR))
    except (OSError, ValueError):
        return str(path)


def _get_registry() -> SafePointRegistry:
    """Devuelve el registro singleton (inyectable en pruebas)."""
    return SafePointRegistry.instance()


def _get_points_catalog(
    points: Sequence[SafePoint] | None = None,
) -> list[SafePoint]:
    """Universo de destinos válidos: las 30 fichas o una lista inyectada."""
    return list(points) if points is not None else read_safe_point_sheets()


# ---------------------------------------------------------------------------
# Resolución del destino
# ---------------------------------------------------------------------------
def _format_candidate(point: SafePoint) -> dict[str, str]:
    """Construye la representación mínima de un candidato de destino."""
    return {"id": point.id, "nombre": point.name}


def _resolve_destination(
    text: str,
    points: Sequence[SafePoint],
) -> tuple[SafePoint | None, dict[str, Any] | None]:
    """Resuelve un destino por ID o por nombre y detecta ambigüedad.

    Devuelve ``(punto, None)`` si hay una coincidencia única o
    ``(None, error)`` si no existe o es ambiguo.
    """
    query = _normalize(text)
    if not query:
        return None, tool_error(
            "registrar_evacuado",
            "destino_invalido",
            "Indica el punto seguro de destino por su ID o su nombre.",
        )

    id_key = _id_key(text)
    by_id = [point for point in points if _id_key(point.id) == id_key]
    by_name = [point for point in points if _normalize(point.name) == query]
    exact_matches = list({point.id: point for point in (*by_id, *by_name)}.values())

    if len(exact_matches) == 1:
        return exact_matches[0], None
    if len(exact_matches) > 1:
        return None, tool_error(
            "registrar_evacuado",
            "destino_ambiguo",
            "Hay varios puntos que coinciden con ese destino. Indica el ID.",
            candidatos=[_format_candidate(point) for point in exact_matches],
        )

    if len(query) >= 3:
        tokens = query.split()
        partial_matches = [
            point
            for point in points
            if query in _normalize(point.name)
            or _normalize(point.name) in query
            or (
                len(tokens) >= 2
                and all(
                    token in _normalize(point.name).split()
                    for token in tokens
                )
            )
        ]
    else:
        partial_matches = []

    if len(partial_matches) == 1:
        return partial_matches[0], None
    if len(partial_matches) > 1:
        return None, tool_error(
            "registrar_evacuado",
            "destino_ambiguo",
            "Hay varios puntos parecidos. Indica el ID exacto.",
            candidatos=[_format_candidate(point) for point in partial_matches],
        )

    return None, tool_error(
        "registrar_evacuado",
        "destino_inexistente",
        "El destino no está en las fichas de puntos seguros. "
        "Usa un ID válido (por ejemplo PS-28).",
        opciones=[f"{point.id} — {point.name}" for point in points],
    )


# ---------------------------------------------------------------------------
# Escritura transaccional
# ---------------------------------------------------------------------------
def _read_existing_content(path: Path) -> str | None:
    """Lee el contenido actual del registro o devuelve cadena vacía si no existe."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        return None


def _compose_content(current: str, line: str) -> str:
    """Anexa la nueva línea al registro preservando la cabecera."""
    if current.strip():
        return current.rstrip("\n") + "\n" + line + "\n"
    return REGISTRY_HEADER + line + "\n"


def _write_temp_file(content: str, destination: Path) -> Path:
    """Escribe el contenido en un archivo temporal en el mismo directorio."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix=".registro_evacuados_", suffix=".tmp", dir=destination.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
    except Exception:
        Path(temp_path).unlink(missing_ok=True)
        raise
    return Path(temp_path)


def _format_registry_line(
    *,
    timestamp: str,
    name: str,
    pickup_point: str,
    condition: str,
    destination: SafePoint,
    arrival_time: str,
    brigade_member: str,
) -> str:
    """Formatea una fila delimitada por barras verticales para el archivo de registro."""
    fields = (
        timestamp,
        name,
        pickup_point,
        condition,
        f"{destination.id} — {destination.name}",
        arrival_time,
        brigade_member,
    )
    return " | ".join(_sanitize_file_field(field) for field in fields)


# ---------------------------------------------------------------------------
# Núcleo de la tool
# ---------------------------------------------------------------------------
def register_evacuee_data(
    *,
    nombre: str = "",
    punto_recogida: str = "",
    condicion: str = "",
    punto_seguro_destino: str = "",
    hora_llegada: str = "",
    brigadista: str = "",
    registry: SafePointRegistry | None = None,
    file_path: Path | str | None = None,
    points: Sequence[SafePoint] | None = None,
) -> dict[str, Any]:
    """Valida, escribe y descuenta cupo para una persona evacuada.

    Los parámetros de inyección (``registry``, ``file_path`` y ``points``) son
    para pruebas; la tool pública usa el singleton y el archivo del proyecto.
    """
    values = {
        "nombre": _clean_text(nombre),
        "punto_recogida": _clean_text(punto_recogida),
        "condicion": _clean_text(condicion),
        "punto_seguro_destino": _clean_text(punto_seguro_destino),
        "hora_llegada": _clean_text(hora_llegada),
        "brigadista": _clean_text(brigadista),
    }

    missing = [field for field, _ in REQUIRED_FIELDS if not values[field]]
    if missing:
        labels = dict(REQUIRED_FIELDS)
        return tool_error(
            "registrar_evacuado",
            "campos_faltantes",
            "Faltan datos obligatorios: "
            + ", ".join(labels[field] for field in missing)
            + ". No se registró a la persona.",
            faltan=missing,
        )

    catalog = _get_points_catalog(points)
    destination, failure = _resolve_destination(values["punto_seguro_destino"], catalog)
    if failure is not None:
        return failure

    assert destination is not None  # garantizado por _resolve_destination

    try:
        current_registry = registry if registry is not None else _get_registry()
        current_capacity = current_registry.available_capacity(destination.id)
    except KeyError:
        return tool_error(
            "registrar_evacuado",
            "destino_inexistente",
            f"El punto {destination.id} no existe en el registro de cupos.",
        )
    except Exception as exc:  # registro no disponible, archivo corrupto, etc.
        return tool_error(
            "registrar_evacuado",
            "registro_no_disponible",
            "No pude consultar los cupos del destino. Intenta de nuevo.",
            detalle=str(exc),
        )

    destination_data = {
        "id": destination.id,
        "nombre": destination.name,
        "capacidad": destination.capacity,
        "cupo_restante": current_capacity,
    }
    if current_capacity <= 0:
        return tool_error(
            "registrar_evacuado",
            "sin_cupo",
            f"El destino {destination.id} — {destination.name} está lleno. "
            "No se registró a la persona; usa otro punto seguro con cupo.",
            destino=destination_data,
        )

    output_path = _get_output_path(file_path)
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")

    with _LOCK:
        current_content = _read_existing_content(output_path)
        if current_content is None:
            return tool_error(
                "registrar_evacuado",
                "error_escritura",
                f"No pude leer {_to_relative_path(output_path)}. No se registró a la persona.",
            )

        line = _format_registry_line(
            timestamp=timestamp,
            name=values["nombre"],
            pickup_point=values["punto_recogida"],
            condition=values["condicion"],
            destination=destination,
            arrival_time=values["hora_llegada"],
            brigade_member=values["brigadista"],
        )

        try:
            temp_path = _write_temp_file(
                _compose_content(current_content, line), output_path
            )
        except OSError as exc:
            return tool_error(
                "registrar_evacuado",
                "error_escritura",
                f"No pude preparar la escritura en {_to_relative_path(output_path)}. "
                "No se registró a la persona.",
                detalle=str(exc),
            )

        try:
            occupied = current_registry.occupy(destination.id, 1)
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            return tool_error(
                "registrar_evacuado",
                "registro_no_disponible",
                "No pude descontar el cupo del destino. No se registró a la persona.",
                detalle=str(exc),
            )

        if not occupied:
            temp_path.unlink(missing_ok=True)
            return tool_error(
                "registrar_evacuado",
                "sin_cupo",
                f"El destino {destination.id} — {destination.name} se llenó mientras "
                "se procesaba el registro. No se registró a la persona.",
                destino={
                    **destination_data,
                    "cupo_restante": current_registry.available_capacity(destination.id),
                },
            )

        try:
            os.replace(temp_path, output_path)
        except OSError as exc:
            detail = str(exc)
            try:
                current_registry.release(destination.id, 1)
            except Exception as rollback_exc:
                detail = f"{detail}; fallo al revertir cupo: {rollback_exc}"
            finally:
                temp_path.unlink(missing_ok=True)
            return tool_error(
                "registrar_evacuado",
                "error_escritura",
                f"No pude guardar {_to_relative_path(output_path)}. "
                "Se revirtió el descuento de cupo.",
                detalle=detail,
            )

        final_capacity = current_registry.available_capacity(destination.id)

    return {
        "ok": True,
        "tool": "registrar_evacuado",
        "simulacion": True,
        "registro": {
            **values,
            "punto_seguro_destino": f"{destination.id} — {destination.name}",
            "fecha_registro": timestamp,
        },
        "destino": {
            "id": destination.id,
            "nombre": destination.name,
            "capacidad": destination.capacity,
            "cupo_restante": final_capacity,
        },
        "archivo": _to_relative_path(output_path),
        "mensaje": (
            f"Registro guardado para {values['nombre']} en {destination.id} — "
            f"{destination.name}. Cupo restante: {final_capacity}. "
            + ACADEMIC_NOTICE
        ),
    }


def register_evacuee_text(
    nombre: str = "",
    punto_recogida: str = "",
    condicion: str = "",
    punto_seguro_destino: str = "",
    hora_llegada: str = "",
    brigadista: str = "",
) -> str:
    """Implementación de la tool: siempre devuelve JSON compacto (``str``)."""
    return compact_json(
        register_evacuee_data(
            nombre=nombre,
            punto_recogida=punto_recogida,
            condicion=condicion,
            punto_seguro_destino=punto_seguro_destino,
            hora_llegada=hora_llegada,
            brigadista=brigadista,
        )
    )


@tool("registrar_evacuado", description=TOOL_DESCRIPTION)
def register_evacuee_tool(
    nombre: str = "",
    punto_recogida: str = "",
    condicion: str = "",
    punto_seguro_destino: str = "",
    hora_llegada: str = "",
    brigadista: str = "",
) -> str:
    """Registra una persona evacuada y descuenta cupo del destino."""
    return register_evacuee_text(
        nombre=nombre,
        punto_recogida=punto_recogida,
        condicion=condicion,
        punto_seguro_destino=punto_seguro_destino,
        hora_llegada=hora_llegada,
        brigadista=brigadista,
    )


ACTION_TOOLS = (register_evacuee_tool,)


__all__ = [
    "ACTION_TOOLS",
    "REGISTRY_HEADER",
    "REQUIRED_FIELDS",
    "TOOL_DESCRIPTION",
    "register_evacuee_data",
    "register_evacuee_text",
    "register_evacuee_tool",
]
