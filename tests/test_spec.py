"""Casos de aceptación de la especificación de ubicación y rutas."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ruta_segura import config
from ruta_segura.core import SafePointRegistry
from ruta_segura.geocoding import (
    CatalogoLugares,
    Geocoder,
    NominatimClient,
    limpiar_muletillas,
)
from ruta_segura.graph import get_network
from ruta_segura.routing import _plan_brigada, _plan_evacuacion


@pytest.fixture(autouse=True)
def cupos_limpios(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(config, "ESTADO_CUPOS", tmp_path / "estado_cupos.json")
    SafePointRegistry.reiniciar_singleton()
    registro = SafePointRegistry.instancia()
    registro.reiniciar_cupos()
    yield
    SafePointRegistry.reiniciar_singleton()


def _mapa_de(payload: dict[str, Any]) -> Path:
    assert payload.get("mapa"), "La salida no incluye la ruta del mapa."
    return config.BASE_DIR / payload["mapa"]


def _raw(tool: Any, payload: dict[str, Any]) -> str:
    return tool.invoke(payload) if hasattr(tool, "invoke") else tool(**payload)


# ---------------------------------------------------------------------------
# Geocodificación
# ---------------------------------------------------------------------------
def test_geocodificacion_mercado_conocoto():
    geocoder = Geocoder(usar_red=False)
    r = geocoder.resolver("Mercado de Conocoto")
    assert r.ok
    assert r.lat == pytest.approx(-0.2976612, abs=0.001)
    assert r.lon == pytest.approx(-78.4802209, abs=0.001)
    assert config.dentro_bbox(r.lat, r.lon)


def test_geocodificacion_lista_brigada():
    geocoder = Geocoder(usar_red=False)
    referencias = [
        "junto al Mercado de Conocoto",
        "Av. Ilaló y río San Pedro",
        "San Rafael, cerca del puente",
        "Capelo, junto a la quebrada",
        "Sangolquí, barrio Selva Alegre",
        "El Triángulo, calle Isla Floreana",
    ]
    for texto in referencias:
        r = geocoder.resolver(texto)
        assert r.ok, f"No se pudo resolver {texto!r}: {r.mensaje}"
        assert config.dentro_bbox(r.lat, r.lon)


def test_desambiguacion_isla_floreana():
    geocoder = Geocoder(usar_red=False)
    r = geocoder.resolver("Isla Floreana")
    assert not r.ok
    assert r.necesita_desambiguacion
    assert len(r.candidatos) >= 2


def test_coordenada_fuera_del_bbox():
    geocoder = Geocoder(usar_red=False)
    r = geocoder.resolver(lat=-0.183571, lon=-78.484458)  # Parque La Carolina
    assert not r.ok
    assert r.dentro_bbox is False
    assert "fuera" in r.mensaje.lower()


def test_normalizacion_y_variantes_nominatim():
    assert limpiar_muletillas("junto al Mercado de Conocoto") == "mercado de conocoto"
    assert limpiar_muletillas("San Rafael, cerca del puente") == "san rafael"
    assert limpiar_muletillas("Capelo, junto a la quebrada") == "capelo"

    geocoder = Geocoder(usar_red=False)
    variantes = geocoder._variantes_nominatim("Capelo, junto a la quebrada")
    assert "capelo, Sangolquí" in variantes
    assert "capelo" in variantes


def test_nominatim_parametros_obligatorios(monkeypatch):
    capturado = {}

    class Respuesta:
        def raise_for_status(self):
            return None

        def json(self):
            return []

    def fake_get(url, params=None, headers=None, timeout=None):
        capturado["url"] = url
        capturado["params"] = params
        capturado["headers"] = headers
        return Respuesta()

    monkeypatch.setattr("ruta_segura.geocoding.requests.get", fake_get)
    cliente = NominatimClient(intervalo_s=0)
    assert cliente.buscar("Mercado de Conocoto") == []
    assert capturado["params"]["countrycodes"] == "ec"
    assert capturado["params"]["bounded"] == 1
    assert capturado["params"]["viewbox"] == config.VIEWBOX
    assert "RutaSegura" in capturado["headers"]["User-Agent"]


def test_fallback_nominatim_y_cache(tmp_path):
    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.ultimo_error = ""

        def buscar(self, texto, limite=5):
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
    catalogo = CatalogoLugares(cache_path=cache)
    geocoder = Geocoder(
        catalogo=catalogo,
        nominatim=FakeNominatim(),
        usar_red=True,
    )
    r = geocoder.resolver("Dirección de prueba 123")
    assert r.ok
    assert r.fuente == "nominatim"
    assert cache.exists()

    # La segunda consulta ya sale de la caché local, sin red.
    catalogo2 = CatalogoLugares(cache_path=cache)
    geocoder2 = Geocoder(catalogo=catalogo2, usar_red=False)
    r2 = geocoder2.resolver("Dirección de prueba 123")
    assert r2.ok
    assert r2.fuente == "catalogo_local"


def test_permitir_red_false_anula_usar_red() -> None:
    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.llamadas = 0
            self.ultimo_error = ""

        def buscar(self, texto, limite=5):
            self.llamadas += 1
            return []

    fake = FakeNominatim()
    geocoder = Geocoder(nominatim=fake, usar_red=True)
    r = geocoder.resolver(
        "zzzz calle inventada 12345", permitir_red=False
    )

    assert not r.ok
    assert r.fuente == "sin_red"
    assert fake.llamadas == 0


def test_permitir_red_true_anula_usar_red(tmp_path) -> None:
    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.llamadas = 0
            self.ultimo_error = ""

        def buscar(self, texto, limite=5):
            self.llamadas += 1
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
    catalogo = CatalogoLugares(cache_path=tmp_path / "cache.json")
    geocoder = Geocoder(
        catalogo=catalogo, nominatim=fake, usar_red=False
    )
    r = geocoder.resolver("Dirección de prueba 123", permitir_red=True)

    assert r.ok
    assert r.fuente == "nominatim"
    assert fake.llamadas == 1


# ---------------------------------------------------------------------------
# Puntos seguros y grafo seguro
# ---------------------------------------------------------------------------
def test_filtro_de_puntos_seguros():
    registro = SafePointRegistry.instancia()
    ids = {p.id for p in registro.candidatos()}
    assert ids == {"PS-11", "PS-27", "PS-12", "PS-28"}


def test_sin_cupos_disponibles():
    registro = SafePointRegistry.instancia()
    for p in registro.candidatos(requerir_cupo=False):
        assert registro.ocupar(p.id, p.capacidad)
    payload = _plan_evacuacion(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        False,
        usar_red=False,
    )
    assert payload["ok"] is False
    assert payload["error"] == "sin_cupo"


def test_grafo_seguro_elimina_aristas_cotopaxi():
    red = get_network()
    assert red.seguro["walk"].number_of_edges() < red.completo["walk"].number_of_edges()
    assert red.seguro["drive"].number_of_edges() < red.completo["drive"].number_of_edges()
    assert red.eliminadas["walk"] > 0
    assert red.eliminadas["drive"] > 0


# ---------------------------------------------------------------------------
# Ruta de evacuación
# ---------------------------------------------------------------------------
def test_ruta_evacuacion_mercado():
    payload = _plan_evacuacion(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        True,
        usar_red=False,
    )
    assert payload["ok"] is True
    assert payload["destino"]["id"] == "PS-11"
    assert payload["distancia_km"] > 0
    assert payload["requiere_vehiculo_brigada"] is True
    assert payload["comparacion"]["seguro_km"] > 0
    assert _mapa_de(payload).exists()


def test_origen_dentro_de_amenaza():
    payload = _plan_evacuacion(
        {"nombre": "Av. Ilaló y río San Pedro", "lat": -0.3015, "lon": -78.4625},
        True,
        False,
        usar_red=False,
    )
    assert payload["ok"] is True
    assert payload["salida_zona"]["dentro_amenaza"] is True
    assert payload["salida_zona"]["tramo_m"] >= 0
    assert payload["comparacion"]["completo_cruza_cotopaxi"] is True
    assert payload["comparacion"]["seguro_cruza_cotopaxi"] is True
    assert _mapa_de(payload).exists()


def test_comparacion_cruza_zona():
    payload = _plan_evacuacion(
        {"nombre": "San Rafael", "lat": -0.3094053, "lon": -78.4557658},
        True,
        False,
        usar_red=False,
    )
    assert payload["ok"] is True
    assert payload["comparacion"]["completo_cruza_cotopaxi"] is True
    assert payload["comparacion"]["seguro_cruza_cotopaxi"] is False


def test_salida_json_compacta():
    from ruta_segura import ruta_evacuacion

    salida = _raw(
        ruta_evacuacion,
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
    assert isinstance(salida, str)
    assert "\n" not in salida
    payload = json.loads(salida)
    assert payload["ok"] is True
    assert "aviso" not in payload
    assert "EJERCICIO ACADÉMICO" not in salida


def test_mapa_contiene_capas():
    payload = _plan_evacuacion(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        False,
        usar_red=False,
    )
    html = _mapa_de(payload).read_text(encoding="utf-8")
    assert "Cotopaxi" in html
    assert "Ruta segura" in html
    assert "Ejercicio académico" in html
    assert "ECU 911" in html
    assert '<details class="rs-aviso-mapa" open' in html
    assert "<summary>⚠️ Aviso del simulacro</summary>" in html


def test_mapa_layer_control_se_agrega_despues_de_capas():
    evac = _plan_evacuacion(
        {"nombre": "Mercado de Conocoto", "lat": -0.2976612, "lon": -78.4802209},
        True,
        False,
        usar_red=False,
    )
    html_evac = _mapa_de(evac).read_text(encoding="utf-8")
    assert "L.control.layers(" in html_evac
    assert "var geo_json_" in html_evac
    assert html_evac.rindex("var geo_json_") < html_evac.index("L.control.layers(")

    brigada = _plan_brigada(
        PERSONAS[:2], "camioneta doble cabina", usar_red=False
    )
    html_brigada = _mapa_de(brigada).read_text(encoding="utf-8")
    assert "L.control.layers(" in html_brigada
    assert "var geo_json_" in html_brigada
    assert "var feature_group_" in html_brigada
    assert html_brigada.rindex("var geo_json_") < html_brigada.index("L.control.layers(")
    assert html_brigada.rindex("var feature_group_") < html_brigada.index(
        "L.control.layers("
    )


# ---------------------------------------------------------------------------
# Ruta de brigada
# ---------------------------------------------------------------------------
PERSONAS = [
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


def test_brigada_camioneta_doble_cabina():
    payload = _plan_brigada(PERSONAS, "camioneta doble cabina", usar_red=False)
    assert payload["ok"] is True
    assert payload["personas"] == 8
    assert payload["sillas_ruedas"] == 2
    assert payload["total"]["viajes"] == 3
    assert payload["viajes"][0]["ocupacion"] == 4
    assert "tsp" in payload["viajes"][0]
    assert _mapa_de(payload).exists()


def test_brigada_acepta_alias_del_multimodal():
    personas = [
        {
            "nombre": "Familia Cando",
            "direccion_referencia": "San Rafael, cerca del puente",
            "condicion": "1 niña, 1 embarazada",
            "cantidad_personas": 3,
        }
    ]
    payload = _plan_brigada(
        personas, "furgoneta adaptada", usar_red=False
    )

    assert payload["ok"] is True
    assert payload["personas"] == 3
    assert payload["sillas_ruedas"] == 0
    assert _mapa_de(payload).exists()


def test_brigada_distancia_incluye_tramo_de_salida(monkeypatch):
    from ruta_segura import routing

    personas = [
        {
            "nombre": "Dentro de Cotopaxi",
            "lat": -0.3015,
            "lon": -78.4625,
            "condicion": "ninguna",
        }
    ]

    original = routing.path_length
    monkeypatch.setattr(routing, "path_length", lambda _G, _p: 1000.0)
    payload = _plan_brigada(personas, "camioneta doble cabina", usar_red=False)
    monkeypatch.setattr(routing, "path_length", original)

    assert payload["ok"] is True
    viaje = payload["viajes"][0]
    assert viaje["salida_zona_m"] > 0
    # Tres tramos de 1 km (base -> persona -> destino -> base) más la salida.
    esperado = round((3 * 1000.0 + viaje["salida_zona_m"]) / 1000.0, 2)
    assert viaje["distancia_km"] == pytest.approx(esperado, abs=0.01)


def test_brigada_furgoneta_adaptada():
    payload = _plan_brigada(PERSONAS, "furgoneta adaptada", usar_red=False)
    assert payload["ok"] is True
    assert payload["total"]["viajes"] == 2
    assert _mapa_de(payload).exists()


def test_brigada_vehiculo_invalido():
    payload = _plan_brigada(PERSONAS, "", usar_red=False)
    assert payload["ok"] is False
    assert payload["error"] == "vehiculo_invalido"
    assert "camioneta doble cabina" in payload["opciones"]
    assert "furgoneta adaptada" in payload["opciones"]


def test_direccion_desconocida_con_sector_no_colapsa_al_centroide(tmp_path: Path):
    llamadas: list[str] = []

    class FakeNominatim(NominatimClient):
        def __init__(self):
            self.ultimo_error = ""

        def buscar(self, texto: str, limite: int = 5):
            llamadas.append(texto)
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

    catalogo = CatalogoLugares(cache_path=tmp_path / "cache.json")
    geocoder = Geocoder(catalogo=catalogo, nominatim=FakeNominatim(), usar_red=True)
    r = geocoder.resolver("Calle García Moreno 450, Conocoto")
    assert r.ok is True
    assert r.fuente == "nominatim"
    assert llamadas


def test_expandir_personas_respeta_sillas_ruedas_en_grupos():
    from ruta_segura.routing import _expandir_personas

    grupo = [
        {
            "nombre": "Familia Pérez",
            "direccion": "Mercado de Conocoto",
            "condicion": "1 silla de ruedas",
            "cantidad": 3,
            "sillas_ruedas": 1,
        }
    ]
    expandidas = _expandir_personas(grupo)
    assert len(expandidas) == 3
    sillas = [p for p in expandidas if "silla" in p["condicion"].lower()]
    assert len(sillas) == 1


def test_ruta_evacuacion_a_pie_none_devuelve_error_como_dato():
    from ruta_segura.routing import ruta_evacuacion

    raw = ruta_evacuacion.invoke(
        {"origen": {"nombre": "Mercado de Conocoto"}, "a_pie": None}
    )
    datos = json.loads(raw)
    assert datos["ok"] is False
    assert datos["error"] == "datos_incompletos"


def test_mapa_escapa_html_en_popups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from ruta_segura import maps

    monkeypatch.setattr(config, "SALIDAS", tmp_path)
    payload = _plan_evacuacion(
        {"nombre": '<script>alert("xss")</script>', "lat": -0.2976, "lon": -78.4802},
        a_pie=True,
        movilidad_reducida=False,
        usar_red=False,
    )
    assert payload["ok"] is True
    contenido = Path(payload["mapa"]).read_text(encoding="utf-8")
    assert '<script>alert("xss")</script>' not in contenido
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in contenido
