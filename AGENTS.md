# AGENTS.md — Ruta Segura

> **Ejercicio académico.** Este proyecto simula una alerta de lahares del
> Cotopaxi. No reemplaza los canales ni protocolos oficiales (SGR, Municipio de
> Quito, ECU 911). Toda interfaz, mapa y demo debe mostrar este aviso.

Instrucciones para agentes de código que trabajen en este repositorio. Léelas
antes de modificar archivos.

---

## 1. Qué es el proyecto

**Ruta Segura** es un asistente conversacional para un centro de coordinación
comunitaria del Valle de los Chillos. Debe atender a ciudadanos y jefes de
brigada, responder solo con el protocolo entregado y calcular rutas que eviten
las zonas de amenaza del Cotopaxi.

La entrega final exige:

| # | Agente | Tecnología | Obligatorio |
|---|---|---|---|
| 1 | Normativa (RAG) | Gemini embeddings + Chroma, chunk por sección | Sí |
| 2 | Lugares | Gemini embeddings + Chroma, chunk por ficha | Sí |
| 3 | Rutas | `@tool` + `osmnx`/`networkx` | Sí |
| 4 | Multimodal | Gemini visión, lee la lista manuscrita | Uno de 4 o 5 |
| 5 | Acción | `@tool` + validación + `registro_evacuados.txt` | Uno de 4 o 5 |
| ⭐ | Orquestador | `create_agent` + `InMemorySaver` + `thread_id` | Sí |

Arquitectura:

```text
Usuario ──► Orquestador (create_agent + Gemini + memoria)
               ├── Normativa  (Chroma: base_conocimiento/)
               ├── Lugares    (Chroma: fichas_puntos_seguros.txt)
               ├── Rutas      (ruta_segura/: grafo + Dijkstra + TSP)
               ├── Multimodal (Gemini visión: imagenes/)
               └── Acción     (registro_evacuados.txt + cupos)
```

## 2. Estado actual

- `ruta_segura/` es el motor de geocodificación y rutas. Está implementado y la
  suite completa pasa (motor + agentes, sin integraciones).
- `CONTRATOS.md` documenta las interfaces reales del motor y las tools de
  agentes. Es la referencia para no romper compatibilidad.
- `asistente/` implementa Normativa (Fase 1), Lugares (Fase 2), Orquestador
  (Fase 3), Multimodal (Fase 4) y Acción (Fase 5). La interfaz oficial es
  `app.py` (Streamlit) y mantiene memoria por `thread_id`.
- Las colecciones Chroma de normativa y lugares se construyen en `chroma_db/`
  con los comandos documentados en `README.md`; no se versionan.
- El flujo oficial multimodal es `asistente/multimodal.py`, que normaliza los
  alias (`cantidad_personas` → `cantidad`, `direccion_referencia` →
  `direccion`) y acepta imágenes de `imagenes/` o `imagenes/uploads/`.

### Fuera de alcance / legado

- La segunda implementación de rutas (`tsp_brigadas.ipynb`, `brigadas.py`) y
  los notebooks exploratorios se retiraron del repositorio. La fuente única de
  rutas es `ruta_segura/`.

## 3. Comandos

```bash
# Entorno
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Suite completa (motor + agentes + interfaz + observabilidad, sin integraciones)
python -m pytest -q

# Tests solo del motor
python -m pytest -q tests/test_spec.py

# Interfaz oficial
streamlit run app.py

# Reconstrucción de colecciones Chroma
python -m asistente.normativa --reconstruir
python -m asistente.lugares --reconstruir

# Observabilidad opcional (Práctica 7)
pip install -r requirements-observabilidad.txt
docker compose up -d
python -m asistente.evaluacion --listar
python -m asistente.evaluacion --correr
```

Los mapas se guardan en `salidas/*.html`. La API key va en `.env`
(`GOOGLE_API_KEY`), nunca en el código ni en el repositorio.

## 4. Estructura

```text
ruta_segura/              Motor de rutas (fuente única)
├── core.py               Configuración, modelos, amenazas, cupos, aviso
├── graph.py              Grafos, G_seguro, snapping, Dijkstra
├── geocoding.py          Cascada de geocodificación + ChromaPlaceIndex
├── routing.py            ruta_evacuacion, ruta_brigada, TSP
└── maps.py               Mapas Folium con aviso académico

asistente/                Capa de agentes (implementada)
├── config.py             Modelo, embeddings, rutas de Chroma, Phoenix y aviso
├── chroma_utils.py       Construcción y caché compartida de colecciones Chroma
├── normativa.py          Agente 1: Chroma por sección + tool de consulta
├── lugares.py            Agente 2: Chroma por ficha + tool de búsqueda
├── rutas.py              Envoltura de las tools de ruta_segura
├── multimodal.py         Agente 4: lista manuscrita con Gemini visión
├── accion.py             Agente 5: registro validado + cupos
├── ui.py                 Helpers puros de la interfaz (mapa, cupos, uploads)
├── ui_components.py      Componentes visuales y estilos de Streamlit
├── telemetria.py         Telemetría opcional Arize Phoenix / OpenInference
├── costos.py             Tokens y costo USD por turno y conversación
├── evaluacion.py         Escenarios de control y evaluación LLM-as-Judge
├── seguridad.py          Detector conservador de prompt injection (etiquetado)
└── orquestador.py        create_agent + InMemorySaver + tools

app.py                    Interfaz Streamlit (entrypoint oficial)
docker-compose.yml        Phoenix local (127.0.0.1:6006, SQLite persistente)
requirements-observabilidad.txt  Dependencias opcionales de Phoenix/evals
tests/                    Tests del motor, agentes e interfaz
datos_mapa/               Fichas, grafos, zonas, catálogo y caché
base_conocimiento/        Documentos ficticios del protocolo (no modificar)
imagenes/                 Imágenes del escenario
imagenes/uploads/         Imágenes subidas desde Streamlit (no se versionan)
salidas/                  Mapas y estado de cupos generados
```

## 5. Reglas de datos y negocio

### Rutas

- El filtro de amenaza usa **solo** `properties.nam == "Cotopaxi"`. Las demás
  zonas del GeoJSON se dibujan, pero no bloquean.
- `G_seguro` elimina las aristas que tocan Cotopaxi. `G_completo` se usa solo
  para el tramo de salida de la zona y para la comparación obligatoria.
- La ruta siempre la calcula la tool. El LLM **nunca** inventa distancias ni
  coordenadas.
- Punto seguro de destino: el más cercano **con cupo**.
- Evacuación a pie: 4 km/h; 2 km/h con movilidad reducida. Límite: < 30 min.
- Silla de ruedas: si el punto seguro está a más de 1 km, debe evacuar en
  vehículo de brigada.
- Brigada: base PS-28 (Parque La Armenia), camioneta 4 equivalentes, furgoneta
  6; una silla ocupa 2. Prioridad: sillas primero, luego cercanía al cauce.
- Cada viaje cierra en el punto seguro con cupo más cercano a la última recogida
  y regresa a la base.
- Las tools no consumen cupos: solo leen `salidas/estado_cupos.json`. El agente
  de Acción es el único que descuenta cupos.

### Agentes de lectura

- **Normativa:** chunk por sección numerada. Metadata: archivo, documento,
  sección, título. Responder solo con el contexto recuperado, citar la sección
  y decir exactamente **"No tengo esa información"** + ECU 911 si no está.
- **Lugares:** un chunk por ficha de `datos_mapa/fichas_puntos_seguros.txt`
  (30 fichas). `LATITUD` y `LONGITUD` van en la **metadata**, nunca en el texto
  que se embebe. Desambiguar si dos resultados tienen similitud parecida.
- **Chroma:** dos colecciones persistentes, métrica coseno
  (`collection_metadata={"hnsw:space": "cosine"}`). Una para normativa y otra
  para lugares.
- **Embeddings:** `GoogleGenerativeAIEmbeddings(model="gemini-embedding-2-preview")`.
- **LLM:** `ChatGoogleGenerativeAI(model="gemini-3.1-flash-lite", temperature=0)`.

### Acción

Los campos obligatorios para registrar una persona evacuada son los de la
sección 8 de `base_conocimiento/02_Plan_Brigadas_Comunitarias.txt`:

1. nombre
2. punto de recogida
3. condición
4. punto seguro o albergue de destino
5. hora de llegada
6. nombre del brigadista

Si falta cualquiera, la tool devuelve qué falta y **no escribe** ni descuenta
cupo. Si el destino está lleno, rechaza el registro. El archivo de salida es
`registro_evacuados.txt`.

### Multimodal

- La salida canónica debe ser compatible con `ruta_brigada`:
  `{nombre, direccion, condicion, cantidad, sillas_ruedas, telefono}`.
- Aceptar/convertir alias: `cantidad_personas` → `cantidad`,
  `direccion_referencia` → `direccion`.
- Si falta un dato, preguntarlo; no inventar coordenadas.
- La imagen del escenario es `imagenes/lista_brigada_conocoto.png`
  (6 registros, 8 personas, 2 sillas de ruedas).

## 6. Contratos e invariantes del motor

Leer `CONTRATOS.md` antes de tocar `ruta_segura/`. Resumen:

- Las tools devuelven `str` con JSON compacto y `ok: bool` como discriminador.
- Error: `{ok: false, tool, error, mensaje, ...}`; nunca lanzar excepciones por
  datos de entrada.
- Coordenadas en EPSG:4326; distancias públicas en km; tiempos en min.
- `ruta_evacuacion(origen, a_pie=True, movilidad_reducida=False)`.
- `ruta_brigada(personas, vehiculo)`.
- `SafePointRegistry` es singleton y persiste cupos en
  `salidas/estado_cupos.json`.
- No modificar `base_conocimiento/`: es la base de evaluación.
- No subir `.env`, claves, datos personales reales ni `.venv`.

### Bugs resueltos

Los tres bugs documentados aquí están corregidos en el código actual:

- `Geocoder.resolver(..., permitir_red=False)` aplica correctamente el override:
  `_resolver_punto` pasa `permitir_red=usar_red` en todos sus caminos.
- La distancia de brigada incluye el `pre_path` de personas dentro de Cotopaxi
  (campo `pre_tramos` en `TripPlan`).
- `seguro_cruza_cotopaxi` evalúa tanto `ruta_segura` como `acceso.pre_path`.
- `ruta_brigada` acepta `direccion_referencia` y `cantidad_personas` directamente.

## 7. Convenciones de código

- Python 3.12, `from __future__ import annotations`, type hints y docstrings en
  español.
- Mantener el estilo de `ruta_segura/`: módulos pequeños, funciones puras cuando
  sea posible, errores como datos.
- No duplicar lógica de rutas: envolver las tools existentes.
- No reescribir archivos completos si basta un cambio puntual.
- No borrar notebooks ni archivos del usuario sin confirmación.
- Los tests nuevos que requieran API key deben marcarse como integración y no
  ejecutarse por defecto.
- Comentarios y mensajes de usuario en español; identificadores en español
  cuando el módulo ya lo hace.

## 8. Flujo de trabajo esperado

1. Leer `CONTRATOS.md` y el módulo que se va a tocar.
2. Verificar el estado con `python -m pytest -q`.
3. Implementar el cambio mínimo.
4. Añadir o ajustar tests.
5. Actualizar `CONTRATOS.md` y `README.md` si cambia una interfaz.
6. Ejecutar la demo afectada y revisar el HTML generado.
7. No mezclar refactors grandes con correcciones de bugs.

## 9. Criterios de aceptación de la entrega

- `streamlit run app.py` inicia el asistente y mantiene memoria por `thread_id`.
- Las dos colecciones Chroma existen, usan coseno y se reconstruyen con un
  comando documentado.
- El escenario del enunciado corre de punta a punta:
  chat → ruta de evacuación → imagen de brigada → plan de viajes → registro →
  mapa final.
- Se demuestran los casos de control:
  mochila de emergencia, pregunta sin respuesta, origen dentro de la zona,
  registro sin hora de llegada, lugar ambiguo y prompt injection.
- `pytest` pasa.
- README completo y video de ≤ 10 minutos.
- Aviso académico visible en interfaz, mapas y video.

## 10. Referencias

- `00_Lineamientos_Generales.md` — arquitectura, requisitos y rúbrica.
- `Enunciado_Ruta_Segura.md` — escenario, tools y casos de control.
- `SPEC_TOOL_UBICACION_Y_RUTAS.md` — especificación del motor de rutas.
- `CONTRATOS.md` — interfaces reales del código.
- `base_conocimiento/*.txt` — reglas del ejercicio (no modificar).
