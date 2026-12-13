# Proyecto Final 2026 — Lineamientos generales

## Asistentes conversacionales de rutas sobre el mapa de Quito

Cinco empresas de Quito quieren un asistente que converse con sus usuarios, entienda a qué lugares se refieren, consulte sus reglas internas y calcule la mejor ruta. Cada equipo trabaja para una empresa:

| Empresa | Problema | Algoritmo de ruta |
|---|---|---|
| **LogiAndes** | Despachar lácteos desde la planta a los mercados con camiones de capacidad limitada | CVRP (TSP + capacidad + varios viajes) |
| **RapiAndes** | Recoger 5 pedidos de comida en restaurantes y entregarlos a 5 clientes | Recogida y entrega con precedencia |
| **TaxiAndes** | Ordenar 5 carreras de un taxista y calcular el cobro de cada una | Orden de carreras minimizando km en vacío |
| **Ruta Patrimonial** | Armar un itinerario a pie por el Centro Histórico según los gustos del turista | Orientación (máximo interés con tiempo limitado) |
| **Ruta Segura** | Llevar a la población al punto seguro más cercano evitando las zonas de lahar | Dijkstra con zonas bloqueadas + TSP con capacidad |

El proyecto reúne todo el semillero: tokens y ventana de contexto (Clase 1), configuración del modelo (Clase 2), prompt engineering (Clase 3), embeddings y similitud coseno (Clase 4), RAG con Chroma (Clase 5), agentes con LangChain (Práctica 6) y observabilidad y hardening (Práctica 7).

---

## 1. Arquitectura obligatoria

La solución sigue el mismo patrón de la Práctica 6 (Asistente de Gastos y Reembolsos de Patito S.A.): varios agentes especializados coordinados por un orquestador.

| # | Agente | Qué hace | Tecnología | ¿Obligatorio? |
|---|---|---|---|---|
| 1 | 🧠 **Normativa (RAG)** | Responde sobre las reglas de la empresa, citando la sección | Embeddings Gemini + Chroma (colección propia) | Sí |
| 2 | 📍 **Lugares (búsqueda semántica)** | Convierte "cerca del Mercado Central" en un punto del mapa | Embeddings Gemini + Chroma (colección propia) | Sí |
| 3 | 🗺️ **Rutas (optimización)** | Calcula el orden, los km, los minutos y el costo | `@tool` creada por el equipo + `osmnx`/`networkx` | Sí |
| 4 | 🖼️ **Multimodal de imagen** | Lee la imagen de prueba y extrae los datos | Gemini con visión | Al menos uno de los dos |
| 5 | ✍️ **Acción (registro)** | Registra el resultado en un `.txt` validando los datos obligatorios | `@tool` + sistema de control | Al menos uno de los dos |
| ⭐ | **Orquestador** | Decide qué agente usar y conversa con el usuario | `create_agent` + `InMemorySaver` | Sí |

```text
                     ┌─────────────────────────────┐
   Usuario (chat) ──►│        ORQUESTADOR           │  create_agent + Gemini + memoria
                     └──────────────┬──────────────┘
      ┌──────────────┬──────────────┼──────────────┬──────────────┐
      ▼              ▼              ▼              ▼              ▼
 🧠 Normativa    📍 Lugares     🗺️ Rutas       🖼️ Multimodal   ✍️ Acción
 (RAG .txt)     (RAG fichas)   (grafo + algoritmo) (Gemini visión) (registro .txt)
```

### Por qué hay dos agentes de lectura

Los embeddings comparan significados, pero **no calculan distancias**. Por eso el mapa se usa de dos formas:

| Representación | Contenido | Uso |
|---|---|---|
| **Base vectorial de lugares** | Una ficha de texto por lugar (`datos_mapa/`). Las coordenadas van en la **metadata**, no en el texto que se embebe | Entender a qué lugar se refiere el usuario |
| **Grafo de calles** | Intersecciones (nodos) y calles (aristas con longitud) | Calcular distancias reales con Dijkstra |

La tool de rutas recibe los lugares ya ubicados, busca el nodo más cercano del grafo para cada uno (`ox.distance.nearest_nodes`), arma la matriz de distancias con Dijkstra y aplica el algoritmo del tema.

---

## 2. Stack técnico

```bash
pip install langchain langchain-google-genai langchain-chroma chromadb osmnx networkx folium pillow
# Equipo 5: además geopandas shapely
# Opcional para comparar: ortools
```

| Componente | Valor usado en las prácticas |
|---|---|
| LLM | `ChatGoogleGenerativeAI(model="gemini-3.1-flash-lite", temperature=0)` |
| Embeddings | `GoogleGenerativeAIEmbeddings(model="gemini-embedding-2-preview")` |
| Base vectorial | Chroma con métrica coseno (`collection_metadata={"hnsw:space": "cosine"}`) |
| Agente | `create_agent` (LangChain 1.x) + `InMemorySaver` y `thread_id` |
| Grafo de calles | `osmnx.graph_from_place(...)` o `graph_from_point(...)`, guardado en `.graphml` |
| Mapa de salida | `folium` (HTML con la ruta numerada) |

> 🔑 La `GOOGLE_API_KEY` va en una variable de entorno o en un archivo `.env` que **no** se sube al repositorio. Obtén la clave gratuita en [Google AI Studio](https://aistudio.google.com/apikey).

> 💡 **El grafo de calles de cada equipo ya viene incluido** en `datos_mapa/*.graphml`, descargado de OpenStreetMap el 01/12/2026. Se carga con `G = ox.load_graphml("datos_mapa/<archivo>.graphml")`, sin internet. Antes de entregarlos se verificó que cada grafo cubre todos los lugares del escenario de prueba. Si un equipo necesita un área mayor, puede descargar otra con `ox.graph_from_point(...)` y guardarla con `ox.save_graphml(G, "grafo.graphml")`.

---

## 3. Materiales de cada equipo

```text
Proyecto_Final_2026/
├── 00_Anuncio_Proyecto_Final.md
├── 00_Lineamientos_Generales.md          ← este documento
└── Equipo_N_<Empresa>/
    ├── Enunciado_<Empresa>.md            ← qué construir y casos de prueba
    ├── base_conocimiento/*.txt           ← reglas de la empresa (ficticias) → agente Normativa
    ├── datos_mapa/fichas_*.txt           ← lugares reales del Geoportal de Quito → agente Lugares
    ├── datos_mapa/grafo_*.graphml        ← grafo de calles de OpenStreetMap → tool de Rutas
    └── imagenes/*.png                    ← imagen de prueba → agente Multimodal
```

- Las **bases de conocimiento** son documentos ficticios, igual que la política de Patito S.A. Sus valores son fijos para que los resultados se puedan verificar.
- Las **fichas de lugares** se generaron a partir de capas reales del [Geoportal de Quito](https://geoportal.quito.gob.ec/geoportal/descargas.php), descargadas y revisadas el 01/12/2026. Cada ficha está separada por `---` y trae `LATITUD` y `LONGITUD`, que deben pasar a la metadata del chunk.

### 3.1 Enlaces de descarga

Las fichas `.txt` ya traen todo lo necesario para el proyecto. Las capas originales sirven si un equipo quiere revisar todas las columnas o abrir el shapefile con `geopandas`. Todos los enlaces del geoportal respondieron el 01/12/2026.

**Geoportal del Municipio de Quito** — página de descargas: <https://geoportal.quito.gob.ec/geoportal/descargas.php>

| Equipo | Capa | Enlace directo | Archivo del paquete que sale de esta capa |
|---|---|---|---|
| 1 | Mercados, ferias y plataformas | [mercado_feria_plataforma_p.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/AM_COMERCIO/mercado_feria_plataforma_p.rar) | `fichas_mercados_quito.txt` |
| 2 | Catastro turístico (restaurantes y otros) | [catastro_turismo_p.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/EPMGDT/catastro_turismo_p.rar) | `fichas_restaurantes_centro_norte.txt` |
| 3 | Estacionamientos de taxis | [estacionamientos_taxis.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/AMT/estacionamientos_taxis.rar) | `fichas_estacionamientos_taxis.txt` |
| 3 | Establecimientos de salud | [EstablecimientosSaludDMQ.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/SALUD/EstablecimientosSaludDMQ.rar) | — (útil para agregar hospitales) |
| 4 | Atractivos turísticos | [atractivo_turismo_p.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/EPMGDT/atractivo_turismo_p.rar) | `fichas_atractivos_turisticos.txt` |
| 4 | Zona especial turística Centro Histórico | [zet_centro_historico_a.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/EPMGDT/zet_centro_historico_a.rar) | — (polígono para recortar el área) |
| 5 | Puntos seguros | [puntos_seguros.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/SEGURIDAD/puntos_seguros.rar) | `fichas_puntos_seguros.txt` |
| 5 | Zonas de amenaza volcánica | [zona_amenaza_flujo_volcanico.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/SEGURIDAD/zona_amenaza_flujo_volcanico.rar) | `zonas_amenaza_volcanica.geojson` |
| 5 | Rutas de evacuación oficiales | [rutas_evacuacion.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/SEGURIDAD/rutas_evacuacion.rar) | — (para comparar con la ruta calculada) |
| 5 | Sitios / lugares seguros | [sitio_lugar_seguro.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/SEGURIDAD/sitio_lugar_seguro.rar) | — (destinos adicionales) |
| Todos | Ejes viales (EPMMOP) | [eje_vial.rar](https://geoportal.quito.gob.ec/geoportal/Descargas/EPMMOP/eje_vial.rar) · [metadato](https://geoportal.quito.gob.ec/geoportal/Descargas/EPMMOP/metadato_eje_vial.pdf) | — (alternativa al grafo de OSM) |

> ⚠️ El eje vial del geoportal no trae sentido de circulación ni velocidad. Para rutas en vehículo se recomienda el grafo de OpenStreetMap.

**Grafo de calles (OpenStreetMap)**

| Fuente | Cómo obtenerla | Observación |
|---|---|---|
| **Incluido en el paquete** | `ox.load_graphml("datos_mapa/grafo_*.graphml")` | Un grafo por equipo (dos para el equipo 5), ya verificado. Es la opción recomendada |
| `osmnx` | `ox.graph_from_point((lat, lon), dist=..., network_type="drive")` | Para descargar un área distinta o más grande |
| Geofabrik — extracto de Ecuador | [ecuador-latest.osm.pbf](https://download.geofabrik.de/south-america/ecuador-latest.osm.pbf) | Todo el país. Respondió en la primera validación del 01/12/2026, pero no en una segunda prueba ese mismo día. Si no responde, usar `osmnx` |

**Cómo abrir los `.rar`:** en Windows 10/11, `tar -xf archivo.rar` o 7-Zip. En Colab: `!apt install unrar` y luego `!unrar x archivo.rar`. Después: `geopandas.read_file("capa.shp")`.

---

## 4. Requisitos funcionales

1. **Conversación con memoria.** El asistente pide los datos que faltan en varios turnos y recuerda lo dicho (`thread_id`).
2. **Dos colecciones de Chroma.** Una para la normativa (chunk por sección numerada) y otra para los lugares (chunk por ficha).
3. **La ruta siempre la calcula la tool.** Si el usuario pide una ruta, el orquestador llama a la tool de rutas; nunca inventa distancias.
4. **"No tengo esa información".** El agente de normativa responde solo con el contexto recuperado y cita la sección. Si no está, lo dice.
5. **Desambiguación.** Si la búsqueda de lugares devuelve dos resultados con similitud parecida, el asistente pregunta cuál es.
6. **Sistema de control.** Cada tool que calcula o registra valida sus datos obligatorios (definidos en la base de conocimiento) y devuelve qué falta en vez de fallar o inventar.
7. **Mapa de salida.** La ruta se muestra en un HTML de `folium` con las paradas numeradas.
8. **Multimodal y/o acción.** Al menos uno de los dos agentes, probado con la imagen o el registro que pide el enunciado.

## 5. Requisitos de ingeniería (alineados con las clases)

| Requisito | Clase |
|---|---|
| Explicar con números (tokens) por qué no se envían todas las fichas y el grafo al LLM | Clase 1 |
| Justificar `temperature`, el modelo elegido y su costo por conversación | Clase 2 |
| System prompt con rol, tarea, formato y restricciones; Few Shot para extraer las paradas en JSON | Clase 3 |
| Mostrar un caso donde la búsqueda semántica falla (nombre popular, error de escritura) y cómo lo mitigaron | Clase 4 |
| Probar al menos dos valores de `top_k` y documentar cuál funcionó mejor | Clase 5 |
| Comparar la solución de la tool con una alternativa (fuerza bruta vs heurística, o propia vs OR-Tools) | Proyecto |
| *(Bonus)* Trazas en Phoenix, evaluación LLM-as-Judge y prueba de *prompt injection* | Práctica 7 |

---

## 6. Entregables

1. **Código fuente** (repositorio) que se ejecute de principio a fin.
2. **README** con:
   - integrantes y empresa asignada;
   - cómo instalar y ejecutar (incluida la configuración de la API key);
   - diagrama de la arquitectura y descripción de cada agente y tool;
   - el algoritmo de rutas usado y la comparación realizada;
   - las decisiones de chunking, `top_k` y prompts;
   - limitaciones conocidas.
3. **Video de máximo 10 minutos** que muestre:
   - la arquitectura (1–2 min);
   - una conversación completa con el escenario de prueba de su enunciado, desde la imagen o el chat hasta el mapa final (4–5 min);
   - los casos de control: dato faltante, pregunta sin respuesta en la normativa y lugar ambiguo (2 min);
   - resultados y limitaciones (1–2 min).

---

## 7. Rúbrica (100 puntos)

| Criterio | Puntos | Qué se evalúa |
|---|---|---|
| Agente de Normativa (RAG) | 15 | Chunking por sección, respuestas ancladas con cita, "No tengo esa información" |
| Agente de Lugares | 15 | Chunk por ficha, coordenadas en la metadata, métrica coseno, desambiguación |
| Tool de rutas | 20 | Resultado correcto, respeta las restricciones del tema, comparación con una alternativa |
| Agente multimodal y/o de acción | 15 | Extrae bien los datos de la imagen y/o registra con validación de datos obligatorios |
| Orquestador y conversación | 15 | Memoria, elige bien la tool, pide los datos faltantes, mapa final |
| Prompt engineering y requisitos de clase | 10 | System prompt estructurado, Few Shot, experimentos de `top_k` y de fallos semánticos |
| README y video | 10 | Claridad, cumplimiento de la duración, demo completa |
| **Bonus** | +10 | Ambos agentes (multimodal y acción), Phoenix + LLM-as-Judge, hardening |

---

## 8. Reglas

- La base de conocimiento entregada no se modifica. Pueden **agregar** documentos, pero las pruebas se hacen con la original.
- Las respuestas sobre reglas, tarifas o protocolos deben salir del agente de normativa, no del conocimiento general del modelo.
- Equipo Ruta Segura: la interfaz y el video deben indicar que es un **ejercicio académico** y que, ante una emergencia real, se siguen las indicaciones oficiales.
- No suban la API key ni datos personales reales al repositorio.

---

## 9. Cómo dibujar los puntos y la ruta en el mapa

Usen **las fichas `.txt` y `folium`**. Cada ficha trae `LATITUD` y `LONGITUD`, que es todo lo necesario para poner un punto, y son las mismas coordenadas que guardan en la metadata de Chroma: cuando el agente de lugares encuentra un sitio, ya tiene con qué dibujarlo. `folium` usa el fondo de OpenStreetMap, es gratuito y no necesita API key. En Jupyter o Colab el mapa se ve dentro del notebook y también se puede guardar como `.html`.

### 9.1 Puntos desde las fichas

```python
from pathlib import Path
import folium

def leer_fichas(ruta):
    fichas = []
    # El primer bloque es la cabecera del archivo; las fichas vienen después
    for bloque in Path(ruta).read_text(encoding="utf-8").split("---\n")[1:]:
        campos = dict(l.split(": ", 1) for l in bloque.strip().splitlines() if ": " in l)
        if "LATITUD" in campos:
            fichas.append(campos)
    return fichas

mercados = leer_fichas("datos_mapa/fichas_mercados_quito.txt")

m = folium.Map(location=[-0.22, -78.51], zoom_start=12)   # centro de Quito
for f in mercados:
    folium.Marker(
        [float(f["LATITUD"]), float(f["LONGITUD"])],
        tooltip=f["Nombre"],
        popup=f"{f['Nombre']}<br>{f.get('Dirección', '')}",
    ).add_to(m)

m.save("mapa_mercados.html")   # en Jupyter basta con escribir: m
```

### 9.2 La ruta calculada por la tool

La tool de rutas obtiene la lista de nodos del grafo de `osmnx` (por ejemplo, con `nx.shortest_path`). Cada nodo tiene sus coordenadas, así que la ruta se dibuja como una línea y las paradas como marcadores numerados:

```python
coords = [(G.nodes[n]["y"], G.nodes[n]["x"]) for n in ruta_nodos]   # y = latitud, x = longitud
folium.PolyLine(coords, weight=5, color="blue").add_to(m)

for i, p in enumerate(paradas_en_orden, start=1):
    folium.Marker(
        [p["lat"], p["lon"]],
        icon=folium.DivIcon(html=f"<div style='background:#1d4ed8;color:white;border-radius:50%;"
                                 f"width:24px;height:24px;text-align:center;font-weight:bold'>{i}</div>"),
    ).add_to(m)
```

### 9.3 Equipo Ruta Segura: zonas de amenaza sombreadas

```python
folium.GeoJson(
    "datos_mapa/zonas_amenaza_volcanica.geojson",
    style_function=lambda f: {"color": "red", "fillOpacity": 0.3},
    tooltip=folium.GeoJsonTooltip(fields=["taz", "nam"]),
).add_to(m)
```

### 9.4 ¿Y Google Maps?

No hace falta. Su API pide una clave con facturación activada y no aporta nada al proyecto. Si quieren un botón "abrir en Google Maps" dentro del popup, basta un enlace sin API: `https://www.google.com/maps?q=-0.2201,-78.5123`.
