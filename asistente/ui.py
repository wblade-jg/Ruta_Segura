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

from langchain_core.messages import HumanMessage, ToolMessage

from ruta_segura.core import BASE_DIR

from .multimodal import CARPETA_IMAGENES, CARPETA_UPLOADS, TIPOS_IMAGEN


# ---------------------------------------------------------------------------
# Mensajes del agente
# ---------------------------------------------------------------------------
_RUTA_MAPA = (
    r"(?:(?:https?://(?:localhost|127\.0\.0\.1)(?::\d+)?)?/|\./)?"
    r"salidas/[\w.-]+\.html"
)
_REFERENCIA_MAPA = (
    rf"(?:\[[^\]\r\n]*\]\(<?{_RUTA_MAPA}>?\)|\x60{_RUTA_MAPA}\x60"
    rf"|<{_RUTA_MAPA}>|(?<![\w/]){_RUTA_MAPA})"
)
_ENLACE_MAPA = re.compile(_REFERENCIA_MAPA, re.IGNORECASE)
_MENSAJE_MAPA = re.compile(
    rf"[ \t]*\b(?:puedes?[ \t]+)?(?:consultar|visualizar|ver|abrir)[ \t]+"
    rf"(?:el[ \t]+mapa|la[ \t]+ruta)[^:\r\n.!?]{{0,80}}:\s*{_REFERENCIA_MAPA}\.?",
    re.IGNORECASE,
)


def ocultar_referencias_mapa(texto: str) -> str:
    """Quita del chat los enlaces a mapas locales y su invitación a consultarlos."""
    if not _ENLACE_MAPA.search(texto):
        return texto

    texto = _MENSAJE_MAPA.sub("", texto)
    texto = _ENLACE_MAPA.sub("", texto)
    return re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", texto).strip()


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


def _es_mensaje_usuario(mensaje: Any) -> bool:
    """Detecta mensajes del usuario (``HumanMessage`` o dicts equivalentes)."""
    if isinstance(mensaje, HumanMessage):
        return True
    if isinstance(mensaje, dict):
        return mensaje.get("role") == "user" or mensaje.get("type") == "human"
    return getattr(mensaje, "type", None) == "human"


def _parsear_json_tool(mensaje: Any) -> dict[str, Any] | None:
    if not _es_respuesta_de_tool(mensaje):
        return None
    contenido = _contenido_de(mensaje)
    if not isinstance(contenido, str) or not contenido.lstrip().startswith("{"):
        return None
    try:
        datos = json.loads(contenido)
    except (TypeError, json.JSONDecodeError):
        return None
    return datos if isinstance(datos, dict) else None


def extraer_mapa(mensajes: Iterable[Any]) -> str | None:
    """Busca el último mapa generado por una tool en los mensajes.

    Las tools de ruta devuelven JSON compacto con ``ok`` y ``mapa``. No se
    interpreta la prosa del LLM: se leen solo las respuestas de las tools.
    """
    for mensaje in reversed(list(mensajes or [])):
        datos = _parsear_json_tool(mensaje)
        if not datos:
            continue
        mapa = datos.get("mapa")
        if datos.get("ok") is True and isinstance(mapa, str) and mapa:
            return mapa
    return None


def extraer_mapa_turno(mensajes: Iterable[Any]) -> str | None:
    """Busca un mapa generado por una tool únicamente en el último turno."""
    return extraer_mapa(_mensajes_del_turno(mensajes))


def _mensajes_del_turno(mensajes: Iterable[Any]) -> list[Any]:
    """Devuelve los mensajes posteriores al último mensaje del usuario."""
    lista = list(mensajes or [])
    for indice in range(len(lista) - 1, -1, -1):
        if _es_mensaje_usuario(lista[indice]):
            return lista[indice + 1 :]
    return lista


def _evento_de_tool(datos: dict[str, Any]) -> dict[str, Any] | None:
    """Normaliza la respuesta JSON de una tool en una tarjeta estructurada."""
    tool = datos.get("tool")
    ok = datos.get("ok")

    if tool == "ruta_evacuacion":
        if ok is True:
            return {
                "tipo": "ruta_evacuacion",
                "origen": datos.get("origen") or {},
                "destino": datos.get("destino") or {},
                "modo": datos.get("modo", "pie"),
                "movilidad_reducida": bool(datos.get("movilidad_reducida")),
                "distancia_km": datos.get("distancia_km"),
                "tiempo_min": datos.get("tiempo_min"),
                "velocidad_kmh": datos.get("velocidad_kmh"),
                "cumple_limite_30_min": datos.get("cumple_limite_30_min"),
                "requiere_vehiculo_brigada": bool(
                    datos.get("requiere_vehiculo_brigada")
                ),
                "salida_zona": datos.get("salida_zona"),
                "comparacion": datos.get("comparacion") or {},
                "mapa": datos.get("mapa"),
            }
        if datos.get("error") == "desambiguacion" and datos.get("candidatos"):
            return {
                "tipo": "desambiguacion_ubicacion",
                "mensaje": datos.get("mensaje", ""),
                "candidatos": list(datos.get("candidatos") or []),
            }
        if ok is False:
            return {
                "tipo": "alerta_tool",
                "tool": tool,
                "error": datos.get("error", "error"),
                "mensaje": datos.get("mensaje", ""),
            }

    elif tool == "ruta_brigada":
        if ok is True:
            return {
                "tipo": "ruta_brigada",
                "vehiculo": datos.get("vehiculo", ""),
                "capacidad": datos.get("capacidad"),
                "base": datos.get("base") or {},
                "personas": datos.get("personas", 0),
                "sillas_ruedas": datos.get("sillas_ruedas", 0),
                "carga_equivalente": datos.get("carga_equivalente", 0),
                "viajes": list(datos.get("viajes") or []),
                "total": datos.get("total") or {},
                "mapa": datos.get("mapa"),
            }
        if ok is False:
            return {
                "tipo": "alerta_tool",
                "tool": tool,
                "error": datos.get("error", "error"),
                "mensaje": datos.get("mensaje", ""),
                "detalles": list(datos.get("detalles") or []),
            }

    elif tool == "buscar_lugar":
        if ok is True:
            candidatos = list(datos.get("candidatos") or [])
            if datos.get("necesita_desambiguacion") and candidatos:
                return {
                    "tipo": "desambiguacion_lugar",
                    "consulta": datos.get("consulta", ""),
                    "mensaje": datos.get("mensaje", ""),
                    "candidatos": candidatos,
                }
            lugar = datos.get("lugar")
            if isinstance(lugar, dict) and lugar:
                return {
                    "tipo": "punto_encuentro",
                    "lugar": lugar,
                    "candidatos": candidatos[1:4],
                }
        elif ok is False:
            return {
                "tipo": "alerta_tool",
                "tool": tool,
                "error": datos.get("error", "error"),
                "mensaje": datos.get("mensaje", ""),
            }

    elif tool == "leer_lista_brigada":
        if ok is True:
            return {
                "tipo": "lista_brigada",
                "estado": datos.get("estado", "ok"),
                "legibilidad": datos.get("legibilidad", "legible"),
                "vehiculo": datos.get("vehiculo"),
                "base": datos.get("base"),
                "filas_detectadas": datos.get("filas_detectadas", 0),
                "personas_en_filas_detectadas": datos.get(
                    "personas_en_filas_detectadas"
                ),
                "sillas_ruedas_en_filas_detectadas": datos.get(
                    "sillas_ruedas_en_filas_detectadas"
                ),
                "registros": list(datos.get("registros") or []),
                "faltantes": list(datos.get("faltantes") or []),
                "requiere_revision": bool(datos.get("requiere_revision")),
                "mensaje": datos.get("mensaje", ""),
            }
        if ok is False:
            return {
                "tipo": "alerta_tool",
                "tool": tool,
                "error": datos.get("error", "error"),
                "mensaje": datos.get("mensaje", ""),
            }

    elif tool == "registrar_evacuado":
        if ok is True:
            return {
                "tipo": "registro_confirmado",
                "registro": datos.get("registro") or {},
                "destino": datos.get("destino") or {},
                "archivo": datos.get("archivo", "registro_evacuados.txt"),
            }
        if ok is False:
            error = datos.get("error", "error")
            if error == "campos_faltantes":
                return {
                    "tipo": "registro_faltantes",
                    "faltan": list(datos.get("faltan") or []),
                    "mensaje": datos.get("mensaje", ""),
                }
            if error == "destino_ambiguo" and datos.get("candidatos"):
                return {
                    "tipo": "desambiguacion_lugar",
                    "consulta": "",
                    "mensaje": datos.get("mensaje", ""),
                    "candidatos": list(datos.get("candidatos") or []),
                }
            return {
                "tipo": "alerta_tool",
                "tool": tool,
                "error": error,
                "mensaje": datos.get("mensaje", ""),
                "destino": datos.get("destino"),
            }

    elif tool == "consultar_normativa":
        if ok is True:
            fragmentos = list(datos.get("fragmentos") or [])
            citas: list[dict[str, Any]] = []
            vistas: set[str] = set()
            for frag in fragmentos:
                cita = str(frag.get("cita") or "").strip()
                if not cita or cita in vistas:
                    continue
                vistas.add(cita)
                citas.append(
                    {
                        "documento": frag.get("documento", ""),
                        "seccion": frag.get("seccion", ""),
                        "titulo": frag.get("titulo", ""),
                        "cita": cita,
                        "similitud": frag.get("similitud"),
                    }
                )
            if citas:
                return {"tipo": "citas_normativa", "citas": citas}
        elif ok is False and datos.get("error") == "sin_contexto":
            return {
                "tipo": "sin_informacion",
                "mensaje": datos.get("mensaje", ""),
            }
        elif ok is False:
            return {
                "tipo": "alerta_tool",
                "tool": tool,
                "error": datos.get("error", "error"),
                "mensaje": datos.get("mensaje", ""),
            }

    return None


def extraer_eventos_turno(mensajes: Iterable[Any]) -> list[dict[str, Any]]:
    """Extrae tarjetas estructuradas de las tools ejecutadas en el último turno."""
    eventos: list[dict[str, Any]] = []
    for mensaje in _mensajes_del_turno(mensajes):
        datos = _parsear_json_tool(mensaje)
        if not datos:
            continue
        evento = _evento_de_tool(datos)
        if evento is not None:
            eventos.append(evento)
    return eventos


def resumen_cupos_seguro(registro: Any) -> dict[str, Any] | None:
    """Resume los cupos activos de puntos seguros sin fallar ante mocks."""
    if registro is None or not hasattr(registro, "candidatos"):
        return None
    try:
        puntos = list(registro.candidatos(requerir_cupo=False))
    except Exception:
        return None
    if not puntos:
        return None
    cupo_total = sum(int(getattr(p, "cupo", 0) or 0) for p in puntos)
    capacidad_total = sum(int(getattr(p, "capacidad", 0) or 0) for p in puntos)
    return {
        "puntos_activos": len(puntos),
        "cupo_total": cupo_total,
        "capacidad_total": capacidad_total,
        "puntos": [
            {
                "id": p.id,
                "nombre": p.nombre,
                "cupo": int(getattr(p, "cupo", 0) or 0),
                "capacidad": int(getattr(p, "capacidad", 0) or 0),
            }
            for p in puntos
        ],
    }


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


def leer_imagen_bytes(
    nombre: str,
    *,
    carpetas: Iterable[Path] | None = None,
) -> bytes | None:
    """Lee una imagen guardada en ``imagenes/uploads/`` o ``imagenes/``."""
    limpio = Path((nombre or "").strip()).name
    if not limpio or limpio != (nombre or "").strip():
        return None
    if Path(limpio).suffix.lower() not in TIPOS_IMAGEN:
        return None
    origenes = tuple(carpetas) if carpetas is not None else (CARPETA_UPLOADS, CARPETA_IMAGENES)
    for carpeta in origenes:
        raiz = Path(carpeta).resolve()
        candidato = (raiz / limpio).resolve()
        if candidato.parent == raiz and candidato.is_file():
            try:
                return candidato.read_bytes()
            except OSError:
                return None
    return None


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
    "extraer_eventos_turno",
    "extraer_mapa",
    "extraer_mapa_turno",
    "guardar_imagen_subida",
    "leer_imagen_bytes",
    "leer_mapa_html",
    "ocultar_referencias_mapa",
    "resumen_cupos_seguro",
    "texto_de_contenido",
    "ultima_respuesta",
]
