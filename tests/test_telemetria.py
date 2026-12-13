"""Pruebas offline del módulo de telemetría Phoenix (modo no-op e idempotencia)."""

from __future__ import annotations

import builtins
import sys
from typing import Any

import pytest

from asistente import config, telemetria


@pytest.fixture(autouse=True)
def _limpiar_telemetria(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Any:
    telemetria.reiniciar_estado_telemetria()
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no_existe.env")
    monkeypatch.delenv("PHOENIX_ENABLED", raising=False)
    monkeypatch.delenv("PHOENIX_COLLECTOR_ENDPOINT", raising=False)
    monkeypatch.delenv("PHOENIX_PROJECT", raising=False)
    monkeypatch.delenv("PHOENIX_API_KEY", raising=False)
    yield
    telemetria.reiniciar_estado_telemetria()


def test_iniciar_phoenix_es_noop_si_desactivado() -> None:
    assert telemetria.iniciar_phoenix() is False
    assert telemetria.phoenix_activo() is False

    with telemetria.contexto_traza("hilo-1", "turno-1") as ctx:
        assert ctx["activo"] is False
        assert ctx["thread_id"] == "hilo-1"
        assert ctx["turno_id"] == "turno-1"

    # Registrar atributos con telemetría apagada nunca lanza.
    telemetria.registrar_metadata_span({"ruta_segura.costo_usd": 0.001})


def test_iniciar_phoenix_degrada_si_faltan_dependencias(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PHOENIX_ENABLED", "1")
    monkeypatch.delitem(sys.modules, "phoenix.otel", raising=False)

    import_real = builtins.__import__

    def _import_sin_phoenix(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "phoenix.otel" or name.startswith("phoenix."):
            raise ImportError("phoenix no instalado")
        return import_real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _import_sin_phoenix)

    with caplog.at_level("WARNING"):
        assert telemetria.iniciar_phoenix() is False
        # Segunda llamada es idempotente y no duplica el aviso.
        assert telemetria.iniciar_phoenix() is False

    assert telemetria.phoenix_activo() is False
    assert len(caplog.records) == 1


def test_normalizar_endpoint_otlp_distingue_http_y_grpc() -> None:
    assert telemetria.normalizar_endpoint_otlp("http://localhost:6006") == (
        "http://localhost:6006/v1/traces",
        "http/protobuf",
    )
    assert telemetria.normalizar_endpoint_otlp("http://127.0.0.1:6006/v1/traces") == (
        "http://127.0.0.1:6006/v1/traces",
        "http/protobuf",
    )
    assert telemetria.normalizar_endpoint_otlp("http://localhost:4317") == (
        "http://localhost:4317",
        "grpc",
    )
