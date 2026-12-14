# Ruta Segura — Asistente de evacuación y brigadas

**Proyecto Final 2026 — Semillero de Inteligencia Artificial**

**Equipo 5 - Empresa asignada: Ruta Segura**

## Integrantes

- Edison Julian Garzon Alvarez
- Freddy Josue Bajaña Fuentes
- Benjamin Gustavo Espinoza Ruiz
- Aizy Gina Vera Cuesta

## Video de presentación

[Ver video de presentación y demostración del proyecto](https://drive.google.com/drive/folders/1NARwLiKJ2yrEHRdZfQIdBWkMjZE6t3BY?usp=sharing)

> ⚠️ **Ejercicio académico.** Simulación de una alerta de lahares. No reemplaza
> los canales ni protocolos oficiales (SGR, Municipio de Quito, ECU 911).

Las tools devuelven **JSON compacto** para el orquestador; la interfaz oficial es
Streamlit (`app.py`) y el aviso académico aparece en la interfaz y en cada mapa.

## 1. Estructura

| Archivo | Responsabilidad |
|---|---|
| `ruta_segura/core.py` | Configuración, modelos, zona Cotopaxi, puntos seguros y aviso |
| `ruta_segura/graph.py` | Carga de grafos, `G_seguro`, snapping y Dijkstra |
| `ruta_segura/geocoding.py` | Cascada de geocodificación, catálogo/caché, Chroma y Nominatim |
| `ruta_segura/routing.py` | `ruta_evacuacion`, `ruta_brigada`, TSP y JSON |
| `ruta_segura/maps.py` | Mapas HTML de evacuación y brigada con aviso |
| `asistente/` | Capa de agentes: configuración, RAG, rutas, multimodal, acción y observabilidad |
| `asistente/chroma_utils.py` | Construcción y caché compartida de colecciones Chroma |
| `asistente/ui.py` | Helpers puros de la interfaz: mapa, textos, cupos y uploads |
| `asistente/ui_components.py` | Componentes visuales, tarjetas y estilos de Streamlit |
| `asistente/telemetry.py` | Telemetría opcional con Arize Phoenix / OpenInference (no-op si está apagada) |
| `asistente/costs.py` | Conteo de tokens y estimación de costo USD por turno e hilo |
| `asistente/evaluation.py` | Escenarios de control, evaluación LLM-as-Judge y CLI `--run` |
| `asistente/security.py` | Detector conservador de prompt injection para trazas |
| `app.py` | Interfaz Streamlit con memoria por `thread_id` y barra de observabilidad |
| `docker-compose.yml` | Servicio local de Arize Phoenix en `127.0.0.1:6006` con SQLite persistente |
| `requirements-observabilidad.txt` | Dependencias opcionales de Phoenix y evaluación (fuera del base) |

## 2. Instalación

Crear y activar el entorno virtual e instalar las dependencias:

### Linux / macOS (Bash)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

`requirements.txt` es el archivo oficial del proyecto completo: incluye el motor
de rutas, LangChain, Gemini, **Chroma** (dependencia obligatoria), Streamlit,
`python-dotenv` y Pillow.

### Configuración de la API key

Configura la API key antes de ejecutar el asistente.

**Linux / macOS:**

```bash
cp .env.example .env
```

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

Edita el archivo `.env` y asigna tu `GOOGLE_API_KEY`, que puedes obtener en:
https://aistudio.google.com/app/apikey

Sin `.env`, la interfaz explica cómo crear el archivo y obtener la clave.
`.env` está en `.gitignore`; nunca lo subas al repositorio.

### Preparación de las colecciones Chroma

Antes de la primera conversación puedes construir las dos colecciones Chroma
(requiere conexión a internet y `GOOGLE_API_KEY`):

```bash
python -m asistente.regulations --rebuild
python -m asistente.places --rebuild
```

### Ejecución de la aplicación

Con el entorno virtual activado, ejecutar el siguiente comando,
válido tanto para Linux/macOS como para Windows:

```bash
python -m streamlit run app.py
```

La aplicación estará disponible normalmente en:
http://localhost:8501
## 3. Uso desde el agente

```python
from ruta_segura import evacuate_route_tool, brigade_route_tool

evacuate_route_tool.invoke({
    "origen": {"nombre": "Mercado de Conocoto"},
    "a_pie": True,
    "movilidad_reducida": True,
})

brigade_route_tool.invoke({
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
- **Mapa:** la interfaz lee el HTML de `salidas/` y lo muestra en el panel
  lateral con `st.components.v1.html`.
- **Cupos:** son compartidos por todas las sesiones y persisten en
  `salidas/estado_cupos.json`; el botón "Reiniciar cupos" los devuelve a la
  capacidad de las fichas.
- **Aviso académico:** visible en la cabecera y encima de cada mapa Folium.
  Se puede minimizar para dar más espacio al mapa.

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
- Si Nominatim rechaza la consulta o no está disponible, se muestra un aviso
  del servicio y el código HTTP, si existe, queda en la traza de la herramienta.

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
├── regulations.py  agente 1: corpus, Chroma y tool consultar_normativa
├── places.py       agente 2: 30 fichas, Chroma y tool buscar_lugar
├── routes.py       envoltura de las tools de ruta_segura
├── multimodal.py   agente 4: lectura de la lista con Gemini visión
├── action.py       agente 5: registro validado y descuento de cupos
└── orchestrator.py create_agent + InMemorySaver + thread_id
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
python -m asistente.regulations --rebuild

# Consultar y ver los fragmentos recuperados con su cita
python -m asistente.regulations --query \
    "¿Qué llevo en la mochila de emergencia?"

# Tests del agente sin red (embeddings TF-IDF y Chroma efímero)
python -m pytest -q tests/test_regulations.py

# Prueba real con Gemini (marcada como integration)
python -m pytest -q -m integration tests/test_regulations.py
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
- **Cupos:** usa `SafePointRegistry.instance().occupy(destino, 1)` y hace la escritura de
  forma transaccional; si falla el archivo, revierte el descuento.
- **Tool:** `registrar_evacuado(...)` devuelve JSON compacto con `ok`,
  `registro`, `destino` y `cupo_restante`.

```python
from asistente.action import register_evacuee_tool

print(register_evacuee_tool.invoke({
    "nombre": "Persona de prueba",
    "punto_recogida": "Mercado de Conocoto",
    "condicion": "adulto mayor",
    "punto_seguro_destino": "PS-28",
    "hora_llegada": "10:45",
    "brigadista": "Brigadista de prueba",
}))

# Reiniciar cupos para repetir la demo
from ruta_segura.core import SafePointRegistry
SafePointRegistry.instance().reset_capacities()
```

```bash
# Tests del agente sin red ni API key (registro y cupos temporales)
python -m pytest -q tests/test_action.py
```

### 9.3 Agente Multimodal (Fase 4)

- **Entrada:** solo el nombre de un PNG/JPG de `imagenes/` o `imagenes/uploads/`; se rechazan rutas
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
python -m asistente.multimodal --image lista_brigada_conocoto.png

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
  `chroma_db/lugares/manifest_lugares.json`; se reconstruye con `--rebuild`.
- **Tool:** `buscar_lugar(texto)` devuelve candidatos con `similitud`, `cita` y
  la bandera `necesita_desambiguacion`. Si dos resultados empatan y están lejos,
  el orquestador debe preguntar cuál elegir.
- **Cascada:** `get_places_index()` entrega un `ChromaPlaceIndex` conservador al
  `Geocoder`. Solo acepta por Chroma los candidatos cuyo **nombre** respalda la
  consulta, para que `Mercado de Conocoto` siga resolviéndose por el catálogo
  local y no como un parque de Conocoto. Si Chroma falla, se usa el catálogo.

```bash
# Reconstruir la colección (requiere GOOGLE_API_KEY)
python -m asistente.places --rebuild

# Buscar y ver similitudes
python -m asistente.places --search "Parque La Moya"

# Tests offline (TF-IDF + Chroma efímero)
python -m pytest -q tests/test_places.py

# Prueba real con Gemini
python -m pytest -q -m integration tests/test_places.py
```

### 9.5 Orquestador (Fase 3)

- **Agente:** `create_agent` de LangChain 1.x + `ChatGoogleGenerativeAI`
  (`gemini-3.1-flash-lite`, `temperature=0`).
- **Memoria:** `InMemorySaver` con `{"configurable": {"thread_id": ...}}`.
  `app.py` guarda el hilo en `st.session_state["thread_id"]`; el botón de
  reinicio crea uno nuevo sin reiniciar el proceso.
- **Prompt:** vive en `asistente/orchestrator.py`; define rol, formato,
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
python -m pytest -q tests/test_orchestrator.py

# Conversación real e inyección de prompt (requiere GOOGLE_API_KEY)
python -m pytest -q -m integration tests/test_orchestrator.py
```

---

## 10. Decisiones de ingeniería (requisitos de clase)

### Arquitectura del sistema

![Flujo de Streamlit al orquestador, sus seis herramientas y los resultados en tarjetas y mapas](docs/arquitectura_ruta_segura.png)

```text
Usuario (Streamlit app.py) ──► Orquestador (create_agent + Gemini + InMemorySaver)
                                  ├── Normativa   (Chroma coseno: base_conocimiento/, 20 secciones)
                                  ├── Lugares     (Chroma coseno: fichas_puntos_seguros.txt, 30 fichas)
                                  ├── Rutas       (ruta_segura/: G_seguro sin Cotopaxi + Dijkstra + TSP)
                                  ├── Multimodal  (Gemini visión: imagenes/ + imagenes/uploads/)
                                  └── Acción      (registro_evacuados.txt + cupos transaccionales)
                                  └── Observabilidad opcional (Phoenix OTLP + costos + LLM-as-Judge)
```

### Presupuesto de tokens (Clase 1)

Enviar todos los recursos al contexto del LLM es inviable tanto por ventana de contexto como por latencia y costo:

| Recurso | Tamaño real | Tokens estimados (~4 bytes/tok) | Por qué no va completo al prompt |
|---|---:|---:|---|
| `grafo_chillos_walk.graphml` | 18,878,614 B | ~4,719,653 | Excede 4.5× la ventana de 1M tokens; el LLM no ejecuta Dijkstra |
| `grafo_chillos_drive.graphml` | 12,220,974 B | ~3,055,243 | Excede 2.9× la ventana de 1M tokens |
| `zonas_amenaza_volcanica.geojson` | 883,919 B | ~220,979 | Geometrías poligonales deben evaluarse con `shapely`/`geopandas` |
| `fichas_puntos_seguros.txt` (30) | 6,322 B | ~1,580 | Se indexan en Chroma (coordenadas en metadata) para recuperar solo `top_k=5` |
| `base_conocimiento/*.txt` (20 sec.) | 5,095 B | ~1,273 | Se indexan por sección numerada para citar con precisión (`top_k=4`) |

En conjunto, los grafos y polígonos suman **~32 MB (~8.0 millones de tokens)**, casi 8 veces la ventana de `gemini-3.1-flash-lite` (1,048,576 tokens). Por eso el cálculo geométrico vive en `ruta_segura/` y el conocimiento en Chroma.

### Modelo, temperatura y costo por conversación (Clase 2)

- **Modelo:** `gemini-3.1-flash-lite` (ventana de 1M tokens, soporte nativo multimodal y tool-calling).
- **`temperature=0.0`:** en un protocolo de emergencia se prioriza reproducibilidad y apego literal a las citas y JSON de las tools, evitando creatividad indeseada.
- **Tarifa oficial verificada (`ai.google.dev`):** **$0.25 / 1M tokens de entrada** y **$1.50 / 1M tokens de salida** (incluidos tokens de razonamiento). Un turno típico con 1–2 llamadas a tools (~2,500 tokens de entrada y ~300 de salida) cuesta **~$0.0011 USD**; una conversación completa de 6 turnos ronda **~$0.006–$0.008 USD**.

### Prompt engineering, `top_k` y fallos semánticos (Clases 3, 4 y 5)

- **System prompt y Few Shot (Clase 3):** `asistente/orchestrator.py` define rol, tarea, formato, reglas de datos, desambiguación, ejemplos de conversación, ejemplos de extracción JSON (`EXTRACTION_EXAMPLES`) y defensa explícita contra *prompt injection*.
- **Fallo semántico y mitigación (Clase 4):** al consultar `"Mercado de Conocoto"` (que no es un punto seguro de las 30 fichas), los embeddings coseno tienden a devolver `"Parque La Moya (Julio Moreno y Mideros, Conocoto)"` por compartir el sector. Mitigación: `RoutesPlaceIndex` exige respaldo léxico en el nombre del candidato para aceptar un resultado de Chroma en la cascada de rutas, delegando direcciones libres al catálogo local (`datos_mapa/catalogo_lugares_chillos.json`) y a Nominatim acotado al `viewbox`.
- **Selección de `top_k` (Clase 5):**
  - Normativa (`TOP_K_REGULATIONS = 4` sobre 20 secciones): con `k = 2` preguntas compuestas (p. ej. prioridades + vehículo + abordaje) omitían secciones complementarias; con `k = 4` se mantiene alta precisión y contexto acotado sin ruido.
  - Lugares (`TOP_K_PLACES = 5` sobre 30 fichas): con `k = 1` no se detectaban empates para desambiguación; con `k = 5` se comparan los dos mejores candidatos (`TIE_THRESHOLD` + `AMBIGUITY_METERS = 500 m`) y se ofrece contexto útil al usuario.
- **Comparación de algoritmos:** `ruta_evacuacion` compara obligatoriamente `G_completo` vs. `G_seguro` (reportando `completo_km`, `seguro_km`, `desvio_km` y si cruza Cotopaxi); `ruta_brigada` compara TSP exacto por permutaciones (`n <= 7`) contra la heurística vecino más cercano + 2-opt (`exacto_km`, `heuristica_km`, `ahorro_km`).

---

## 11. Observabilidad y evaluación (Práctica 7)

El proyecto incluye soporte opcional para trazas en **Arize Phoenix**, cálculo de costo por turno/conversación, detección conservadora de *prompt injection* y evaluación **LLM-as-Judge**, sin afectar la ejecución offline ni los tests base cuando Docker o las dependencias opcionales no están presentes.

### Instalación opcional y despliegue local de Phoenix

```bash
# 1) Instalar dependencias opcionales (separadas de requirements.txt)
.venv/bin/pip install -r requirements-observabilidad.txt

# 2) Levantar Phoenix local (puertos solo en 127.0.0.1, SQLite persistente)
docker compose up -d
curl -fsS http://127.0.0.1:6006/healthz
```

Activar trazas en `.env`:

```bash
PHOENIX_ENABLED=1
PHOENIX_COLLECTOR_ENDPOINT=http://localhost:6006
PHOENIX_PROJECT=ruta-segura
# INPUT_PRICE_USD_1M=0.25
# OUTPUT_PRICE_USD_1M=1.50
```

> **Privacidad y seguridad:** Phoenix expone los puertos `6006` y `4317` únicamente en `127.0.0.1` y los datos del simulacro son ficticios. Si alguna vez se despliega fuera de localhost, activar autenticación con `PHOENIX_ENABLE_AUTH=true` y configurar `PHOENIX_API_KEY`.

### Evaluación LLM-as-Judge y pruebas de observabilidad

```bash
# Listar los 8 escenarios de control
.venv/bin/python -m asistente.evaluation --list

# Ejecutar la evaluación real con Gemini (guarda JSON en salidas/eval/<timestamp>.json)
.venv/bin/python -m asistente.evaluation --run

# Ejecutar tests offline de observabilidad y seguridad (no requieren Docker ni API key)
.venv/bin/python -m pytest -q tests/test_costs.py tests/test_telemetry.py tests/test_security.py tests/test_evaluation.py
```

- **Trazas:** `app.py` llama `init_phoenix()` antes de importar `asistente.orchestrator`, agrupa por sesión (`thread_id`), correlaciona cada turno (`turn_id`) y adjunta `ruta_segura.cost_usd`, tokens y la etiqueta `possible_injection` (sin bloquear el turno).
- **Barra lateral:** muestra estado de Phoenix, tokens acumulados y costo estimado del hilo (se reinicia con "Nueva conversación").



