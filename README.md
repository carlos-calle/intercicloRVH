# Interciclo RVH - PC 2: Gemelo Digital de Trafico con SUMO y TraCI

> Modulo de simulacion del proyecto **Traffic Gemelo**.  
> Esta PC no ejecuta vision artificial ni visualizacion local: consume el JSON producido por la PC 1, selecciona automaticamente el escenario SUMO correcto, genera rutas compatibles con el mapa activo, inyecta vehiculos mediante TraCI y adapta el semaforo segun congestion.

---

## 1. Resumen Ejecutivo

Este repositorio implementa la **Fase 2 del gemelo digital**: la sincronizacion entre detecciones vehiculares provenientes de video y una red vial simulada en SUMO.

La PC del compañero realiza la percepcion con YOLO/OpenCV/ByteTrack y publica un endpoint HTTP:

```bash
watch -n 0.5 'curl -s http://10.24.163.61:5000/detections | jq .'
```

Esta PC consulta ese endpoint, interpreta el JSON y ejecuta:

1. Seleccion automatica del mapa SUMO con `current_map`.
2. Generacion automatica de rutas desde el `.net.xml` activo.
3. Conversion de detecciones a vehiculos SUMO.
4. Inferencia de direccion usando movimiento/homografia.
5. Control adaptativo del semaforo segun `congestion` y `total`.
6. Escritura de metricas tecnicas en `runtime/sumo_metrics.json`.

El resultado es un gemelo digital operativo: los vehiculos detectados en el video se representan como agentes dentro de SUMO y el semaforo cambia de estrategia segun la carga vehicular reportada por el sistema de vision.

---

## 2. Alcance de Esta PC

### Lo que hace esta PC

- Consume `GET /detections` desde la PC 1.
- Ejecuta SUMO o SUMO-GUI.
- Controla SUMO mediante TraCI.
- Genera rutas compatibles con el mapa activo.
- Inserta vehiculos detectados por el video.
- Aplica filtros de confianza por tipo.
- Convierte velocidad en pixeles a velocidad en m/s.
- Usa homografia si el JSON la incluye.
- Controla el semaforo de forma adaptativa.
- Escribe metricas de depuracion en `runtime/sumo_metrics.json`.

### Lo que no hace esta PC

- No ejecuta YOLO.
- No procesa video crudo.
- No sirve visualizacion local.
- No modifica el pipeline de percepcion de la PC 1.
- No decide manualmente el mapa: lo toma de `current_map` cuando esta disponible.

Esta separacion es importante para defender el diseño: el proyecto queda modularizado en percepcion, simulacion y visualizacion, con responsabilidades claras.

---

## 3. Arquitectura General

```text
PC 1 - Percepcion
YOLO/OpenCV/ByteTrack + Flask
http://10.24.163.61:5000/detections
        |
        | JSON cada ~0.5 s
        v
PC 2 - Simulacion
src/traci_middleware.py
        |
        | TraCI
        v
SUMO / SUMO-GUI
        |
        v
runtime/sumo_metrics.json
```

La comunicacion entre las PCs se realiza con HTTP. Esto reduce acoplamiento: PC 1 puede cambiar internamente su modelo de vision mientras respete el contrato JSON, y PC 2 puede cambiar de mapa o estrategia de simulacion sin tocar el detector.

---

## 4. Contrato JSON Recibido

Ejemplo real del endpoint de PC 1:

```json
{
  "congestion": "MEDIUM",
  "counts": {
    "bus": 1,
    "car": 3,
    "motorcycle": 0,
    "truck": 0
  },
  "current_map": "m_tecnico",
  "density": 0.2,
  "homography_matrix": [
    [-0.004853460434649555, -0.12412641910725314, 233.61332018829103],
    [0.006164079696915259, 0.04220118055816069, 376.22264492073583],
    [-0.00002780246958296157, -0.00014463696826643403, 1.0]
  ],
  "source": "respaldo1",
  "status_stream": "fallback loop",
  "timestamp": 1779132121.3070786,
  "total": 4,
  "vehicles": [
    {
      "bbox": [1015, 232, 1260, 364],
      "confidence": 0.89,
      "id": 2490,
      "speed_px": 91.91,
      "type": "bus"
    }
  ]
}
```

### Campos utilizados por esta PC

| Campo | Uso en simulacion |
|---|---|
| `current_map` | Selecciona automaticamente el escenario SUMO. |
| `homography_matrix` | Proyecta centroides del video a coordenadas de mundo. |
| `source` | Identifica la fuente de video. |
| `status_stream` | Permite distinguir directo de respaldo/loop. |
| `congestion` | Determina el programa semaforico adaptativo. |
| `density` | Indicador de saturacion visual. |
| `counts` | Conteo por clase vehicular. |
| `total` | Umbral numerico adicional para congestion. |
| `vehicles[].id` | Identidad fisica del track. |
| `vehicles[].bbox` | Centro del objeto detectado. |
| `vehicles[].confidence` | Filtro contra falsos positivos. |
| `vehicles[].speed_px` | Velocidad reportada por vision. |
| `vehicles[].type` | Tipo SUMO: carro, bus, camion, moto, bicicleta. |

---

## 5. Archivos Principales

```text
interciclo_rvh/
├── config/
│   └── calibration.json
├── sim/
│   ├── m_tecnico.net.xml
│   ├── m_tecnico.sumocfg
│   ├── m_migrantes.net.xml
│   ├── m_migrantes.sumocfg
│   ├── m_directo.net.xml
│   ├── m_directo.sumocfg
│   ├── routes_tecnico.rou.xml
│   ├── routes_migrantes.rou.xml
│   └── routes_directo.rou.xml
├── src/
│   ├── traci_middleware.py
│   ├── check_calibration.py
│   ├── detector_to_sumo.py
│   └── mock_detections_server.py
├── runtime/
│   ├── auto_routes_*.rou.xml
│   ├── sumo_metrics.json
│   └── calibration_sample.json
├── README.md
└── requirements.txt
```

### `src/traci_middleware.py`

Es el nucleo del sistema. Contiene:

- Cliente HTTP para `/detections`.
- Seleccion de escenario.
- Generacion automatica de rutas.
- Conversion de detecciones a vehiculos SUMO.
- Inferencia de ruta.
- Control semaforico.
- Escritura de metricas.

### `config/calibration.json`

Centraliza parametros de calibracion:

```json
{
  "frame_width": 1920,
  "frame_height": 1080,
  "pixels_per_meter": 40,
  "detector_fps": 16,
  "speed_unit": "px_per_second",
  "route_mode": "motion",
  "route_warmup_observations": 2,
  "route_min_delta_px": 30,
  "use_homography": true,
  "route_min_delta_m": 0.75,
  "default_scenario": "auto",
  "fallback_scenario": "m_tecnico",
  "auto_generate_routes": true
}
```

---

## 6. Seleccion Automatica de Escenario

La PC 1 envia `current_map`. El middleware normaliza ese nombre y lo cruza con la tabla interna de escenarios:

| `current_map` | Archivo SUMO | Semaforo |
|---|---|---|
| `m_tecnico` | `sim/m_tecnico.sumocfg` | `766908551` |
| `m_migrantes` | `sim/m_migrantes.sumocfg` | `J0` |
| `m_directo` | `sim/m_directo.sumocfg` | `J6` |
| sin respuesta inicial | `sim/m_tecnico.sumocfg` | `766908551` |

Esta decision evita un error tipico: abrir un mapa SUMO mientras el video pertenece a otro escenario. Si `current_map` cambia durante la ejecucion, el middleware avisa y deja de inyectar vehiculos de ese mapa nuevo, porque SUMO no permite reemplazar la red vial en caliente. La solucion correcta es reiniciar el middleware para cargar el nuevo `.sumocfg`.

### Defensa ante el docente

No se codifico una sola interseccion fija. El sistema es multi-escenario: el mapa se selecciona desde el JSON del modulo de percepcion. Esto permite que la simulacion siga a la fuente de video activa sin editar manualmente rutas o configuraciones.

---

## 7. Generacion Automatica de Rutas

### Problema

Cada `.net.xml` importado desde OSM tiene IDs de edges diferentes:

- `m_tecnico` usa edges como `-552272187#1`.
- `m_migrantes` usa edges como `-1077779468`.
- `m_directo` usa edges como `401297324#0.38`.

Si el middleware dependiera de nombres fijos, solo funcionaria con un mapa. Por eso se implemento un generador automatico de rutas.

### Solucion implementada

Con `auto_generate_routes = true`, el middleware:

1. Lee el `.sumocfg` activo.
2. Extrae el `.net.xml` correspondiente.
3. Busca conexiones controladas por el semaforo del escenario.
4. Lee la geometria (`shape`) de cada edge.
5. Calcula el angulo de cada edge.
6. Selecciona la mejor pareja entrada-salida para cada ruta logica.
7. Escribe un archivo `runtime/auto_routes_<escenario>.rou.xml`.
8. Arranca SUMO con `--route-files runtime/auto_routes_<escenario>.rou.xml`.

### Rutas logicas expuestas

| Ruta logica | Significado |
|---|---|
| `west_east` | Oeste hacia Este |
| `east_west` | Este hacia Oeste |
| `south_north` | Sur hacia Norte |
| `north_south` | Norte hacia Sur |

### Criterio geometrico

Cada ruta logica tiene un angulo esperado:

```python
ROUTE_BEARINGS = {
    "west_east": 0.0,
    "south_north": 90.0,
    "east_west": 180.0,
    "north_south": 270.0,
}
```

Para cada conexion candidata `(from_edge, to_edge)`, el middleware calcula un puntaje:

```text
score =
  0.55 * diferencia_angular(from_edge, direccion_objetivo)
+ 0.35 * diferencia_angular(to_edge, direccion_objetivo)
+ 0.10 * diferencia_angular(from_edge, to_edge)
```

La mejor conexion es la de menor `score`.

### Ejemplo real: `m_tecnico`

Archivo generado:

```text
runtime/auto_routes_m_tecnico.rou.xml
```

Rutas generadas:

```xml
<route id="west_east" edges="-552272187#1 -552272187#0"/>
<route id="east_west" edges="552272187#0.126 552272187#1"/>
<route id="south_north" edges="86134858#0.396 86134858#1"/>
<route id="north_south" edges="-86134858#10 -86134858#0"/>
```

### Respaldo estatico

Los archivos `sim/routes_*.rou.xml` se mantienen como respaldo. Se pueden usar con:

```bash
python3 src/traci_middleware.py --no-auto-routes
```

### Defensa ante el docente

La generacion automatica de rutas demuestra que la solucion no es un hardcode fragil. El sistema se adapta al grafo vial real del mapa SUMO seleccionado y conserva nombres logicos estables para el resto del pipeline.

---

## 8. Homografia y Conversion de Coordenadas

La PC 1 envia una matriz `homography_matrix`. Esta matriz permite proyectar un punto del plano de imagen a coordenadas de mundo.

Para cada vehiculo:

1. Se calcula el centro del bbox:

```python
cx = (x1 + x2) / 2
cy = (y1 + y2) / 2
```

2. Si hay homografia activa:

```text
[X, Y, W]^T = H * [cx, cy, 1]^T
world_x = X / W
world_y = Y / W
```

3. Si no hay homografia, se usa conversion lineal:

```python
world_x = origin_x + center_x_px / pixels_per_meter
world_y = origin_y + (frame_height - center_y_px) / pixels_per_meter
```

### Parametros relevantes

| Parametro | Valor | Justificacion |
|---|---:|---|
| `frame_width` | 1920 | Resolucion del frame recibido. |
| `frame_height` | 1080 | Resolucion del frame recibido. |
| `pixels_per_meter` | 40 | Fallback lineal si no llega homografia. |
| `use_homography` | `true` | Mayor fidelidad ante perspectiva de camara. |
| `route_min_delta_m` | 0.75 | Desplazamiento minimo para inferir movimiento en mundo. |

### Defensa ante el docente

La homografia es clave porque una camara en perspectiva no conserva proporciones: un desplazamiento de 20 px cerca del horizonte no representa lo mismo que 20 px cerca de la camara. Usar homografia reduce ese error y permite inferir mejor la direccion del vehiculo.

---

## 9. Conversion de Velocidad

El JSON trae `speed_px`. En la configuracion actual se interpreta como pixeles por segundo:

```json
"speed_unit": "px_per_second"
```

Conversion:

```python
speed_ms = speed_px / pixels_per_meter
```

Si la PC 1 cambiara la semantica y enviara pixeles por frame, el middleware puede ejecutarse con:

```bash
python3 src/traci_middleware.py --speed-unit px_per_frame
```

Formula alternativa:

```python
speed_ms = (speed_px * detector_fps) / pixels_per_meter
```

### Saturacion por tipo

Para evitar velocidades fisicamente exageradas, el middleware limita la velocidad maxima por tipo:

| Tipo | Velocidad maxima aproximada |
|---|---:|
| `car` | 13.9 m/s |
| `bus` | 11.1 m/s |
| `truck` | 11.1 m/s |
| `motorcycle` | 15.0 m/s |
| `bicycle` | 5.5 m/s |

SUMO puede imprimir warnings como:

```text
Choosing new speed factor ...
```

Esto no es un error: SUMO ajusta internamente el factor de velocidad para poder cumplir la velocidad de salida solicitada.

---

## 10. Gestion de Identidad Vehicular

### Problema observado

El detector puede cambiar momentaneamente la clase de un mismo objeto:

```text
id=12941 type=bus
id=12941 type=car
```

Si la identidad se construyera como `type:id`, SUMO podria duplicar el mismo vehiculo.

### Solucion implementada

El middleware usa el `id` del tracker como identidad fisica:

```python
track_key = f"track:{physical_id}"
```

El `type` se usa para crear el `vType` al insertar el vehiculo, pero no para distinguir la identidad del track.

### Defensa ante el docente

Esta decision reconoce una propiedad real de los modelos de vision: la clasificacion puede fluctuar, pero el ID de tracking es la senal mas estable para representar continuidad fisica. Separar identidad y clase reduce duplicados y mejora la consistencia temporal.

---

## 11. Filtros de Confianza

El middleware filtra detecciones antes de insertarlas en SUMO:

```json
"min_confidence_by_type": {
  "car": 0.25,
  "bus": 0.55,
  "truck": 0.50,
  "motorcycle": 0.30,
  "bicycle": 0.30
}
```

Justificacion:

- `car` es la clase dominante y suele ser estable.
- `bus` y `truck` son mas costosos en la simulacion porque ocupan mas espacio; un falso positivo puede bloquear el cruce.
- `motorcycle` y `bicycle` tienen umbral intermedio para no perder objetos pequenos.

### Ajuste rapido

Para endurecer globalmente:

```bash
python3 src/traci_middleware.py --min-confidence 0.4
```

Para ajustar por clase, editar `config/calibration.json`.

---

## 12. Inferencia de Ruta

El JSON actual no trae:

- `edge`
- `lane`
- `route_id`
- `entry_direction`
- `exit_direction`

Por eso la PC 2 infiere la ruta con dos fuentes:

### 1. Movimiento del track

Se acumulan observaciones del mismo `id`:

```text
(t1, x1, y1)
(t2, x2, y2)
```

Luego se calcula:

```python
dx = x2 - x1
dy = y2 - y1
```

Si el desplazamiento supera el umbral:

- Movimiento horizontal positivo -> `west_east`.
- Movimiento horizontal negativo -> `east_west`.
- Movimiento vertical positivo -> `north_south`.
- Movimiento vertical negativo -> `south_north`.

Con homografia activa, el umbral es `route_min_delta_m`. Sin homografia, se usa `route_min_delta_px`.

### 2. Fallback por posicion del bbox

Si el movimiento aun es insuficiente, se usa la zona del frame:

```text
cx < 33% frame_width  -> west_east
cx > 66% frame_width  -> east_west
cy < 50% frame_height -> north_south
cy >= 50% frame_height -> south_north
```

### Latencia controlada

```json
"route_warmup_observations": 2
```

Con dos observaciones se reduce la latencia de insercion sin depender de un solo frame.

### Defensa ante el docente

Como el detector no envia edge ni ruta, la simulacion no puede conocer giros reales con certeza absoluta. La inferencia implementada usa continuidad temporal y homografia para tomar la mejor decision posible con los datos disponibles. La mejora natural seria que la PC 1 envie `route_hint` o `edge_hint` basado en ROIs calibradas.

---

## 13. Insercion de Vehiculos en SUMO

La insercion ocurre con TraCI:

```python
traci.vehicle.add(
    vehID=veh_id,
    routeID=route_id,
    typeID=sumo_type,
    depart="now",
    departLane="best",
    departPos="base",
    departSpeed=f"{speed_ms:.2f}",
)
```

Luego se aplica color segun tipo:

| Tipo | Color SUMO |
|---|---|
| `car` | Verde |
| `bus` | Azul |
| `truck` | Cian |
| `motorcycle` | Magenta |
| `bicycle` | Naranja |

### Evitar vehiculos congelados

Cuando un vehiculo ya existe, el middleware no fuerza continuamente su velocidad. Usa:

```python
traci.vehicle.setSpeed(veh_id, -1)
```

Esto devuelve el control al modelo interno de SUMO para que el vehiculo frene ante un semaforo rojo y acelere con verde.

### Limpieza de tracks

Si un track desaparece, el sistema no elimina agresivamente vehiculos que ya avanzaron. Esto evita borrar vehiculos detenidos en rojo solo porque el detector dejo de verlos por un momento.

---

## 14. Control Semaforico Adaptativo

El middleware lee:

- `congestion`
- `total`

Y ajusta la duracion de fase:

| Condicion | Programa | Duracion objetivo |
|---|---|---:|
| `LOW` o `total <= 3` | `tl_green_wave` | 18 s |
| `MEDIUM` o `total <= 7` | `tl_normal` | 25 s |
| `HIGH` o `total <= 12` | `tl_adaptive` | 35 s |
| `CRITICAL` o `total >= 13` | `tl_emergency` | 45 s |

### Cuidado implementado

No se resetea la duracion del semaforo en cada poll. Solo se actualiza al entrar a una nueva fase verde. Esto evita un bug clasico: si la congestion oscila entre `MEDIUM` y `HIGH`, el semaforo podria reiniciar el temporizador indefinidamente y nunca cambiar de fase.

### Defensa ante el docente

No se trata solo de mostrar vehiculos. El sistema usa la percepcion como entrada de control: la simulacion responde a la carga vehicular detectada.

---

## 15. Metricas de Diagnostico

Cada ciclo escribe:

```text
runtime/sumo_metrics.json
```

Campos relevantes:

```json
{
  "calibration": {
    "scenario": "m_tecnico",
    "auto_routes_active": true,
    "route_file": "runtime/auto_routes_m_tecnico.rou.xml",
    "route_edges": {
      "west_east": ["-552272187#1", "-552272187#0"]
    },
    "homography_active": true,
    "tls_id": "766908551"
  },
  "source": {
    "current_map": "m_tecnico",
    "video_source": "respaldo1",
    "status_stream": "fallback loop",
    "total": 8,
    "density": 0.4,
    "congestion": "HIGH"
  },
  "sumo": {
    "active_vehicles": 18,
    "mean_speed_ms": 6.919,
    "mean_waiting_s": 0.1,
    "tls_program": "tl_adaptive",
    "tls_phase": 0
  }
}
```

Comando util:

```bash
jq '{scenario: .calibration.scenario, routes: .calibration.route_edges, source: .source, sumo: .sumo}' runtime/sumo_metrics.json
```

---

## 16. Ejecucion

### Ejecutar con SUMO-GUI

```bash
cd /home/carlos/Documentos/interciclo_rvh
python3 src/traci_middleware.py
```

### Ejecutar sin GUI

```bash
python3 src/traci_middleware.py --nogui
```

### Forzar escenario

```bash
python3 src/traci_middleware.py --scenario m_tecnico
python3 src/traci_middleware.py --scenario m_migrantes
python3 src/traci_middleware.py --scenario m_directo
```

### Usar otra IP

```bash
python3 src/traci_middleware.py --endpoint http://IP_DE_PC1:5000/detections
```

### Prueba corta

```bash
python3 src/traci_middleware.py --nogui --duration 12 --traci-port 8825
```

### Ver contrato real

```bash
curl -s http://10.24.163.61:5000/detections | jq .
```

---

## 17. Validacion Realizada

Se realizaron pruebas de pre-vuelo con la IP real de la PC 1:

```bash
curl -s http://10.24.163.61:5000/detections | jq .
python3 -m py_compile src/traci_middleware.py src/check_calibration.py src/mock_detections_server.py scripts/analyze_endpoint.py
sumo -c sim/m_tecnico.sumocfg --end 1
sumo -c sim/m_migrantes.sumocfg --end 1
sumo -c sim/m_directo.sumocfg --end 1
python3 src/check_calibration.py --samples 4 --interval 0.2
python3 src/traci_middleware.py --nogui --duration 12 --traci-port 8825
sumo-gui --version
```

Resultado de la prueba:

| Validacion | Resultado |
|---|---|
| Endpoint PC 1 responde | Correcto |
| JSON contiene `current_map` | Correcto |
| JSON contiene `homography_matrix` | Correcto |
| Python compila | Correcto |
| SUMO carga `m_tecnico` | Correcto |
| SUMO carga `m_migrantes` | Correcto |
| SUMO carga `m_directo` | Correcto |
| Rutas automaticas activas | Correcto |
| Insercion TraCI | Correcto |
| Errores Python/TraCI | Ninguno en prueba |
| Visualizacion local | Eliminada intencionalmente |

Advertencias observadas:

```text
Unused states in tlLogic '766908551'
Choosing new speed factor ...
```

Interpretacion:

- `Unused states`: warning del programa semaforico importado desde SUMO; no bloquea la simulacion.
- `Choosing new speed factor`: SUMO ajusta la velocidad deseada del vehiculo; no es un error.

---

## 18. Dependencias

```text
requests
traci
sumolib
```

Instalacion:

```bash
pip install -r requirements.txt
```

SUMO debe estar instalado en el sistema:

```bash
sumo --version
sumo-gui --version
```

Version validada:

```text
Eclipse SUMO 1.18.0
```

---

## 19. Parametros CLI Relevantes

```text
--endpoint URL
    URL del endpoint /detections.

--scenario NAME
    auto, map1int_50m, m_tecnico, m_migrantes, m_directo.

--nogui
    Ejecuta SUMO sin interfaz grafica.

--duration SECS
    Duracion de simulacion. 0 significa indefinido.

--poll-interval SECS
    Intervalo de consulta al endpoint.

--step-length SECS
    Paso temporal de SUMO.

--sync-position
    Usa moveToXY. Util para debug, mas costoso.

--route-mode motion|bbox
    Modo de inferencia de ruta.

--no-auto-routes
    Usa routes_*.rou.xml en lugar de generar rutas desde el .net.xml.

--no-homography
    Ignora homography_matrix y usa conversion lineal px/m.

--min-confidence N
    Umbral global de confianza.
```

---

## 20. Preguntas Dificiles y Respuestas de Defensa

### Por que usar SUMO?

SUMO esta especializado en simulacion microscopica de trafico. Permite modelar vehiculos individuales, rutas, tipos, carriles, semaforos y metricas operacionales. Para un gemelo digital vial, es mas adecuado que dibujar vehiculos manualmente en una interfaz grafica.

### Por que usar TraCI?

TraCI permite controlar SUMO en tiempo real desde Python. Sin TraCI, la simulacion seria estatica: rutas y vehiculos tendrian que estar definidos antes de iniciar. Con TraCI, los vehiculos se insertan dinamicamente segun el video.

### Por que no se usa directamente la trayectoria exacta del video?

Porque el JSON no trae `edge`, `lane` ni trayectoria completa. Trae bbox, velocidad, tipo e ID. Con esos datos se puede inferir direccion, pero no conocer con certeza cada giro. Por eso el sistema usa movimiento e homografia, y deja como mejora futura que PC 1 envie `route_hint`.

### Por que generar rutas automaticamente?

Porque los mapas importados desde OSM no comparten IDs de edges. Si se hardcodean edges, el sistema solo sirve para un mapa. La generacion automatica permite que el mismo middleware funcione con `m_tecnico`, `m_migrantes` y `m_directo`.

### Por que usar homografia?

Porque el video tiene perspectiva. La homografia permite interpretar movimiento en un plano de mundo, no solo en pixeles. Esto mejora la inferencia de direccion y evita que la escala dependa de la posicion del vehiculo en la imagen.

### Por que filtrar por confianza?

Porque un falso positivo de bus o camion ocupa mucho espacio en SUMO y puede alterar artificialmente el trafico. Los filtros reducen errores de simulacion causados por detecciones dudosas.

### Por que la visualizacion ya no esta aqui?

Por separacion de responsabilidades. Esta PC queda dedicada a SUMO/TraCI. La visualizacion se ejecuta en la PC del compañero, que ya maneja el video y puede presentar la interfaz junto al stream.

### Que representa `fallback loop`?

Indica que PC 1 esta enviando datos desde un video/respaldo en loop, no necesariamente desde una camara en vivo. El middleware funciona igual, pero para defensa se debe aclarar si la fuente activa es `live` o `fallback loop`.

---

## 21. Limitaciones Conocidas

1. **No hay giros reales garantizados.**  
   Sin `route_hint` o `edge_hint`, la PC 2 infiere direccion pero no puede conocer la intencion exacta del vehiculo.

2. **El tipo vehicular puede fluctuar.**  
   El detector puede cambiar una clase entre frames. Se mitiga usando el `id` fisico como clave de tracking.

3. **Los mapas OSM pueden tener semaforos con warnings.**  
   SUMO puede advertir fases incompletas o estados no usados. Mientras SUMO cargue y TraCI controle fases, no es bloqueante.

4. **La homografia depende de la calibracion de PC 1.**  
   Si la matriz enviada no corresponde al video activo, la inferencia de rutas pierde precision.

5. **No reemplaza una simulacion de demanda completa.**  
   Es un gemelo reactivo basado en detecciones. No predice demanda futura, sino que replica y controla el estado observado.

---

## 22. Mejoras Futuras Recomendadas

1. Agregar `route_hint` en PC 1 usando ROIs de entrada/salida.
2. Agregar `edge_hint` para mapear detecciones a edges reales de SUMO.
3. Diferenciar giros: norte->este, norte->oeste, etc.
4. Calibrar una homografia independiente por cada `current_map`.
5. Enviar `camera_id` o `source_id` para multiples camaras.
6. Sincronizar reloj real entre PCs si se requiere analisis temporal formal.
7. Exportar metricas agregadas por minuto para evaluacion cuantitativa.

---

## 23. Flujo Recomendado para Presentacion

1. Verificar endpoint:

```bash
curl -s http://10.24.163.61:5000/detections | jq '{current_map, source, status_stream, total, congestion, counts}'
```

2. Ejecutar validacion rapida:

```bash
python3 src/check_calibration.py --samples 5 --interval 0.2
```

3. Ejecutar SUMO-GUI:

```bash
python3 src/traci_middleware.py
```

4. Explicar en la consola:

```text
Scenario: m_tecnico / m_migrantes / m_directo
Auto routes: runtime/auto_routes_*.rou.xml
Homography: use_homography=True
Traffic light: id=...
```

5. Mostrar que `runtime/sumo_metrics.json` confirma:

```bash
jq '{scenario: .calibration.scenario, auto_routes: .calibration.auto_routes_active, source: .source, sumo: .sumo}' runtime/sumo_metrics.json
```

---

## 24. Comando Principal Final

```bash
cd /home/carlos/Documentos/interciclo_rvh
python3 src/traci_middleware.py
```

Si se desea ejecutar sin interfaz grafica:

```bash
python3 src/traci_middleware.py --nogui
```

Si se desea forzar el escenario actualmente probado:

```bash
python3 src/traci_middleware.py --scenario m_tecnico
```

---

## 25. Frase de Defensa

> En esta PC implementamos el puente entre la percepcion y la simulacion. No nos limitamos a leer conteos: convertimos detecciones individuales en agentes SUMO, elegimos automaticamente el mapa activo, generamos rutas compatibles desde la topologia real del `.net.xml`, usamos homografia para interpretar movimiento en coordenadas de mundo y controlamos el semaforo con una politica adaptativa basada en congestion. El resultado es una simulacion reactiva, modular y justificable tecnicamente como gemelo digital de trafico.
