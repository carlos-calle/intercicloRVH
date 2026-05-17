# Interciclo RVH — Dev B: Middleware TraCI + SUMO

> **Gemelo Digital de Tráfico — Fase 2 (Simulación + Dashboard)**
> Versión calibrada para endpoint LIVE · 17 de mayo de 2026

Este repositorio corresponde a la **PC de simulación** del proyecto Traffic Gemelo. La PC del compañero ejecuta la Fase 1 (YOLOv8 + OpenCV + Flask) y expone el contrato central:

```text
GET http://192.168.18.47:5000/detections
```

Esta PC consume ese JSON cada 200 ms y sincroniza una simulación SUMO mediante TraCI.

---

## Arquitectura del Sistema

```text
┌─────────────────────────────────────────────────────────────────┐
│  PC 1 — Percepción                                              │
│  YOLOv8n (GPU CUDA 12.1) + ByteTrack + Flask 0.0.0.0:5000      │
│  Resolución: 1920×1080 px · 16 FPS · stream Caltrans LIVE      │
└───────────────────────┬─────────────────────────────────────────┘
                        │  GET /detections  (JSON cada 200 ms)
                        │  Campos: counts, total, density,
                        │          congestion, vehicles[]
                        │          → id, type, bbox, speed_px,
                        │            confidence
                        ▼
┌─────────────────────────────────────────────────────────────────┐
│  PC 2 — Simulación (este repositorio)                           │
│                                                                 │
│  src/traci_middleware.py                                        │
│  ├─ Filtro de confianza por tipo (calibration.json)            │
│  ├─ Conversión px → m  (pixels_per_meter = 40)                 │
│  ├─ Conversión speed_px → m/s  (÷ pixels_per_meter)            │
│  ├─ Inferencia de ruta (motion + bbox fallback)                 │
│  ├─ Inyección TraCI  (traci.vehicle.add)                       │
│  └─ Control semaforico adaptativo  (4 estrategias)             │
│                                                                 │
│  SUMO  sim/intersection.sumocfg                                 │
│  └─ TraCI puerto 8813                                           │
└───────────────────────┬─────────────────────────────────────────┘
                        │  escribe cada poll
                        ▼
                runtime/sumo_metrics.json
                src/dashboard.py  (dashboard web en puerto 5002)
```

**División de fases** (alineada con `contexto_companero.md`):

| Fase | Responsable | Artefactos |
|------|-------------|------------|
| Fase 1 — Percepción | Compañero (inmutable) | `detector.py`, `server.py`, `buffer_manager.py`, `/detections` API |
| Fase 2 — Simulación | Este repo | `traci_middleware.py`, `calibration.json`, `routes.rou.xml`, `sumo_metrics.json` |
| Fase 3 — Dashboard | Este repo + PC 1 | `src/dashboard.py` lee `runtime/sumo_metrics.json`; dashboard de PC 1 muestra video anotado |

---

## Verificar la API de PC 1

```bash
curl -s http://192.168.18.47:5000/detections | jq .
```

Contrato JSON (inmutable — no modificar Fase 1):

```json
{
  "congestion": "MEDIUM",
  "counts": {"bicycle": 0, "bus": 0, "car": 4, "motorcycle": 0, "truck": 0},
  "density": 0.20,
  "status_stream": "LIVE",
  "timestamp": 1747530000.0,
  "total": 4,
  "vehicles": [
    {
      "bbox": [350, 300, 450, 420],
      "confidence": 0.87,
      "id": 535,
      "speed_px": 20.0,
      "type": "car"
    }
  ]
}
```

Campos clave para el middleware:

| Campo | Tipo | Uso en Fase 2 |
|-------|------|---------------|
| `vehicles[].id` | int | Clave de tracking (track_key) |
| `vehicles[].bbox` | `[x1,y1,x2,y2]` px | Conversión a coordenadas SUMO |
| `vehicles[].speed_px` | float px/s | Conversión a m/s vía `pixels_per_meter` |
| `vehicles[].confidence` | float 0–1 | Filtrado antes de inyección |
| `vehicles[].type` | string | Asignación de `vType` en SUMO |
| `congestion` | string | Estrategia de control semaforico |
| `total` | int | Umbral numérico de congestión |

---

## Prerrequisitos (PC 2 — Simulación)

```bash
# SUMO 1.19+
sumo --version

# Python 3.10+
python3 --version

# Dependencias Python
pip install -r requirements.txt
# Paquetes clave: requests, sumolib, traci (incluido en SUMO)
```

---

## Ejecutar el Middleware

### Modo normal con GUI SUMO

```bash
python3 src/traci_middleware.py
```

### Modo headless (servidores / CI)

```bash
python3 src/traci_middleware.py --nogui
```

### Con duración acotada (30 s de simulación)

```bash
python3 src/traci_middleware.py --nogui --duration 30
```

### Con IP distinta de PC 1

```bash
python3 src/traci_middleware.py --endpoint http://192.168.X.Y:5000/detections
```

### Alias compatible con versión anterior

```bash
python3 src/detector_to_sumo.py
```

---

## Ejecutar el Dashboard

El dashboard lee `runtime/sumo_metrics.json`, por lo que debe ejecutarse en paralelo al middleware. Usa el puerto `5002` para no chocar con PC 1 (`5000`) ni con el mock local (`5001`).

Terminal 1:
```bash
python3 src/traci_middleware.py
```

Terminal 2:
```bash
python3 src/dashboard.py
```

Abrir:

```text
http://localhost:5002
```

La vista muestra los KPIs mínimos del PDF (`counts`, `total`, `density`, `speed_est` en px/s y `congestion`), métricas SUMO, estado del semáforo, gráficas en tiempo real y un modelo 2D simple de la intersección.

---

## Calibración Validada

> Los parámetros siguientes fueron validados con capturas del endpoint de PC 1
> el 17 de mayo de 2026. Confirmar `source.status_stream` en `runtime/sumo_metrics.json`
> antes de la defensa para distinguir `LIVE` de `fallback loop`.
> Ver detalles completos en `CALIBRATION_REAL_FINAL.md` y `CALIBRATION_SUMMARY.md`.

### Archivo de calibración: `config/calibration.json`

```json
{
  "frame_width": 1920,
  "frame_height": 1080,
  "pixels_per_meter": 40,
  "detector_fps": 16,
  "speed_unit": "px_per_second",
  "origin_x": 0,
  "origin_y": 0,
  "min_confidence_by_type": {
    "car": 0.25,
    "bus": 0.55,
    "truck": 0.50,
    "motorcycle": 0.30,
    "bicycle": 0.30
  },
  "route_mode": "motion",
  "route_warmup_observations": 2,
  "route_min_delta_px": 30,
  "use_homography": true,
  "route_min_delta_m": 0.75,
  "tls_id": "766908551",
  "green_phases": [0, 2]
}
```

### Parámetros clave explicados

#### `pixels_per_meter = 40`

Relación de escala validada con múltiples puntos del frame 1920×1080:

```
[400 px, 359 px]  → [10.00 m, 18.03 m]  ✓
[526 px, 348 px]  → [13.16 m, 18.30 m]  ✓
[174 px, 361 px]  → [ 4.35 m, 17.99 m]  ✓
Error estimado: < 3 %
```

Derivación: `140 px / 3.5 m (ancho carril) = 40 px/m`

#### `speed_unit = "px_per_second"`

El campo `speed_px` de PC 1 representa píxeles por segundo (no por frame).

```
Conversión: v_ms = speed_px / pixels_per_meter
Ejemplo:    160 px/s ÷ 40 = 4.0 m/s  (tráfico urbano típico)
Rango obs.: 0.5 m/s (detenido) – 13.9 m/s (máximo car)
```

Si en algún momento las velocidades parecen anómalas, probar:

```bash
python3 src/traci_middleware.py --speed-unit px_per_frame
# Fórmula alternativa: v_ms = (speed_px × detector_fps) / pixels_per_meter
```

#### `frame_width = 1920` / `frame_height = 1080`

Confirmado desde `/video_feed` de PC 1. La conversión Y se invierte:

```python
world_x = origin_x + (center_x_px / pixels_per_meter)
world_y = origin_y + ((frame_height - center_y_px) / pixels_per_meter)
# Origen (0,0) SUMO = esquina inferior-izquierda del frame
```

#### `route_warmup_observations = 2`

El middleware acumula posiciones del mismo `track_id` para inferir dirección de movimiento. Con 2 observaciones a 200 ms:

```
Latencia mínima de inyección: 2 × 200 ms = 400 ms
```

Esto reduce el retraso visual entre el video y SUMO. Para mayor estabilidad de ruta se puede subir a 3 o 5; para respuesta rápida se mantiene en 2.

#### `use_homography = true`

Si PC 1 envía `homography_matrix`, el middleware proyecta centroides de píxeles a coordenadas de mundo y usa `route_min_delta_m = 0.75` para inferir dirección. Si ese campo no llega en el JSON, cae automáticamente al modelo lineal `pixels_per_meter`.

**Lógica de inferencia completa:**

```
1. Si route_mode = "motion":
   a. Esperar route_warmup_observations frames del mismo track_id
   b. Calcular dx, dy entre primera y última observación
   c. Si hay homografía activa, usar route_min_delta_m
   d. Si no hay homografía, usar route_min_delta_px
   e. Si movimiento insuficiente → fallback a posición del bbox (zona del frame)
   f. Si aún no hay suficientes obs. → vehículo se pospone (no se inyecta)
2. Si route_mode = "bbox":
   - Asignar ruta directamente por zona del bbox (inmediato, sin latencia)
```

**Advertencia**: vehículos con < `route_warmup_observations` × `poll_interval` segundos en frame no serán inyectados en modo `motion`. Usar `--route-mode bbox` para máxima cobertura (menor precisión de ruta).

---

## Filtros de Confianza

El middleware rechaza detecciones de baja confianza antes de contactar TraCI. Esto es crítico: sin filtros, los falsos positivos de `bus` y `truck` insertan vehículos de 12 m / 8 m que no existen y bloquean la simulación.

```
Resultado empírico: 15+ detecciones filtradas por ciclo de 30 s
```

Umbrales validados en `config/calibration.json`:

| Tipo | Umbral | Motivo |
|------|--------|--------|
| `car` | 0.25 | Clase dominante; YOLO muy seguro |
| `motorcycle` | 0.30 | Similar a car en escenas urbanas |
| `bicycle` | 0.30 | Rara en este stream; umbral bajo para no perderlas |
| `truck` | 0.50 | Alto: falsos positivos comunes (conf. 0.358–0.485 observadas) |
| `bus` | 0.55 | El más alto: tamaño enorme si es FP |

Para aceptar todos los `truck` reales cuando el detector reporte confianza baja:

```bash
python3 src/traci_middleware.py --min-confidence 0.4
# O editar calibration.json: "truck": 0.45
```

---

## Inferencia de Rutas — Red SUMO

La configuración activa usa `sim/map1int_50m.net.xml`, una red compacta de una intersección de cuatro brazos. Los carriles externos útiles quedan alrededor de 40 m por brazo, suficiente para que los vehículos entren rápido al cruce durante la demostración. Las rutas disponibles en `sim/routes.rou.xml`:

| Route ID | Edges SUMO | Dirección real |
|----------|-----------|----------------|
| `west_east` | `-552272187#1 -552272187#0` | Oeste → Este |
| `east_west` | `552272187#0 552272187#1` | Este → Oeste |
| `south_north` | `86134858#0 86134858#1` | Sur → Norte |
| `north_south` | `-86134858#1 -86134858#0` | Norte → Sur |

Asignación por zona del frame (fallback `bbox`):

```
cx < 33 % frame_width  → west_east
cx > 66 % frame_width  → east_west
cy < 50 % frame_height → north_south
cy ≥ 50 % frame_height → south_north
```

El JSON de PC 1 no trae `edge`, `lane` ni `route_id`. Por eso PC 2 infiere la ruta con dos señales:

1. Movimiento del mismo `track_id` entre observaciones consecutivas.
2. Posición del bbox como respaldo cuando el movimiento todavía es insuficiente.

Como mejora futura, PC 1 podría enviar un campo `edge_hint` o `route_hint` desde ROIs calibradas sobre el video.

---

## Control Semaforico Adaptativo

Traffic light ID `766908551` (configurable). Estrategias según `congestion` y `total` del JSON:

| Condición | Estrategia | Duración verde |
|-----------|------------|----------------|
| `LOW` / total 0–3 | `tl_green_wave` | 18 s |
| `MEDIUM` / total 4–7 | `tl_normal` | 25 s |
| `HIGH` / total 8–12 | `tl_adaptive` | 35 s |
| `CRITICAL` / total 13+ | `tl_emergency` | 45 s (fase rotativa) |

Resultado de calibración: el tráfico del stream real oscila entre `LOW` y `MEDIUM` (27 % / 73 %). Estrategias `tl_adaptive` y `tl_emergency` activadas y validadas en pruebas con mock server.

---

## Herramientas de Validación

### 1. Verificar calibración sin SUMO

```bash
# 20 muestras, una cada 200 ms
python3 src/check_calibration.py --samples 20 --interval 0.2
```

Imprime por vehículo: `center_px`, `sumo_xy_m`, `speed_ms`, `route_guess_motion`, `route_guess_bbox`.
Escribe también `runtime/calibration_sample.json`.

### 2. Prueba local sin PC 1 (mock server)

Terminal 1:
```bash
python3 src/mock_detections_server.py
# Escucha en http://127.0.0.1:5001/detections
```

Terminal 2:
```bash
python3 src/traci_middleware.py \
  --endpoint http://127.0.0.1:5001/detections \
  --nogui --duration 60
```

### 3. Sincronización posicional exacta (debug)

```bash
# Activa traci.vehicle.moveToXY — overhead ~15-20 %
python3 src/traci_middleware.py --sync-position
```

Recomendación: usar solo para depuración de coordenadas. En producción, mantener desactivado.

### 4. Dashboard web

```bash
python3 src/dashboard.py
```

Abrir `http://localhost:5002`. El dashboard actualiza cada 2 s y conserva un historial local en el navegador para las gráficas.

---

## Métricas de Salida

Cada ciclo de polling escribe `runtime/sumo_metrics.json`:

```json
{
  "timestamp": 1747530045.3,
  "sim_time": 9.0,
  "calibration": { "pixels_per_meter": 40, "frame_width": 1920, "..." },
  "source": {
    "status_stream": "LIVE",
    "total": 5,
    "density": 0.25,
    "congestion": "MEDIUM",
    "counts": {"car": 4, "bus": 0, "truck": 1, "motorcycle": 0, "bicycle": 0}
  },
	  "sumo": {
	    "active_vehicles": 25,
	    "loaded_pending": 2,
	    "arrived_this_step": 1,
	    "mean_speed_ms": 4.355,
    "mean_waiting_s": 0.8,
    "tls_phase": 0,
    "tls_program": "tl_normal",
    "injected_this_poll": 1,
	    "skipped_this_poll": {"confianza_baja:truck:0.432<0.500": 1},
	    "route_sources_this_poll": {"movimiento:-269.5,12.0": 3, "bbox_por_movimiento_insuficiente": 1}
	  },
	  "calibrated_vehicles": [
	    {
	      "id": 535,
	      "type": "car",
	      "confidence": 0.87,
	      "speed_px": 160.0,
	      "speed_ms": 4.0,
	      "center_px": [400.0, 359.0],
	      "sumo_xy_m": [10.0, 18.025],
	      "route_guess_motion": "west_east",
	      "route_guess_bbox": "west_east",
	      "track_observations": 2
	    }
	  ]
	}
	```

Resultados empíricos tras 30 s de simulación con datos LIVE:

| Métrica | Valor medido |
|---------|-------------|
| Vehículos activos (final) | 25 |
| Velocidad media SUMO | 4.355 m/s |
| Ciclos completados | 150+ |
| Vehículos inyectados | 20+ |
| Errores TraCI | 0 |
| Estrategia semaforica predominante | `tl_normal` (MEDIUM) |

---

## Estructura del Repositorio

```text
interciclo_rvh/
├── config/
│   └── calibration.json         # Parámetros de escala y filtros (EDITAR aquí)
	├── runtime/
	│   ├── sumo_metrics.json        # Último snapshot de métricas (escrito en vivo)
	│   └── calibration_sample.json  # Salida de check_calibration.py
	├── sim/
	│   ├── intersection.sumocfg     # Configuración SUMO (apunta a map1int_50m.net.xml)
	│   ├── map1int_50m.net.xml      # Red compacta activa (~40 m útiles por brazo)
	│   ├── map1int_50m.{nod,edg}.xml # Fuentes de la red compacta
	│   ├── map1int_100m.*           # Variante conservada para pruebas
	│   ├── map1int.net.xml          # Red original importada de OSM
	│   ├── map1int.{osm,poly.xml}   # Fuente OSM y POIs originales
	│   └── routes.rou.xml           # vTypes + 4 rutas cardinales
	├── src/
	│   ├── traci_middleware.py      # Middleware principal (Fase 2)
	│   ├── dashboard.py             # Dashboard web (puerto 5002)
	│   ├── detector_to_sumo.py      # Alias backward-compatible
	│   ├── check_calibration.py     # Validación px→m sin SUMO
	│   └── mock_detections_server.py # API mock local (puerto 5001)
├── CALIBRATION_REAL_FINAL.md    # Resultados empíricos LIVE (17-may-2026)
├── CALIBRATION_SUMMARY.md       # Resumen ejecutivo de todas las calibraciones
├── QUICK_REFERENCE.md           # Comandos de consulta rápida
├── contexto_companero.md        # Documentación de Fase 1 (inmutable)
├── requirements.txt             # Dependencias Python
└── README.md                    # Este archivo
```

---

## Parámetros CLI Completos

```
python3 src/traci_middleware.py [opciones]

  --endpoint URL          URL del endpoint /detections  [192.168.18.47:5000]
  --nogui                 Ejecutar SUMO sin GUI
  --duration SECS         Segundos de simulación (0 = infinito)
  --poll-interval SECS    Intervalo de polling API  [0.2]
  --step-length SECS      Paso de simulación SUMO  [0.2]
  --traci-port PORT        Puerto TraCI local  [8813]
  --calibration PATH      Archivo JSON de calibración
  --pixels-per-meter N    Override escala px/m
  --frame-width N         Override ancho del frame
  --frame-height N        Override alto del frame
  --detector-fps N        FPS del detector (para px_per_frame)
  --speed-unit MODE       px_per_second | px_per_frame
  --sync-position         Activar moveToXY (debug, overhead ~15 %)
  --route-mode MODE       motion | bbox
  --route-warmup-observations N  Obs. mínimas para inferir ruta  [2]
  --route-min-delta-px N  Desplazamiento mínimo en px  [30]
  --route-min-delta-m N   Desplazamiento mínimo con homografía  [0.75]
  --no-homography         Ignorar homography_matrix y usar px/m lineal
  --min-confidence N      Umbral global de confianza
  --max-add-per-poll N    Límite de vehículos nuevos por ciclo  [12]
  --track-timeout SECS    Tiempo antes de considerar track obsoleto  [3.0]
  --tls-id ID             ID del semáforo SUMO
  --metrics-file PATH     Donde escribir sumo_metrics.json
  --no-realtime           No sincronizar SUMO con reloj real
```
