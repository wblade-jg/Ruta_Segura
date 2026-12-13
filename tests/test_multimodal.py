"""Pruebas de la Fase 4: agente Multimodal.

Las pruebas normales no usan red ni ``GOOGLE_API_KEY``: inyectan un lector falso
y usan las imágenes reales solo para validar nombre, nitidez y manejo de
archivos. La lectura real con Gemini está marcada como ``integration``.
"""

from __future__ import annotations

import json

import pytest

from asistente import multimodal
from asistente.orchestrator import AGENT_TOOLS, SYSTEM_PROMPT
from ruta_segura.routing import expand_people

SCENARIO_IMAGE = "lista_brigada_conocoto.png"
BLURRY_IMAGE = "lista_brigada_capelo_baja_legibilidad.png"

SCENARIO_READING = {
    "legibilidad": "legible",
    "registros": [
        {
            "nombre": "Pedro Simbaña",
            "direccion": "junto al Mercado de Conocoto",
            "condicion": "silla de ruedas",
            "cantidad": 1,
            "sillas_ruedas": 1,
            "telefono": "09X XXX XX01",
        },
        {
            "nombre": "Luz Toapanta",
            "direccion": "Av. Illaló y río San Pedro",
            "condicion": "adulta mayor",
            "cantidad": 1,
            "sillas_ruedas": 0,
            "telefono": "09X XXX XX02",
        },
        {
            "nombre": "Familia Cando (3)",
            "direccion": "San Rafael, cerca del puente",
            "condicion": "1 niña, 1 embarazada",
            "cantidad": 3,
            "sillas_ruedas": 0,
            "telefono": "09X XXX XX03",
        },
        {
            "nombre": "José Guamán",
            "direccion": "Capelo, junto a la quebrada",
            "condicion": "silla de ruedas",
            "cantidad": 1,
            "sillas_ruedas": 1,
            "telefono": "09X XXX XX04",
        },
        {
            "nombre": "Teresa Ayala",
            "direccion": "Sangolquí, barrio Selva Alegre",
            "condicion": "adulta mayor",
            "cantidad": 1,
            "sillas_ruedas": 0,
            "telefono": None,
        },
        {
            "nombre": "Mario Pilco",
            "direccion": "El Triángulo, calle Isla Floreana",
            "condicion": "ninguna (ayuda)",
            "cantidad": 1,
            "sillas_ruedas": 0,
            "telefono": "09X XXX XX06",
        },
    ],
    "vehiculo": "camioneta doble cabina",
    "base": "Parque La Armenia",
}


def _fake_reader(_image: bytes, _mime: str) -> dict:
    return SCENARIO_READING


# ---------------------------------------------------------------------------
# M-01: archivos y nitidez
# ---------------------------------------------------------------------------
def test_missing_image_does_not_call_model() -> None:
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("no debe llamarse al lector")

    result = multimodal.read_brigade_sheet_data(
        "no_existe.png", reader=fail_if_called
    )

    assert result["ok"] is False
    assert result["error"] == "imagen_no_encontrada"
    assert SCENARIO_IMAGE in result["disponibles"]


@pytest.mark.parametrize(
    "name",
    [
        "../lista_brigada_conocoto.png",
        "/etc/passwd.png",
        "lista_brigada_conocoto.txt",
        "",
    ],
)
def test_invalid_image_name(name: str) -> None:
    result = multimodal.read_brigade_sheet_data(name)
    assert result["ok"] is False
    assert result["error"] == "nombre_imagen_invalido"


def test_blurry_image_rejected_before_model() -> None:
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("no debe llamarse al lector")

    result = multimodal.read_brigade_sheet_data(
        BLURRY_IMAGE, reader=fail_if_called
    )

    assert result["ok"] is False
    assert result["error"] == "imagen_borrosa"
    assert result["motivo"] == "baja_nitidez"
    assert result["nitidez"] < multimodal.SHARPNESS_THRESHOLD


def test_corrupt_image_returns_error_without_nameerror(tmp_path) -> None:
    (tmp_path / "corrupta.png").write_bytes(b"esto no es una imagen")

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("no debe llamarse al lector")

    result = multimodal.read_brigade_sheet_data(
        "corrupta.png", folder=tmp_path, reader=fail_if_called
    )

    assert result["ok"] is False
    assert result["error"] == "imagen_invalida"
    assert "corrupta.png" in result["disponibles"]


def test_uploaded_image_is_found_in_uploads(monkeypatch, tmp_path) -> None:
    source = multimodal.IMAGES_DIR_PATH / SCENARIO_IMAGE
    (tmp_path / "subida.png").write_bytes(source.read_bytes())
    monkeypatch.setattr(multimodal, "UPLOADS_DIR_PATH", tmp_path)

    result = multimodal.read_brigade_sheet_data(
        "subida.png", reader=_fake_reader
    )

    assert result["ok"] is True
    assert result["filas_detectadas"] == 6


def test_injected_reader_reads_real_image() -> None:
    result = multimodal.read_brigade_sheet_data(
        SCENARIO_IMAGE, reader=_fake_reader
    )

    assert result["ok"] is True
    assert result["tool"] == "leer_lista_brigada"
    assert result["simulacion"] is True
    assert result["filas_detectadas"] == 6
    assert result["personas_en_filas_detectadas"] == 8
    assert result["sillas_ruedas_en_filas_detectadas"] == 2
    assert result["vehiculo"] == "camioneta doble cabina"
    assert result["base"] == "Parque La Armenia"


# ---------------------------------------------------------------------------
# M-02: esquema canónico y alias
# ---------------------------------------------------------------------------
def test_notebook_aliases_are_normalized() -> None:
    record = multimodal.normalize_record(
        {
            "nombre": "Familia Cando (3)",
            "direccion_referencia": "San Rafael, cerca del puente",
            "condicion": "1 niña, 1 embarazada",
            "cantidad_personas": 3,
            "telefono": "09X XXX XX03",
        }
    )

    assert record["direccion"] == "San Rafael, cerca del puente"
    assert record["cantidad"] == 3
    assert "direccion_referencia" not in record
    assert "cantidad_personas" not in record


def test_familia_cando_expands_to_three_people() -> None:
    record = multimodal.normalize_record(
        {
            "nombre": "Familia Cando (3)",
            "direccion_referencia": "San Rafael, cerca del puente",
            "condicion": "1 niña, 1 embarazada",
            "cantidad_personas": 3,
        }
    )

    expanded = expand_people([record])

    assert len(expanded) == 3
    assert all(person["_group"] == "Familia Cando (3)" for person in expanded)


def test_wheelchairs_derived_from_condition_when_missing() -> None:
    record = multimodal.normalize_record(
        {
            "nombre": "Pedro Simbaña",
            "direccion": "junto al Mercado de Conocoto",
            "condicion": "silla de ruedas",
        }
    )

    assert record["cantidad"] == 1
    assert record["sillas_ruedas"] == 1


def test_summary_accepts_aliases_in_rows() -> None:
    result = multimodal.summarize_reading(
        {
            "legibilidad": "legible",
            "registros": [
                {
                    "nombre": "Familia Cando (3)",
                    "direccion_referencia": "San Rafael",
                    "condicion": "1 niña, 1 embarazada",
                    "cantidad_personas": 3,
                }
            ],
        }
    )

    assert result["ok"] is True
    assert result["registros"][0]["direccion"] == "San Rafael"
    assert result["personas_en_filas_detectadas"] == 3


# ---------------------------------------------------------------------------
# Faltantes, legibilidad y errores
# ---------------------------------------------------------------------------
def test_missing_phone_is_informative_and_non_blocking() -> None:
    result = multimodal.summarize_reading(SCENARIO_READING)

    missing = {item["campo"]: item for item in result["faltantes"]}
    assert "telefono" in missing
    assert missing["telefono"]["obligatorio"] is False
    assert result["requiere_revision"] is False
    assert result["estado"] == "ok"


def test_missing_required_field_requires_review() -> None:
    result = multimodal.summarize_reading(
        {
            "legibilidad": "legible",
            "registros": [
                {
                    "nombre": "Persona sin dirección",
                    "condicion": "ninguna",
                    "cantidad": 1,
                }
            ],
        }
    )

    fields = {item["campo"] for item in result["faltantes"]}
    assert "direccion" in fields
    assert result["requiere_revision"] is True
    assert result["estado"] == "parcial"


def test_partial_list_without_missing_fields_requires_review() -> None:
    result = multimodal.summarize_reading(
        {
            "legibilidad": "parcial",
            "registros": [
                {
                    "nombre": "Luz Toapanta",
                    "direccion": "Av. Illaló",
                    "condicion": "adulta mayor",
                    "cantidad": 1,
                    "telefono": "09X",
                }
            ],
        }
    )

    assert result["ok"] is True
    assert result["requiere_revision"] is True
    assert result["estado"] == "parcial"


def test_illegible_image_does_not_invent() -> None:
    result = multimodal.summarize_reading(
        {"legibilidad": "ilegible", "registros": []}
    )

    assert result["ok"] is False
    assert result["error"] == "sin_registros_legibles"
    assert "registros" not in result


def test_invalid_reading_returns_error() -> None:
    result = multimodal.read_brigade_sheet_data(
        SCENARIO_IMAGE, reader=lambda *_: {"legibilidad": "otra-cosa"}
    )

    assert result["ok"] is False
    assert result["error"] == "lectura_invalida"


def test_missing_api_key_returns_error(monkeypatch) -> None:
    from asistente.config import ConfigurationError

    def fail(**_kwargs):
        raise ConfigurationError("Falta la variable GOOGLE_API_KEY.")

    monkeypatch.setattr(multimodal, "create_llm", fail)

    result = multimodal.read_brigade_sheet_data(SCENARIO_IMAGE)

    assert result["ok"] is False
    assert result["error"] == "configuracion"


def test_reader_failure_returns_error() -> None:
    def fail(*_args):
        raise RuntimeError("sin red")

    result = multimodal.read_brigade_sheet_data(
        SCENARIO_IMAGE, reader=fail
    )

    assert result["ok"] is False
    assert result["error"] == "lectura_fallida"


# ---------------------------------------------------------------------------
# Tool y orquestador
# ---------------------------------------------------------------------------
def test_tool_returns_compact_json() -> None:
    raw = multimodal.read_brigade_sheet_tool.invoke(
        {"nombre_imagen": "no_existe.png"}
    )

    assert "\n" not in raw
    data = json.loads(raw)
    assert data["ok"] is False
    assert data["tool"] == "leer_lista_brigada"


def test_tool_and_prompt_are_registered() -> None:
    assert multimodal.read_brigade_sheet_tool.name == "leer_lista_brigada"
    assert multimodal.read_brigade_sheet_tool in AGENT_TOOLS

    assert "leer_lista_brigada" in SYSTEM_PROMPT
    assert "sillas de ruedas" in SYSTEM_PROMPT
    assert "no inventes" in SYSTEM_PROMPT.lower()


# ---------------------------------------------------------------------------
# Integración real con Gemini (requiere GOOGLE_API_KEY y red)
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_real_scenario_reading_with_gemini() -> None:
    from asistente.config import get_api_key

    get_api_key()
    result = multimodal.read_brigade_sheet_data(SCENARIO_IMAGE)

    assert result["ok"] is True
    assert result["filas_detectadas"] == 6
    assert result["personas_en_filas_detectadas"] == 8
    assert result["sillas_ruedas_en_filas_detectadas"] == 2
