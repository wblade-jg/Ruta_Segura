"""Helpers de la interfaz Streamlit.

Este módulo es independiente de Streamlit: solo contiene funciones puras para
extraer el mapa de la respuesta del agente, convertir mensajes a texto y
guardar las imágenes que sube el usuario. Así la interfaz queda fina y los
helpers se pueden probar sin navegador ni API key.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Iterable

from langchain_core.messages import HumanMessage, ToolMessage

from ruta_segura.core import BASE_DIR

from .multimodal import ALLOWED_IMAGE_TYPES, IMAGES_DIR_PATH, UPLOADS_DIR_PATH


# ---------------------------------------------------------------------------
# Mensajes del agente
# ---------------------------------------------------------------------------
_MAP_PATH_PATTERN = (
    r"(?:(?:https?://(?:localhost|127\.0\.0\.1)(?::\d+)?)?/|\./)?"
    r"salidas/[\w.-]+\.html"
)
_MAP_REF_PATTERN = (
    rf"(?:\[[^\]\r\n]*\]\(<?{_MAP_PATH_PATTERN}>?\)|\x60{_MAP_PATH_PATTERN}\x60"
    rf"|<{_MAP_PATH_PATTERN}>|(?<![\w/]){_MAP_PATH_PATTERN})"
)
_MAP_LINK_RE = re.compile(_MAP_REF_PATTERN, re.IGNORECASE)
_MAP_INVITE_RE = re.compile(
    rf"[ \t]*\b(?:puedes?[ \t]+)?(?:consultar|visualizar|ver|abrir)[ \t]+"
    rf"(?:el[ \t]+mapa|la[ \t]+ruta)[^:\r\n.!?]{{0,80}}:\s*{_MAP_REF_PATTERN}\.?",
    re.IGNORECASE,
)


def hide_map_references(text: str) -> str:
    """Quita del chat los enlaces a mapas locales y su invitación a consultarlos."""
    if not _MAP_LINK_RE.search(text):
        return text

    text = _MAP_INVITE_RE.sub("", text)
    text = _MAP_LINK_RE.sub("", text)
    return re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", text).strip()


_SCRIPT_STYLE_RE = re.compile(
    r"<\s*(?:script|style)\b[^>]*>.*?<\s*/\s*(?:script|style)\s*>",
    re.IGNORECASE | re.DOTALL,
)
_TABLE_RE = re.compile(
    r"<\s*table\b[^>]*>(.*?)<\s*/\s*table\s*>",
    re.IGNORECASE | re.DOTALL,
)
_TABLE_ROW_RE = re.compile(
    r"<\s*tr\b[^>]*>(.*?)<\s*/\s*tr\s*>",
    re.IGNORECASE | re.DOTALL,
)
_TABLE_CELL_RE = re.compile(
    r"<\s*(?:td|th)\b[^>]*>(.*?)<\s*/\s*(?:td|th)\s*>",
    re.IGNORECASE | re.DOTALL,
)
_TABLE_TAG_RE = re.compile(
    r"<\s*/?\s*(?:table|thead|tbody|tfoot|caption|tr|td|th)\b[^<>]*>",
    re.IGNORECASE,
)
_BR_TAG_RE = re.compile(r"<\s*br\s*/?\s*>", re.IGNORECASE)
_BLOCK_TAG_RE = re.compile(
    r"<\s*/?\s*(?:p|div|li|ul|ol|h[1-6]|blockquote|section|article|"
    r"header|footer|pre|hr)\b[^<>]*>",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(
    r"<\s*/?\s*(?:a|abbr|b|big|blockquote|br|caption|center|code|div|em|"
    r"figcaption|figure|font|footer|h[1-6]|header|hr|i|img|li|link|meta|ol|"
    r"p|pre|script|section|small|span|strong|style|sub|sup|table|tbody|td|"
    r"tfoot|th|thead|tr|u|ul)\b[^<>]*>",
    re.IGNORECASE,
)
_FENCE_RE = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)


def _table_to_text(match: re.Match[str]) -> str:
    """Convierte una tabla HTML del modelo en filas de texto separadas por ``|``."""
    rows: list[str] = []
    for row_html in _TABLE_ROW_RE.findall(match.group(1)):
        cells = []
        for cell_html in _TABLE_CELL_RE.findall(row_html):
            cell_text = _BR_TAG_RE.sub(" ", cell_html)
            cell_text = _HTML_TAG_RE.sub("", cell_text)
            cells.append(re.sub(r"\s+", " ", cell_text).strip())
        if cells:
            rows.append(" | ".join(cells))
    if not rows:
        return "\n"
    return "\n" + "\n".join(rows) + "\n"


def clean_chat_html(text: str) -> str:
    """Convierte el HTML que a veces escribe el modelo en texto para el chat.

    Streamlit escapa el HTML por seguridad (``unsafe_allow_html=False``), así
    que una respuesta con ``<br>`` o ``<table>`` se vería como código crudo.
    Aquí se eliminan las etiquetas conservando su contenido: los saltos se
    vuelven saltos de línea, las tablas se aplanan a filas legibles y se
    descarta el contenido de ``script`` y ``style``. Las comparaciones
    (``< 30 min``) y los identificadores entre ángulos (``<PS-28>``) se dejan
    intactos, igual que el código entre comillas invertidas.
    """
    if not text or not re.search(r"[<&]", text):
        return text

    bloques: list[str] = []

    def _guardar_bloque(match: re.Match[str]) -> str:
        bloques.append(match.group(0))
        return f"\x00{len(bloques) - 1}\x00"

    cleaned = _FENCE_RE.sub(_guardar_bloque, text)
    cleaned = html.unescape(cleaned)
    cleaned = _SCRIPT_STYLE_RE.sub("", cleaned)
    cleaned = _TABLE_RE.sub(_table_to_text, cleaned)
    cleaned = _BR_TAG_RE.sub("\n", cleaned)
    cleaned = _TABLE_TAG_RE.sub("", cleaned)
    cleaned = _BLOCK_TAG_RE.sub("\n", cleaned)
    cleaned = _HTML_TAG_RE.sub("", cleaned)

    cleaned = cleaned.replace("\xa0", " ")
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    for indice, bloque in enumerate(bloques):
        cleaned = cleaned.replace(f"\x00{indice}\x00", bloque)
    return cleaned.strip()


def extract_text_from_content(content: Any) -> str:
    """Extrae texto de un contenido de LangChain (``str`` o bloques)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text") or block.get("content")
                if text:
                    parts.append(str(text))
        return "\n".join(parts).strip()
    return str(content)


def get_last_response(result: Any) -> str:
    """Devuelve el texto del último mensaje del estado del agente."""
    messages = (
        result.get("messages", [])
        if isinstance(result, dict)
        else getattr(result, "messages", [])
    )
    if not messages:
        return ""
    last_message = messages[-1]
    content = getattr(last_message, "content", last_message)
    return extract_text_from_content(content)


def _get_message_content(message: Any) -> Any:
    """Obtiene el contenido de un mensaje tipo dict u objeto LangChain."""
    if isinstance(message, dict):
        return message.get("content")
    return getattr(message, "content", None)


def _is_tool_message(message: Any) -> bool:
    """Detecta respuestas de tools (``ToolMessage`` o dicts con rol tool)."""
    if isinstance(message, ToolMessage):
        return True
    if isinstance(message, dict):
        return message.get("role") == "tool" or message.get("type") == "tool"
    return getattr(message, "type", None) == "tool"


def _is_user_message(message: Any) -> bool:
    """Detecta mensajes del usuario (``HumanMessage`` o dicts equivalentes)."""
    if isinstance(message, HumanMessage):
        return True
    if isinstance(message, dict):
        return message.get("role") == "user" or message.get("type") == "human"
    return getattr(message, "type", None) == "human"


def _parse_tool_json(message: Any) -> dict[str, Any] | None:
    """Parsea el JSON compacto devuelto por una tool; devuelve ``None`` si no aplica."""
    if not _is_tool_message(message):
        return None
    content = _get_message_content(message)
    if not isinstance(content, str) or not content.lstrip().startswith("{"):
        return None
    try:
        data = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def extract_map_path(messages: Iterable[Any]) -> str | None:
    """Busca el último mapa generado por una tool en los mensajes.

    Las tools de ruta devuelven JSON compacto con ``ok`` y ``mapa``. No se
    interpreta la prosa del LLM: se leen solo las respuestas de las tools.
    """
    for message in reversed(list(messages or [])):
        data = _parse_tool_json(message)
        if not data:
            continue
        map_path = data.get("mapa")
        if data.get("ok") is True and isinstance(map_path, str) and map_path:
            return map_path
    return None


def extract_turn_map_path(messages: Iterable[Any]) -> str | None:
    """Busca un mapa generado por una tool únicamente en el último turno."""
    return extract_map_path(_get_turn_messages(messages))


def _get_turn_messages(messages: Iterable[Any]) -> list[Any]:
    """Devuelve los mensajes posteriores al último mensaje del usuario."""
    message_list = list(messages or [])
    for index in range(len(message_list) - 1, -1, -1):
        if _is_user_message(message_list[index]):
            return message_list[index + 1 :]
    return message_list


def _build_tool_event(data: dict[str, Any]) -> dict[str, Any] | None:
    """Normaliza la respuesta JSON de una tool en una tarjeta estructurada."""
    tool_name = data.get("tool")
    ok = data.get("ok")

    if tool_name == "ruta_evacuacion":
        if ok is True:
            return {
                "type": "evacuation_route",
                "origin": data.get("origen") or {},
                "destination": data.get("destino") or {},
                "mode": data.get("modo", "pie"),
                "reduced_mobility": bool(data.get("movilidad_reducida")),
                "distance_km": data.get("distancia_km"),
                "time_min": data.get("tiempo_min"),
                "speed_kmh": data.get("velocidad_kmh"),
                "within_30_min_limit": data.get("cumple_limite_30_min"),
                "requires_brigade_vehicle": bool(
                    data.get("requiere_vehiculo_brigada")
                ),
                "zone_exit": data.get("salida_zona"),
                "comparison": data.get("comparacion") or {},
                "map_path": data.get("mapa"),
            }
        if data.get("error") == "desambiguacion" and data.get("candidatos"):
            return {
                "type": "location_disambiguation",
                "message": data.get("mensaje", ""),
                "candidates": list(data.get("candidatos") or []),
            }
        if ok is False:
            return {
                "type": "tool_alert",
                "tool": tool_name,
                "error": data.get("error", "error"),
                "message": data.get("mensaje", ""),
            }

    elif tool_name == "ruta_brigada":
        if ok is True:
            return {
                "type": "brigade_route",
                "vehicle": data.get("vehiculo", ""),
                "capacity": data.get("capacidad"),
                "base": data.get("base") or {},
                "people_count": data.get("personas", 0),
                "wheelchairs_count": data.get("sillas_ruedas", 0),
                "equivalent_load": data.get("carga_equivalente", 0),
                "trips": list(data.get("viajes") or []),
                "total": data.get("total") or {},
                "map_path": data.get("mapa"),
            }
        if ok is False:
            return {
                "type": "tool_alert",
                "tool": tool_name,
                "error": data.get("error", "error"),
                "message": data.get("mensaje", ""),
                "details": list(data.get("detalles") or []),
            }

    elif tool_name == "buscar_lugar":
        if ok is True:
            candidates = list(data.get("candidatos") or [])
            if data.get("necesita_desambiguacion") and candidates:
                return {
                    "type": "place_disambiguation",
                    "query": data.get("consulta", ""),
                    "message": data.get("mensaje", ""),
                    "candidates": candidates,
                }
            place = data.get("lugar")
            if isinstance(place, dict) and place:
                return {
                    "type": "meeting_point",
                    "place": place,
                    "candidates": candidates[1:4],
                }
        elif ok is False:
            return {
                "type": "tool_alert",
                "tool": tool_name,
                "error": data.get("error", "error"),
                "message": data.get("mensaje", ""),
            }

    elif tool_name == "leer_lista_brigada":
        if ok is True:
            return {
                "type": "brigade_list",
                "status": data.get("estado", "ok"),
                "legibility": data.get("legibilidad", "legible"),
                "vehicle": data.get("vehiculo"),
                "base": data.get("base"),
                "detected_rows": data.get("filas_detectadas", 0),
                "detected_people": data.get("personas_en_filas_detectadas"),
                "detected_wheelchairs": data.get(
                    "sillas_ruedas_en_filas_detectadas"
                ),
                "records": list(data.get("registros") or []),
                "missing": list(data.get("faltantes") or []),
                "requires_review": bool(data.get("requiere_revision")),
                "message": data.get("mensaje", ""),
            }
        if ok is False:
            return {
                "type": "tool_alert",
                "tool": tool_name,
                "error": data.get("error", "error"),
                "message": data.get("mensaje", ""),
            }

    elif tool_name == "registrar_evacuado":
        if ok is True:
            return {
                "type": "registration_confirmed",
                "record": data.get("registro") or {},
                "destination": data.get("destino") or {},
                "file_path": data.get("archivo", "registro_evacuados.txt"),
            }
        if ok is False:
            error_code = data.get("error", "error")
            if error_code == "campos_faltantes":
                return {
                    "type": "registration_missing",
                    "missing": list(data.get("faltan") or []),
                    "message": data.get("mensaje", ""),
                }
            if error_code == "destino_ambiguo" and data.get("candidatos"):
                return {
                    "type": "place_disambiguation",
                    "query": "",
                    "message": data.get("mensaje", ""),
                    "candidates": list(data.get("candidatos") or []),
                }
            return {
                "type": "tool_alert",
                "tool": tool_name,
                "error": error_code,
                "message": data.get("mensaje", ""),
                "destination": data.get("destino"),
            }

    elif tool_name == "consultar_normativa":
        if ok is True:
            chunks = list(data.get("fragmentos") or [])
            citations: list[dict[str, Any]] = []
            seen: set[str] = set()
            for chunk in chunks:
                citation = str(chunk.get("cita") or "").strip()
                if not citation or citation in seen:
                    continue
                seen.add(citation)
                citations.append(
                    {
                        "document": chunk.get("documento", ""),
                        "section": chunk.get("seccion", ""),
                        "title": chunk.get("titulo", ""),
                        "citation": citation,
                        "similarity": chunk.get("similitud"),
                    }
                )
            if citations:
                return {"type": "regulation_citations", "citations": citations}
        elif ok is False and data.get("error") == "sin_contexto":
            return {
                "type": "no_information",
                "message": data.get("mensaje", ""),
            }
        elif ok is False:
            return {
                "type": "tool_alert",
                "tool": tool_name,
                "error": data.get("error", "error"),
                "message": data.get("mensaje", ""),
            }

    return None


def extract_turn_events(messages: Iterable[Any]) -> list[dict[str, Any]]:
    """Extrae tarjetas estructuradas de las tools ejecutadas en el último turno."""
    events: list[dict[str, Any]] = []
    for message in _get_turn_messages(messages):
        data = _parse_tool_json(message)
        if not data:
            continue
        event = _build_tool_event(data)
        if event is not None:
            events.append(event)
    return events


def get_safe_capacity_summary(registry: Any) -> dict[str, Any] | None:
    """Resume los cupos activos de puntos seguros sin fallar ante mocks."""
    if registry is None or not hasattr(registry, "candidates"):
        return None
    try:
        points = list(registry.candidates(require_capacity=False))
    except Exception:
        return None
    if not points:
        return None
    available_total = sum(int(getattr(p, "available", 0) or 0) for p in points)
    total_capacity = sum(int(getattr(p, "capacity", 0) or 0) for p in points)
    return {
        "active_points": len(points),
        "available_capacity": available_total,
        "total_capacity": total_capacity,
        "points": [
            {
                "id": p.id,
                "name": p.name,
                "available": int(getattr(p, "available", 0) or 0),
                "capacity": int(getattr(p, "capacity", 0) or 0),
            }
            for p in points
        ],
    }


# ---------------------------------------------------------------------------
# Archivos
# ---------------------------------------------------------------------------
def _sanitize_filename(filename: str) -> str:
    """Normaliza el nombre de una imagen y rechaza extensiones no permitidas."""
    file_path = Path((filename or "").strip())
    suffix = file_path.suffix.lower()
    if suffix not in ALLOWED_IMAGE_TYPES:
        allowed = ", ".join(sorted(ALLOWED_IMAGE_TYPES))
        raise ValueError(f"Formato no permitido. Usa uno de: {allowed}.")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", file_path.stem).strip("._")
    return f"{stem or 'lista'}{suffix}"


def save_uploaded_image(
    filename: str,
    content: bytes,
    thread_id: str,
    *,
    folder: Path | str | None = None,
) -> Path:
    """Guarda una imagen subida en ``imagenes/uploads/`` y devuelve su ruta.

    El nombre final incluye un prefijo del hilo para evitar colisiones entre
    sesiones. La tool multimodal solo recibe el nombre del archivo, nunca una
    ruta arbitraria.
    """
    if not content:
        raise ValueError("La imagen está vacía.")
    target_dir = Path(folder) if folder is not None else UPLOADS_DIR_PATH
    target_dir.mkdir(parents=True, exist_ok=True)
    prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", (thread_id or "sesion").strip())
    target_file = target_dir / f"{prefix[:32]}_{_sanitize_filename(filename)}"
    target_file.write_bytes(content)
    return target_file


def read_image_bytes(
    filename: str,
    *,
    folders: Iterable[Path] | None = None,
) -> bytes | None:
    """Lee una imagen guardada en ``imagenes/uploads/`` o ``imagenes/``."""
    clean_name = Path((filename or "").strip()).name
    if not clean_name or clean_name != (filename or "").strip():
        return None
    if Path(clean_name).suffix.lower() not in ALLOWED_IMAGE_TYPES:
        return None
    source_dirs = (
        tuple(folders) if folders is not None else (UPLOADS_DIR_PATH, IMAGES_DIR_PATH)
    )
    for folder in source_dirs:
        root_dir = Path(folder).resolve()
        candidate = (root_dir / clean_name).resolve()
        if candidate.parent == root_dir and candidate.is_file():
            try:
                return candidate.read_bytes()
            except OSError:
                return None
    return None


def read_map_html(map_path: str | Path, *, base_dir: Path | str | None = None) -> str:
    """Lee un HTML generado en ``salidas/`` y evita rutas fuera del proyecto."""
    root_dir = Path(base_dir) if base_dir is not None else BASE_DIR
    file_path = Path(map_path)
    if not file_path.is_absolute():
        file_path = root_dir / file_path
    file_path = file_path.resolve()
    outputs_dir = (root_dir / "salidas").resolve()
    if file_path != outputs_dir and outputs_dir not in file_path.parents:
        raise ValueError("El mapa debe estar dentro de la carpeta salidas/.")
    return file_path.read_text(encoding="utf-8")


__all__ = [
    "clean_chat_html",
    "extract_map_path",
    "extract_text_from_content",
    "extract_turn_events",
    "extract_turn_map_path",
    "get_last_response",
    "get_safe_capacity_summary",
    "hide_map_references",
    "read_image_bytes",
    "read_map_html",
    "save_uploaded_image",
]
