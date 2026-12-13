"""Errores de Nominatim en el motor y en los avisos de Streamlit."""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest
from requests import Response

from asistente.ui import extract_turn_events
from asistente.ui_components import _build_alert_html
from ruta_segura.geocoding import Geocoder, NominatimClient, PlaceCatalog
from ruta_segura.routing import plan_brigade, plan_evacuation


ADDRESS = "Sangolquí, junto al mercado"


def _response(status: int) -> Response:
    response = Response()
    response.status_code = status
    response.url = "https://nominatim.openstreetmap.org/search"
    response._content = b"[]" if status == 200 else b"Access denied"
    return response


def _geocoder(tmp_path) -> Geocoder:
    return Geocoder(
        catalog=PlaceCatalog(tmp_path / "catalogo.json", tmp_path / "cache.json"),
        nominatim=NominatimClient(interval_s=0),
    )


def test_nominatim_empty_result_clears_previous_provider_failure(monkeypatch, tmp_path):
    request = Mock(return_value=_response(403))
    monkeypatch.setattr("ruta_segura.geocoding.requests.get", request)
    geocoder = _geocoder(tmp_path)

    blocked = geocoder.resolve(ADDRESS)
    assert blocked.source == "nominatim_no_disponible"
    assert blocked.http_status == 403
    request.assert_called_once()

    request.return_value = _response(200)
    request.reset_mock()
    empty = geocoder.resolve(ADDRESS)
    assert empty.source == "nominatim_sin_resultado"
    assert empty.http_status is None
    assert "calle o punto de referencia" in empty.message
    assert request.call_count > 1


@pytest.mark.parametrize("tool_name", ["ruta_evacuacion", "ruta_brigada"])
def test_provider_failure_keeps_http_status_out_of_route_alert(monkeypatch, tmp_path, tool_name):
    request = Mock(return_value=_response(403))
    monkeypatch.setattr("ruta_segura.geocoding.requests.get", request)
    monkeypatch.setattr("ruta_segura.routing._create_geocoder", lambda **_: _geocoder(tmp_path))

    if tool_name == "ruta_evacuacion":
        result = plan_evacuation(ADDRESS, on_foot=True, reduced_mobility=False)
    else:
        people = [
            {"nombre": "Persona 1", "direccion": ADDRESS},
            {"nombre": "Persona 2", "direccion": "Conocoto, junto al parque"},
        ]
        result = plan_brigade(people, "furgoneta adaptada")

    request.assert_called_once()
    assert result["ok"] is False
    assert result["tool"] == tool_name
    assert result["error"] == "nominatim_no_disponible"
    assert result["detalles"][0]["estado_http"] == 403
    [event] = extract_turn_events([{"role": "tool", "content": json.dumps(result)}])
    card = _build_alert_html(event)
    assert "rs-callout--amber" in card
    assert "El servicio de ubicación no está disponible" in card
    assert "403" not in card
    assert "https://" not in card
