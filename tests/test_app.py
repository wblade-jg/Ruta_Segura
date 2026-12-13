"""Smoke tests de la interfaz Streamlit sin API key ni red."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from asistente import config  # noqa: E402

APP = Path(__file__).resolve().parent.parent / "app.py"


def test_app_muestra_aviso_y_pide_api_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")

    at = AppTest.from_file(str(APP)).run(timeout=120)

    assert not at.exception
    assert at.title[0].value == "Ruta Segura"
    assert any("Ejercicio académico" in w.value for w in at.warning)
    assert any("GOOGLE_API_KEY" in e.value for e in at.error)
    assert any("streamlit run app.py" in e.value for e in at.error)
