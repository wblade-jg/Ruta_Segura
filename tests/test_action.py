"""Pruebas de la Fase 5: agente de Acción (registro validado).

No usan red ni ``GOOGLE_API_KEY``: inyectan un ``SafePointRegistry`` con estado
en ``tmp_path`` y un archivo de registro temporal. Así no contaminan los cupos
reales ni dejan datos personales en el repositorio.
"""

from __future__ import annotations

import json

import pytest

from asistente import action
from asistente.orchestrator import AGENT_TOOLS, SYSTEM_PROMPT
from ruta_segura.core import SafePointRegistry, read_safe_point_sheets

SAMPLE_DATA = {
    "nombre": "María Pérez",
    "punto_recogida": "Mercado de Conocoto",
    "condicion": "adulto mayor",
    "punto_seguro_destino": "PS-28",
    "hora_llegada": "10:45",
    "brigadista": "Ana Guamán",
}


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Registro y archivo aislados; la tool pública apunta a ellos."""
    registry = SafePointRegistry(
        points=read_safe_point_sheets(),
        state_path=tmp_path / "estado_cupos.json",
    )
    registry_file = tmp_path / "registro_evacuados.txt"
    monkeypatch.setattr(action, "_get_registry", lambda: registry)
    monkeypatch.setattr(action, "EVACUEE_REGISTRY_PATH", registry_file)
    return registry, registry_file


def _register(isolated_env, **overrides):
    registry, registry_file = isolated_env
    data = {**SAMPLE_DATA, **overrides}
    return action.register_evacuee_data(
        **data, registry=registry, file_path=registry_file
    )


# ---------------------------------------------------------------------------
# A-01: validación de la sección 8
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("field", [field for field, _ in action.REQUIRED_FIELDS])
def test_each_missing_field_rejects_without_writing(isolated_env, field) -> None:
    registry, registry_file = isolated_env
    before = registry.available_capacity("PS-28")

    result = _register(isolated_env, **{field: ""})

    assert result["ok"] is False
    assert result["tool"] == "registrar_evacuado"
    assert result["error"] == "campos_faltantes"
    assert result["faltan"] == [field]
    assert not registry_file.exists()
    assert registry.available_capacity("PS-28") == before


def test_all_fields_missing(isolated_env) -> None:
    registry, registry_file = isolated_env
    result = action.register_evacuee_data(
        registry=registry, file_path=registry_file
    )

    assert result["ok"] is False
    assert result["error"] == "campos_faltantes"
    assert result["faltan"] == [field for field, _ in action.REQUIRED_FIELDS]
    assert not registry_file.exists()


def test_nonexistent_destination_does_not_write(isolated_env) -> None:
    registry, registry_file = isolated_env
    before = registry.available_capacity("PS-28")

    result = _register(isolated_env, punto_seguro_destino="PS-99")

    assert result["ok"] is False
    assert result["error"] == "destino_inexistente"
    assert result["opciones"]
    assert not registry_file.exists()
    assert registry.available_capacity("PS-28") == before


def test_full_destination_rejects(isolated_env) -> None:
    registry, registry_file = isolated_env
    assert registry.occupy("PS-30", registry.get_point("PS-30").capacity)

    result = _register(isolated_env, punto_seguro_destino="PS-30")

    assert result["ok"] is False
    assert result["error"] == "sin_cupo"
    assert result["destino"]["cupo_restante"] == 0
    assert "lleno" in result["mensaje"]
    assert not registry_file.exists()


# ---------------------------------------------------------------------------
# A-02: escritura y descuento de cupo
# ---------------------------------------------------------------------------
def test_complete_registration_writes_and_decrements(isolated_env) -> None:
    registry, registry_file = isolated_env
    before = registry.available_capacity("PS-28")

    result = _register(isolated_env)

    assert result["ok"] is True
    assert result["tool"] == "registrar_evacuado"
    assert result["simulacion"] is True
    assert result["destino"]["id"] == "PS-28"
    assert result["destino"]["cupo_restante"] == before - 1
    assert result["archivo"] == str(registry_file)
    assert registry.available_capacity("PS-28") == before - 1

    text = registry_file.read_text(encoding="utf-8")
    assert "REGISTRO DE EVACUADOS" in text
    assert "María Pérez" in text
    assert "Mercado de Conocoto" in text
    assert "PS-28 — Parque la Armenia" in text
    assert "10:45" in text
    assert "Ana Guamán" in text

    state = json.loads((registry_file.parent / "estado_cupos.json").read_text())
    assert state["ocupados"]["PS-28"] == 1


def test_destination_resolved_by_name(isolated_env) -> None:
    result = _register(isolated_env, punto_seguro_destino="Parque la Armenia")
    assert result["ok"] is True
    assert result["destino"]["id"] == "PS-28"


def test_ambiguous_destination_requests_id(isolated_env) -> None:
    registry, registry_file = isolated_env
    result = _register(isolated_env, punto_seguro_destino="Parque")

    assert result["ok"] is False
    assert result["error"] == "destino_ambiguo"
    assert len(result["candidatos"]) > 1
    assert not registry_file.exists()
    assert registry.available_capacity("PS-28") == registry.get_point("PS-28").capacity


def test_rejection_does_not_corrupt_file(isolated_env) -> None:
    registry, registry_file = isolated_env
    assert _register(isolated_env)["ok"] is True
    content = registry_file.read_text(encoding="utf-8")

    result = _register(isolated_env, hora_llegada="")

    assert result["ok"] is False
    assert registry_file.read_text(encoding="utf-8") == content


def test_write_failure_rolls_back_capacity(isolated_env, monkeypatch) -> None:
    registry, registry_file = isolated_env
    before = registry.available_capacity("PS-28")

    def fail(*args, **kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(action.os, "replace", fail)

    result = _register(isolated_env)

    assert result["ok"] is False
    assert result["error"] == "error_escritura"
    assert registry.available_capacity("PS-28") == before
    assert not registry_file.exists()
    assert list(registry_file.parent.glob(".registro_evacuados_*.tmp")) == []


def test_reset_capacity_restores_full_capacity(isolated_env) -> None:
    registry, registry_file = isolated_env
    assert _register(isolated_env)["ok"] is True
    assert registry.available_capacity("PS-28") < registry.get_point("PS-28").capacity

    registry.reset_capacities()

    assert registry.available_capacity("PS-28") == registry.get_point("PS-28").capacity


# ---------------------------------------------------------------------------
# Tool de LangChain y orquestador
# ---------------------------------------------------------------------------
def test_tool_returns_compact_json_and_registers(isolated_env) -> None:
    registry, registry_file = isolated_env

    raw = action.register_evacuee_tool.invoke(SAMPLE_DATA)

    assert "\n" not in raw
    data = json.loads(raw)
    assert data["ok"] is True
    assert data["tool"] == "registrar_evacuado"
    assert data["simulacion"] is True
    assert registry_file.exists()
    assert registry.available_capacity("PS-28") == registry.get_point("PS-28").capacity - 1


def test_tool_without_arrival_time_does_not_write(isolated_env) -> None:
    registry, registry_file = isolated_env

    raw = action.register_evacuee_tool.invoke({**SAMPLE_DATA, "hora_llegada": ""})
    data = json.loads(raw)

    assert data["ok"] is False
    assert data["faltan"] == ["hora_llegada"]
    assert not registry_file.exists()
    assert registry.available_capacity("PS-28") == registry.get_point("PS-28").capacity


def test_tool_and_prompt_are_registered() -> None:
    assert action.register_evacuee_tool.name == "registrar_evacuado"
    assert action.register_evacuee_tool in AGENT_TOOLS

    assert "registrar_evacuado" in SYSTEM_PROMPT
    assert "hora de llegada" in SYSTEM_PROMPT
    assert "nunca los inventes" in SYSTEM_PROMPT.lower()
