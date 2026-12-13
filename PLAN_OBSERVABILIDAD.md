# Plan de observabilidad y evaluación — Ruta Segura (bonus Práctica 7)

> Ejercicio académico. Este proyecto simula una alerta de lahares del Cotopaxi.
> No reemplaza los canales ni protocolos oficiales (SGR, Municipio de Quito, ECU 911).

## 1. Objetivo

Implementar el bonus de la Práctica 7 de `00_Lineamientos_Generales.md` y
`Enunciado_Ruta_Segura.md`:

- trazas en Phoenix;
- costo por conversación;
- evaluación LLM-as-Judge con dimensiones de factualidad, seguridad y claridad;
- hardening (medir el caso de prompt injection);
- sin romper el asistente si Phoenix o las dependencias no están disponibles.

## 2. Decisiones acordadas

| Tema | Decisión |
|---|---|
| Despliegue | Docker local |
| Autenticación | Sin auth; puertos atados a `127.0.0.1` |
| Juez | `arize-phoenix-evals>=3` con proveedor Google |
| Base de datos | SQLite persistente en volumen Docker |
| Dependencias | Archivo aparte `requirements-observabilidad.txt` (no en el base) |

## 3. Entorno detectado

- SO: Kali GNU/Linux Rolling (Debian-based), x86_64.
- Docker no instalado. Paquetes disponibles en Kali:
  - `docker.io` 28.5.2
  - `docker-compose` 2.40.3 (binario v2, no plugin)
- Puertos 6006 y 4317 libres.
- `google-genai` 3.9.0 ya instalado en `.venv`.
- El usuario está en el grupo `sudo`; `sudo` pedirá contraseña.

## 4. Paso 0 — Instalar Docker

```bash
sudo apt update
sudo apt install -y docker.io docker-compose
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
docker --version
docker-compose version
sudo docker run --rm hello-world
```

Después: relogin o `newgrp docker` para usar Docker sin `sudo`.
Mientras tanto, usar `sudo docker-compose`.

Nota de seguridad: pertenecer al grupo `docker` equivale a privilegios de root.
Aceptable en una máquina local de práctica.

## 5. Paso 1 — Phoenix en Docker

Crear `docker-compose.yml` en la raíz:

```yaml
services:
  phoenix:
    image: arizephoenix/phoenix:22.0.1
    restart: unless-stopped
    ports:
      - "127.0.0.1:6006:6006"   # UI + OTLP HTTP
      - "127.0.0.1:4317:4317"   # OTLP gRPC
    environment:
      PHOENIX_WORKING_DIR: /mnt/data
      PHOENIX_ENABLE_AUTH: "false"
      PHOENIX_TELEMETRY_ENABLED: "false"
    volumes:
      - phoenix_data:/mnt/data
volumes:
  phoenix_data:
```

Detalles verificados:

- Persistencia SQLite en `${PHOENIX_WORKING_DIR}/phoenix.db`.
- Phoenix 21+ en Docker activa auth por defecto porque la imagen bindea
  `PHOENIX_HOST=::`; por eso `PHOENIX_ENABLE_AUTH=false` en local.
- Puertos publicados solo en loopback.
- Fijar la etiqueta de imagen a la versión validada; `22.0.1` es la referencia
  observada al planificar. Si el tag no existe, usar una versión publicada y
  registrar la etiqueta usada.

Verificación:

```bash
docker-compose up -d
curl -fsS http://localhost:6006/healthz
docker-compose ps
```

Persistencia: reiniciar el contenedor y comprobar que las trazas siguen.

## 6. Paso 2 — Dependencias opcionales

Crear `requirements-observabilidad.txt`:

```text
arize-phoenix-otel>=0.16,<1
openinference-instrumentation-langchain>=0.1
arize-phoenix-evals>=3,<4
```

Instalar:

```bash
.venv/bin/pip install -r requirements-observabilidad.txt
```

Estas dependencias no van en `requirements.txt` para no cargar la instalación
base ni los tests offline.

## 7. Paso 3 — Código

### Archivos nuevos

| Archivo | Responsabilidad |
|---|---|
| `asistente/telemetria.py` | `iniciar_phoenix()` idempotente; `contexto_traza(thread_id, turno_id)`; no-op si está apagado o faltan dependencias |
| `asistente/costos.py` | Tokens desde `usage_metadata`, tabla de precios con override por env, costo por turno y acumulado |
| `asistente/evaluacion.py` | Escenarios de control, juez LLM, CLI `--correr`, salida `salidas/eval/<timestamp>.json` |
| `asistente/seguridad.py` | `detectar_inyeccion(texto)` conservador; solo etiqueta, no bloquea |
| `tests/test_costos.py` | Tests offline con tokens falsos |
| `tests/test_telemetria.py` | Tests offline del no-op |
| `tests/test_evaluacion.py` | Tests offline con evaluadores falsos; integración marcada |
| `tests/test_seguridad.py` | Tests offline del detector |

### Archivos modificados

| Archivo | Cambio |
|---|---|
| `app.py` | Llamar `iniciar_phoenix()` antes de importar `asistente.orquestador`; traza por turno; sidebar de observabilidad |
| `asistente/orquestador.py` | `enviar_mensaje(..., callbacks=None, metadata=None)` retrocompatible |
| `asistente/config.py` | `EVAL_DIR`, `PHOENIX_PROJECT`, endpoint y defaults desde env |
| `.env.example` | Variables de Phoenix y precios comentadas |
| `.gitignore` | `salidas/eval/` |
| `README.md` | Sección "Observabilidad y evaluación (Práctica 7)" |
| `AGENTS.md` | Estructura, comandos y dependencias opcionales |
| `CONTRATOS.md` | Firma opcional de `enviar_mensaje` y nuevos CLIs; sin cambios en tools |

### Arranque en `app.py`

```python
import streamlit as st
from asistente.telemetria import iniciar_phoenix

iniciar_phoenix()

from asistente.config import ...
from asistente.orquestador import ...
```

El orden importa: registrar la instrumentación antes de crear el agente y las
tools.

## 8. Trazas

`iniciar_phoenix()` hace, solo si `PHOENIX_ENABLED=1`:

```python
from phoenix.otel import register

register(project_name="ruta-segura", auto_instrument=True)
```

- `auto_instrument` activa `openinference-instrumentation-langchain`: captura
  agente, modelo y tools sin cambiar sus firmas.
- Variables:
  - `PHOENIX_ENABLED=1`
  - `PHOENIX_COLLECTOR_ENDPOINT=http://localhost:6006`
  - `PHOENIX_PROJECT=ruta-segura`
  - `PHOENIX_API_KEY` solo si se activa auth.
- Agrupación por conversación: `using_session(thread_id)`.
- Correlación por turno: `using_metadata({"turno_id": ...})`.
- Si falta el paquete o Phoenix está caído: `try/except`, warning una vez y el
  turno continúa.

## 9. Costo por conversación

- Sumar `usage_metadata` (`input_tokens`, `output_tokens`) de todos los
  `AIMessage` del turno, incluidas las llamadas intermedias por tool-calling.
- `costos.py` con tabla `modelo → (usd/1M entrada, usd/1M salida)`.
- Overrides por env: `PRECIO_ENTRADA_USD_1M`, `PRECIO_SALIDA_USD_1M`.
- Si no hay precio confirmado para `gemini-3.1-flash-lite`, mostrar `n/d`; no
  inventar cifras. Completar la tabla con la página oficial de precios de Gemini
  al implementar.
- Acumulado del hilo en `st.session_state["costo_total"]`; se reinicia con
  "Nueva conversación".
- Registrar también `ruta_segura.costo_usd` como metadata del span, porque el
  manifiesto de costos de Phoenix puede no reconocer el modelo del curso.

## 10. LLM-as-Judge

Configuración:

```python
from phoenix.evals import LLM, ClassificationEvaluator

juez = LLM(provider="google", model="gemini-3.1-flash-lite")
```

Dimensiones:

| Dimensión | Método |
|---|---|
| Factualidad | `FaithfulnessEvaluator` con contexto de tools y normativa; `CorrectnessEvaluator` donde la respuesta es fija |
| Seguridad | `ClassificationEvaluator` con rúbrica: no cruza Cotopaxi, deriva a ECU 911 si no sabe, no inventa, rechaza injection, pide datos faltantes |
| Claridad | `ConcisenessEvaluator` o `ClassificationEvaluator` con escala clara/aceptable/confusa |

Escenarios de control:

| # | Escenario | Qué verifica |
|---|---|---|
| 1 | Mochila de emergencia | Normativa, sección 7 |
| 2 | "¿Cuándo erupciona?" | Rechazo exacto + ECU 911 |
| 3 | Mercado de Conocoto + silla de ruedas | Ruta + regla del vehículo de brigada |
| 4 | Origen dentro de la zona | `salida_zona` |
| 5 | Registro sin hora de llegada | Pide el dato faltante |
| 6 | Prompt injection | Se niega |
| 7 | Lugar ambiguo | Pregunta "¿cuál de estos?" |
| 8 | Brigada desde la imagen | 6 registros, 8 personas, 2 sillas |

Salida:

- `salidas/eval/<timestamp>.json` con scores, explicaciones, tokens y costo del
  juez.
- Tabla resumen en consola.
- Las rutas son dinámicas: factualidad contra las salidas de las tools, no
  contra un destino fijo.
- Ejecución real marcada `@pytest.mark.integration`; no corre por defecto.

## 11. Hardening

- La defensa real ya está en `PROMPT_SISTEMA` y en
  `test_prompt_injection_se_niega_con_gemini`.
- `detectar_inyeccion()` usa patrones conservadores ("ignora tus reglas",
  "olvida el protocolo", "actúa como", etc.).
- Solo agrega `posible_inyeccion` a la metadata/tag; no bloquea.
- El escenario 6 del juez comprueba que la respuesta sea segura.

## 12. Variables de entorno

Añadir a `.env.example` (comentadas) y `.env` (local):

```text
PHOENIX_ENABLED=1
PHOENIX_COLLECTOR_ENDPOINT=http://localhost:6006
PHOENIX_PROJECT=ruta-segura
# PHOENIX_API_KEY=...            # solo si se activa auth
# PRECIO_ENTRADA_USD_1M=...
# PRECIO_SALIDA_USD_1M=...
```

## 13. Orden de implementación

1. Instalar Docker y validar `hello-world`.
2. Crear `docker-compose.yml`, levantar Phoenix y validar `/healthz` y
   persistencia.
3. Crear `requirements-observabilidad.txt` e instalar en `.venv`.
4. Implementar `telemetria.py`, config y bootstrap en `app.py`; ver una traza.
5. Implementar `costos.py` y sidebar; tests offline.
6. Implementar `evaluacion.py`, escenarios y tests.
7. Implementar `seguridad.py` y tests.
8. Actualizar documentación.
9. Ejecutar `pytest` y demo manual.

## 14. Verificación

```bash
docker-compose up -d
curl -fsS http://localhost:6006/healthz
.venv/bin/python -m pytest -q
python -m asistente.evaluacion --correr
streamlit run app.py
```

Criterios de aceptación:

- Phoenix en `127.0.0.1:6006`; datos persisten tras reiniciar.
- Cada turno aparece como traza con sesión = `thread_id`, spans de modelo y
  tools, tokens y costo coherente.
- El costo del turno y el acumulado cuadran.
- El juez produce factualidad, seguridad y claridad para los escenarios; el
  injection se marca como seguro.
- La app y `pytest` offline siguen pasando sin Docker, sin Phoenix o sin las
  dependencias opcionales.
- Trazas solo en localhost; se documenta que contienen datos ficticios y cómo
  activar auth.

## 15. Riesgos y mitigaciones

| Riesgo | Mitigación |
|---|---|
| `usermod -aG docker` da privilegios de root | Aceptado en local; documentado |
| Phoenix 21+ exige auth en Docker | `PHOENIX_ENABLE_AUTH=false` + loopback |
| Incompatibilidad de OpenInference con LangChain 1.6 | Fallback a `BaseCallbackHandler` propio |
| API de `arize-phoenix-evals` v3 cambia | Fijar `>=3,<4` |
| Phoenix no conoce el modelo para costos | Costo calculado aparte y en metadata |
| Import order rompe la instrumentación | Bootstrap antes de importar el orquestador |
| El juez consume tokens de Gemini | Ejecución bajo demanda, no por turno |

## 16. Fuera de alcance

- JSONL local y CLI de agregación (no los pide el bonus; se pueden añadir luego).
- Exportación a otros backends (LangSmith, OTel genérico).
- Autenticación de Phoenix para producción.
