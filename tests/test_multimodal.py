"""Pruebas de la Fase 4: agente Multimodal.

Las pruebas normales no usan red ni ``GOOGLE_API_KEY``: inyectan un lector falso
y usan las imágenes reales solo para validar nombre, nitidez y manejo de
archivos. La lectura real con Gemini está marcada como ``integration``.
"""

from __future__ import annotations

import json

import pytest

from asistente import multimodal
from asistente.orquestador import PROMPT_SISTEMA, TOOLS_AGENTE
from ruta_segura.routing import _expandir_personas

IMAGEN_ESCENARIO = "lista_brigada_conocoto.png"
IMAGEN_BORROSA = "lista_brigada_capelo_baja_legibilidad.png"

LECTURA_ESCENARIO = {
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


def _lector_falso(_imagen: bytes, _mime: str) -> dict:
    return LECTURA_ESCENARIO


# ---------------------------------------------------------------------------
# M-01: archivos y nitidez
# ---------------------------------------------------------------------------
def test_imagen_inexistente_no_llama_al_modelo() -> None:
    def no_llamar(*_args, **_kwargs):
        raise AssertionError("no debe llamarse al lector")

    resultado = multimodal.leer_lista_brigada_datos(
        "no_existe.png", lector=no_llamar
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "imagen_no_encontrada"
    assert IMAGEN_ESCENARIO in resultado["disponibles"]


@pytest.mark.parametrize(
    "nombre",
    [
        "../lista_brigada_conocoto.png",
        "/etc/passwd.png",
        "lista_brigada_conocoto.txt",
        "",
    ],
)
def test_nombre_de_imagen_invalido(nombre: str) -> None:
    resultado = multimodal.leer_lista_brigada_datos(nombre)
    assert resultado["ok"] is False
    assert resultado["error"] == "nombre_imagen_invalido"


def test_imagen_borrosa_se_rechaza_antes_del_modelo() -> None:
    def no_llamar(*_args, **_kwargs):
        raise AssertionError("no debe llamarse al lector")

    resultado = multimodal.leer_lista_brigada_datos(
        IMAGEN_BORROSA, lector=no_llamar
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "imagen_borrosa"
    assert resultado["motivo"] == "baja_nitidez"
    assert resultado["nitidez"] < multimodal.UMBRAL_NITIDEZ


def test_imagen_corrupta_devuelve_error_sin_nameerror(tmp_path) -> None:
    (tmp_path / "corrupta.png").write_bytes(b"esto no es una imagen")

    def no_llamar(*_args, **_kwargs):
        raise AssertionError("no debe llamarse al lector")

    resultado = multimodal.leer_lista_brigada_datos(
        "corrupta.png", carpeta=tmp_path, lector=no_llamar
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "imagen_invalida"
    assert "corrupta.png" in resultado["disponibles"]


def test_imagen_subida_se_encuentra_en_uploads(
    monkeypatch, tmp_path
) -> None:
    origen = multimodal.CARPETA_IMAGENES / IMAGEN_ESCENARIO
    (tmp_path / "subida.png").write_bytes(origen.read_bytes())
    monkeypatch.setattr(multimodal, "CARPETA_UPLOADS", tmp_path)

    resultado = multimodal.leer_lista_brigada_datos(
        "subida.png", lector=_lector_falso
    )

    assert resultado["ok"] is True
    assert resultado["filas_detectadas"] == 6


def test_lector_inyectado_lee_la_imagen_real() -> None:
    resultado = multimodal.leer_lista_brigada_datos(
        IMAGEN_ESCENARIO, lector=_lector_falso
    )

    assert resultado["ok"] is True
    assert resultado["tool"] == "leer_lista_brigada"
    assert resultado["simulacion"] is True
    assert resultado["filas_detectadas"] == 6
    assert resultado["personas_en_filas_detectadas"] == 8
    assert resultado["sillas_ruedas_en_filas_detectadas"] == 2
    assert resultado["vehiculo"] == "camioneta doble cabina"
    assert resultado["base"] == "Parque La Armenia"


# ---------------------------------------------------------------------------
# M-02: esquema canónico y alias
# ---------------------------------------------------------------------------
def test_alias_del_notebook_se_normalizan() -> None:
    registro = multimodal.normalizar_registro(
        {
            "nombre": "Familia Cando (3)",
            "direccion_referencia": "San Rafael, cerca del puente",
            "condicion": "1 niña, 1 embarazada",
            "cantidad_personas": 3,
            "telefono": "09X XXX XX03",
        }
    )

    assert registro["direccion"] == "San Rafael, cerca del puente"
    assert registro["cantidad"] == 3
    assert "direccion_referencia" not in registro
    assert "cantidad_personas" not in registro


def test_familia_cando_se_expande_en_tres_personas() -> None:
    registro = multimodal.normalizar_registro(
        {
            "nombre": "Familia Cando (3)",
            "direccion_referencia": "San Rafael, cerca del puente",
            "condicion": "1 niña, 1 embarazada",
            "cantidad_personas": 3,
        }
    )

    expandidas = _expandir_personas([registro])

    assert len(expandidas) == 3
    assert all(persona["_grupo"] == "Familia Cando (3)" for persona in expandidas)


def test_sillas_se_derivan_de_la_condicion_si_faltan() -> None:
    registro = multimodal.normalizar_registro(
        {
            "nombre": "Pedro Simbaña",
            "direccion": "junto al Mercado de Conocoto",
            "condicion": "silla de ruedas",
        }
    )

    assert registro["cantidad"] == 1
    assert registro["sillas_ruedas"] == 1


def test_resumen_acepta_alias_en_las_filas() -> None:
    resultado = multimodal.resumir_lectura(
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

    assert resultado["ok"] is True
    assert resultado["registros"][0]["direccion"] == "San Rafael"
    assert resultado["personas_en_filas_detectadas"] == 3


# ---------------------------------------------------------------------------
# Faltantes, legibilidad y errores
# ---------------------------------------------------------------------------
def test_telefono_faltante_es_informativo_y_no_bloquea() -> None:
    resultado = multimodal.resumir_lectura(LECTURA_ESCENARIO)

    faltantes = {falta["campo"]: falta for falta in resultado["faltantes"]}
    assert "telefono" in faltantes
    assert faltantes["telefono"]["obligatorio"] is False
    assert resultado["requiere_revision"] is False
    assert resultado["estado"] == "ok"


def test_dato_obligatorio_faltante_requiere_revision() -> None:
    resultado = multimodal.resumir_lectura(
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

    campos = {falta["campo"] for falta in resultado["faltantes"]}
    assert "direccion" in campos
    assert resultado["requiere_revision"] is True
    assert resultado["estado"] == "parcial"


def test_lista_parcial_sin_faltantes_requiere_revision() -> None:
    resultado = multimodal.resumir_lectura(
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

    assert resultado["ok"] is True
    assert resultado["requiere_revision"] is True
    assert resultado["estado"] == "parcial"


def test_imagen_ilegible_no_inventa() -> None:
    resultado = multimodal.resumir_lectura(
        {"legibilidad": "ilegible", "registros": []}
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "sin_registros_legibles"
    assert "registros" not in resultado


def test_lectura_invalida_se_devuelve_como_error() -> None:
    resultado = multimodal.leer_lista_brigada_datos(
        IMAGEN_ESCENARIO, lector=lambda *_: {"legibilidad": "otra-cosa"}
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "lectura_invalida"


def test_falta_de_api_key_se_devuelve_como_error(monkeypatch) -> None:
    from asistente.config import ConfiguracionError

    def falla(**_kwargs):
        raise ConfiguracionError("Falta la variable GOOGLE_API_KEY.")

    monkeypatch.setattr(multimodal, "crear_llm", falla)

    resultado = multimodal.leer_lista_brigada_datos(IMAGEN_ESCENARIO)

    assert resultado["ok"] is False
    assert resultado["error"] == "configuracion"


def test_fallo_del_lector_se_devuelve_como_error() -> None:
    def falla(*_args):
        raise RuntimeError("sin red")

    resultado = multimodal.leer_lista_brigada_datos(
        IMAGEN_ESCENARIO, lector=falla
    )

    assert resultado["ok"] is False
    assert resultado["error"] == "lectura_fallida"


# ---------------------------------------------------------------------------
# Tool y orquestador
# ---------------------------------------------------------------------------
def test_tool_devuelve_json_compacto() -> None:
    crudo = multimodal.leer_lista_brigada.invoke(
        {"nombre_imagen": "no_existe.png"}
    )

    assert "\n" not in crudo
    datos = json.loads(crudo)
    assert datos["ok"] is False
    assert datos["tool"] == "leer_lista_brigada"


def test_tool_y_prompt_quedan_registrados() -> None:
    assert multimodal.leer_lista_brigada.name == "leer_lista_brigada"
    assert multimodal.leer_lista_brigada in TOOLS_AGENTE

    assert "leer_lista_brigada" in PROMPT_SISTEMA
    assert "sillas de ruedas" in PROMPT_SISTEMA
    assert "no inventes" in PROMPT_SISTEMA.lower()


# ---------------------------------------------------------------------------
# Integración real con Gemini (requiere GOOGLE_API_KEY y red)
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_lectura_real_del_escenario_con_gemini() -> None:
    from asistente.config import obtener_api_key

    obtener_api_key()
    resultado = multimodal.leer_lista_brigada_datos(IMAGEN_ESCENARIO)

    assert resultado["ok"] is True
    assert resultado["filas_detectadas"] == 6
    assert resultado["personas_en_filas_detectadas"] == 8
    assert resultado["sillas_ruedas_en_filas_detectadas"] == 2
