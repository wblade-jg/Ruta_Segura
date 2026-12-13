# Contratos de `ruta_segura`

Documento de referencia de las **interfaces** que expone y consume el paquete:
tools públicas, modelos de datos, funciones internas, formatos de archivo y
constantes de configuración. Derivado del código actual (ver referencias
`archivo:línea`).

> Principio transversal: **nunca se inventan coordenadas ni destinos.** Un
> fallo se comunica con `ok: false` y un `mensaje`, no con una excepción ni con
> datos inventados.

---

## 0. Convenciones generales

| Aspecto | Contrato |
|---|---|
| Formato de salida de tools | `str` con **JSON compacto** (`separators=(",", ":")`, `ensure_ascii=False`). |
| Discriminador | Siempre existe `ok: bool`. |
| Identidad | Éxito incluye `tool` y `simulacion: true`. |
| Unidades | Distancias internas en **metros**; salida pública en **km** (2 decimales). Tiempos en **min** (1 decimal). |
| Coordenadas | `(lat, lon)` en EPSG:4326, redondeadas a **6 decimales** en la salida. |
| Mapas | Ruta **relativa** a `BASE_DIR` (p. ej. `salidas/evacuacion_....html`). |
| Errores | `{ok: false, tool, error, mensaje, ...extra}` (`routing.py:68`). |

---

## 1. Tool pública `ruta_evacuacion`

`ruta_evacuacion` en `routing.py`. Ruta segura al punto de evacuación con cupo más cercano.

### Entrada

```python
ruta_evacuacion(origen: dict, a_pie: bool = True, movilidad_reducida: bool = False) -> str
```

| Campo | Tipo | Obligatorio | Contrato |
|---|---|---|---|
| `origen` | `dict` | sí | `{"nombre", "lat", "lon"}` o `{"nombre", "direccion"/"referencia"/"texto"}`. Si trae `lat` **y** `lon` se usa directo; si no, se geocodifica el texto. Internamente también se tolera `str`. |
| `a_pie` | `bool` | no (`True`) | `True` → grafo `walk`, 4 km/h (2 km/h si movilidad reducida). `False` → grafo `drive`. |
| `movilidad_reducida` | `bool` | no (`False`) | A pie: baja velocidad a 2 km/h y activa la regla de vehículo de brigada (`km > 1.0`). |

> La tool **no** expone `usar_red`; usa el default `True` (`routing.py:543`).

### Salida de éxito

```json
{
  "ok": true,
  "tool": "ruta_evacuacion",
  "simulacion": true,
  "origen": {
    "nombre": "string", "lat": 0.0, "lon": 0.0,
    "fuente": "string", "confianza": 0.0, "dentro_amenaza": false
  },
  "modo": "pie | vehiculo",
  "movilidad_reducida": false,
  "destino": {
    "id": "PS-xx", "nombre": "string", "lat": 0.0, "lon": 0.0,
    "direccion": "string", "cupo_restante": 0, "capacidad": 0
  },
  "distancia_km": 0.0,
  "tiempo_min": 0.0,
  "velocidad_kmh": 4.0,
  "cumple_limite_30_min": true,
  "requiere_vehiculo_brigada": false,
  "salida_zona": null,
  "comparacion": {
    "completo_km": 0.0,
    "completo_cruza_cotopaxi": false,
    "seguro_km": 0.0,
    "seguro_cruza_cotopaxi": false,
    "desvio_km": 0.0,
    "filtro": "properties.nam == 'Cotopaxi'"
  },
  "mapa": "salidas/evacuacion_....html"
}
```

Tipos y valores especiales:

| Campo | Tipo | Notas |
|---|---|---|
| `modo` | `"pie"` \| `"vehiculo"` | — |
| `velocidad_kmh` | `float \| null` | `null` en vehículo. |
| `cumple_limite_30_min` | `bool \| null` | `null` en vehículo (la regla es solo a pie). |
| `requiere_vehiculo_brigada` | `bool` | `movilidad_reducida and distancia_km > 1.0`. |
| `salida_zona` | `null` \| `dict` | Si el origen está dentro de Cotopaxi: `{dentro_amenaza: true, lat, lon, tramo_m, instruccion}`. |
| `comparacion.completo_km` | `float \| null` | `null` si `G_completo` no conecta. |
| `comparacion.completo_cruza_cotopaxi` | `bool \| null` | — |
| `comparacion.desvio_km` | `float \| null` | `seguro − completo` (positivo ⇒ la segura es más larga). |

### Salida de error

```json
{ "ok": false, "tool": "ruta_evacuacion", "error": "CODIGO", "mensaje": "string", "candidatos": [] }
```

Códigos (`routing.py`):

| `error` | Causa |
|---|---|
| `datos_incompletos` | `a_pie` no se pudo determinar. |
| `geocodificacion` | No se pudo ubicar el origen. |
| `nominatim_no_disponible` | Falló el servicio de ubicación. El código HTTP, si existe, queda en `detalles[].estado_http`. |
| `desambiguacion` | Varios lugares parecidos; incluye `candidatos` (`nombre`, `lat`, `lon`, `fuente`). |
| `sin_cupo` | No hay puntos seguros con cupo dentro del área. |
| `sin_ruta` | No existe camino seguro desde el origen a ningún destino. |

---

## 2. Tool pública `ruta_brigada`

`ruta_brigada` en `routing.py`. Plan de recogida con capacidad, varios viajes y TSP.

### Entrada

```python
ruta_brigada(personas: list[dict], vehiculo: str) -> str
```

Cada elemento de `personas`:

| Campo | Tipo | Contrato |
|---|---|---|
| `nombre` | `str` | Nombre o etiqueta. |
| `lat` / `latitud` | `float` | Coordenada directa (junto con lon). |
| `lon` / `longitud` / `lng` | `float` | Coordenada directa. |
| `direccion` / `direccion_referencia` / `referencia` / `texto` | `str` | Alternativa a coordenadas; se geocodifica. |
| `condicion` | `str` | `"silla de ruedas"` ⇒ ocupa **2** cupos. Default `"ninguna"`. |
| `telefono` | `str` | Informativo. |
| `cantidad` / `cantidad_personas` | `int` | Expande la entrada en N personas (`_expandir_personas`). |

Regla: cada persona **debe** tener coordenadas **o** dirección; si no,
`_plan_brigada` acumula el error y devuelve `geocodificacion` con `detalles`.

`vehiculo` se normaliza (`_normalizar_vehiculo`):

| Texto contiene | Vehículo normalizado | Capacidad (equivalentes) |
|---|---|---|
| `camioneta` | `"camioneta doble cabina"` | 4 |
| `furgoneta`, `van`, `adaptada` | `"furgoneta adaptada"` | 6 |

Cualquier otro valor ⇒ `vehiculo_invalido` (con `opciones`).

### Salida de éxito

```json
{
  "ok": true,
  "tool": "ruta_brigada",
  "simulacion": true,
  "vehiculo": "camioneta doble cabina",
  "capacidad": 4,
  "base": {"id": "PS-28", "nombre": "Parque la Armenia", "lat": 0.0, "lon": 0.0},
  "personas": 0,
  "sillas_ruedas": 0,
  "carga_equivalente": 0,
  "viajes": [
    {
      "numero": 1,
      "ocupacion": 0,
      "paradas": [{"orden": 1, "nombre": "string", "condicion": "string", "dentro_amenaza": false}],
      "cierre": {"id": "PS-xx", "nombre": "string", "lat": 0.0, "lon": 0.0, "cupo_restante": 0},
      "distancia_km": 0.0,
      "retorno_base_km": 0.0,
      "conduccion_min": 0.0,
      "abordaje_min": 0.0,
      "salida_zona_min": 0.0,
      "salida_zona_m": 0.0,
      "tiempo_total_min": 0.0,
      "tsp": {
        "exacto_km": 0.0,
        "heuristica_km": 0.0,
        "ahorro_km": 0.0,
        "metodo": "exacto | nn_2opt"
      }
    }
  ],
  "total": {"viajes": 1, "distancia_km": 0.0, "tiempo_min": 0.0},
  "mapa": "salidas/brigada_....html"
}
```

Notas:

- `ocupacion` = suma de `cupos_equivalentes` (silla = 2).
- `abordaje_min` = 10 min por silla de ruedas, 5 min por persona.
- `salida_zona_min` = tiempo de los tramos previos de personas dentro de Cotopaxi.
- `salida_zona_m` = metros de esos tramos previos; `distancia_km` **incluye**
  `salida_zona_m` además del recorrido por `G_seguro`.
- La distancia incluye `pre_length` de cada persona dentro de Cotopaxi, de modo
  que tiempo y distancia usan la misma base.
- `tsp.exacto_km` es `null` si hay más de 7 personas (no se permuta); se usa
  `nn_2opt`.
- El cierre por viaje descuenta cupo en una copia en memoria (`cupos_plan`);
  **no** modifica `estado_cupos.json`.

### Salida de error

Mismos campos base. Códigos: `personas_faltantes`, `vehiculo_invalido`,
`geocodificacion` (con `detalles: [{nombre, error, mensaje, candidatos?}]`),
`nominatim_no_disponible` (incluye `detalles[].estado_http` si hubo respuesta HTTP),
`sin_cupo`, `sin_ruta`.

---

## 3. Modelos de datos (`core.py`)

### `GeocodeResult` (`core.py:85`)

```python
GeocodeResult(
    ok: bool,
    lat: float | None = None,
    lon: float | None = None,
    nombre: str | None = None,
    fuente: str = "",
    confianza: float = 0.0,
    display_name: str | None = None,
    sector: str | None = None,
    mensaje: str = "",
    necesita_desambiguacion: bool = False,
    candidatos: list[dict] = [],
    dentro_bbox: bool = True,
    dentro_amenaza: bool | None = None,
    http_status: int | None = None,
)
```

- `to_dict() -> dict` serializa todos los campos.
- Invariantes: `ok=True` ⇒ `lat/lon` no nulos y `dentro_bbox=True`.
- `ok=False` puede ser fallo, fuera de área o ambigüedad (revisar
  `necesita_desambiguacion`).
- `dentro_amenaza=None` cuando no se evaluó (fuera del bbox).

### `SafePoint` (`core.py:122`)

```python
SafePoint(id, nombre, lat, lon, capacidad,
          direccion="", tipo="punto seguro de concentración",
          cupo_disponible: int | None = None)
```

- `cupo` (propiedad) = `capacidad` si `cupo_disponible is None`, si no
  `max(0, cupo_disponible)`.

### `Persona` (`core.py:139`)

```python
Persona(nombre, lat, lon, condicion="ninguna", telefono="",
        direccion="", fuente_geocodificacion="", grupo="")
```

- `es_silla_ruedas` (propiedad): detecta `"silla"`, `"wheelchair"` o `"ruedas"`.
- `cupos_equivalentes` (propiedad): `2` si silla de ruedas, si no `1`.

### `GraphAccess` (`core.py:160`)

```python
GraphAccess(node: int, lat: float, lon: float,
            pre_path: list[int] = [], pre_length: float = 0.0,
            inside_threat: bool = False, snapped_node: int | None = None,
            nota: str = "")
```

- `node`: nodo de entrada a `G_seguro`.
- `pre_path` / `pre_length`: tramo por `G_completo` si hay que salir de Cotopaxi.
- `inside_threat`: el origen estaba dentro de la amenaza.
- `snapped_node`: nodo crudo del snapping.

### `TripStop` y `TripPlan` (`core.py:174`, `core.py:181`)

```python
TripStop(persona: Persona, access: GraphAccess, orden: int)

TripPlan(
    numero, personas, paradas, destino: SafePoint,
    distancia_km, tiempo_conduccion_min, tiempo_abordaje_min,
    tiempo_total_min, retorno_base_km, cupo_restante_destino=0,
    ruta_nodos=[], rutas_por_tramo=[], comparacion_tsp={}, pre_tramos=[],
)
```

- `TripPlan.ocupacion_equivalente` = suma de `cupos_equivalentes`.

### `ThreatZones` (`core.py:206`)

- Constructor exige que el GeoJSON contenga `nam == "Cotopaxi"`.
- `contiene(lat, lon) -> bool`, `punto_dentro(Point) -> bool`,
  `distancia_m(lat, lon) -> float`, `intersecta(geometría) -> bool`,
  `nombres() -> list[str]`.
- Solo Cotopaxi filtra aristas; los demás volcanes se cargan pero no se usan
  para el filtro.

### `SafePointRegistry` (`core.py:293`)

Singleton con cupos persistentes.

| Método | Contrato |
|---|---|
| `instancia()` | Singleton. |
| `reiniciar_singleton()` | Limpia el singleton (tests). |
| `ocupados(id) -> int` | Personas ocupadas. |
| `cupo(id) -> int` | `max(0, capacidad − ocupados)`; `KeyError` si el id no existe. |
| `punto(id) -> SafePoint` | Copia con `cupo_disponible` actual. |
| `ocupar(id, personas=1) -> bool` | `False` si no alcanza; persiste. |
| `liberar(id, personas=1)` | Baja el ocupado y persiste. |
| `reiniciar_cupos()` | Todo a capacidad; persiste. |
| `candidatos(requerir_cupo=True) -> list[SafePoint]` | Filtra bbox + fuera de Cotopaxi + cupo > 0. |

---

## 4. Contratos de geocodificación (`geocoding.py`)

### `Geocoder`

```python
Geocoder(catalogo=None, nominatim=None, place_index=None,
         usar_red=True, threat=None)

resolver(texto=None, *, lat=None, lon=None, permitir_red=None) -> GeocodeResult
resolver_lote(textos, *, permitir_red=None) -> list[GeocodeResult]
```

Cascada: coordenadas directas → Chroma → catálogo/caché → Nominatim acotado.

`fuente` posibles: `coordenadas_directas`, `chroma_lugares`,
`catalogo_local`, `cache_geocodificacion`, `nominatim`, y en fallo
`sin_resultado`, `fuera_bbox`, `validacion_espacial`, `sin_red`,
`nominatim_sin_resultado`, `nominatim_no_disponible`, `desambiguacion`, `datos_incompletos`,
`datos_invalidos`.

`permitir_red` sobrescribe `usar_red` del constructor en ambas direcciones.

### `CatalogoLugares`

```python
CatalogoLugares(ruta=CATALOGO_LUGARES, cache_path=CACHE_GEOCODIFICACION)
buscar(texto, limite=5) -> list[dict]   # score >= 0.60, ordenado
guardar_cache(consulta, candidato) -> None
```

Candidato (dict) con `id, nombre, lat, lon, sector, tipo, fuente, proveedor,
notas, aproximado, confianza, display_name`.

### `ChromaPlaceIndex`

```python
ChromaPlaceIndex(collection, n_results=5, min_similarity=0.45)
buscar(texto) -> list[dict]
```

- Requiere `lat/lon` (o `LATITUD/LONGITUD`) en metadata.
- `similitud = 1 − distancia`; descarta `< min_similarity`.
- `fuente="chroma_lugares"`.

El agente de Lugares entrega una subclase conservadora
(`asistente.lugares.IndiceLugaresParaRutas`) que además exige respaldo léxico en
el nombre del candidato. Se inyecta en las tools con
`ruta_segura.routing.configurar_indice_lugares(index)`; las tools crean su
`Geocoder` con ese índice mediante `_crear_geocoder()`. Si se pasa `None`, la
cascada vuelve al catálogo local.

### `NominatimClient`

```python
NominatimClient(url=NOMINATIM_URL, user_agent=NOMINATIM_USER_AGENT,
                intervalo_s=1.1, timeout_s=30)
buscar(texto, limite=5) -> list[dict]
```

- Rate limit global de **1.1 s** entre peticiones.
- Parámetros: `format=jsonv2`, `addressdetails=1`, `countrycodes=ec`,
  `viewbox=VIEWBOX`, `bounded=1`, `accept-language=es`.
- Devuelve `[]` tanto en fallo como cuando no hay coincidencias. En fallo,
  `last_error` indica la causa y `last_http_status` conserva el estado HTTP si existe.

---

## 5. Contratos del grafo (`graph.py`)

### `NetworkData`

```python
NetworkData(walk_complete, drive_complete, walk_safe, drive_safe,
            threat, eliminadas_walk, eliminadas_drive)

grafo(a_pie=True, seguro=True) -> nx.MultiDiGraph
resolver_acceso(*, a_pie, lat, lon, nodos_permitidos, dentro_amenaza=None) -> GraphAccess
nodo_punto_seguro(*, a_pie, lat, lon, nodos_permitidos) -> int
```

- `red.completo["walk"|"drive"]` y `red.seguro["walk"|"drive"]`.
- `seguro` = copia con aristas que tocan Cotopaxi eliminadas.

### Funciones de grafo

| Función | Contrato |
|---|---|
| `get_network() -> NetworkData` | `@lru_cache(maxsize=1)`; `reiniciar_redes()` limpia. |
| `nearest_node(G, lat, lon) -> int` | `X=lon, Y=lat`. |
| `nearest_allowed_node(G, lat, lon, allowed) -> int` | Nodo permitido más cercano. |
| `nodos_que_alcazan(G, destinos) -> set[int]` | Ancestros + destinos (dirigido). |
| `nodos_alcanzables_desde(G, origen) -> set[int]` | Descendientes + origen. |
| `path_length(G, path) -> float` | Metros. |
| `path_coords(G, path) -> list[tuple[lat, lon]]` | Para mapas. |
| `path_time_minutes(G, path, velocidad_por_defecto=25) -> float` | Minutos, 40 km/h en Autopista Rumiñahui. |
| `route_crosses_threat(G, path, threat) -> bool` | Alguna arista toca Cotopaxi. |
| `edge_geometry(G, u, v, data=None)` | Geometría o recta entre nodos. |
| `best_edge(G, u, v) -> dict \| None` | Arista de menor `length`. |

---

## 6. Formatos de archivo

### `datos_mapa/fichas_puntos_seguros.txt`

Bloques separados por `---`. El parser acepta un bloque si contiene `ID:` y
`LATITUD:`.

```
---
ID: PS-28
Nombre: Parque la Armenia
Tipo: punto seguro de concentración
Dirección: ...
Capacidad (personas): 500
LATITUD: -0.270168
LONGITUD: -78.470290
---
```

Campos leídos: `ID`, `Nombre`, `Tipo`, `Dirección`, `Capacidad (personas)`,
`LATITUD`, `LONGITUD`.

### `datos_mapa/catalogo_lugares_chillos.json`

```json
{
  "version": 1,
  "lugares": [
    {
      "id": "LOC-...", "nombre": "...", "aliases": ["..."],
      "lat": 0.0, "lon": 0.0, "sector": "...",
      "tipo": "...", "fuente": "...", "notas": "...", "aproximado": false
    }
  ]
}
```

### `datos_mapa/cache_geocodificacion.json`

```json
{
  "consultas": {
    "<clave normalizada>": {
      "consulta_original": "...",
      "nombre": "...", "lat": 0.0, "lon": 0.0,
      "sector": "...", "display_name": "...", "fuente": "..."
    }
  }
}
```

### `salidas/estado_cupos.json`

```json
{ "ocupados": { "PS-28": 0 } }
```

Escrito por `SafePointRegistry`; se ignora el estado de IDs desconocidos.

### `datos_mapa/zonas_amenaza_volcanica.geojson`

- GeoJSON `FeatureCollection`. Requerido: al menos una feature con
  `properties.nam == "Cotopaxi"` (si no, `ThreatZones` lanza `ValueError`).
- `properties` usados en el mapa: `nam`, `taz`, `nvl_az`.

### `datos_mapa/grafo_chillos_{walk,drive}.graphml`

- Nodos: atributos `x` (lon), `y` (lat).
- Aristas: `length` (metros, requerido para el ruteo), `geometry` (LineString,
  opcional), `name` (opcional, para velocidad de autopista), `highway`.
- Cargados con `osmnx` como `MultiDiGraph` dirigido.

---

## 7. Constantes de configuración (`core.py`)

| Constante | Valor | Uso |
|---|---|---|
| `MIN/MAX_LAT`, `MIN/MAX_LON` | recorte del valle | Validación de bbox. |
| `VIEWBOX` | `minlon,maxlat,maxlon,minlat` | Nominatim `bounded`. |
| `VELOCIDAD_PIE_KMH` | 4.0 | A pie normal. |
| `VELOCIDAD_PIE_REDUCIDA_KMH` | 2.0 | A pie con movilidad reducida. |
| `VELOCIDAD_VEHICULO_KMH` | 25.0 | Vehículo en calles. |
| `VELOCIDAD_AUTOPISTA_KMH` | 40.0 | Autopista Rumiñahui. |
| `LIMITE_PIE_MIN` | 30.0 | Regla `< 30 min` a pie. |
| `UMBRAL_SILLA_RUEDAS_KM` | 1.0 | Umbral para `requiere_vehiculo_brigada`. |
| `CAPACIDAD_VEHICULOS` | camioneta 4 / furgoneta 6 | Capacidad equivalente. |
| `BASE_BRIGADA_*` | `PS-28`, Parque la Armenia | Base de brigadas. |
| `AMBIGUEDAD_METROS` | 500.0 | Distancia mínima entre rivales. |
| `NOMINATIM_MIN_INTERVALO_S` | 1.1 | Rate limit. |

---

## 8. Garantías e invariantes

1. Las tools devuelven **JSON válido** con `ok` como discriminador; los errores
   de entrada se reportan, no se lanzan.
2. **No se inventan** coordenadas ni puntos seguros.
3. El ruteo usa **`G_seguro`**; `G_completo` solo para el tramo de salida de
   Cotopaxi y para la comparación obligatoria.
4. Los planes **no consumen cupos**; solo leen `estado_cupos.json`.
5. `seguro_km` es `pre_length + Dijkstra`; `desvio_km = seguro − completo`.
   `seguro_cruza_cotopaxi` incluye el `pre_path` de salida si el origen está
   dentro de la amenaza.
6. Una silla de ruedas ocupa **2** cupos equivalentes.
7. Nominatim es el **último** recurso y respeta 1.1 s entre peticiones.

### Desviaciones conocidas (a fecha del documento)

- La salida de `ruta_brigada` reporta `salida_zona_min` y `salida_zona_m`
  aunque no haya personas dentro de la amenaza (valor 0.0).

---

## 9. Mapa de módulos

```
core.py       → config, modelos (GeocodeResult, SafePoint, Persona,
                 GraphAccess, TripStop, TripPlan), ThreatZones,
                 SafePointRegistry
geocoding.py  → Geocoder, CatalogoLugares, ChromaPlaceIndex, NominatimClient
graph.py      → NetworkData, get_network, snapping, rutas y métricas
routing.py    → tools ruta_evacuacion / ruta_brigada + helpers TSP
                + configurar_indice_lugares() para la cascada Chroma
maps.py       → dibujar_evacuacion / dibujar_brigada (HTML en salidas/)
```

---

## 10. Tools de la capa de agentes

Las tools de `asistente/` siguen las mismas convenciones del motor: `str` con
JSON compacto, `ok: bool` como discriminador y errores como datos.

### 10.1 `registrar_evacuado` (`asistente/accion.py`)

Registra una persona evacuada y descuenta **un** cupo del destino. No escribe ni
descuenta si falta un campo, el destino no existe o está lleno.

**Entrada** (todos los campos son obligatorios para registrar):

| Campo | Tipo | Contrato |
|---|---|---|
| `nombre` | `str` | Nombre de la persona. |
| `punto_recogida` | `str` | Dirección o referencia de recogida. |
| `condicion` | `str` | Silla de ruedas, adulto mayor, embarazada, niño, ninguna… |
| `punto_seguro_destino` | `str` | ID (`PS-28`) o nombre único de una de las 30 fichas. |
| `hora_llegada` | `str` | Hora informada por el brigadista; no se valida el formato. |
| `brigadista` | `str` | Nombre del brigadista que registra. |

**Salida de éxito:**

```json
{
  "ok": true,
  "tool": "registrar_evacuado",
  "simulacion": true,
  "registro": {
    "nombre": "string", "punto_recogida": "string", "condicion": "string",
    "punto_seguro_destino": "PS-28 — Parque la Armenia",
    "hora_llegada": "10:45", "brigadista": "string",
    "fecha_registro": "ISO-8601"
  },
  "destino": {"id": "PS-28", "nombre": "Parque la Armenia",
              "capacidad": 50000, "cupo_restante": 49999},
  "archivo": "registro_evacuados.txt",
  "mensaje": "string"
}
```

**Salida de error** (siempre `ok: false`):

| `error` | Extra | Causa |
|---|---|---|
| `campos_faltantes` | `faltan: [campo]` | Falta al menos un campo obligatorio. |
| `destino_invalido` | — | Destino vacío. |
| `destino_inexistente` | `opciones` | El ID/nombre no está en las fichas. |
| `destino_ambiguo` | `candidatos` | Varios nombres parecidos; pedir el ID. |
| `sin_cupo` | `destino` | El destino está lleno. |
| `registro_no_disponible` | `detalle` | No se pudo consultar/descontar el cupo. |
| `error_escritura` | `detalle` | Falló la escritura; se revierte el cupo. |

**Archivo:** `registro_evacuados.txt` (raíz, en `.gitignore`) con encabezado y
una línea por persona:
`fecha_registro | nombre | punto_recogida | condicion | destino | hora_llegada | brigadista`.
La escritura y el descuento son transaccionales: si `os.replace` falla, se
libera el cupo y no queda un registro parcial.

### 10.2 `leer_lista_brigada` (`asistente/multimodal.py`)

Lee una lista manuscrita de `imagenes/` y devuelve los registros en el esquema
canónico de `ruta_brigada`.

**Entrada:** `leer_lista_brigada(nombre_imagen: str)`. Solo el nombre de un
`.png`, `.jpg` o `.jpeg` dentro de `imagenes/` o `imagenes/uploads/`; se
rechazan rutas absolutas, `..` y otras extensiones.

**Salida de éxito:**

```json
{
  "ok": true,
  "tool": "leer_lista_brigada",
  "simulacion": true,
  "estado": "ok | parcial",
  "legibilidad": "legible | parcial | ilegible",
  "registros": [
    {"nombre": "string", "direccion": "string", "condicion": "string",
     "cantidad": 1, "sillas_ruedas": 0, "telefono": "string"}
  ],
  "vehiculo": "string | null",
  "base": "string | null",
  "filas_detectadas": 0,
  "personas_en_filas_detectadas": 0,
  "sillas_ruedas_en_filas_detectadas": 0,
  "faltantes": [
    {"fila": 1, "nombre": "string", "campo": "telefono",
     "etiqueta": "teléfono", "obligatorio": false}
  ],
  "requiere_revision": false,
  "mensaje": "string"
}
```

Reglas:

- Alias aceptados y normalizados: `direccion_referencia` → `direccion`,
  `cantidad_personas` → `cantidad`.
- Si `cantidad` falta y el nombre la trae escrita (`Familia Cando (3)`), se usa
  ese número; un nombre individual sin marca asume `1`. Un grupo sin cantidad
  queda como faltante obligatorio.
- `sillas_ruedas` se deriva de la condición solo si aparece explícitamente
  (`silla de ruedas`, `2 sillas`).
- El teléfono faltante es informativo (`obligatorio: false`) y no bloquea la
  ruta.
- La nitidez se mide antes de llamar a Gemini; por debajo de `500` se devuelve
  `imagen_borrosa` sin leer.
- `ruta_brigada` acepta el esquema canónico y también los alias
  `cantidad_personas` y `direccion_referencia` directamente.

**Salida de error:**

| `error` | Causa |
|---|---|
| `nombre_imagen_invalido` | Ruta, extensión o nombre no permitido. |
| `imagen_no_encontrada` | El archivo no existe o no se pudo abrir. |
| `imagen_invalida` | No es un PNG/JPG válido. |
| `imagen_borrosa` | Nitidez por debajo del umbral (`nitidez`, `umbral`). |
| `configuracion` | Falta `GOOGLE_API_KEY` o una dependencia. |
| `lectura_fallida` | Gemini falló o devolvió algo inesperado. |
| `lectura_invalida` | La lectura no cumple el esquema. |
| `sin_registros_legibles` | Imagen ilegible; no se inventaron filas. |

### 10.3 `buscar_lugar` (`asistente/lugares.py`)

Busca puntos seguros y lugares en la colección Chroma construida desde las 30
fichas de `datos_mapa/fichas_puntos_seguros.txt`.

**Entrada:** `buscar_lugar(texto: str)`. El texto es un nombre, una dirección o
una referencia del Valle de los Chillos.

**Salida de éxito:**

```json
{
  "ok": true,
  "tool": "buscar_lugar",
  "consulta": "string",
  "top_k": 5,
  "necesita_desambiguacion": false,
  "lugar": {
    "id": "PS-11", "nombre": "Parque La Moya",
    "direccion": "Julio Moreno y Mideros, Conocoto", "capacidad": 17000,
    "tipo": "punto seguro de concentración",
    "lat": -0.300532, "lon": -78.472477, "similitud": 0.87,
    "cita": "PS-11 — Parque La Moya (Julio Moreno y Mideros, Conocoto)"
  },
  "candidatos": ["...mismo esquema..."],
  "mensaje": "string",
  "instruccion": "string"
}
```

Reglas:

- Un chunk por ficha; `LATITUD`/`LONGITUD` viven en la metadata, nunca en el
  texto embebido.
- `similitud = 1 − distancia` (coseno), recortada a `[0, 1]`.
- `necesita_desambiguacion = true` cuando los dos mejores candidatos difieren
  poco en similitud y están a más de `AMBIGUEDAD_METROS`; en ese caso `lugar`
  es `null` y el orquestador debe preguntar cuál elegir.
- `indice_lugares()` adapta la colección a `ChromaPlaceIndex` y aplica el guard
  léxico usado por la cascada de rutas.

**Salida de error** (siempre `ok: false`):

| `error` | Extra | Causa |
|---|---|---|
| `texto_vacio` | — | No se indicó un lugar. |
| `top_k_invalido` | — | `k < 1`. |
| `sin_coincidencias` | `consulta` | Ningún candidato supera la similitud mínima. |
| `configuracion` | `reconstruir` | Falta `GOOGLE_API_KEY` o una dependencia. |
| `coleccion_no_disponible` | `detalle`, `reconstruir` | Chroma no está disponible o hay que reconstruir. |

### 10.4 `consultar_normativa` (`asistente/normativa.py`)

Recupera secciones del protocolo y del plan de brigadas desde Chroma. Un chunk
por sección numerada (20 en total); devuelve los fragmentos con su cita.

**Entrada:** `consultar_normativa(pregunta: str)` (la función interna
`buscar_normativa(pregunta: str, *, k: int | None = None, ...)` acepta `k` y
`similitud_minima` para diagnóstico y pruebas).

**Salida de éxito:**

```json
{
  "ok": true,
  "tool": "consultar_normativa",
  "pregunta": "string",
  "top_k": 4,
  "similitud_minima": 0.15,
  "fragmentos": [
    {
      "archivo": "01_Protocolo_Evacuacion_Lahares.txt",
      "documento": "Protocolo de Evacuación ante Lahares",
      "seccion": "7", "titulo": "MOCHILA DE EMERGENCIA",
      "chunk_id": "string", "similitud": 0.62,
      "cita": "documento, sección 7 (MOCHILA DE EMERGENCIA)",
      "texto": "string"
    }
  ],
  "citas": ["string"],
  "instruccion": "string"
}
```

Reglas:

- `similitud = 1 − distancia` (coseno). Se descartan los fragmentos por debajo
  de `SIMILITUD_MINIMA_NORMATIVA` (0.15 por defecto). El umbral se puede
  sobrescribir con `similitud_minima` para diagnóstico.
- Si ningún fragmento supera el umbral, la tool devuelve `sin_contexto` con
  `MENSAJE_SIN_CONTEXTO` (incluye "No tengo esa información" y ECU 911).

**Salida de error:** `pregunta_vacia`, `top_k_invalido`, `configuracion`,
`coleccion_no_disponible` y `sin_contexto`.

---

## 11. Orquestador y observabilidad (`asistente/orquestador.py`, `telemetria.py`, `costos.py`, `evaluacion.py`, `seguridad.py`)

### 11.1 `enviar_mensaje`

```python
enviar_mensaje(
    agente: Any,
    mensaje: str,
    thread_id: str,
    *,
    callbacks: list[Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> Any
```

Retrocompatible con llamadas posicionales `(agente, mensaje, thread_id)`.

### 11.2 Telemetría, costos y seguridad

- `iniciar_phoenix(*, forzar: bool = False) -> bool`: idempotente; solo activa
  instrumentación si `PHOENIX_ENABLED=1` y las dependencias de
  `requirements-observabilidad.txt` están instaladas.
- `contexto_traza(thread_id, turno_id=None, *, metadata=None, tags=None)`:
  context manager no-op cuando Phoenix está apagado; cuando está activo agrupa
  por `session.id = thread_id` y abre span de turno `ruta_segura.turno`.
- `resumen_costo_turno(mensajes, *, modelo=MODELO_LLM, solo_ultimo_turno=True)`:
  suma `usage_metadata` de todos los `AIMessage` del turno y aplica la tabla
  oficial (o `PRECIO_ENTRADA_USD_1M` / `PRECIO_SALIDA_USD_1M`; `"n/d"` si el
  modelo no tiene tarifa).
- `detectar_inyeccion(texto) -> dict`: devuelve `posible_inyeccion`, `patrones`
  y `etiquetas`; solo etiqueta, nunca bloquea.

### 11.3 CLI de evaluación

```bash
python -m asistente.evaluacion --listar
python -m asistente.evaluacion --correr [--escenarios id1,id2] [--salida-dir salidas/eval]
```

Ejecuta los 8 escenarios de control, evalúa factualidad, seguridad y claridad
con `arize-phoenix-evals>=3` y escribe el reporte JSON en
`salidas/eval/<timestamp>.json`. Sin cambios en las firmas de las 6 tools.
