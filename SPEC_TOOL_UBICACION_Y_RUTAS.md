# Especificación Técnica — Tool de Ubicación (Geocodificación) y Cálculo de Rutas (`Ruta Segura`)

> **Alcance:** Este documento especifica únicamente la implementación de la cadena de ubicación del punto de partida (geocodificación) y la tool de cálculo de rutas (`ruta_evacuacion` y `ruta_brigada`) sobre el mapa del Valle de los Chillos.
> ⚠️ **Aviso académico:** Proyecto de simulación académica; no reemplaza canales ni protocolos oficiales (SGR, Municipio de Quito, ECU 911).

---

## 1. Problema que resuelve esta especificación

En los datos entregados del proyecto:
- `datos_mapa/fichas_puntos_seguros.txt` contiene **únicamente 30 destinos** (`PS-01` a `PS-30`, puntos seguros de concentración) y la base operativa (`PS-28` Parque la Armenia).
- **No existen fichas de puntos de partida** para la ubicación del ciudadano (p. ej. *"Mercado de Conocoto"*) ni para las direcciones de recogida de brigadas (p. ej. *"San Rafael, cerca del puente"*, *"Capelo, junto a la quebrada"*, *"El Triángulo, calle Isla Floreana"*).

Por ello, la implementación se divide en dos etapas acopladas:
1. **Resolución de coordenadas de origen `(lat, lon)`**: resolver lugares de partida con Chroma (si aplica) + catálogo local/caché + geocodificación con Nominatim acotada al grafo.
2. **Cálculo de rutas sobre grafo modificado**: proyectar `(lon, lat)` a nodos del grafo OSMnx (`nearest_nodes`), filtrar aristas bloqueadas por zonas de amenaza del Cotopaxi y calcular rutas con Dijkstra (multi-destino para ciudadano; matriz de distancias + TSP con capacidad para brigadas).

---

## 2. Entradas y datos geográficos reales del proyecto

| Recurso | Ruta en el proyecto | Detalle verificado |
|---|---|---|
| Grafo peatonal | `datos_mapa/grafo_chillos_walk.graphml` | 18 284 nodos, 45 748 tramos. Cobertura ~7 km alrededor de `(-0.29, -78.46)`. Bounding box real: `LAT [-0.352936, -0.227060]`, `LON [-78.522940, -78.397117]`. |
| Grafo vehicular | `datos_mapa/grafo_chillos_drive.graphml` | 12 472 nodos, 29 062 tramos. Para `ruta_brigada`. |
| Zonas de amenaza | `datos_mapa/zonas_amenaza_volcanica.geojson` | 10 polígonos. **Filtrar estrictamente** por `properties["nam"] == "Cotopaxi"` (1 feature: *Lahares primarios*, nivel *Muy Alto*). |
| Puntos seguros | `datos_mapa/fichas_puntos_seguros.txt` | 30 fichas totales. **Solo 4 están dentro del bounding box del grafo de Los Chillos** (ver sección 4.2). |

---

## 3. Especificación de Geocodificación (Ubicación del Punto de Partida)

### 3.1 Cumplimiento de lineamientos
- **Chroma es obligatorio para los puntos seguros** (Agente de Lugares: chunk por ficha, `LATITUD`/`LONGITUD` en metadata, métrica coseno, desambiguación).
- **Nominatim NO reemplaza a Chroma**, sino que actúa como **geocodificador de respaldo** para puntos de partida libres que no figuran en `fichas_puntos_seguros.txt`.
- Se evita Google Maps API (descartada en lineamientos por requerir facturación).

### 3.2 Tubería en cascada para resolver una dirección textual → `(lat, lon)`

Dado un texto de entrada `texto_lugar`:

1. **Entrada directa de coordenadas:** si el usuario o el estado ya provee `(lat, lon)`, validar que esté dentro del bounding box del grafo (o a distancia razonable) y pasar directo a la etapa de grafo.
2. **Búsqueda local prioritaria (offline / determinista):**
   - Consultar primero la **colección Chroma de lugares** (por si el origen coincide con un punto seguro o un catálogo complementario de referencias locales del Valle de los Chillos agregado sin modificar `base_conocimiento/*.txt`).
   - Consultar un **diccionario/caché local (JSON)** con referencias conocidas del dominio y consultas previas resueltas, para garantizar funcionamiento sin internet en evaluaciones/demos y precisión en puntos críticos (p. ej. `Mercado de Conocoto`: `-0.297524, -78.480240` según capa oficial del Geoportal `mercado_feria_plataforma_p`, o `-0.298551, -78.481105` en OSM).
3. **Geocodificación externa con Nominatim (fallback):**
   - **Normalización previa obligatoria:** antes de consultar, limpiar muletillas y descripciones coloquiales que hacen fallar a Nominatim (ej. *"junto al"*, *"cerca del puente"*, *"junto a la quebrada"*, *"barrio"*, *"calle"*). En pruebas empíricas, 6 de 7 consultas literales de la lista de brigada devolvieron `0` resultados.
   - **Parámetros obligatorios de petición:**
     - `User-Agent` identificatorio propio (política de uso de OSM/Nominatim).
     - Respetar límite de **≥ 1.1 s entre peticiones** cuando se procese un lote (ej. lista de 6 personas de brigada).
     - `countrycodes="ec"`.
     - `viewbox="-78.522940,-0.227060,-78.397117,-0.352936"` (formato `left,top,right,bottom` usando el bounding box exacto del grafo) + `bounded=1`.
   - **Estrategia de fallback de consultas (de específica a general):**
     1. `<calle_o_poi>, <sector>` (p. ej. `Mercado de Conocoto, Conocoto`)
     2. `<sector>, Sangolquí` o `<sector>, Conocoto` (nota empírica: usar `"Rumiñahui"` puede fallar en OSM; p. ej. `"Capelo, Rumiñahui"` da 0 resultados mientras `"Capelo, Sangolquí"` resuelve a `-0.314747, -78.460077`).
     3. `<calle_o_poi>` solo dentro del `viewbox`, **exigiendo confirmación/desambiguación** si el resultado cae en otro sector o si existen múltiples candidatos dentro del valle (ej. `"Isla Floreana"` sola en el valle resuelve en Conocoto a ~5.9 km al norte de `"El Triángulo, Sangolquí"`).
   - **Validación espacial:** verificar `MIN_LAT <= lat <= MAX_LAT` y `MIN_LON <= lon <= MAX_LON`. Si ningún intento resuelve o hay ambigüedad relevante, devolver mensaje estructurado pidiendo aclaración/referencia al usuario en lugar de inventar coordenadas.

---

## 4. Especificación de la Tool de Rutas (`ruta_evacuacion` y `ruta_brigada`)

### 4.1 Construcción del grafo seguro (`G_seguro`)

Al inicializar la tool (cacheado en memoria para no recargar `.graphml` en cada turno):
1. Cargar:
   - `G_walk_completo = ox.load_graphml("datos_mapa/grafo_chillos_walk.graphml")`
   - `G_drive_completo = ox.load_graphml("datos_mapa/grafo_chillos_drive.graphml")`
2. Cargar `datos_mapa/zonas_amenaza_volcanica.geojson` con `geopandas` y filtrar:
   ```python
   amenaza_cotopaxi = gdf[gdf["nam"] == "Cotopaxi"].unary_union
   ```
3. Construir `G_walk_seguro` y `G_drive_seguro` copiando el grafo correspondiente y eliminando toda arista `(u, v, k)` cuya geometría (`data["geometry"]`, o `LineString([(x_u, y_u), (x_v, y_v)])` si no trae `geometry`) intersecte (`intersects`) con `amenaza_cotopaxi`.
4. Conservar también `G_walk_completo` y `G_drive_completo` para:
   - El cálculo obligatorio de **comparación** (ruta sobre grafo completo vs. ruta sobre grafo sin zonas de amenaza).
   - El caso de control donde el origen está **dentro** de la zona de amenaza.

### 4.2 Filtrado obligatorio de puntos seguros candidatos

Aunque `fichas_puntos_seguros.txt` contiene 30 puntos seguros, **solo 4 se encuentran dentro del área cubierta por los grafos de Los Chillos**:

| ID | Nombre | Latitud | Longitud | Capacidad inicial |
|---|---|---|---|---|
| `PS-11` | Parque La Moya | `-0.300532` | `-78.472477` | 17 000 |
| `PS-28` | Parque la Armenia | `-0.270168` | `-78.470290` | 50 000 |
| `PS-27` | Parque Metropolitano Sur | `-0.329165` | `-78.516246` | 50 000 |
| `PS-12` | Planta de Tratamiento Puengasi | `-0.238320` | `-78.495285` | 65 500 |

**Regla crítica de implementación:**
- Antes de ejecutar `ox.distance.nearest_nodes`, **filtrar los puntos seguros** manteniendo únicamente aquellos:
  1. Con **cupo disponible > 0** (considerando el estado actual de registros si aplica el reto en vivo).
  2. Cuyas coordenadas caigan dentro del **bounding box del grafo** (y que no queden dentro de `amenaza_cotopaxi`).
- **Por qué:** si se pasan los 26 puntos seguros del norte/centro/sur de Quito a `nearest_nodes`, OSMnx los asignará artificialmente a nodos del borde del grafo de 7 km y devolverá distancias y destinos falsos.
- Si ningún punto seguro candidato tiene cupo, la tool debe informarlo explícitamente sin inventar destinos.

### 4.3 Snapping de coordenadas al grafo (`nearest_nodes`)

- Usar `ox.distance.nearest_nodes(G, X=lon, Y=lat)` (**longitud primero `X`, latitud después `Y`**).
- **Caso borde — Origen dentro de la zona de amenaza:**
  1. Evaluar `Point(lon, lat).intersects(amenaza_cotopaxi)` (o `within`).
  2. **Si está fuera:** hacer `nearest_nodes` sobre `G_seguro`. Verificar que el nodo pertenezca a un componente que alcance al menos un destino seguro; si cayó en un fragmento aislado por el recorte de aristas, seleccionar el nodo alcanzable más cercano en `G_seguro`.
  3. **Si está dentro:** NO hacer `nearest_nodes` directo sobre `G_seguro` (quedaría aislado o sin ruta). En su lugar:
     - Hacer `nearest_nodes` sobre `G_completo`.
     - Buscar con Dijkstra en `G_completo` el nodo seguro más cercano **fuera** de `amenaza_cotopaxi` (que tenga conectividad en `G_seguro` hacia puntos seguros) para generar la **primera instrucción: salir de la zona de amenaza** por ese tramo corto.
     - Continuar el trazado desde ese nodo de salida sobre `G_seguro` hasta el punto seguro con cupo más cercano.

### 4.4 Tool 1: `ruta_evacuacion(origen: dict, a_pie: bool, movilidad_reducida: bool) -> str`

- **Entrada esperada:**
  - `origen`: `{"nombre": str, "lat": float, "lon": float}` (si faltan `lat`/`lon`, resolver primero con el módulo de geocodificación).
  - `a_pie`: booleano.
  - `movilidad_reducida`: booleano.
- **Algoritmo (Dijkstra multi-destino):**
  1. Seleccionar grafo (`walk` si `a_pie=True`, `drive` si `a_pie=False`).
  2. Aplicar la lógica de zona de amenaza (4.3) y obtener `distancias = nx.single_source_dijkstra_path_length(G_seguro, nodo_inicio, weight="length")`.
  3. Evaluar todos los puntos seguros filtrados (con cupo y dentro del grafo) y elegir el de menor `distancias[nodo_destino]`.
  4. Reconstruir la secuencia de nodos con `nx.shortest_path(G_seguro, nodo_inicio, nodo_destino, weight="length")` (más el tramo previo en `G_completo` si el origen estaba en zona de amenaza).
  5. Calcular ruta paralela en `G_completo` para la **comparación obligatoria** (verificando si la ruta directa cruza el polígono y cuántos metros varía el desvío seguro).
- **Cálculos de protocolo que debe devolver:**
  - Destino seleccionado (`ID`, `Nombre`, cupo restante).
  - Distancia real en km (`metros / 1000`).
  - Tiempo estimado en minutos usando velocidades del protocolo:
    - A pie estándar: **4 km/h** (`distancia_km / 4 * 60`).
    - A pie movilidad reducida acompañada: **2 km/h** (`distancia_km / 2 * 60`).
  - **Validación de regla de 30 minutos:** indicar si cumple el límite de `< 30 min` a pie.
  - **Validación de silla de ruedas / movilidad reducida:** si `movilidad_reducida=True` y `distancia_km > 1.0`, indicar explícitamente que según el protocolo debe evacuar en **vehículo de brigada** y no a pie.
  - Ruta de archivo `.html` generado con `folium` (conteniendo zonas de amenaza sombreadas, ruta segura, ruta sin filtrar para comparación, marcador de origen y destino).

### 4.5 Tool 2: `ruta_brigada(personas: list[dict], vehiculo: str) -> str`

- **Entrada esperada:**
  - `personas`: lista de diccionarios `[{"nombre": str, "lat": float, "lon": float, "condicion": str}, ...]` (si alguna persona trae `direccion` sin `lat`/`lon`, geocodificar antes con el módulo de sección 3).
  - `vehiculo`: `"camioneta doble cabina"` o `"furgoneta adaptada"` (validar contra opciones permitidas; si falta o es inválido, devolver qué falta).
- **Restricciones del protocolo:**
  - Base fija: **Parque la Armenia** (`PS-28`, `-0.270168, -78.470290`), sale y regresa a ella después de cada viaje.
  - Capacidad (1 silla de ruedas ocupa **2 lugares**):
    - `camioneta doble cabina`: 4 equivalentes (4 sentadas, o 2 personas + 1 silla de ruedas).
    - `furgoneta adaptada`: 6 equivalentes (6 personas, o 3 personas + 2 sillas de ruedas).
  - Prioridad de viajes: si la carga supera la capacidad del vehículo, dividir en varios viajes priorizando **primero personas en silla de ruedas** y **luego proximidad al cauce del río / zona de amenaza**.
  - Fin de cada viaje: el punto seguro con cupo más cercano a la última recogida realizada en ese viaje, y regreso al Parque la Armenia (excepto si es el último viaje, reportando retorno si aplica según el plan).
  - Tiempos:
    - Velocidad en vehículo sobre `G_drive_seguro`: **25 km/h** en calles del valle; **40 km/h** en aristas cuyo `name` corresponda a `Autopista General Rumiñahui` (fuera de amenaza).
    - Tiempo de abordaje: **+10 min** por persona en silla de ruedas; **+5 min** por cualquier otra recogida.
- **Algoritmo (Matriz Dijkstra + TSP con capacidad):**
  1. Mapear base, todas las personas y los puntos seguros candidatos con cupo a nodos de `G_drive_seguro` (aplicando la regla 4.3 si alguna persona está dentro de `amenaza_cotopaxi`).
  2. Construir la matriz de distancias reales `dist[i][j]` usando Dijkstra sobre `G_drive_seguro` (`weight="length"`).
  3. Agrupar en viajes respetando capacidad equivalente (personas + 2 por cada silla de ruedas) y prioridad (silla de ruedas primero, luego menor distancia al polígono del río/lahar).
  4. Para cada viaje, optimizar el orden de recogida (TSP exacto por permutaciones si `n <= 7` por viaje, o heurística nearest-neighbor + 2-opt, seleccionando al final el punto seguro con cupo más cercano al último punto recogido) y comparar contra una alternativa (p. ej. fuerza bruta vs. vecino más cercano u OR-Tools, como pide la rúbrica).
- **Salida de la tool:**
  - Lista de viajes con orden de paradas, ocupación del vehículo en cada viaje, punto seguro de cierre, distancia en km, tiempo total estimado (conducción + abordaje) y ruta al mapa `.html` de `folium` con paradas numeradas.

---

## 5. Generación del Mapa (`folium`)

Cada ejecución exitosa de `ruta_evacuacion` o `ruta_brigada` genera un `.html` con:
1. Capa base OpenStreetMap centrada en los puntos de la ruta.
2. Polígonos de `datos_mapa/zonas_amenaza_volcanica.geojson` sombreados en rojo (`fillOpacity=0.3`), destacando la zona `Cotopaxi`.
3. Línea de **ruta segura** (`G_seguro`) en azul/verde y, cuando aplique comparación, línea de **ruta sin restricción** (`G_completo`) en naranja/gris punteado.
4. Marcadores numerados en orden (origen/base, paradas de recogida, punto seguro destino) con tooltip/popup indicando nombre y condición.

---

## 6. Casos de prueba de aceptación de esta tool

1. **Geocodificación ciudadano:** `"Mercado de Conocoto"` → resuelve dentro del grafo (`-0.298551, -78.481105` o `-0.297524, -78.480240`), no falla por falta de archivo de orígenes.
2. **Geocodificación lista brigada:** las 6 referencias de `imagenes/lista_brigada_conocoto.png` pasan por limpieza + `viewbox`; las intersecciones ambiguas o sin match exacto (p. ej. *"Av. Ilaló y río San Pedro"* o *"Isla Floreana"*) activan fallback de sector o desambiguación sin salirse del grafo del valle.
3. **Filtro de volcán y de cobertura:** `PS-01` (Parque La Carolina) y otros 25 puntos fuera del recorte de 7 km no contaminan el cálculo de rutas en Los Chillos; solo `PS-11`, `PS-28`, `PS-27` y `PS-12` compiten como destinos dentro del grafo.
4. **Origen dentro de amenaza:** una coordenada dentro del polígono `Cotopaxi` no lanza `NetworkXNoPath`; devuelve primera instrucción de salida de la zona de lahar y luego continúa hacia el punto seguro más cercano con cupo.
5. **Comparación obligatoria:** para un mismo origen, `G_completo` vs `G_seguro` muestra en el HTML cómo la ruta sin filtro cruza la zona de amenaza y la ruta filtrada la rodea.
6. **Sin cupos disponibles:** si todos los puntos seguros dentro del grafo tienen cupo `0`, la tool informa que no hay destinos con cupo disponible.
