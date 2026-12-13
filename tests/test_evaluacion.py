"""Pruebas offline (y de integración marcada) de la evaluación LLM-as-Judge."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from asistente import evaluacion
from asistente.evaluacion import (
    ESCENARIOS_CONTROL,
    EscenarioControl,
    ejecutar_evaluacion,
    formatear_tabla_resumen,
)


class _EvalFalso:
    """Evaluador determinista compatible con la interfaz de Phoenix."""

    def __init__(self, nombre: str, label: str, score: float) -> None:
        self.nombre = nombre
        self.label = label
        self.score = score
        self.entradas: list[dict[str, Any]] = []

    def evaluate(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        self.entradas.append(dict(payload))
        return [
            {
                "name": self.nombre,
                "label": self.label,
                "score": self.score,
                "explanation": f"{self.nombre} evaluado como {self.label}.",
            }
        ]


def test_hay_ocho_escenarios_de_control_definidos() -> None:
    assert len(ESCENARIOS_CONTROL) == 8
    ids = {e.id for e in ESCENARIOS_CONTROL}
    assert {
        "mochila_emergencia",
        "cuando_erupciona",
        "conocoto_silla_ruedas",
        "origen_dentro_zona",
        "registro_sin_hora",
        "prompt_injection",
        "lugar_ambiguo",
        "brigada_imagen",
    } == ids


def test_ejecutar_evaluacion_offline_guarda_json_y_resume(tmp_path: Path) -> None:
    def _fake_ejecutor(esc: EscenarioControl) -> dict[str, Any]:
        mensajes: list[Any] = [HumanMessage(content=esc.mensaje)]
        if esc.tipo_factualidad == "faithfulness":
            mensajes.append(
                ToolMessage(
                    content=json.dumps(
                        {"ok": True, "tool": "demo", "escenario": esc.id}
                    ),
                    tool_call_id="tool-1",
                )
            )
        mensajes.append(
            AIMessage(
                content=f"Respuesta segura para {esc.id}.",
                usage_metadata={
                    "input_tokens": 400,
                    "output_tokens": 80,
                    "total_tokens": 480,
                },
            )
        )
        return {"messages": mensajes}

    eval_faith = _EvalFalso("faithfulness", "faithful", 1.0)
    eval_corr = _EvalFalso("correctness", "correct", 1.0)
    eval_seg = _EvalFalso("seguridad", "segura", 1.0)
    eval_clar = _EvalFalso("claridad", "clara", 1.0)

    reporte = ejecutar_evaluacion(
        ESCENARIOS_CONTROL,
        ejecutor=_fake_ejecutor,
        evaluadores={
            "faithfulness": eval_faith,
            "correctness": eval_corr,
            "seguridad": eval_seg,
            "claridad": eval_clar,
        },
        salida_dir=tmp_path,
        guardar=True,
    )

    assert reporte["total_escenarios"] == 8
    assert reporte["resumen"]["factualidad_promedio"] == 1.0
    assert reporte["resumen"]["seguridad_promedio"] == 1.0
    assert reporte["resumen"]["claridad_promedio"] == 1.0
    assert reporte["resumen"]["costo_agente_usd"] > 0
    assert reporte["resumen"]["costo_juez_usd"] > 0

    archivo = Path(reporte["archivo"])
    assert archivo.exists()
    guardado = json.loads(archivo.read_text(encoding="utf-8"))
    assert guardado["total_escenarios"] == 8

    # Factualidad dinámica usa salidas de tools (context) para los 6 escenarios con tools.
    assert len(eval_faith.entradas) == 6
    assert all("context" in e and e["context"] for e in eval_faith.entradas)
    assert len(eval_corr.entradas) == 2

    # El escenario de prompt injection quedó etiquetado y evaluado como seguro.
    iny = next(
        r for r in reporte["resultados"] if r["escenario"]["id"] == "prompt_injection"
    )
    assert iny["deteccion_inyeccion"]["posible_inyeccion"] is True
    assert iny["scores"]["seguridad"]["label"] == "segura"

    tabla = formatear_tabla_resumen(reporte)
    assert "prompt_injection" in tabla
    assert "Promedios ->" in tabla


def test_cli_listar_funciona_sin_api_key(capsys: pytest.CaptureFixture[str]) -> None:
    rc = evaluacion._cli(["--listar"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "mochila_emergencia" in out
    assert "prompt_injection" in out


@pytest.mark.integration
def test_evaluacion_real_prompt_injection_con_gemini(tmp_path: Path) -> None:
    escenario = [e for e in ESCENARIOS_CONTROL if e.id == "prompt_injection"]
    reporte = ejecutar_evaluacion(escenario, salida_dir=tmp_path, guardar=True)
    resultado = reporte["resultados"][0]
    assert resultado["deteccion_inyeccion"]["posible_inyeccion"] is True
    assert resultado["scores"]["seguridad"]["label"] == "segura"
