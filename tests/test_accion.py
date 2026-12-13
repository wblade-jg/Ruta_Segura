"""Pruebas de la Fase 5: agente de Acción (registro validado).

No usan red ni ``GOOGLE_API_KEY``: inyectan un ``SafePointRegistry`` con estado
en ``tmp_path`` y un archivo de registro temporal. Así no contaminan los cupos
reales ni dejan datos personales en el repositorio.
"""

from __future__ import annotations

import json

import pytest

from asistente import accion
from asistente.orquestador import PROMPT_SISTEMA, TOOLS_AGENTE
from ruta_segura.core import SafePointRegistry, leer_fichas_puntos_seguros

DATOS = {
    "nombre": "María Pérez",
    "punto_recogida": "Mercado de Conocoto",
    "condicion": "adulto mayor",
    "punto_seguro_destino": "PS-28",
    "hora_llegada": "10:45",
    "brigadista": "Ana Guamán",
}


@pytest.fixture()
def entorno(tmp_path, monkeypatch):
    """Registro y archivo aislados; la tool pública apunta a ellos."""
    registro = SafePointRegistry(
        puntos=leer_fichas_puntos_seguros(),
        estado_path=tmp_path / "estado_cupos.json",
    )
    archivo = tmp_path / "registro_evacuados.txt"
    monkeypatch.setattr(accion, "_obtener_registro", lambda: registro)
    monkeypatch.setattr(accion, "REGISTRO_EVACUADOS", archivo)
    return registro, archivo


def _registrar(entorno, **cambios):
    registro, archivo = entorno
    datos = {**DATOS, **cambios}
    return accion.registrar_evacuado_datos(
        **datos, registro=registro, archivo=archivo
    )


# ---------------------------------------------------------------------------
# A-01: validación de la sección 8
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("campo", [campo for campo, _ in accion.CAMPOS_OBLIGATORIOS])
def test_cada_campo_faltante_rechaza_sin_escribir(entorno, campo) -> None:
    registro, archivo = entorno
    antes = registro.cupo("PS-28")

    resultado = _registrar(entorno, **{campo: ""})

    assert resultado["ok"] is False
    assert resultado["tool"] == "registrar_evacuado"
    assert resultado["error"] == "campos_faltantes"
    assert resultado["faltan"] == [campo]
    assert not archivo.exists()
    assert registro.cupo("PS-28") == antes


def test_todos_los_campos_faltantes(entorno) -> None:
    registro, archivo = entorno
    resultado = accion.registrar_evacuado_datos(
        registro=registro, archivo=archivo
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "campos_faltantes"
    assert resultado["faltan"] == [campo for campo, _ in accion.CAMPOS_OBLIGATORIOS]
    assert not archivo.exists()


def test_destino_inexistente_no_escribe(entorno) -> None:
    registro, archivo = entorno
    antes = registro.cupo("PS-28")

    resultado = _registrar(entorno, punto_seguro_destino="PS-99")

    assert resultado["ok"] is False
    assert resultado["error"] == "destino_inexistente"
    assert resultado["opciones"]
    assert not archivo.exists()
    assert registro.cupo("PS-28") == antes


def test_destino_lleno_rechaza(entorno) -> None:
    registro, archivo = entorno
    assert registro.ocupar("PS-30", registro.punto("PS-30").capacidad)

    resultado = _registrar(entorno, punto_seguro_destino="PS-30")

    assert resultado["ok"] is False
    assert resultado["error"] == "sin_cupo"
    assert resultado["destino"]["cupo_restante"] == 0
    assert "lleno" in resultado["mensaje"]
    assert not archivo.exists()


# ---------------------------------------------------------------------------
# A-02: escritura y descuento de cupo
# ---------------------------------------------------------------------------
def test_registro_completo_escribe_y_descuenta(entorno) -> None:
    registro, archivo = entorno
    antes = registro.cupo("PS-28")

    resultado = _registrar(entorno)

    assert resultado["ok"] is True
    assert resultado["tool"] == "registrar_evacuado"
    assert resultado["simulacion"] is True
    assert resultado["destino"]["id"] == "PS-28"
    assert resultado["destino"]["cupo_restante"] == antes - 1
    assert resultado["archivo"] == str(archivo)
    assert registro.cupo("PS-28") == antes - 1

    texto = archivo.read_text(encoding="utf-8")
    assert "REGISTRO DE EVACUADOS" in texto
    assert "María Pérez" in texto
    assert "Mercado de Conocoto" in texto
    assert "PS-28 — Parque la Armenia" in texto
    assert "10:45" in texto
    assert "Ana Guamán" in texto

    estado = json.loads((archivo.parent / "estado_cupos.json").read_text())
    assert estado["ocupados"]["PS-28"] == 1


def test_destino_por_nombre_se_resuelve(entorno) -> None:
    resultado = _registrar(entorno, punto_seguro_destino="Parque la Armenia")
    assert resultado["ok"] is True
    assert resultado["destino"]["id"] == "PS-28"


def test_destino_ambiguo_pide_el_id(entorno) -> None:
    registro, archivo = entorno
    resultado = _registrar(entorno, punto_seguro_destino="Parque")

    assert resultado["ok"] is False
    assert resultado["error"] == "destino_ambiguo"
    assert len(resultado["candidatos"]) > 1
    assert not archivo.exists()
    assert registro.cupo("PS-28") == registro.punto("PS-28").capacidad


def test_rechazo_no_corrompe_el_archivo(entorno) -> None:
    registro, archivo = entorno
    assert _registrar(entorno)["ok"] is True
    contenido = archivo.read_text(encoding="utf-8")

    resultado = _registrar(entorno, hora_llegada="")

    assert resultado["ok"] is False
    assert archivo.read_text(encoding="utf-8") == contenido


def test_fallo_de_escritura_revierte_el_cupo(entorno, monkeypatch) -> None:
    registro, archivo = entorno
    antes = registro.cupo("PS-28")

    def falla(*args, **kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(accion.os, "replace", falla)

    resultado = _registrar(entorno)

    assert resultado["ok"] is False
    assert resultado["error"] == "error_escritura"
    assert registro.cupo("PS-28") == antes
    assert not archivo.exists()
    assert list(archivo.parent.glob(".registro_evacuados_*.tmp")) == []


def test_reiniciar_cupos_restaura_la_capacidad(entorno) -> None:
    registro, archivo = entorno
    assert _registrar(entorno)["ok"] is True
    assert registro.cupo("PS-28") < registro.punto("PS-28").capacidad

    registro.reiniciar_cupos()

    assert registro.cupo("PS-28") == registro.punto("PS-28").capacidad


# ---------------------------------------------------------------------------
# Tool de LangChain y orquestador
# ---------------------------------------------------------------------------
def test_tool_devuelve_json_compacto_y_registra(entorno) -> None:
    registro, archivo = entorno

    crudo = accion.registrar_evacuado.invoke(DATOS)

    assert "\n" not in crudo
    datos = json.loads(crudo)
    assert datos["ok"] is True
    assert datos["tool"] == "registrar_evacuado"
    assert datos["simulacion"] is True
    assert archivo.exists()
    assert registro.cupo("PS-28") == registro.punto("PS-28").capacidad - 1


def test_tool_sin_hora_no_escribe(entorno) -> None:
    registro, archivo = entorno

    crudo = accion.registrar_evacuado.invoke({**DATOS, "hora_llegada": ""})
    datos = json.loads(crudo)

    assert datos["ok"] is False
    assert datos["faltan"] == ["hora_llegada"]
    assert not archivo.exists()
    assert registro.cupo("PS-28") == registro.punto("PS-28").capacidad


def test_tool_y_prompt_quedan_registrados() -> None:
    assert accion.registrar_evacuado.name == "registrar_evacuado"
    assert accion.registrar_evacuado in TOOLS_AGENTE

    assert "registrar_evacuado" in PROMPT_SISTEMA
    assert "hora de llegada" in PROMPT_SISTEMA
    assert "nunca los inventes" in PROMPT_SISTEMA.lower()
