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

import json
import os
import re
import tempfile
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from langchain_core.tools import tool

from ruta_segura.core import (
    BASE_DIR,
    SafePoint,
    SafePointRegistry,
    leer_fichas_puntos_seguros,
)

from .config import AVISO_ACADEMICO, REGISTRO_EVACUADOS

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
CAMPOS_OBLIGATORIOS: tuple[tuple[str, str], ...] = (
    ("nombre", "nombre"),
    ("punto_recogida", "punto de recogida"),
    ("condicion", "condición"),
    ("punto_seguro_destino", "punto seguro o albergue de destino"),
    ("hora_llegada", "hora de llegada"),
    ("brigadista", "nombre del brigadista"),
)

CABECERA_REGISTRO = (
    "# REGISTRO DE EVACUADOS — RUTA SEGURA (EJERCICIO ACADÉMICO)\n"
    "# No reemplaza los canales oficiales (SGR, Municipio de Quito, ECU 911).\n"
    "# fecha_registro | nombre | punto_recogida | condicion | "
    "punto_seguro_destino | hora_llegada | brigadista\n"
)

DESCRIPCION_TOOL = (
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
def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _error(tool_name: str, code: str, mensaje: str, **extra: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": tool_name,
        "error": code,
        "mensaje": mensaje,
        **extra,
    }


def _texto(valor: Any) -> str:
    """Normaliza un valor de entrada a texto recortado."""
    if valor is None:
        return ""
    return str(valor).strip()


def _normalizar(texto: Any) -> str:
    """Minúsculas, sin acentos ni signos, para comparar nombres e IDs."""
    limpio = unicodedata.normalize("NFKD", _texto(texto))
    limpio = "".join(caracter for caracter in limpio if not unicodedata.combining(caracter))
    limpio = re.sub(r"[^a-z0-9]+", " ", limpio.lower())
    return re.sub(r"\s+", " ", limpio).strip()


def _clave_id(texto: Any) -> str:
    return _normalizar(texto).replace(" ", "")


def _campo_archivo(valor: Any) -> str:
    """Evita que un valor rompa el formato de una línea del registro."""
    return re.sub(r"\s+", " ", _texto(valor).replace("|", "/"))


def _ruta_salida(archivo: Path | str | None) -> Path:
    return Path(archivo) if archivo is not None else Path(REGISTRO_EVACUADOS)


def _ruta_relativa(ruta: Path) -> str:
    try:
        return str(ruta.resolve().relative_to(BASE_DIR))
    except (OSError, ValueError):
        return str(ruta)


def _obtener_registro() -> SafePointRegistry:
    """Devuelve el registro singleton (inyectable en pruebas)."""
    return SafePointRegistry.instancia()


def _catalogo_puntos(
    puntos: Sequence[SafePoint] | None = None,
) -> list[SafePoint]:
    """Universo de destinos válidos: las 30 fichas o una lista inyectada."""
    return list(puntos) if puntos is not None else leer_fichas_puntos_seguros()


# ---------------------------------------------------------------------------
# Resolución del destino
# ---------------------------------------------------------------------------
def _candidato(punto: SafePoint) -> dict[str, str]:
    return {"id": punto.id, "nombre": punto.nombre}


def _resolver_destino(
    texto: str,
    puntos: Sequence[SafePoint],
) -> tuple[SafePoint | None, dict[str, Any] | None]:
    """Resuelve un destino por ID o por nombre y detecta ambigüedad.

    Devuelve ``(punto, None)`` si hay una coincidencia única o
    ``(None, error)`` si no existe o es ambiguo.
    """
    consulta = _normalizar(texto)
    if not consulta:
        return None, _error(
            "registrar_evacuado",
            "destino_invalido",
            "Indica el punto seguro de destino por su ID o su nombre.",
        )

    clave = _clave_id(texto)
    por_id = [punto for punto in puntos if _clave_id(punto.id) == clave]
    por_nombre = [punto for punto in puntos if _normalizar(punto.nombre) == consulta]
    exactos = list({punto.id: punto for punto in (*por_id, *por_nombre)}.values())

    if len(exactos) == 1:
        return exactos[0], None
    if len(exactos) > 1:
        return None, _error(
            "registrar_evacuado",
            "destino_ambiguo",
            "Hay varios puntos que coinciden con ese destino. Indica el ID.",
            candidatos=[_candidato(punto) for punto in exactos],
        )

    if len(consulta) >= 3:
        tokens = consulta.split()
        parciales = [
            punto
            for punto in puntos
            if consulta in _normalizar(punto.nombre)
            or _normalizar(punto.nombre) in consulta
            or (
                len(tokens) >= 2
                and all(
                    token in _normalizar(punto.nombre).split()
                    for token in tokens
                )
            )
        ]
    else:
        parciales = []

    if len(parciales) == 1:
        return parciales[0], None
    if len(parciales) > 1:
        return None, _error(
            "registrar_evacuado",
            "destino_ambiguo",
            "Hay varios puntos parecidos. Indica el ID exacto.",
            candidatos=[_candidato(punto) for punto in parciales],
        )

    return None, _error(
        "registrar_evacuado",
        "destino_inexistente",
        "El destino no está en las fichas de puntos seguros. "
        "Usa un ID válido (por ejemplo PS-28).",
        opciones=[f"{punto.id} — {punto.nombre}" for punto in puntos],
    )


# ---------------------------------------------------------------------------
# Escritura transaccional
# ---------------------------------------------------------------------------
def _leer_contenido(ruta: Path) -> str | None:
    try:
        return ruta.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except OSError:
        return None


def _componer_contenido(actual: str, linea: str) -> str:
    if actual.strip():
        return actual.rstrip("\n") + "\n" + linea + "\n"
    return CABECERA_REGISTRO + linea + "\n"


def _escribir_temporal(contenido: str, destino: Path) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    descriptor, ruta_temporal = tempfile.mkstemp(
        prefix=".registro_evacuados_", suffix=".tmp", dir=destino.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            archivo.write(contenido)
    except Exception:
        Path(ruta_temporal).unlink(missing_ok=True)
        raise
    return Path(ruta_temporal)


def _linea_registro(
    *,
    marca: str,
    nombre: str,
    punto_recogida: str,
    condicion: str,
    destino: SafePoint,
    hora_llegada: str,
    brigadista: str,
) -> str:
    campos = (
        marca,
        nombre,
        punto_recogida,
        condicion,
        f"{destino.id} — {destino.nombre}",
        hora_llegada,
        brigadista,
    )
    return " | ".join(_campo_archivo(campo) for campo in campos)


# ---------------------------------------------------------------------------
# Núcleo de la tool
# ---------------------------------------------------------------------------
def registrar_evacuado_datos(
    *,
    nombre: str = "",
    punto_recogida: str = "",
    condicion: str = "",
    punto_seguro_destino: str = "",
    hora_llegada: str = "",
    brigadista: str = "",
    registro: SafePointRegistry | None = None,
    archivo: Path | str | None = None,
    puntos: Sequence[SafePoint] | None = None,
) -> dict[str, Any]:
    """Valida, escribe y descuenta cupo para una persona evacuada.

    Los parámetros de inyección (``registro``, ``archivo`` y ``puntos``) son
    para pruebas; la tool pública usa el singleton y el archivo del proyecto.
    """
    valores = {
        "nombre": _texto(nombre),
        "punto_recogida": _texto(punto_recogida),
        "condicion": _texto(condicion),
        "punto_seguro_destino": _texto(punto_seguro_destino),
        "hora_llegada": _texto(hora_llegada),
        "brigadista": _texto(brigadista),
    }

    faltan = [campo for campo, _ in CAMPOS_OBLIGATORIOS if not valores[campo]]
    if faltan:
        etiquetas = dict(CAMPOS_OBLIGATORIOS)
        return _error(
            "registrar_evacuado",
            "campos_faltantes",
            "Faltan datos obligatorios: "
            + ", ".join(etiquetas[campo] for campo in faltan)
            + ". No se registró a la persona.",
            faltan=faltan,
        )

    catalogo = _catalogo_puntos(puntos)
    destino, fallo = _resolver_destino(valores["punto_seguro_destino"], catalogo)
    if fallo is not None:
        return fallo

    assert destino is not None  # garantizado por _resolver_destino

    try:
        registro_actual = registro if registro is not None else _obtener_registro()
        cupo_actual = registro_actual.cupo(destino.id)
    except KeyError:
        return _error(
            "registrar_evacuado",
            "destino_inexistente",
            f"El punto {destino.id} no existe en el registro de cupos.",
        )
    except Exception as exc:  # registro no disponible, archivo corrupto, etc.
        return _error(
            "registrar_evacuado",
            "registro_no_disponible",
            "No pude consultar los cupos del destino. Intenta de nuevo.",
            detalle=str(exc),
        )

    destino_datos = {
        "id": destino.id,
        "nombre": destino.nombre,
        "capacidad": destino.capacidad,
        "cupo_restante": cupo_actual,
    }
    if cupo_actual <= 0:
        return _error(
            "registrar_evacuado",
            "sin_cupo",
            f"El destino {destino.id} — {destino.nombre} está lleno. "
            "No se registró a la persona; usa otro punto seguro con cupo.",
            destino=destino_datos,
        )

    ruta = _ruta_salida(archivo)
    marca = datetime.now().astimezone().isoformat(timespec="seconds")

    with _LOCK:
        actual = _leer_contenido(ruta)
        if actual is None:
            return _error(
                "registrar_evacuado",
                "error_escritura",
                f"No pude leer {_ruta_relativa(ruta)}. No se registró a la persona.",
            )

        linea = _linea_registro(
            marca=marca,
            nombre=valores["nombre"],
            punto_recogida=valores["punto_recogida"],
            condicion=valores["condicion"],
            destino=destino,
            hora_llegada=valores["hora_llegada"],
            brigadista=valores["brigadista"],
        )

        try:
            temporal = _escribir_temporal(_componer_contenido(actual, linea), ruta)
        except OSError as exc:
            return _error(
                "registrar_evacuado",
                "error_escritura",
                f"No pude preparar la escritura en {_ruta_relativa(ruta)}. "
                "No se registró a la persona.",
                detalle=str(exc),
            )

        try:
            ocupado = registro_actual.ocupar(destino.id, 1)
        except Exception as exc:
            temporal.unlink(missing_ok=True)
            return _error(
                "registrar_evacuado",
                "registro_no_disponible",
                "No pude descontar el cupo del destino. No se registró a la persona.",
                detalle=str(exc),
            )

        if not ocupado:
            temporal.unlink(missing_ok=True)
            return _error(
                "registrar_evacuado",
                "sin_cupo",
                f"El destino {destino.id} — {destino.nombre} se llenó mientras "
                "se procesaba el registro. No se registró a la persona.",
                destino={**destino_datos, "cupo_restante": registro_actual.cupo(destino.id)},
            )

        try:
            os.replace(temporal, ruta)
        except OSError as exc:
            registro_actual.liberar(destino.id, 1)
            temporal.unlink(missing_ok=True)
            return _error(
                "registrar_evacuado",
                "error_escritura",
                f"No pude guardar {_ruta_relativa(ruta)}. "
                "Se revirtió el descuento de cupo.",
                detalle=str(exc),
            )

        cupo_final = registro_actual.cupo(destino.id)

    return {
        "ok": True,
        "tool": "registrar_evacuado",
        "simulacion": True,
        "registro": {
            **valores,
            "punto_seguro_destino": f"{destino.id} — {destino.nombre}",
            "fecha_registro": marca,
        },
        "destino": {
            "id": destino.id,
            "nombre": destino.nombre,
            "capacidad": destino.capacidad,
            "cupo_restante": cupo_final,
        },
        "archivo": _ruta_relativa(ruta),
        "mensaje": (
            f"Registro guardado para {valores['nombre']} en {destino.id} — "
            f"{destino.nombre}. Cupo restante: {cupo_final}. "
            + AVISO_ACADEMICO
        ),
    }


def registrar_evacuado_texto(
    nombre: str = "",
    punto_recogida: str = "",
    condicion: str = "",
    punto_seguro_destino: str = "",
    hora_llegada: str = "",
    brigadista: str = "",
) -> str:
    """Implementación de la tool: siempre devuelve JSON compacto (``str``)."""
    return _json(
        registrar_evacuado_datos(
            nombre=nombre,
            punto_recogida=punto_recogida,
            condicion=condicion,
            punto_seguro_destino=punto_seguro_destino,
            hora_llegada=hora_llegada,
            brigadista=brigadista,
        )
    )


@tool("registrar_evacuado", description=DESCRIPCION_TOOL)
def registrar_evacuado(
    nombre: str = "",
    punto_recogida: str = "",
    condicion: str = "",
    punto_seguro_destino: str = "",
    hora_llegada: str = "",
    brigadista: str = "",
) -> str:
    """Registra una persona evacuada y descuenta cupo del destino."""
    return registrar_evacuado_texto(
        nombre=nombre,
        punto_recogida=punto_recogida,
        condicion=condicion,
        punto_seguro_destino=punto_seguro_destino,
        hora_llegada=hora_llegada,
        brigadista=brigadista,
    )


TOOLS_ACCION = (registrar_evacuado,)


__all__ = [
    "CAMPOS_OBLIGATORIOS",
    "CABECERA_REGISTRO",
    "DESCRIPCION_TOOL",
    "TOOLS_ACCION",
    "registrar_evacuado",
    "registrar_evacuado_datos",
    "registrar_evacuado_texto",
]
