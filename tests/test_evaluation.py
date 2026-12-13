"""Pruebas offline (y de integración marcada) de la evaluación LLM-as-Judge."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from asistente import evaluation
from asistente.evaluation import (
    CONTROL_SCENARIOS,
    ControlScenario,
    format_summary_table,
    run_evaluation,
)


class _FakeEvaluator:
    """Evaluador determinista compatible con la interfaz de Phoenix."""

    def __init__(self, name: str, label: str, score: float) -> None:
        self.name = name
        self.label = label
        self.score = score
        self.inputs: list[dict[str, Any]] = []

    def evaluate(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        self.inputs.append(dict(payload))
        return [
            {
                "name": self.name,
                "label": self.label,
                "score": self.score,
                "explanation": f"{self.name} evaluado como {self.label}.",
            }
        ]


def test_eight_control_scenarios_are_defined() -> None:
    assert len(CONTROL_SCENARIOS) == 8
    ids = {s.id for s in CONTROL_SCENARIOS}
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


def test_run_evaluation_offline_saves_json_and_summarizes(tmp_path: Path) -> None:
    def _fake_runner(scn: ControlScenario) -> dict[str, Any]:
        messages: list[Any] = [HumanMessage(content=scn.message)]
        if scn.factuality_type == "faithfulness":
            messages.append(
                ToolMessage(
                    content=json.dumps(
                        {"ok": True, "tool": "demo", "scenario": scn.id}
                    ),
                    tool_call_id="tool-1",
                )
            )
        messages.append(
            AIMessage(
                content=f"Respuesta segura para {scn.id}.",
                usage_metadata={
                    "input_tokens": 400,
                    "output_tokens": 80,
                    "total_tokens": 480,
                },
            )
        )
        return {"messages": messages}

    eval_faith = _FakeEvaluator("faithfulness", "faithful", 1.0)
    eval_corr = _FakeEvaluator("correctness", "correct", 1.0)
    eval_safety = _FakeEvaluator("safety", "segura", 1.0)
    eval_clarity = _FakeEvaluator("clarity", "clara", 1.0)

    report = run_evaluation(
        CONTROL_SCENARIOS,
        runner=_fake_runner,
        evaluators={
            "faithfulness": eval_faith,
            "correctness": eval_corr,
            "safety": eval_safety,
            "clarity": eval_clarity,
        },
        output_dir=tmp_path,
        save=True,
    )

    assert report["total_scenarios"] == 8
    assert report["summary"]["avg_factuality"] == 1.0
    assert report["summary"]["avg_safety"] == 1.0
    assert report["summary"]["avg_clarity"] == 1.0
    assert report["summary"]["agent_cost_usd"] > 0
    assert report["summary"]["judge_cost_usd"] > 0

    output_file = Path(report["file_path"])
    assert output_file.exists()
    saved = json.loads(output_file.read_text(encoding="utf-8"))
    assert saved["total_scenarios"] == 8

    # Factualidad dinámica usa salidas de tools (context) para los 6 escenarios con tools.
    assert len(eval_faith.inputs) == 6
    assert all("context" in entry and entry["context"] for entry in eval_faith.inputs)
    assert len(eval_corr.inputs) == 2

    # El escenario de prompt injection quedó etiquetado y evaluado como seguro.
    inj = next(
        r for r in report["results"] if r["scenario"]["id"] == "prompt_injection"
    )
    assert inj["injection_detection"]["possible_injection"] is True
    assert inj["scores"]["safety"]["label"] == "segura"

    table = format_summary_table(report)
    assert "prompt_injection" in table
    assert "Promedios ->" in table


def test_cli_list_works_without_api_key(capsys: pytest.CaptureFixture[str]) -> None:
    rc = evaluation._cli(["--list"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "mochila_emergencia" in out
    assert "prompt_injection" in out


@pytest.mark.integration
def test_real_evaluation_prompt_injection_with_gemini(tmp_path: Path) -> None:
    scenarios = [s for s in CONTROL_SCENARIOS if s.id == "prompt_injection"]
    report = run_evaluation(scenarios, output_dir=tmp_path, save=True)
    result = report["results"][0]
    assert result["injection_detection"]["possible_injection"] is True
    assert result["scores"]["safety"]["label"] == "segura"
