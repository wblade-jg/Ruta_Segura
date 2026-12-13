"""Pruebas offline del módulo de telemetría Phoenix (modo no-op e idempotencia)."""

from __future__ import annotations

import builtins
import sys
from typing import Any

import pytest

from asistente import config, telemetry


@pytest.fixture(autouse=True)
def _clean_telemetry(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Any:
    telemetry.reset_telemetry_state()
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")
    monkeypatch.delenv("PHOENIX_ENABLED", raising=False)
    monkeypatch.delenv("PHOENIX_COLLECTOR_ENDPOINT", raising=False)
    monkeypatch.delenv("PHOENIX_PROJECT", raising=False)
    monkeypatch.delenv("PHOENIX_API_KEY", raising=False)
    yield
    telemetry.reset_telemetry_state()


def test_init_phoenix_is_noop_when_disabled() -> None:
    assert telemetry.init_phoenix() is False
    assert telemetry.is_phoenix_active() is False

    with telemetry.trace_context("hilo-1", "turn-1") as ctx:
        assert ctx["active"] is False
        assert ctx["thread_id"] == "hilo-1"
        assert ctx["turn_id"] == "turn-1"

    # Registrar atributos con telemetría apagada nunca lanza.
    telemetry.record_span_metadata({"ruta_segura.cost_usd": 0.001})


def test_init_phoenix_degrades_gracefully_when_missing_deps(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PHOENIX_ENABLED", "1")
    monkeypatch.delitem(sys.modules, "phoenix.otel", raising=False)

    real_import = builtins.__import__

    def _import_without_phoenix(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "phoenix.otel" or name.startswith("phoenix."):
            raise ImportError("phoenix no instalado")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _import_without_phoenix)

    with caplog.at_level("WARNING"):
        assert telemetry.init_phoenix() is False
        # Segunda llamada es idempotente y no duplica el aviso.
        assert telemetry.init_phoenix() is False

    assert telemetry.is_phoenix_active() is False
    assert len(caplog.records) == 1


def test_normalize_otlp_endpoint_distinguishes_http_and_grpc() -> None:
    assert telemetry.normalize_otlp_endpoint("http://localhost:6006") == (
        "http://localhost:6006/v1/traces",
        "http/protobuf",
    )
    assert telemetry.normalize_otlp_endpoint("http://127.0.0.1:6006/v1/traces") == (
        "http://127.0.0.1:6006/v1/traces",
        "http/protobuf",
    )
    assert telemetry.normalize_otlp_endpoint("http://localhost:4317") == (
        "http://localhost:4317",
        "grpc",
    )
