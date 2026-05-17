# 🚀 REFERENCIA RÁPIDA - COMANDOS Y CONFIGURACIONES

## 📍 UBICACIÓN DEL PROYECTO
```bash
cd /home/carlos/Documentos/interciclo_rvh
```

---

## 🧪 PRUEBAS Y VALIDACIÓN

### Validar Calibración (SIN SUMO)
```bash
# Ver 20 muestras de conversiones píxeles-metros
python3 src/check_calibration.py --samples 20 --interval 0.2

# Con speed_unit alternativo
python3 src/check_calibration.py --samples 10 --speed-unit px_per_frame

# Con output personalizado
python3 src/check_calibration.py --output /tmp/test_calib.json
```

### Simular SIN PC 1
```bash
# Terminal 1: API falsa
python3 src/mock_detections_server.py

# Terminal 2: Middleware
python3 src/traci_middleware.py --endpoint http://127.0.0.1:5001/detections --nogui
```

---

## 🎮 EJECUTAR SIMULACIÓN

### Con GUI (visual, lento)
```bash
python3 src/traci_middleware.py
```

### Sin GUI (rápido, para servidores)
```bash
python3 src/traci_middleware.py --nogui
```

### Con otra IP de PC 1
```bash
python3 src/traci_middleware.py --endpoint http://IP:5000/detections
```

### Con duración limitada (30 segundos)
```bash
python3 src/traci_middleware.py --duration 30 --nogui
```

---

## ⚙️ CONFIGURACIONES AVANZADAS

### Speed Unit (píxeles por frame vs por segundo)
```bash
# Actual (recomendado)
python3 src/traci_middleware.py --speed-unit px_per_second

# Alternativo (si velocidades son anormales)
python3 src/traci_middleware.py --speed-unit px_per_frame
```

### Sincronización Exacta de Posición (debug)
```bash
# Habilitar sync preciso (ralentiza 15-20%)
python3 src/traci_middleware.py --sync-position
```

### Umbral Global de Confianza
```bash
# Aceptar solo detecciones con 40%+ confianza
python3 src/traci_middleware.py --min-confidence 0.4
```

### Parámetros de Ruta
```bash
# Cambiar observaciones mínimas (default 8)
python3 src/traci_middleware.py --route-warmup-observations 5

# Cambiar delta mínimo de movimiento (default 30px)
python3 src/traci_middleware.py --route-min-delta-px 50
```

---

## 📊 MONITOREO Y MÉTRICAS

### Ver último snapshot de métricas
```bash
tail -20 runtime/sumo_metrics.json
```

### Contar vehículos activos en última métrica
```bash
python3 -c "import json; data = json.load(open('runtime/sumo_metrics.json')); print('Vehículos activos:', data['sumo']['active_vehicles'])"
```

### Monitorear en tiempo real
```bash
watch -n 0.5 'tail -5 runtime/sumo_metrics.json'
```

### Comparar calibración antes/después
```bash
diff runtime/calibration_sample.json runtime/calibration_sample.json.old
```

---

## 🔧 EDITAR CONFIGURACIÓN

### Ubicación
```
config/calibration.json
```

### Parámetros principales

**Escala de píxeles:**
```json
"pixels_per_meter": 40
```
*Si los vehículos están muy pequeños/grandes en SUMO, ajustar aquí*

**Filtros de confianza:**
```json
"min_confidence_by_type": {
  "car": 0.25,
  "bus": 0.55,
  "truck": 0.50,
  "motorcycle": 0.30,
  "bicycle": 0.30
}
```
*Aumentar si hay demasiados falsos positivos, bajar si hay falsas negativas*

**Control del semáforo:**
```json
"tls_id": "766908551",
"green_phases": [0, 2]
```
*ID y fases se obtienen de la red SUMO (sim/*.net.xml)*

---

## 🐛 TROUBLESHOOTING RÁPIDO

### "No pude leer http://192.168.18.47:5000/detections"
```bash
# Verificar si PC 1 está corriendo
curl -s http://192.168.18.47:5000/health | jq .

# Usar mock local si está caída
python3 src/mock_detections_server.py &
python3 src/traci_middleware.py --endpoint http://127.0.0.1:5001/detections
```

### "SUMO no encontrado"
```bash
# Instalar SUMO
sudo apt update && sudo apt install -y sumo sumo-tools sumo-doc

# Verificar
which sumo
sumo --version
```

### "Velocidades parecen incorrectas"
```bash
# Probar modo alternativo
python3 src/traci_middleware.py --speed-unit px_per_frame

# O ajustar calibración
# Editar: config/calibration.json → "pixels_per_meter"
```

### "Muchos vehículos rechazados"
```bash
# Ver qué se está filtrando
python3 src/check_calibration.py --samples 10

# Buscar líneas con "skipped"
# Ajustar umbrales en config/calibration.json
```

### "Los vehículos saltan o se teleportan"
```bash
# Normalmente ocurre si hay cambio de ruta
# Solución: activar sync exacto (lento)
python3 src/traci_middleware.py --sync-position

# O ajustar delta mínimo de movimiento
python3 src/traci_middleware.py --route-min-delta-px 20
```

---

## 📈 FLUJO DE TRABAJO TÍPICO

```bash
# 1. Verificar calibración actual
python3 src/check_calibration.py --samples 5

# 2. Si velocidades/posiciones ven mal, editar config/calibration.json
nano config/calibration.json

# 3. Re-validar con check_calibration
python3 src/check_calibration.py --samples 5

# 4. Una vez satisfecho, ejecutar middleware
python3 src/traci_middleware.py

# 5. Observar en SUMO:
#    - Posiciones correctas ✓
#    - Movimiento suave ✓
#    - Semáforo adapta según congestion ✓

# 6. Revisar métricas
tail -50 runtime/sumo_metrics.json | python3 -m json.tool
```

---

## 📞 ARCHIVOS IMPORTANTES

| Archivo | Propósito |
|---------|-----------|
| `src/traci_middleware.py` | Middleware principal |
| `src/check_calibration.py` | Validar calibración |
| `config/calibration.json` | Configuración (EDITAR AQUÍ) |
| `runtime/sumo_metrics.json` | Salida de métricas |
| `runtime/calibration_sample.json` | Última muestra de calibración |
| `sim/intersection.sumocfg` | Config SUMO |

---

## 🎯 ATAJOS ÚTILES

```bash
# Ver todos los parámetros disponibles
python3 src/traci_middleware.py --help

# Ver calibración cargada
python3 -c "import json; print(json.dumps(json.load(open('config/calibration.json')), indent=2))"

# Limpiar archivos de runtime
rm runtime/*.json

# Ver logs sin ruido
python3 src/traci_middleware.py 2>&1 | grep -E "INFO|ERROR|WARN"
```

---

**Última actualización**: 17/05/2026  
**Calibración status**: ✅ COMPLETA
