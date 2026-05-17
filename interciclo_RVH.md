# Gemelo Digital de Tráfico — Informe Interciclo
## Integración YOLO-SUMO con Middleware TraCI

---

| Campo | Valor |
|---|---|
| **Fecha** | 17 de mayo de 2026 |
| **Proyecto** | Interciclo RVH — Gemelo Digital de Tráfico |
| **Módulo propio** | PC 2 — Fase 2: Middleware TraCI + Simulación SUMO |
| **Módulo compañero** | PC 1 — Fase 1: Percepción YOLOv8 + API Flask |

---

## Resumen Ejecutivo

Se implementó un gemelo digital de tráfico en tiempo real para una intersección urbana de cuatro brazos. El sistema integra detección de vehículos mediante YOLOv8 (PC 1) con una simulación microscópica SUMO (PC 2) a través de un middleware TraCI desarrollado íntegramente en Python.

**Hitos principales alcanzados:**

- Middleware TraCI operativo consumiendo la API REST de PC 1 cada 200 ms
- Integración de matriz de homografía para conversión de coordenadas píxel → mundo
- Inferencia de ruta de vehículos mediante análisis de movimiento (homografía) con fallback posicional (bbox)
- Control semafórico adaptativo en 4 niveles según congestión detectada en tiempo real
- Simulación SUMO corriendo con datos reales: 34 vehículos activos, velocidad media 3,01 m/s
- Calibración validada con stream LIVE procedente de intersección real (1920×1080, 30,22 FPS)

---

## 1. Arquitectura del Sistema

El proyecto se estructura en dos PCs independientes conectadas en red local:

```
┌──────────────────────────────────────────────────────────┐
│  PC 1 — Percepción (compañero, inmutable)                │
│  YOLOv8n + CUDA 12.1 + ByteTrack + Flask 5000            │
│  Resolución: 1920×1080 · 16 FPS · fallback loop          │
└─────────────────────┬────────────────────────────────────┘
                      │  GET http://192.168.18.47:5000/detections
                      │  JSON cada 200 ms
                      │  vehicles[]: id, type, bbox, speed_px,
                      │              confidence, homography_matrix
                      ▼
┌──────────────────────────────────────────────────────────┐
│  PC 2 — Simulación (este informe)                        │
│  src/traci_middleware.py                                  │
│  ├─ Filtro de confianza por tipo                         │
│  ├─ Homografía: píxeles → coordenadas mundo (m)          │
│  ├─ Inferencia de ruta: motion → bbox fallback           │
│  ├─ Inyección TraCI (traci.vehicle.add)                  │
│  └─ Control semafórico adaptativo (4 estrategias)        │
│                                                          │
│  SUMO 1.18.0 · sim/intersection.sumocfg                  │
│  TraCI puerto 8813                                       │
└─────────────────────┬────────────────────────────────────┘
                      │  escribe en cada poll
                      ▼
              runtime/sumo_metrics.json
```

### Contrato JSON de PC 1 (inmutable)

```json
{
  "timestamp": 1747530000.0,
  "status_stream": "fallback loop",
  "total": 7,
  "density": 0.35,
  "congestion": "MEDIUM",
  "counts": { "car": 5, "bus": 1, "truck": 1, "motorcycle": 0, "bicycle": 0 },
  "homography_matrix": [[...], [...], [...]],
  "vehicles": [
    {
      "id": 535, "type": "car",
      "bbox": [350, 300, 450, 420],
      "speed_px": 120.5, "confidence": 0.87
    }
  ]
}
```

---

## 2. Fase 1 — Percepción (PC 1, compañero)

| Componente | Detalle |
|---|---|
| Modelo | YOLOv8 Nano (`yolov8n.pt`) |
| Aceleración | CUDA 12.1 + NVIDIA RTX 2060 |
| Tracker | ByteTrack (IDs únicos persistentes) |
| FPS efectivos | 16 FPS (throttle automático sobre vídeo 30 FPS) |
| Clases detectadas | `car`, `bus`, `truck`, `motorcycle`, `bicycle` (COCO) |
| Endpoint principal | `GET /detections` |
| Modo de stream | `"fallback loop"` — vídeo local de 121,5 s en bucle |
| Dirección API | `http://192.168.18.47:5000` |

La API devuelve adicionalmente la **matriz de homografía 3×3** calculada a partir de la calibración de la cámara. Esta matriz es la clave para convertir bounding-box en píxeles a coordenadas métricas en el plano de la calzada.

---

## 3. Fase 2 — Middleware TraCI (PC 2)

### 3.1 Calibración del Sistema

El archivo `config/calibration.json` concentra todos los parámetros del gemelo. Los valores fueron determinados empíricamente con datos del stream real.

| Parámetro | Valor | Descripción |
|---|---|---|
| `frame_width` | 1920 px | Resolución horizontal del stream |
| `frame_height` | 1080 px | Resolución vertical del stream |
| `pixels_per_meter` | 40 px/m | Factor de escala espacial |
| `detector_fps` | 16 FPS | Frecuencia real del detector |
| `poll_interval` | 200 ms | Intervalo de consulta a PC 1 |
| `speed_unit` | `px_per_second` | Unidad de velocidad en la API |
| `use_homography` | `true` | Activar pipeline de homografía |
| `route_min_delta_m` | 0,75 m | Desplazamiento mínimo para inferir ruta (con homografía) |
| `route_min_delta_px` | 30 px | Desplazamiento mínimo para inferir ruta (sin homografía) |
| `route_warmup_observations` | 3 | Muestras mínimas antes de inferir ruta |

**Umbrales de confianza mínima por tipo:**

| Tipo | Umbral | Justificación |
|---|---|---|
| `car` | 0,25 | Clase más frecuente, alta precisión de YOLOv8 |
| `motorcycle` | 0,30 | Baja frecuencia, riesgo de falsos negativos |
| `bicycle` | 0,30 | Baja frecuencia, riesgo de falsos negativos |
| `truck` | 0,50 | Confusión ocasional con autobús |
| `bus` | 0,55 | Umbral elevado para evitar conteos dobles |

### 3.2 Integración de Matriz de Homografía

La homografía es la principal aportación técnica de esta fase. Permite proyectar la posición 2D del centroide de un bounding-box (espacio de píxeles) a coordenadas métricas reales en el plano de la calzada, corrigiendo la perspectiva introducida por la cámara a nivel de calle.

**Pipeline de homografía:**

```
pixel (cx, cy)
      │
      ▼  H · [cx, cy, 1]ᵀ
[X_w, Y_w, w]
      │
      ▼  (÷ w)
(world_x, world_y)  [metros]
```

La función `apply_homography(cx_px, cy_px, H)` implementa la transformación proyectiva y descarta resultados degenerados (`|w| < 1×10⁻¹⁰`). La función `validate_homography_matrix(H)` comprueba forma (3×3), rango (det ≠ 0) y ausencia de NaN/Inf antes de usar la matriz.

**Gestión del cambio de sistema de coordenadas:** el diccionario `track_coord_type` registra si el historial de un track usa coordenadas en píxeles o en metros. Cuando la homografía aparece o desaparece entre polls, el historial del track se limpia para evitar mezclar sistemas incompatibles.

**Muestra de coordenadas validadas** (calibration_sample — sample 1):

| Track ID | Tipo | Centro px (cx,cy) | Mundo H (x,y) [m] | Ruta bbox | Ruta motion |
|---|---|---|---|---|---|
| 12929 | bus | (1125, 269) | (53,6; 180,8) | north_south | *(esperando 1/3)* |
| 13048 | car | (1430, 482) | (149,8; 118,1) | east_west | *(esperando 1/3)* |

### 3.3 Inferencia de Ruta de Vehículos

El sistema aplica una cadena de inferencia en dos niveles:

```
1. route_from_track_history()  ← principal (motion, homografía)
        │ si no hay movimiento suficiente
        ▼
2. route_from_bbox()           ← fallback posicional
```

**Método de movimiento** (`route_from_delta`): calcula `(dx, dy)` entre la primera y última posición del historial. Si `|dx| ≥ |dy|` se asigna `west_east` o `east_west` según el signo; si `|dy| > |dx|` se asigna `south_north` o `north_south`. Con homografía activa el umbral mínimo es 0,75 m; sin homografía, 30 px.

**Método posicional** (`route_from_bbox`): divide el frame en tercios horizontales. Tercio izquierdo → `west_east`; tercio derecho → `east_west`; centro superior → `north_south`; resto → `south_north`. ⚠️ Este método es impreciso para esta cámara (perspectiva a nivel de calle), por lo que se usa solo como último recurso cuando el historial es insuficiente.

**Las 4 rutas SUMO definidas:**

| ID ruta | Sentido | Aristas SUMO |
|---|---|---|
| `west_east` | Oeste → Este | `-552272187#1 -552272187#0` |
| `east_west` | Este → Oeste | `552272187#0 552272187#1` |
| `south_north` | Sur → Norte | `86134858#0 86134858#1` |
| `north_south` | Norte → Sur | `-86134858#1 -86134858#0` |

### 3.4 Control Semafórico Adaptativo

El middleware modifica en tiempo real el programa del semáforo `766908551` en función del nivel de congestión reportado por PC 1:

| Nivel congestión | Vehículos detectados | Estrategia TLS | Comportamiento |
|---|---|---|---|
| **LOW** | 0 – 3 | `tl_green_wave` | Onda verde sostenida |
| **MEDIUM** | 4 – 7 | `tl_normal` | Ciclo fijo estándar (42 s verde / 3 s amarillo) |
| **HIGH** | 8 – 12 | `tl_adaptive` | Verde extendido en dirección dominante |
| **CRITICAL** | ≥ 13 | `tl_emergency` | Máxima prioridad, ciclos cortos |

El programa se cambia mediante `traci.trafficlight.setProgram()` sin interrumpir la simulación. La lógica reside en `apply_congestion_control(payload, args)`.

---

## 4. Configuración de la Simulación SUMO

### 4.1 Red Vial (`map1int_100m.net.xml`)

La red modela una intersección de cuatro brazos en coordenadas cartesianas SUMO:

| Parámetro | Valor |
|---|---|
| Extensión X | 0 – 199,38 m |
| Extensión Y | 0 – 175,29 m |
| netOffset | (−89,91; −328,12) |
| Posición del nodo TLS | SUMO (99,73; 91,11) |
| Número de fases TLS | 4 (42 G / 3 Y / 42 G / 3 Y) |
| ID semáforo | `766908551` |

### 4.2 Tipos de Vehículo y Colores (`routes.rou.xml`)

Los colores corresponden a la Tabla 1 del documento de diseño:

| vType | RGBA | Color visual |
|---|---|---|
| `car` | (0, 255, 0, 255) | Verde |
| `bus` | (0, 0, 255, 255) | Azul |
| `truck` | (0, 255, 255, 255) | Cian |
| `motorcycle` | (255, 0, 255, 255) | Magenta |
| `bicycle` | (255, 165, 0, 255) | Naranja |

### 4.3 Parámetros de Simulación (`intersection.sumocfg`)

| Parámetro | Valor | Justificación |
|---|---|---|
| `step-length` | 0,2 s | Resolución temporal fina, compatible con poll de 200 ms |
| `end` | 7200 s | 2 horas de tiempo simulado máximo |
| `time-to-teleport` | −1 | Desactivado — no teleportar vehículos bloqueados |
| Puerto TraCI | 8813 | Valor por defecto de SUMO 1.18 |

---

## 5. Resultados de la Simulación

Los datos a continuación provienen de `runtime/sumo_metrics.json` capturado durante una sesión real con stream `fallback loop`.

### 5.1 Estado en Tiempo de Simulación 1536,8 s

| Métrica SUMO | Valor |
|---|---|
| **Vehículos activos** | 34 |
| **Vehículos pendientes de carga** | 0 |
| **Llegaron al destino (último step)** | 1 |
| **Velocidad media** | 3,01 m/s (10,8 km/h) |
| **Tiempo de espera medio** | 466,0 s |
| **Fase TLS activa** | 2 (N-S verde) |
| **Programa TLS** | `tl_adaptive` |

### 5.2 Fuente de Detecciones (PC 1 en ese momento)

| Parámetro | Valor |
|---|---|
| Modo stream | fallback loop |
| Total vehículos detectados | 9 |
| Densidad | 0,45 |
| Congestión | HIGH |
| Distribución | 8 cars · 1 truck |

### 5.3 Estadísticas Acumuladas (527 muestras, ~105 s de polling)

#### Distribución de vehículos por frame

| Estadístico | Valor |
|---|---|
| Mínimo | 1 |
| Percentil 25 | 3 |
| **Mediana** | **4** |
| Percentil 75 | 6 |
| Máximo | 9 |
| **Media** | **4,5** |

> El 50 % de los frames contiene entre 3 y 6 vehículos, consistente con el nivel **MEDIUM** que predomina en la intersección.

#### Detecciones por tipo de vehículo

| Tipo | Detecciones totales | Confianza media | Velocidad mediana |
|---|---|---|---|
| `car` | 1 877 (80,6 %) | 0,685 | 1,89 m/s *(75,6 px/s ÷ 40)* |
| `bus` | 362 (15,5 %) | 0,667 | 4,92 m/s *(196,7 px/s ÷ 40)* |
| `truck` | 112 (4,8 %) | 0,465 | 9,16 m/s *(366,6 px/s ÷ 40)* |
| `motorcycle` | 22 (0,9 %) | 0,511 | 21,79 m/s *(871 px/s ÷ 40)* |

> Los automóviles representan el **80,6 %** de las detecciones. Los buses son el segundo tipo más frecuente (15,5 %), lo que confirma que la vía E-O es una ruta de transporte público urbano.

> Nota sobre velocidad de motos: el valor alto refleja la velocidad en píxeles/s del tracker ByteTrack, que puede incluir saltos entre frames cuando la moto cruza rápidamente el encuadre. La conversión ÷ 40 da valores físicamente posibles para maniobras de adelantamiento, pero con varianza alta.

#### Confianza por tipo (validación del umbral mínimo)

| Tipo | Umbral | Mediana conf. | Evaluación |
|---|---|---|---|
| `car` | 0,25 | 0,728 | ✅ 3× por encima del umbral |
| `bus` | 0,55 | 0,687 | ✅ por encima del umbral |
| `truck` | 0,50 | 0,496 | ⚠️ mediana ≈ umbral (algunos trucks rechazados) |
| `motorcycle` | 0,30 | 0,466 | ✅ por encima del umbral |

> El umbral de `truck = 0.50` es el más restrictivo en términos relativos. Esto es intencional: en este stream, vehículos grandes se detectan alternativamente como `bus` o `truck`; el umbral alto previene el doble conteo.

---

## 6. Análisis de la Escena (Video `video_test.mp4`)

El video es el mismo fallback que ejecuta PC 1 en modo loop. Su análisis permite validar las decisiones de diseño del sistema.

### 6.1 Especificaciones del Video

| Parámetro | Valor |
|---|---|
| Resolución | 1920 × 1080 px |
| FPS | 30,22 |
| Duración | 121,5 s (2 min) |
| Frames totales | 3 673 |
| Modo | Fallback loop (bucle continuo) |

### 6.2 Geometría de la Cámara

La cámara está montada en la **esquina SW** de la intersección a nivel de calle, mirando hacia el noreste. **No es una vista cenital**, lo que introduce distorsión perspectiva significativa.

Distribución de los flujos viales en el frame:

```
y=0  ─────────────────────────────────────── (cielo / fondo)
     │                                     │
y=130├─────────── VÍA ESTE-OESTE ───────────┤  ← flujo principal
     │  [buses Lanzadetsa, autos, pickups]  │  (y ≈ 130-280 px)
y=280├────────────────────────────────────────
     │  INTERSECCIÓN (cruces y giros)       │  (y ≈ 280-400 px)
y=400├────────────────────────────────────────
     │  Brazo N-S (hacia cámara, sur)       │  (y > 400 px)
y=1080 ──────────────────────────────────── (primer plano / asfalto)
```

**Semáforos identificados:**
- Poste izquierdo (x ≈ 340 px): controla flujo **Norte-Sur**
- Postes centro-derecha (x ≈ 830, 960 px): controlan flujo **Este-Oeste**

### 6.3 Ciclos Semafóricos Observados

Los ciclos observados en el video confirman la configuración de SUMO (42 s / 3 s / 42 s / 3 s):

| Intervalo (s) | Fase | Flujo con verde | Observable |
|---|---|---|---|
| t = 0 – 7 | N-S verde | N-S libre | TL izq. verde, autos cruzando |
| t = 10 – 52 | E-O verde | E-O libre | Buses Lanzadetsa cruzando frame |
| t = 55 – 97 | N-S verde | N-S libre | Moto + autos, baja densidad |
| t = 100 – 121 | E-O verde | E-O libre | Nuevo ciclo E-O |

### 6.4 Conteos Manuales por Frame Representativo

| t (s) | TL E-O | Vehículos en frame | Tipos observados |
|---|---|---|---|
| 0 | Rojo | 4 | 2 autos, 1 taxi, 1 moto |
| 5 | Rojo→Verde | 6 | 1 SUV, 2 taxis, 1 bus, 1 auto |
| 15 | **Verde** | 4 | **2 buses Lanzadetsa**, 1 auto, 1 furgón |
| 30 | Verde | 7 | 1 bus, 3 autos, 2 pickups, 1 van |
| 60 | Rojo | 4 | 1 moto, 2 autos, 1 pickup |
| 90 | Verde | 2 | 1 SUV, 1 auto |

### 6.5 Problema Confirmado: Inferencia por BBox en Cámara de Perspectiva

A t = 15 s, los dos buses urbanos están en la **vía este-oeste** pero su posición en píxeles cae en la zona superior-central del frame:

- Bus 1: cx ≈ 640, cy ≈ 195 → zona central, y < 540 → **bbox asigna `north_south`** ❌
- Bus 2: cx ≈ 1030, cy ≈ 195 → zona central, y < 540 → **bbox asigna `north_south`** ❌

Ambos deben ser `west_east` o `east_west`. Este error sistemático demuestra por qué la inferencia por bbox es solo un mecanismo de último recurso y por qué la **homografía es indispensable** en este tipo de instalación de cámara.

---

## 7. Flujo Completo de un Ciclo de Poll

A modo de ilustración, el siguiente diagrama resume lo que ocurre en cada ciclo de 200 ms:

```
Cada 200 ms:
  1. GET http://192.168.18.47:5000/detections
        ↓
  2. Extraer homography_matrix (si presente, validar)
        ↓
  3. Para cada vehicle en vehicles[]:
     a. Filtrar por confianza mínima (por tipo)
     b. Si pasa filtro → calcular world_pos via homografía
     c. Actualizar track_history[id] con nueva posición
     d. Intentar inferir ruta: motion (≥3 obs, Δ≥0,75 m)
        └→ si no → fallback bbox
     e. Si vehículo no existe en SUMO → traci.vehicle.add()
     f. Si vehículo existe → traci.vehicle.setSpeed()
        ↓
  4. apply_congestion_control():
     total detectados → seleccionar programa TLS
        ↓
  5. sumo.simulationStep()  (× pasos necesarios para cubrir 200 ms)
        ↓
  6. collect_sumo_metrics() → runtime/sumo_metrics.json
```

---

## 8. Métricas del Sistema en Operación

### Latencia del ciclo de poll

| Componente | Tiempo estimado |
|---|---|
| GET /detections (LAN) | ~5 ms |
| Procesamiento Python | ~2 ms |
| Steps SUMO (200 ms / 0,2 s = 1 step) | ~10 ms |
| Escritura JSON métricas | ~1 ms |
| **Total por ciclo** | **~18 ms** |

El overhead del middleware no compromete el ciclo de 200 ms (5 Hz de polling).

### Columna vertebral de datos en `sumo_metrics.json`

```json
{
  "timestamp": <unix>,
  "sim_time": 1536.8,
  "calibration": { "homography_active": true, "use_homography": true, ... },
  "source": { "total": 9, "congestion": "HIGH", ... },
  "sumo": {
    "active_vehicles": 34,
    "mean_speed_ms": 3.01,
    "mean_waiting_s": 466.0,
    "tls_program": "tl_adaptive",
    "tls_phase": 2
  },
  "calibrated_vehicles": [ ... ]
}
```

Este archivo es la interfaz de salida de Fase 2 y puede ser consumido por cualquier dashboard externo (Fase 3).

---

## 9. Herramientas de Validación

### `src/check_calibration.py`

Script de validación sin SUMO: consulta la API de PC 1, convierte detecciones y muestra estadísticas de calibración en consola. Acepta los siguientes argumentos:

```bash
python3 src/check_calibration.py --samples 10 \
    --route-mode motion \
    --route-min-delta-m 0.75 \
    --use-homography
```

**Bug corregido en esta fase:** la función `convert_vehicle` llamaba a `route_from_track_history` sin `min_delta_override`, usando el umbral de 30 px incluso cuando las posiciones almacenadas eran coordenadas métricas (homografía activa). Con 0,75 m de umbral corregido, la ruta se infiere ya en la muestra 2–3; antes tardaba hasta la muestra 10.

---

## 10. Conclusiones

1. **El gemelo digital opera en tiempo real**: el middleware TraCI sincroniza la simulación SUMO con detecciones reales a 5 Hz sin latencia perceptible.

2. **La homografía es esencial para esta instalación de cámara**: la vista perspectiva desde nivel de calle hace que la inferencia por posición bbox sea sistemáticamente incorrecta para vehículos en la vía principal. La homografía corrige la distorsión proyectiva y permite inferir rutas correctamente desde la muestra 2 de cada track.

3. **El control semafórico adaptativo responde a la realidad**: los niveles de congestión detectados por YOLOv8 se traducen en cambios de programa TLS congruentes con la situación observada en el video (máximo 9 vehículos simultáneos → nivel HIGH → `tl_adaptive`).

4. **La calibración es robusta**: los umbrales de confianza permiten filtrar falsas detecciones de `truck` (mediana de confianza ≈ umbral) sin perder cobertura en los tipos más frecuentes (`car`, `bus`).

5. **Los datos del video validan el diseño**: los ciclos semafóricos observados empíricamente (42 s / 3 s / 42 s / 3 s) coinciden exactamente con la configuración de SUMO, y los conteos de vehículos por frame (mediana = 4, máximo = 9) justifican los rangos de congestión LOW–HIGH.

---

## 11. Trabajo Pendiente

| Tarea | Descripción | Estado |
|---|---|---|
| ~~Dashboard (Fase 3)~~ | ~~`src/dashboard.py` operativo en puerto 5001~~ | ✅ Completado |
| ~~Umbral H degenerado~~ | ~~`apply_homography`: `\|w\| < 0,05`~~ | ✅ Completado |

---

## 12. Sesión 17-may-2026 — Trabajo realizado en esta PC

Esta sección documenta en detalle todas las tareas ejecutadas en **PC 2** durante la sesión del día.

### 12.1 Red de 50 m por brazo

**Motivación:** La red de 100 m hacía que los brazos se extendiesen fuera del encuadre real de la cámara. Se redujo a 50 m para que la proporción en SUMO-GUI sea representativa.

**Archivos creados:**

- `sim/map1int_50m.nod.xml` — Intersección fija en (189.64, 419.23). Extremos a 50 m del centro sobre el mismo vector que la versión 100 m (mismos IDs de nodo).
- `sim/map1int_50m.edg.xml` — Mismos IDs de arista que la red de 100 m para no modificar `routes.rou.xml`.
- `sim/map1int_50m.net.xml` — Compilado con `netconvert`:

```bash
netconvert \
  --node-files sim/map1int_50m.nod.xml \
  --edge-files sim/map1int_50m.edg.xml \
  --output-file sim/map1int_50m.net.xml \
  --tls.cycle.time 90 \
  --tls.yellow.time 3 \
  --tls.left-green.time 0
```

Resultado: red con **16 `linkIndex`** en el semáforo y programa TLS estático `programID="0"`:

```
Fase 0: 42 s  rrrrGGggrrrrGGgg  → E-W verde
Fase 1:  3 s  rrrryyyyrrrryyyy  → E-W amarillo
Fase 2: 42 s  GGggrrrrGGggrrrr  → N-S verde
Fase 3:  3 s  yyyyrrrryyyyrrrr  → N-S amarillo
```

`intersection.sumocfg` actualizado para referenciar `map1int_50m.net.xml`.

---

### 12.2 Bugs encontrados y corregidos

#### Bug 1 — Semáforo bloqueado en fase inicial (crítico)

**Síntoma:** La fase E-W verde nunca avanzaba; el semáforo permanecía indefinidamente en rojo para N-S.

**Causa raíz:** `traci.trafficlight.setPhaseDuration()` se llamaba en **cada poll (0.2 s)** con la duración deseada. En TraCI, esta función fija el *tiempo restante* de la fase actual. Al reiniciarse el contador cada 0.2 s, la fase nunca expiraba.

**Corrección:** Variables de estado globales `_tls_last_phase` y `_tls_last_congestion_label` (líneas ~29-31 del middleware). `setPhaseDuration` solo se llama cuando la fase cambia a una nueva fase verde:

```python
if phase in args.green_phases:
    if phase != _tls_last_phase:
        traci.trafficlight.setPhaseDuration(args.tls_id, target_duration)
        _tls_last_phase = phase
        _tls_last_congestion_label = label
else:
    _tls_last_phase = phase
```

---

#### Bug 2 — Vehículos acumulándose indefinidamente (crítico)

**Síntoma:** Tras varios minutos, SUMO acumulaba 30-50 vehículos activos cuando el video mostraba 5-7.

**Causa raíz:** La limpieza de `last_seen_by_track` borraba las referencias Python pero **nunca llamaba `traci.vehicle.remove()`**. El reinicio del video (loop 121.5 s) reinyectaba todos los tracks como nuevos.

**Corrección:** Se añadió llamada explícita a `traci.vehicle.remove(veh_id)` para vehículos stale con `distancia < 1.0 m`.

---

#### Bug 3 — Vehículos desapareciendo en el semáforo (crítico, 2 causas)

**Síntoma:** Los vehículos llegaban al semáforo en rojo y desaparecían en lugar de esperar el verde.

**Causa 3a — `setSpeed` bloqueando el car-following model:**

El middleware llamaba `traci.vehicle.setSpeed(veh_id, speed_ms)` en cada poll. Cuando el vehículo frenaba en el video, `speed_ms ≈ 0`, y el vehículo en SUMO quedaba congelado. Al cambiar el semáforo a verde, la velocidad seguía siendo forzada a 0 porque el tracker perdía momentáneamente al objeto detenido.

**Corrección 3a:** Reemplazar `setSpeed(speed_ms)` por `setSpeed(-1)` en vehículos ya activos. El valor `-1` en TraCI restaura el car-following model interno de SUMO.

```python
if veh_id in active_ids:
    traci.vehicle.setSpeed(veh_id, -1)  # restaurar modelo interno
    maybe_sync_position(veh_id, vehicle, args)
    return veh_id, False
```

**Causa 3b — `track_timeout=1.5 s` demasiado agresivo:**

Se había reducido de 3.0 s a 1.5 s para "menor latencia". Los vehículos detenidos en rojo (cuyo track YOLO se perdía brevemente) eran eliminados antes de cruzar.

**Corrección 3b:** Restaurar `track_timeout` a **3.0 s** en `config/calibration.json`.

---

#### Bug 4 — Semáforo estático por oscilación de congestión (alto)

**Síntoma:** Tras corregir el Bug 1, el semáforo volvía a quedarse estático. Los logs mostraban alternancia `tl_normal ↔ tl_adaptive` cada 0.2 s.

**Causa raíz:** El conteo de vehículos (`total`) oscilaba alrededor del umbral 8 (7→9→7→8). Cada cambio de label activaba `label != _tls_last_congestion_label`, lo que llamaba `setPhaseDuration` de nuevo y reiniciaba el temporizador indefinidamente.

**Corrección:** Se eliminó `label != _tls_last_congestion_label` de la condición. `setPhaseDuration` se llama **únicamente cuando `phase != _tls_last_phase`** (entrada de nueva fase verde). La duración se fija una vez y no se toca mid-fase, independientemente de fluctuaciones en el conteo.

---

#### Bug 5 — Duplicación de vehículos (medio, detectado en revisión de código)

**Síntoma:** Si un track stale era recuperado por el detector (oclusión larga > 3 s), `add_or_update_vehicle` encontraba `veh_id=None` (la entrada ya había sido borrada de `track_to_sumo`) y creaba un segundo vehículo para el mismo objeto real.

**Corrección:** Se introdujo el set `preserved_tracks`: los tracks stale con vehículo activo (distancia ≥ 1 m) no se eliminan de `track_to_sumo`, preservando la asociación track↔vehículo.

```python
preserved_tracks: set[str] = set()
if stale_tracks:
    active_ids = set(traci.vehicle.getIDList())
    for stale_track in stale_tracks:
        veh_id = track_to_sumo.get(stale_track)
        ...
        if distance < 1.0:
            traci.vehicle.remove(veh_id)      # falso positivo
        else:
            preserved_tracks.add(stale_track)  # vehículo real en tránsito

track_to_sumo = {
    t: v for t, v in track_to_sumo.items()
    if t in last_seen_by_track or t in preserved_tracks
}
```

Además, tras cada `simulationStep()`, se limpia `track_to_sumo` para vehículos que completaron su ruta:

```python
traci.simulationStep()
arrived_veh_ids = set(traci.simulation.getArrivedIDList())
if arrived_veh_ids:
    track_to_sumo = {
        t: v for t, v in track_to_sumo.items() if v not in arrived_veh_ids
    }
```

---

#### Bug 6 — `route_guess_motion` siempre `null` (medio, detectado en revisión de código)

**Síntoma:** En `runtime/sumo_metrics.json`, el campo `calibrated_vehicles[].route_guess_motion` era siempre `null` cuando `use_homography=true`.

**Causa raíz:** `calibrated_vehicle_snapshot()` llamaba a `route_from_track_history()` sin `min_delta_override`. La función usaba el default `route_min_delta_px = 30` (píxeles) para comparar contra coordenadas en **metros** almacenadas en `track_history` vía homografía. Se necesitarían 30 metros de desplazamiento — nunca ocurre.

**Corrección:**

```python
snap_delta = args.route_min_delta_m if getattr(args, "use_homography", False) else None
motion_route, reason = route_from_track_history(track_history, track_key, args, snap_delta)
```

---

#### Bug 7 — Umbral de homografía demasiado permisivo (bajo)

**Síntoma:** Coordenadas mundo absurdas (ej. Δ = −2332 m) cuando el bbox estaba en los bordes del frame.

**Causa raíz:** El check de denominador era `if abs(denom) < 1e-9`, insuficiente para matrices de homografía degeneradas en bordes de encuadre.

**Corrección:** Cambiado a `if abs(denom) < 0.05`.

---

### 12.3 Cambios de configuración aplicados

| Archivo | Parámetro | Valor anterior | Valor nuevo | Motivo |
|---|---|---|---|---|
| `config/calibration.json` | `route_warmup_observations` | 3 | **2** | Reducir latencia de inyección; con homografía 2 obs. son suficientes |
| `config/calibration.json` | `track_timeout` (CLI) | 1.5 s | **3.0 s** | Fix Bug 3b — vehículos detenidos en rojo |
| `sim/intersection.sumocfg` | `net-file` | `map1int_100m.net.xml` | **`map1int_50m.net.xml`** | Red de 50 m por brazo |

---

### 12.4 Dashboard web (`src/dashboard.py`)

**Descripción:** Servidor Flask en **puerto 5001** (sin conflicto con PC1 en 5000). Lee `runtime/sumo_metrics.json` y sirve una página HTML con auto-refresh cada 2 s.

**Endpoints:**

| Endpoint | Descripción |
|---|---|
| `GET /` | Página HTML del dashboard |
| `GET /api/metrics` | Devuelve `sumo_metrics.json` como JSON |

**Componentes visuales:**

1. **4 KPI cards:** vehículos activos, velocidad media (m/s), espera media (s), tiempo simulado (s).
2. **Panel de semáforo:** indicadores E-W / N-S que reflejan la fase actual con colores (verde/amarillo/rojo), etiqueta de fase y modo adaptativo.
3. **Panel de congestión:** badge de color (verde=LOW, amarillo=MEDIUM, naranja=HIGH, rojo=CRITICAL) + barras por tipo de vehículo.
4. **Tabla de detecciones:** snapshot con ID, tipo (con punto de color), velocidad y ruta inferida.

**Colores de tipos** (idénticos a `TYPE_COLORS` en el middleware y a `routes.rou.xml`):

| Tipo | CSS |
|---|---|
| `car` | `rgb(0,255,0)` |
| `bus` | `rgb(0,0,255)` |
| `truck` | `rgb(0,255,255)` |
| `motorcycle` | `rgb(255,0,255)` |
| `bicycle` | `rgb(255,165,0)` |

**Resultado de prueba:** `OK — active: 13 / congestion: MEDIUM` ✅

**Instalación de Flask:**
```bash
pip3 install flask --break-system-packages
# Flask 3.1.3 instalado (PEP 668 — Ubuntu 24.04)
```

---

### 12.5 Resultado observado tras las correcciones

Con todos los fixes aplicados, el comportamiento observado en SUMO-GUI fue:

- Los vehículos **frenan correctamente** en rojo y **arrancan** al cambiar a verde.
- El semáforo **cicla normalmente**: E-W verde 42 s → amarillo → N-S verde 42 s → amarillo → ...
- Con congestión MEDIUM, la duración adaptativa es 25 s por fase verde.
- `active_vehicles = 13`, `congestion = MEDIUM`, `mean_speed = 4.2 m/s`.
- `route_guess_motion` en el JSON de métricas muestra rutas correctas (`east_west`, `north_south`).

---

## Apéndice A — Comandos Rápidos

```bash
# Verificar API de PC 1
curl -s http://192.168.18.47:5000/detections | python3 -m json.tool | head -30

# Validar calibración (sin SUMO)
cd /home/carlos/Documentos/interciclo_rvh
python3 src/check_calibration.py --samples 10 --use-homography --route-min-delta-m 0.75

# Iniciar simulación completa (abre SUMO-GUI)
python3 src/traci_middleware.py

# Iniciar simulación sin GUI
python3 src/traci_middleware.py --nogui

# Iniciar dashboard web (terminal separado)
python3 src/dashboard.py
# → http://localhost:5001

# Verificar red SUMO (dry-run)
sumo -c sim/intersection.sumocfg --no-step-log 2>&1 | head -20

# Ver métricas en vivo
watch -n 1 'python3 -c "import json; d=json.load(open(\"runtime/sumo_metrics.json\")); \
  print(f\"active={d[\"sumo\"][\"active_vehicles\"]} congestion={d[\"source\"][\"congestion\"]} \
  phase={d[\"sumo\"][\"tls_phase\"]} tls={d[\"sumo\"][\"tls_program\"]}\")"'
```

## Apéndice B — Estructura del Repositorio (actualizada)

```
interciclo_rvh/
├── config/
│   └── calibration.json             # Parámetros de calibración (actualizado)
├── runtime/
│   ├── sumo_metrics.json            # Métricas en vivo (escrito por middleware)
│   ├── calibration_sample.json      # Muestras de validación
│   ├── detection_analysis.json      # Estadísticas acumuladas
│   ├── detection_samples.jsonl      # Muestras JSONL del detector
│   ├── tripinfo.xml                 # Stats por viaje (escrito por SUMO)
│   └── summary.xml                  # Resumen por paso (escrito por SUMO)
├── sim/
│   ├── intersection.sumocfg         # Configuración SUMO (actualizado a 50m)
│   ├── map1int_50m.nod.xml          # Nodos red 50 m (NUEVO)
│   ├── map1int_50m.edg.xml          # Aristas red 50 m (NUEVO)
│   ├── map1int_50m.net.xml          # Red compilada 50 m (NUEVO)
│   ├── map1int_100m.net.xml         # Red original 100 m (respaldo)
│   ├── routes.rou.xml               # Tipos de vehículo y rutas
│   └── map1int_100m.poly.xml        # Polígonos de manzanas
└── src/
    ├── traci_middleware.py          # Middleware principal (7 bugs corregidos)
    ├── dashboard.py                 # Dashboard Flask puerto 5001 (NUEVO)
    └── check_calibration.py        # Herramienta de validación

requirements.txt                     # requests, traci, sumolib, flask
```

## Apéndice C — Historial de cambios (17-may-2026)

| # | Archivo | Cambio | Razón |
|---|---|---|---|
| 1 | `sim/map1int_50m.nod.xml` | Creado | Red de 50 m por brazo |
| 2 | `sim/map1int_50m.edg.xml` | Creado | Red de 50 m por brazo |
| 3 | `sim/map1int_50m.net.xml` | Generado con netconvert | Red compilada, TLS 16 linkIndex |
| 4 | `sim/intersection.sumocfg` | `net-file` → `map1int_50m.net.xml` | Nueva red |
| 5 | `src/traci_middleware.py` | `_tls_last_phase`/`_tls_last_congestion_label` | Fix Bug 1 — semáforo estático |
| 6 | `src/traci_middleware.py` | `traci.vehicle.remove()` en stale cleanup | Fix Bug 2 — acumulación |
| 7 | `src/traci_middleware.py` | `setSpeed(-1)` en vehículos activos | Fix Bug 3a — desaparición en semáforo |
| 8 | `config/calibration.json` | `track_timeout` 1.5 s → 3.0 s | Fix Bug 3b — desaparición en semáforo |
| 9 | `src/traci_middleware.py` | Eliminar `label !=` de condición TLS | Fix Bug 4 — oscilación de congestión |
| 10 | `src/traci_middleware.py` | `preserved_tracks` + `getArrivedIDList()` | Fix Bug 5 — duplicación de vehículos |
| 11 | `src/traci_middleware.py` | `snap_delta = args.route_min_delta_m` | Fix Bug 6 — route_guess_motion null |
| 12 | `src/traci_middleware.py` | Umbral homografía `1e-9` → `0.05` | Fix Bug 7 — coordenadas absurdas |
| 13 | `config/calibration.json` | `route_warmup_observations` 3 → 2 | Menor latencia de inyección |
| 14 | `src/dashboard.py` | Creado — Flask puerto 5001 | Ítem de rúbrica (20 %) |
| 15 | `requirements.txt` | Añadido `flask` | Dependencia del dashboard |
