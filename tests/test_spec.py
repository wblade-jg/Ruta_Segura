"""Casos de aceptación de la especificación de ubicación y rutas."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ruta_segura import config
from ruta_segura.core import SafePointRegistry
from ruta_segura.geocoding import (
    Geocoder,
    NominatimClient,
    PlaceCatalog,
    clean_colloquial_fillers,
)
from ruta_segura.graph import get_network
from ruta_segura.routing import plan_brigade, plan_evacuation


@pytest.fixture(autouse=True)
def clean_capacities(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(config, "CAPACITY_STATE_PATH", tmp_path / "estado_cupos.json")
    SafePointRegistry.reset_singleton()
    registry = SafePointRegistry.instance()
    registry.reset_capacities()
    yield
    SafePointRegistry.reset_singleton()


def _map_path_from(payload: dict[str, Any]) -> Path:
    assert payload.get("mapa"), "La salida no incluye la ruta del mapa."
    return config.BASE_DIR / payload["mapa"]


def _raw_invoke(tool: Any, payload: dict[str, Any]) -> str:
    return tool.invoke(payload) if hasattr(tool, "invoke") else tool(**payload)


# ---------------------------------------------------------------------------
# Geocodificación
# ---------------------------------------------------------------------------
def test_geocoding_mercado_conocoto():
    geocoder = Geocoder(use_network=False)
    r = geocoder.resolve("Mercado de Conocoto")
    assert r.ok
    assert r.lat == pytest.approx(-0.2976612, abs=0.001)
    assert r.lon == pytest.approx(-78.4802209, abs=0.001)
    assert config.is_within_bbox(r.lat, r.lon)


def test_geocoding_brigade_list():
    geocoder = Geocoder(use_network=False)
    references = [
        "junto al Mercado de Conocoto",
        "Av. Ilaló y río San Pedro",
        "San Rafael, cerca del puente",
        "Capelo, junto a la quebrada",
        "Sangolquí, barrio Selva Alegre",
        "El Triángulo, calle Isla Floreana",
    ]
    for text in references:
        r = geocoder.resolve(text)
        assert r.ok, f"No se pudo resolver {text!r}: {r.message}"
        assert config.is_within_bbox(r.lat, r.lon)


def test_disambiguation_isla_floreana():
    geocoder = Geocoder(use_network=False)
    r = geocoder.resolve("Isla Floreana")
    assert not r.ok
    assert r.needs_disambiguation
    assert len(r.candidates) >= 2


def test_coordinate_out_of_bbox():
    geocoder = Geocoder(use_network=False)
    r = geocoder.resolve(lat=-0.183571, lon=-78.484458)  # Parque La Carolina
    assert not r.ok
    assert r.within_bbox is False
    assert "fuera" in r.message.lower()


def test_normalization_and_nominatim_variants():
    assert clean_colloquial_fillers("junto al Mercado de Conocoto") == "mercado de conocoto"
    assert clean_colloquial_fillers("San Rafael, cerca del puente") == "san rafael"
    assert clean_colloquial_fillers("Capelo, junto a la quebrada") == "capelo"

    geocoder = Geocoder(use_network=False)
    variants = geocoder._nominatim_variants("Capelo, junto a la quebrada")
    assert "capelo, Sangolquí" in variants
    assert "capelo" in variants


def test_nominatim_required_params(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return []

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        captured["headers"] = headers
        return FakeResponse()

    monkeypatch.setattr("ruta_segura.geocoding.requests.get", fake_get)
    client = NominatimClient(interval_s=0)
    assert client.search("Mercado de Conocoto") == []
    assert captured["params"]["countrycodes"] == "ec"
    assert captured["params"]["bounded"] == 1
    assert captured["params"]["viewbox"] == config.VIEWBOX
    assert "RutaSegura" in captured["headers"]["User-Agent"]


def test_nominatim_fallback_and_cache(tmp_path):
    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.last_error = ""

        def search(self, text, limit=5):
            return [
                {
                    "lat": "-0.3010",
                    "lon": "-78.4750",
                    "display_name": "Dirección de prueba, Conocoto",
                    "name": "Dirección de prueba",
                    "importance": 0.2,
                    "address": {"suburb": "Conocoto", "city": "Quito"},
                }
            ]

    cache = tmp_path / "cache.json"
    catalog = PlaceCatalog(cache_path=cache)
    geocoder = Geocoder(
        catalog=catalog,
        nominatim=FakeNominatim(),
        use_network=True,
    )
    r = geocoder.resolve("Dirección de prueba 123")
    assert r.ok
    assert r.source == "nominatim"
    assert cache.exists()

    # La segunda consulta ya sale de la caché local, sin red.
    catalog2 = PlaceCatalog(cache_path=cache)
    geocoder2 = Geocoder(catalog=catalog2, use_network=False)
    r2 = geocoder2.resolve("Dirección de prueba 123")
    assert r2.ok
    assert r2.source == "catalogo_local"


def test_allow_network_false_overrides_use_network() -> None:
    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.calls = 0
            self.last_error = ""

        def search(self, text, limit=5):
            self.calls += 1
            return []

    fake = FakeNominatim()
    geocoder = Geocoder(nominatim=fake, use_network=True)
    r = geocoder.resolve(
        "zzzz calle inventada 12345", allow_network=False
    )

    assert not r.ok
    assert r.source == "sin_red"
    assert fake.calls == 0


def test_allow_network_true_overrides_use_network(tmp_path) -> None:
    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.calls = 0
            self.last_error = ""

        def search(self, text, limit=5):
            self.calls += 1
            return [
                {
                    "lat": "-0.3010",
                    "lon": "-78.4750",
                    "display_name": "Dirección de prueba, Conocoto",
                    "name": "Dirección de prueba",
                    "importance": 0.2,
                    "address": {"suburb": "Conocoto", "city": "Quito"},
                }
            ]

    fake = FakeNominatim()
    catalog = PlaceCatalog(cache_path=tmp_path / "cache.json")
    geocoder = Geocoder(
        catalog=catalog, nominatim=fake, use_network=False
    )
    r = geocoder.resolve("Dirección de prueba 123", allow_network=True)

    assert r.ok
    assert r.source == "nominatim"
    assert fake.calls == 1


# ---------------------------------------------------------------------------
# Puntos seguros y grafo seguro
# ---------------------------------------------------------------------------
def test_safe_points_filter():
    registry = SafePointRegistry.instance()
    ids = {p.id for p in registry.candidates()}
    assert ids == {"PS-11", "PS-27", "PS-12", "PS-28"}


def test_no_available_capacity():
    registry = SafePointRegistry.instance()
    for p in registry.candidates(require_capacity=False):
        assert registry.occupy(p.id, p.capacity)
    payload = plan_evacuation(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        False,
        use_network=False,
    )
    assert payload["ok"] is False
    assert payload["error"] == "sin_cupo"


def test_safe_graph_removes_cotopaxi_edges():
    network = get_network()
    assert network.safe["walk"].number_of_edges() < network.complete["walk"].number_of_edges()
    assert network.safe["drive"].number_of_edges() < network.complete["drive"].number_of_edges()
    assert network.removed_edges["walk"] > 0
    assert network.removed_edges["drive"] > 0


# ---------------------------------------------------------------------------
# Ruta de evacuación
# ---------------------------------------------------------------------------
def test_evacuation_route_market():
    payload = plan_evacuation(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        True,
        use_network=False,
    )
    assert payload["ok"] is True
    assert payload["destino"]["id"] == "PS-11"
    assert payload["distancia_km"] > 0
    assert payload["requiere_vehiculo_brigada"] is True
    assert payload["comparacion"]["seguro_km"] > 0
    assert _map_path_from(payload).exists()


def test_origin_inside_threat_zone():
    payload = plan_evacuation(
        {"nombre": "Av. Ilaló y río San Pedro", "lat": -0.3015, "lon": -78.4625},
        True,
        False,
        use_network=False,
    )
    assert payload["ok"] is True
    assert payload["salida_zona"]["dentro_amenaza"] is True
    assert payload["salida_zona"]["tramo_m"] >= 0
    assert payload["comparacion"]["completo_cruza_cotopaxi"] is True
    assert payload["comparacion"]["seguro_cruza_cotopaxi"] is True
    assert _map_path_from(payload).exists()


def test_comparison_crosses_threat_zone():
    payload = plan_evacuation(
        {"nombre": "San Rafael", "lat": -0.3094053, "lon": -78.4557658},
        True,
        False,
        use_network=False,
    )
    assert payload["ok"] is True
    assert payload["comparacion"]["completo_cruza_cotopaxi"] is True
    assert payload["comparacion"]["seguro_cruza_cotopaxi"] is False


def test_compact_json_output():
    from ruta_segura import evacuate_route_tool

    output = _raw_invoke(
        evacuate_route_tool,
        {
            "origen": {
                "nombre": "Mercado de Conocoto",
                "lat": -0.2976612,
                "lon": -78.4802209,
            },
            "a_pie": True,
            "movilidad_reducida": False,
        },
    )
    assert isinstance(output, str)
    assert "\n" not in output
    payload = json.loads(output)
    assert payload["ok"] is True
    assert "aviso" not in payload
    assert "EJERCICIO ACADÉMICO" not in output


def test_map_contains_layers():
    payload = plan_evacuation(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        False,
        use_network=False,
    )
    html = _map_path_from(payload).read_text(encoding="utf-8")
    assert "Cotopaxi" in html
    assert "Ruta segura" in html
    assert "Ejercicio académico" in html
    assert "ECU 911" in html
    assert '<details class="rs-aviso-mapa" open' in html
    assert "<summary>⚠️ Aviso del simulacro</summary>" in html


def test_map_layer_control_added_after_layers():
    evac = plan_evacuation(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        False,
        use_network=False,
    )
    html_evac = _map_path_from(evac).read_text(encoding="utf-8")
    assert "L.control.layers(" in html_evac
    assert "var geo_json_" in html_evac
    assert html_evac.rindex("var geo_json_") < html_evac.index("L.control.layers(")

    brigade = plan_brigade(
        SAMPLE_PEOPLE[:2], "camioneta doble cabina", use_network=False
    )
    html_brigade = _map_path_from(brigade).read_text(encoding="utf-8")
    assert "L.control.layers(" in html_brigade
    assert "var geo_json_" in html_brigade
    assert "var feature_group_" in html_brigade
    assert html_brigade.rindex("var geo_json_") < html_brigade.index("L.control.layers(")
    assert html_brigade.rindex("var feature_group_") < html_brigade.index(
        "L.control.layers("
    )


# ---------------------------------------------------------------------------
# Ruta de brigada
# ---------------------------------------------------------------------------
SAMPLE_PEOPLE = [
    {
        "nombre": "Pedro Simbaña",
        "direccion": "junto al Mercado de Conocoto",
        "condicion": "silla de ruedas",
    },
    {
        "nombre": "Luz Toapanta",
        "direccion": "Av. Ilaló y río San Pedro",
        "condicion": "adulta mayor",
    },
    {
        "nombre": "Familia Cando",
        "cantidad": 3,
        "direccion": "San Rafael, cerca del puente",
        "condicion": "1 niña, 1 embarazada",
    },
    {
        "nombre": "José Guamán",
        "direccion": "Capelo, junto a la quebrada",
        "condicion": "silla de ruedas",
    },
    {
        "nombre": "Teresa Ayala",
        "direccion": "Sangolquí, barrio Selva Alegre",
        "condicion": "adulta mayor",
    },
    {
        "nombre": "Mario Pilco",
        "direccion": "El Triángulo, calle Isla Floreana",
        "condicion": "ninguna (ayuda)",
    },
]


def test_brigade_pickup_truck():
    payload = plan_brigade(SAMPLE_PEOPLE, "camioneta doble cabina", use_network=False)
    assert payload["ok"] is True
    assert payload["personas"] == 8
    assert payload["sillas_ruedas"] == 2
    assert payload["total"]["viajes"] == 3
    assert payload["viajes"][0]["ocupacion"] == 4
    assert "tsp" in payload["viajes"][0]
    assert _map_path_from(payload).exists()


def test_brigade_accepts_multimodal_aliases():
    people = [
        {
            "nombre": "Familia Cando",
            "direccion_referencia": "San Rafael, cerca del puente",
            "condicion": "1 niña, 1 embarazada",
            "cantidad_personas": 3,
        }
    ]
    payload = plan_brigade(
        people, "furgoneta adaptada", use_network=False
    )

    assert payload["ok"] is True
    assert payload["personas"] == 3
    assert payload["sillas_ruedas"] == 0
    assert _map_path_from(payload).exists()


def test_brigade_distance_includes_exit_segment(monkeypatch):
    from ruta_segura import routing

    people = [
        {
            "nombre": "Dentro de Cotopaxi",
            "lat": -0.3015,
            "lon": -78.4625,
            "condicion": "ninguna",
        }
    ]

    original = routing.path_length
    monkeypatch.setattr(routing, "path_length", lambda _G, _p: 1000.0)
    payload = plan_brigade(people, "camioneta doble cabina", use_network=False)
    monkeypatch.setattr(routing, "path_length", original)

    assert payload["ok"] is True
    trip = payload["viajes"][0]
    assert trip["salida_zona_m"] > 0
    # Tres tramos de 1 km (base -> persona -> destino -> base) más la salida.
    expected = round((3 * 1000.0 + trip["salida_zona_m"]) / 1000.0, 2)
    assert trip["distancia_km"] == pytest.approx(expected, abs=0.01)


def test_brigade_adapted_van():
    payload = plan_brigade(SAMPLE_PEOPLE, "furgoneta adaptada", use_network=False)
    assert payload["ok"] is True
    assert payload["total"]["viajes"] == 2
    assert _map_path_from(payload).exists()


def test_brigade_invalid_vehicle():
    payload = plan_brigade(SAMPLE_PEOPLE, "", use_network=False)
    assert payload["ok"] is False
    assert payload["error"] == "vehiculo_invalido"
    assert "camioneta doble cabina" in payload["opciones"]
    assert "furgoneta adaptada" in payload["opciones"]


def test_unknown_address_with_sector_does_not_collapse_to_centroid(tmp_path: Path):
    calls: list[str] = []

    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.last_error = ""

        def search(self, text: str, limit: int = 5):
            calls.append(text)
            return [
                {
                    "lat": "-0.2990",
                    "lon": "-78.4780",
                    "name": "Calle García Moreno 450",
                    "display_name": "Calle García Moreno 450, Conocoto, Quito",
                    "address": {"suburb": "Conocoto"},
                    "importance": 0.5,
                }
            ]

    catalog = PlaceCatalog(cache_path=tmp_path / "cache.json")
    geocoder = Geocoder(catalog=catalog, nominatim=FakeNominatim(), use_network=True)
    r = geocoder.resolve("Calle García Moreno 450, Conocoto")
    assert r.ok is True
    assert r.source == "nominatim"
    assert calls


def test_expand_people_respects_wheelchairs_in_groups():
    from ruta_segura.routing import expand_people

    group = [
        {
            "nombre": "Familia Pérez",
            "direccion": "Mercado de Conocoto",
            "condicion": "1 silla de ruedas",
            "cantidad": 3,
            "sillas_ruedas": 1,
        }
    ]
    expanded = expand_people(group)
    assert len(expanded) == 3
    wheelchairs = [p for p in expanded if "silla" in p["condicion"].lower()]
    assert len(wheelchairs) == 1


def test_evacuate_route_none_on_foot_returns_data_error():
    from ruta_segura.routing import evacuate_route_tool

    raw = evacuate_route_tool.invoke(
        {"origen": {"nombre": "Mercado de Conocoto"}, "a_pie": None}
    )
    data = json.loads(raw)
    assert data["ok"] is False
    assert data["error"] == "datos_incompletos"


def test_map_escapes_html_in_popups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "OUTPUTS_DIR", tmp_path)
    payload = plan_evacuation(
        {"nombre": '<script>alert("xss")</script>', "lat": -0.2976, "lon": -78.4802},
        on_foot=True,
        reduced_mobility=False,
        use_network=False,
    )
    assert payload["ok"] is True
    content = Path(payload["mapa"]).read_text(encoding="utf-8")
    assert '<script>alert("xss")</script>' not in content
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in content
