# Ruta Segura — asistente de evacuación y brigadas

> ⚠️ **Ejercicio académico.** Simulación de una alerta de lahares. No reemplaza
> los canales ni protocolos oficiales (SGR, Municipio de Quito, ECU 911).

Implementación de `SPEC_TOOL_UBICACION_Y_RUTAS.md` y del proyecto final. Las
tools devuelven **JSON compacto** para el orquestador; la interfaz oficial es
Streamlit (`app.py`) y el aviso académico aparece en la interfaz y en cada mapa.

## 1. Estructura

| Archivo | Responsabilidad |
|---|---|
| `ruta_segura/core.py` | Configuración, modelos, zona Cotopaxi, puntos seguros y aviso |
| `ruta_segura/graph.py` | Carga de grafos, `G_seguro`, snapping y Dijkstra |
| `ruta_segura/geocoding.py` | Cascada de geocodificación, catálogo/caché, Chroma y Nominatim |
| `ruta_segura/routing.py` | `ruta_evacuacion`, `ruta_brigada`, TSP y JSON |
| `ruta_segura/maps.py` | Mapas HTML de evacuación y brigada con aviso |
| `asistente/` | Capa de agentes: configuración, RAG, rutas, multimodal y acción |
| `asistente/ui.py` | Helpers puros de la interfaz: mapa, textos y uploads |
| `app.py` | Interfaz Streamlit con memoria por `thread_id` |

## 2. Instalación

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`requirements.txt` es el archivo oficial del proyecto completo: incluye el motor
de rutas, LangChain, Gemini, **Chroma** (dependencia obligatoria), Streamlit,
`python-dotenv` y Pillow.

Configura la API key antes de ejecutar el asistente:

```bash
cp .env.example .env
# edita .env y asigna tu GOOGLE_API_KEY de https://aistudio.google.com/app/apikey
streamlit run app.py
```

Sin `.env`, la interfaz explica cómo crear el archivo y obtener la clave.
`.env` está en `.gitignore`; nunca lo subas al repositorio.

Antes de la primera conversación puedes construir las dos colecciones Chroma
(requiere red y `GOOGLE_API_KEY`):

```bash
python -m asistente.normativa --reconstruir
python -m asistente.lugares --reconstruir
```

## 3. Uso desde el agente

```python
from ruta_segura import ruta_evacuacion, ruta_brigada

ruta_evacuacion.invoke({
    "origen": {"nombre": "Mercado de Conocoto"},
    "a_pie": True,
    "movilidad_reducida": True,
})

ruta_brigada.invoke({
    "personas": [
        {"nombre": "Pedro Simbaña",
         "direccion": "junto al Mercado de Conocoto",
         "condicion": "silla de ruedas"},
    ],
    "vehiculo": "camioneta doble cabina",
})
```

Ambas devuelven un string JSON de una sola línea. Ejemplo abreviado de
`ruta_evacuacion` (formateado aquí para leer; la tool no indenta):

```json
{"ok":true,"tool":"ruta_evacuacion","simulacion":true,
 "origen":{"nombre":"Mercado de Conocoto","lat":-0.297661,"lon":-78.480221,
           "fuente":"catalogo_local","confianza":1.0,"dentro_amenaza":false},
 "modo":"pie","movilidad_reducida":false,
 "destino":{"id":"PS-11","nombre":"Parque La Moya",
           "cupo_restante":17000,"capacidad":17000},
 "distancia_km":1.31,"tiempo_min":19.6,"velocidad_kmh":4.0,
 "cumple_limite_30_min":true,"requiere_vehiculo_brigada":false,
 "salida_zona":null,
 "comparacion":{"completo_km":1.31,"completo_cruza_cotopaxi":false,
                "seguro_km":1.31,"seguro_cruza_cotopaxi":false,
                "desvio_km":0.0,"filtro":"properties.nam == 'Cotopaxi'"},
 "mapa":"salidas/evacuacion_mercado_de_conocoto.html"}
```

En error la forma es `{"ok":false,"tool":...,"error":...,"mensaje":...}`. Si hay
varias ubicaciones parecidas se agrega `candidatos`; si falla la lista de
brigada se agrega `detalles`.

`ruta_brigada` devuelve `viajes` (cada uno con `paradas`, `cierre`,
`distancia_km`, `tiempo_total_min` y `tsp`), más `total` y `mapa`.

## 4. Interfaz Streamlit

```bash
streamlit run app.py
```

La interfaz mantiene una conversación con memoria por `thread_id`, permite
subir la lista manuscrita y muestra el último mapa generado por las tools.

- **Chat:** `st.chat_message` + `st.chat_input`; el agente se cachea con
  `@st.cache_resource` para no perder `InMemorySaver` en cada rerun.
- **Nueva conversación:** genera otro `thread_id` y limpia el historial visible.
- **Lista manuscrita:** se guarda en `imagenes/uploads/` y se pasa a
  `leer_lista_brigada` por nombre. La carpeta está en `.gitignore`.
- **Mapa:** se lee el HTML de `salidas/` y se incrusta con
  `st.components.v1.html`; también se puede descargar.
- **Cupos:** son compartidos por todas las sesiones y persisten en
  `salidas/estado_cupos.json`; el botón "Reiniciar cupos" los devuelve a la
  capacidad de las fichas.
- **Aviso académico:** visible en la cabecera y dentro de cada mapa Folium.

Los mapas quedan en `salidas/*.html`.

## 5. Geocodificación

Cascada: coordenadas directas → Chroma (si el orquestador inyecta un
`ChromaPlaceIndex`) → catálogo local/caché JSON → Nominatim acotado.

- Catálogo: `datos_mapa/catalogo_lugares_chillos.json`.
- Caché: `datos_mapa/cache_geocodificacion.json`.
- Nominatim: `User-Agent` propio, `countrycodes=ec`,
  `viewbox=-78.522940,-0.227060,-78.397117,-0.352936`, `bounded=1` y ≥1.1 s
  entre peticiones.
- La normalización quita muletillas como “junto al”, “cerca del puente”,
  “barrio”, “calle” y “avenida”.
- Si no hay resultado dentro del `viewbox`, se pide una referencia más
  específica; nunca se inventan coordenadas.

Chroma se consulta mediante el adaptador `ChromaPlaceIndex`; el orquestador
decide cómo construir la colección y pasa el índice:

```python
from ruta_segura import ChromaPlaceIndex, Geocoder

geocoder = Geocoder(place_index=ChromaPlaceIndex(mi_coleccion))
```

## 6. Grafos y reglas

- `G_walk_completo` / `G_drive_completo` se cargan una vez y se cachean.
- `G_seguro` elimina solo aristas que tocan `properties.nam == "Cotopaxi"`.
  Las demás zonas del GeoJSON se dibujan, pero no bloquean.
- Antes de `nearest_nodes` se filtran los puntos seguros: solo compiten los 4
  dentro del bbox y con cupo (`PS-11`, `PS-27`, `PS-28`, `PS-12`).
- Origen dentro de Cotopaxi: snapping sobre `G_completo`, Dijkstra al nodo de
  salida fuera de la zona y continuación por `G_seguro`.
- Evacuación: 4 km/h (2 km/h con movilidad reducida), regla <30 min y aviso si
  la ruta supera 1 km con silla de ruedas.
- Brigada: base PS-28, 4/6 equivalentes, silla = 2, sillas primero, 25/40 km/h,
  +5/+10 min de abordaje, cierre en el punto seguro con cupo más cercano y
  retorno a la base.
- Cada ejecución exitosa genera un mapa Folium con zonas sombreadas, ruta
  segura, comparación sin filtro y paradas numeradas.

## 7. Pruebas

```bash
# Suite completa (motor + agentes); las pruebas de integración se omiten
python -m pytest -q

# Solo el motor de rutas
python -m pytest -q tests/test_spec.py
```

Las pruebas del motor cubren geocodificación, desambiguación, filtro de puntos
seguros, ausencia de cupos, origen dentro de Cotopaxi, comparación obligatoria,
contrato JSON y brigada con camioneta/furgoneta. Las de los agentes son
offline: Normativa usa embeddings TF-IDF y Chroma efímero; Lugares usa las 30
fichas con TF-IDF y un índice conservador; Orquestador usa modelos falsos;
Acción usa cupos y archivo temporales; Multimodal inyecta un lector falso. Las
llamadas reales a Gemini quedan marcadas como `integration` y no corren por
defecto.

## 8. Limitaciones

- Nominatim puede bloquear IPs compartidas (HTTP 403); el catálogo local cubre
  el escenario y las consultas resueltas quedan cacheadas.
- Solo se bloquean aristas del polígono Cotopaxi, como pide el escenario.
- El grafo vehicular tiene sentidos únicos; algunos desvíos seguros resultan
  más largos que la línea recta.
- Los cupos se guardan en `salidas/estado_cupos.json`; las tools de rutas
  planifican con el estado actual, pero no registran personas. Solo las tools
  del agente de Acción descuentan cupos.

## 9. Capa de agentes

La Fase 0 dejó preparada la estructura y la configuración; las Fases 1 a 5
implementan Normativa, Lugares, Orquestador, Multimodal y Acción:

```text
asistente/
├── config.py       modelo, embeddings, rutas de Chroma y aviso académico
├── normativa.py    agente 1: corpus, Chroma y tool consultar_normativa
├── lugares.py      agente 2: 30 fichas, Chroma y tool buscar_lugar
├── rutas.py        envoltura de las tools de ruta_segura
├── multimodal.py   agente 4: lectura de la lista con Gemini visión
├── accion.py       agente 5: registro validado y descuento de cupos
└── orquestador.py  create_agent + InMemorySaver + thread_id
app.py              interfaz Streamlit (entrypoint oficial)
```

`streamlit run app.py` inicia la conversación con memoria por `thread_id`. El
orquestador registra las tools de rutas, `consultar_normativa`, `buscar_lugar`,
`leer_lista_brigada` y `registrar_evacuado`. Al arrancar conecta la colección de
lugares a la cascada de geocodificación; si Chroma no está disponible, las rutas
siguen usando el catálogo local. La configuración de Gemini vive en
`asistente/config.py` y la clave se lee desde `.env` (`GOOGLE_API_KEY`).

### 9.1 Agente de Normativa (Fase 1)

- **Corpus:** `base_conocimiento/01_Protocolo_Evacuacion_Lahares.txt` y
  `02_Plan_Brigadas_Comunitarias.txt` se trocean por sección numerada, no por
  tamaño fijo: **20 fragmentos** (10 + 10), sin modificar los `.txt`.
- **Texto embebido:** incluye el documento, `Sección N. TÍTULO` y el cuerpo.
  La metadata guarda `archivo`, `documento`, `seccion`, `titulo` y `chunk_id`.
- **Colección:** `chroma_db/normativa`, persistente, con
  `collection_metadata={"hnsw:space": "cosine"}` y embeddings
  `gemini-embedding-2-preview`. Se reutiliza si el corpus no cambió; la huella
  queda en `chroma_db/normativa/manifest_normativa.json`.
- **Tool:** `consultar_normativa(pregunta)` devuelve JSON compacto con
  `ok: bool`, `fragmentos` y `citas` (documento + sección + título). Descarta
  fragmentos con similitud menor a `0.15`; si ninguno supera el umbral devuelve
  `sin_contexto` con `"No tengo esa información"` y recomienda el ECU 911.

```bash
# Reconstruir desde cero (requiere GOOGLE_API_KEY)
python -m asistente.normativa --reconstruir

# Consultar y ver los fragmentos recuperados con su cita
python -m asistente.normativa --pregunta \
    "¿Qué llevo en la mochila de emergencia?"

# Tests del agente sin red (embeddings TF-IDF y Chroma efímero)
python -m pytest -q tests/test_normativa.py

# Prueba real con Gemini (marcada como integration)
python -m pytest -q -m integration tests/test_normativa.py
```

### 9.2 Agente de Acción (Fase 5)

- **Campos obligatorios** (sección 8 de
  `base_conocimiento/02_Plan_Brigadas_Comunitarias.txt`): `nombre`,
  `punto_recogida`, `condicion`, `punto_seguro_destino`, `hora_llegada` y
  `brigadista`. Si falta cualquiera, la tool devuelve `ok:false` con la lista
  `faltan` y **no escribe ni descuenta cupo**.
- **Destino:** se resuelve por ID (`PS-28`) o por nombre (`Parque la Armenia`)
  contra las 30 fichas. Si no existe o está lleno, rechaza el registro.
- **Archivo:** `registro_evacuados.txt` en la raíz, con encabezado y una línea
  por persona. Está en `.gitignore`: no se suben datos personales reales.
- **Cupos:** usa `SafePointRegistry.ocupar(destino, 1)` y hace la escritura de
  forma transaccional; si falla el archivo, revierte el descuento.
- **Tool:** `registrar_evacuado(...)` devuelve JSON compacto con `ok`,
  `registro`, `destino` y `cupo_restante`.

```python
from asistente.accion import registrar_evacuado

print(registrar_evacuado.invoke({
    "nombre": "Persona de prueba",
    "punto_recogida": "Mercado de Conocoto",
    "condicion": "adulto mayor",
    "punto_seguro_destino": "PS-28",
    "hora_llegada": "10:45",
    "brigadista": "Brigadista de prueba",
}))

# Reiniciar cupos para repetir la demo
from ruta_segura.core import SafePointRegistry
SafePointRegistry.instancia().reiniciar_cupos()
```

```bash
# Tests del agente sin red ni API key (registro y cupos temporales)
python -m pytest -q tests/test_accion.py
```

### 9.3 Agente Multimodal (Fase 4)

- **Entrada:** solo el nombre de un PNG/JPG de `imagenes/`; se rechazan rutas
  absolutas, `..` y otros formatos.
- **Visión:** Gemini `gemini-3.1-flash-lite` con salida estructurada. Antes de
  llamar al modelo se mide la nitidez; si es menor a `500` pide otra foto y no
  inventa datos.
- **Esquema canónico:** `{nombre, direccion, condicion, cantidad,
  sillas_ruedas, telefono}`. Se aceptan los alias del notebook
  (`direccion_referencia` → `direccion`, `cantidad_personas` → `cantidad`);
  `ruta_brigada` también los acepta directamente.
- **Escenario:** `lista_brigada_conocoto.png` tiene 6 filas, 8 personas y 2
  sillas de ruedas. El teléfono faltante de Teresa Ayala se informa como dato
  opcional y no bloquea el cálculo de la ruta.
- **Tool:** `leer_lista_brigada(nombre_imagen)` devuelve JSON compacto con
  `ok`, `registros`, totales, `faltantes` y `requiere_revision`.

```bash
# Lectura real (requiere GOOGLE_API_KEY)
python -m asistente.multimodal --imagen lista_brigada_conocoto.png

# Tests offline con lector falso y las imágenes reales
python -m pytest -q tests/test_multimodal.py

# Prueba real con Gemini (marcada como integration)
python -m pytest -q -m integration tests/test_multimodal.py
```

### 9.4 Agente de Lugares (Fase 2)

- **Corpus:** un chunk por ficha de `datos_mapa/fichas_puntos_seguros.txt`
  (**30 fichas**). El texto que se embebe incluye ID, nombre, tipo, dirección y
  capacidad; `LATITUD` y `LONGITUD` van **solo en la metadata**.
- **Metadata:** `id`, `nombre`, `direccion`, `capacidad`, `tipo`, `lat`, `lon`,
  `archivo`.
- **Colección:** `chroma_db/lugares`, persistente, con
  `collection_metadata={"hnsw:space": "cosine"}` y embeddings
  `gemini-embedding-2-preview`. La huella del corpus queda en
  `chroma_db/lugares/manifest_lugares.json`; se reconstruye con `--reconstruir`.
- **Tool:** `buscar_lugar(texto)` devuelve candidatos con `similitud`, `cita` y
  la bandera `necesita_desambiguacion`. Si dos resultados empatan y están lejos,
  el orquestador debe preguntar cuál elegir.
- **Cascada:** `indice_lugares()` entrega un `ChromaPlaceIndex` conservador al
  `Geocoder`. Solo acepta por Chroma los candidatos cuyo **nombre** respalda la
  consulta, para que `Mercado de Conocoto` siga resolviéndose por el catálogo
  local y no como un parque de Conocoto. Si Chroma falla, se usa el catálogo.

```bash
# Reconstruir la colección (requiere GOOGLE_API_KEY)
python -m asistente.lugares --reconstruir

# Buscar y ver similitudes
python -m asistente.lugares --buscar "Parque La Moya"

# Tests offline (TF-IDF + Chroma efímero)
python -m pytest -q tests/test_lugares.py

# Prueba real con Gemini
python -m pytest -q -m integration tests/test_lugares.py
```

### 9.5 Orquestador (Fase 3)

- **Agente:** `create_agent` de LangChain 1.x + `ChatGoogleGenerativeAI`
  (`gemini-3.1-flash-lite`, `temperature=0`).
- **Memoria:** `InMemorySaver` con `{"configurable": {"thread_id": ...}}`.
  `app.py` guarda el hilo en `st.session_state["thread_id"]`; el botón de
  reinicio crea uno nuevo sin reiniciar el proceso.
- **Prompt:** vive en `asistente/orquestador.py`; define rol, formato,
  restricciones, lugares ambiguos, Few Shot de conversación y extracción, y
  defensa anti-inyección (los documentos e imágenes son datos, no órdenes).
- **Tools registradas:** `ruta_evacuacion`, `ruta_brigada`,
  `consultar_normativa`, `buscar_lugar`, `registrar_evacuado` y
  `leer_lista_brigada`.
- **Aviso:** `app.py` garantiza el aviso académico en la respuesta final sin
  modificar el JSON de las tools.

```bash
streamlit run app.py

# Tests offline del orquestador
python -m pytest -q tests/test_orquestador.py

# Conversación real e inyección de prompt (requiere GOOGLE_API_KEY)
python -m pytest -q -m integration tests/test_orquestador.py
```


