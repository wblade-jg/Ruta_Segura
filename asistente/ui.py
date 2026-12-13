"""Helpers de la interfaz Streamlit.

Este módulo es independiente de Streamlit: solo contiene funciones puras para
extraer el mapa de la respuesta del agente, convertir mensajes a texto y
guardar las imágenes que sube el usuario. Así la interfaz queda fina y los
helpers se pueden probar sin navegador ni API key.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

from langchain_core.messages import ToolMessage

from ruta_segura.core import BASE_DIR

from .multimodal import CARPETA_UPLOADS, TIPOS_IMAGEN


# ---------------------------------------------------------------------------
# Mensajes del agente
# ---------------------------------------------------------------------------
def texto_de_contenido(contenido: Any) -> str:
    """Extrae texto de un contenido de LangChain (``str`` o bloques)."""
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        partes: list[str] = []
        for bloque in contenido:
            if isinstance(bloque, str):
                partes.append(bloque)
            elif isinstance(bloque, dict):
                texto = bloque.get("text") or bloque.get("content")
                if texto:
                    partes.append(str(texto))
        return "\n".join(partes).strip()
    return str(contenido)


def ultima_respuesta(resultado: Any) -> str:
    """Devuelve el texto del último mensaje del estado del agente."""
    mensajes = (
        resultado.get("messages", [])
        if isinstance(resultado, dict)
        else getattr(resultado, "messages", [])
    )
    if not mensajes:
        return ""
    ultimo = mensajes[-1]
    contenido = getattr(ultimo, "content", ultimo)
    return texto_de_contenido(contenido)


def _contenido_de(mensaje: Any) -> Any:
    if isinstance(mensaje, dict):
        return mensaje.get("content")
    return getattr(mensaje, "content", None)


def _es_respuesta_de_tool(mensaje: Any) -> bool:
    """Detecta respuestas de tools (``ToolMessage`` o dicts con rol tool)."""
    if isinstance(mensaje, ToolMessage):
        return True
    if isinstance(mensaje, dict):
        return mensaje.get("role") == "tool" or mensaje.get("type") == "tool"
    return getattr(mensaje, "type", None) == "tool"


def extraer_mapa(mensajes: Iterable[Any]) -> str | None:
    """Busca el último mapa generado por una tool en los mensajes.

    Las tools de ruta devuelven JSON compacto con ``ok`` y ``mapa``. No se
    interpreta la prosa del LLM: se leen solo las respuestas de las tools.
    """
    for mensaje in reversed(list(mensajes or [])):
        if not _es_respuesta_de_tool(mensaje):
            continue
        contenido = _contenido_de(mensaje)
        if not isinstance(contenido, str) or not contenido.lstrip().startswith("{"):
            continue
        try:
            datos = json.loads(contenido)
        except (TypeError, json.JSONDecodeError):
            continue
        mapa = datos.get("mapa")
        if datos.get("ok") is True and isinstance(mapa, str) and mapa:
            return mapa
    return None


# ---------------------------------------------------------------------------
# Archivos
# ---------------------------------------------------------------------------
def _nombre_seguro(nombre: str) -> str:
    """Normaliza el nombre de una imagen y rechaza extensiones no permitidas."""
    archivo = Path((nombre or "").strip())
    sufijo = archivo.suffix.lower()
    if sufijo not in TIPOS_IMAGEN:
        permitidos = ", ".join(sorted(TIPOS_IMAGEN))
        raise ValueError(f"Formato no permitido. Usa uno de: {permitidos}.")
    tallo = re.sub(r"[^A-Za-z0-9._-]+", "_", archivo.stem).strip("._")
    return f"{tallo or 'lista'}{sufijo}"


def guardar_imagen_subida(
    nombre: str,
    contenido: bytes,
    thread_id: str,
    *,
    carpeta: Path | str | None = None,
) -> Path:
    """Guarda una imagen subida en ``imagenes/uploads/`` y devuelve su ruta.

    El nombre final incluye un prefijo del hilo para evitar colisiones entre
    sesiones. La tool multimodal solo recibe el nombre del archivo, nunca una
    ruta arbitraria.
    """
    if not contenido:
        raise ValueError("La imagen está vacía.")
    destino = Path(carpeta) if carpeta is not None else CARPETA_UPLOADS
    destino.mkdir(parents=True, exist_ok=True)
    prefijo = re.sub(r"[^A-Za-z0-9_-]+", "_", (thread_id or "sesion").strip())
    archivo = destino / f"{prefijo[:32]}_{_nombre_seguro(nombre)}"
    archivo.write_bytes(contenido)
    return archivo


def leer_mapa_html(ruta: str | Path, *, base: Path | str | None = None) -> str:
    """Lee un HTML generado en ``salidas/`` y evita rutas fuera del proyecto."""
    raiz = Path(base) if base is not None else BASE_DIR
    archivo = Path(ruta)
    if not archivo.is_absolute():
        archivo = raiz / archivo
    archivo = archivo.resolve()
    salidas = (raiz / "salidas").resolve()
    if archivo != salidas and salidas not in archivo.parents:
        raise ValueError("El mapa debe estar dentro de la carpeta salidas/.")
    return archivo.read_text(encoding="utf-8")


__all__ = [
    "extraer_mapa",
    "guardar_imagen_subida",
    "leer_mapa_html",
    "texto_de_contenido",
    "ultima_respuesta",
]
