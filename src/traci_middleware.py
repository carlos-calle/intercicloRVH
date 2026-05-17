#!/usr/bin/env python3
"""Dev B middleware: Traffic Gemelo detections API -> SUMO via TraCI."""

from __future__ import annotations

import argparse
import itertools
import json
import re
import time
from pathlib import Path
from typing import Any

import requests
import traci
from sumolib import checkBinary


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENDPOINT = "http://192.168.18.47:5000/detections"
DEFAULT_SUMO_CONFIG = ROOT / "sim" / "intersection.sumocfg"
DEFAULT_METRICS_FILE = ROOT / "runtime" / "sumo_metrics.json"
DEFAULT_CALIBRATION_FILE = ROOT / "config" / "calibration.json"

DEFAULT_TLS_ID = "766908551"
ROUTES = ("west_east", "east_west", "south_north", "north_south")
DEFAULT_GREEN_PHASES = (0, 2)

# Estado de seguimiento del semáforo — evita resetear setPhaseDuration en cada poll
_tls_last_phase: int = -1
_tls_last_congestion_label: str = ""

SUMO_TYPES = {
    "car": "car",
    "bus": "bus",
    "truck": "truck",
    "motorcycle": "motorcycle",
    "bicycle": "bicycle",
}

TYPE_ALIASES = {
    "auto": "car",
    "automobile": "car",
    "carro": "car",
    "suv": "car",
    "van": "car",
    "pickup": "truck",
    "lorry": "truck",
    "moto": "motorcycle",
    "motorbike": "motorcycle",
    "bike": "bicycle",
}

DEFAULT_MIN_CONFIDENCE_BY_TYPE = {
    "car": 0.25,
    "bus": 0.55,
    "truck": 0.50,
    "motorcycle": 0.30,
    "bicycle": 0.30,
}

TYPE_DEFAULT_SPEED_MS = {
    "car": 8.0,
    "bus": 5.5,
    "truck": 5.5,
    "motorcycle": 9.0,
    "bicycle": 3.0,
}

TYPE_MAX_SPEED_MS = {
    "car": 13.9,
    "bus": 11.1,
    "truck": 11.1,
    "motorcycle": 15.0,
    "bicycle": 5.5,
}

TYPE_COLORS = {
    # Colors per PDF Table 1 (Cuadro 1): car=Verde, truck=Cian, bus=Azul, motorcycle=Magenta, bicycle=Naranja.
    "car": (0, 255, 0, 255),
    "bus": (0, 0, 255, 255),
    "truck": (0, 255, 255, 255),
    "motorcycle": (255, 0, 255, 255),
    "bicycle": (255, 165, 0, 255),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Poll /detections from PC1 and synchronize vehicles/semaphore behavior in SUMO."
    )
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="Traffic Gemelo /detections URL.")
    parser.add_argument("--sumo-config", default=str(DEFAULT_SUMO_CONFIG), help="SUMO .sumocfg path.")
    parser.add_argument("--nogui", action="store_true", help="Run SUMO without the GUI.")
    parser.add_argument("--poll-interval", type=float, default=0.2, help="Seconds between API polls.")
    parser.add_argument("--step-length", type=float, default=0.2, help="SUMO simulation step length.")
    parser.add_argument("--traci-port", type=int, default=8813, help="Local TCP port used by TraCI.")
    parser.add_argument("--duration", type=float, default=0.0, help="Simulation seconds. 0 means forever.")
    parser.add_argument("--calibration", default=str(DEFAULT_CALIBRATION_FILE), help="Calibration JSON file.")
    parser.add_argument("--frame-width", type=float, default=None, help="Detector frame width in pixels.")
    parser.add_argument("--frame-height", type=float, default=None, help="Detector frame height in pixels.")
    parser.add_argument("--pixels-per-meter", type=float, default=None, help="Calibration value from video.")
    parser.add_argument("--detector-fps", type=float, default=None, help="FPS used by the detector pipeline.")
    parser.add_argument(
        "--speed-unit",
        choices=("px_per_second", "px_per_frame"),
        default=None,
        help="How to interpret vehicles[].speed_px from the API.",
    )
    parser.add_argument("--origin-x", type=float, default=None, help="SUMO x origin for optional position sync.")
    parser.add_argument("--origin-y", type=float, default=None, help="SUMO y origin for optional position sync.")
    parser.add_argument("--tls-id", default=None, help="SUMO traffic light id controlled by the middleware.")
    parser.add_argument(
        "--sync-position",
        action="store_true",
        help="Use traci.vehicle.moveToXY with calibrated bbox centers. Requires calibration.",
    )
    parser.add_argument("--track-timeout", type=float, default=3.0, help="Seconds before a missing camera track is stale.")
    parser.add_argument("--min-confidence", type=float, default=None, help="Global confidence threshold for detections.")
    parser.add_argument("--max-add-per-poll", type=int, default=12, help="Safety cap for new vehicles per poll.")
    parser.add_argument(
        "--route-mode",
        choices=("motion", "bbox"),
        default=None,
        help="How to infer SUMO routes when the detector does not send edge/route hints.",
    )
    parser.add_argument(
        "--route-warmup-observations",
        type=int,
        default=None,
        help="Accepted observations to wait before falling back to bbox route inference.",
    )
    parser.add_argument(
        "--route-min-delta-px",
        type=float,
        default=None,
        help="Minimum track displacement in pixels needed to infer a route from motion.",
    )
    parser.add_argument("--metrics-file", default=str(DEFAULT_METRICS_FILE), help="Where to write SUMO metrics JSON.")
    parser.add_argument("--no-realtime", action="store_true", help="Do not pace SUMO to wall-clock time.")
    parser.add_argument(
        "--no-homography",
        action="store_true",
        help="Ignore homography_matrix from the API payload and use px/m linear conversion instead.",
    )
    parser.add_argument(
        "--route-min-delta-m",
        type=float,
        default=None,
        help="Minimum displacement in world units to accept a homography-based route inference.",
    )
    return apply_calibration(parser.parse_args())


def load_calibration(path: str | Path) -> dict[str, Any]:
    calibration_path = Path(path)
    defaults: dict[str, Any] = {
        "frame_width": 1920.0,
        "frame_height": 1080.0,
        "pixels_per_meter": 40.0,
        "detector_fps": 16.0,
        "speed_unit": "px_per_second",
        "origin_x": 0.0,
        "origin_y": 0.0,
        "min_confidence_by_type": DEFAULT_MIN_CONFIDENCE_BY_TYPE,
        "route_mode": "motion",
        "route_warmup_observations": 8,
        "route_min_delta_px": 30.0,
        "tls_id": DEFAULT_TLS_ID,
        "green_phases": list(DEFAULT_GREEN_PHASES),
    }

    if not calibration_path.exists():
        return defaults

    try:
        loaded = json.loads(calibration_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[WARN] No pude leer calibracion {calibration_path}: {exc}")
        return defaults

    if not isinstance(loaded, dict):
        print(f"[WARN] Calibracion {calibration_path} no es un objeto JSON.")
        return defaults

    return {**defaults, **loaded}


def apply_calibration(args: argparse.Namespace) -> argparse.Namespace:
    calibration = load_calibration(args.calibration)
    args.frame_width = float(args.frame_width if args.frame_width is not None else calibration["frame_width"])
    args.frame_height = float(args.frame_height if args.frame_height is not None else calibration["frame_height"])
    args.pixels_per_meter = float(
        args.pixels_per_meter if args.pixels_per_meter is not None else calibration["pixels_per_meter"]
    )
    args.detector_fps = float(args.detector_fps if args.detector_fps is not None else calibration["detector_fps"])
    args.speed_unit = args.speed_unit or str(calibration["speed_unit"])
    args.origin_x = float(args.origin_x if args.origin_x is not None else calibration["origin_x"])
    args.origin_y = float(args.origin_y if args.origin_y is not None else calibration["origin_y"])
    args.tls_id = str(args.tls_id if args.tls_id is not None else calibration.get("tls_id", DEFAULT_TLS_ID))
    green_phases = calibration.get("green_phases", list(DEFAULT_GREEN_PHASES))
    if not isinstance(green_phases, list) or not green_phases:
        green_phases = list(DEFAULT_GREEN_PHASES)
    args.green_phases = tuple(int(phase) for phase in green_phases)
    route_mode = getattr(args, "route_mode", None) or str(calibration.get("route_mode", "motion"))
    if route_mode not in ("motion", "bbox"):
        print(f"[WARN] route_mode invalido '{route_mode}', usando 'motion'.")
        route_mode = "motion"
    args.route_mode = route_mode
    route_warmup_arg = getattr(args, "route_warmup_observations", None)
    args.route_warmup_observations = max(
        1, int(route_warmup_arg if route_warmup_arg is not None else calibration.get("route_warmup_observations", 8))
    )
    route_delta_arg = getattr(args, "route_min_delta_px", None)
    args.route_min_delta_px = max(
        1.0, float(route_delta_arg if route_delta_arg is not None else calibration.get("route_min_delta_px", 30.0))
    )
    confidence_by_type = calibration.get("min_confidence_by_type", DEFAULT_MIN_CONFIDENCE_BY_TYPE)
    if not isinstance(confidence_by_type, dict):
        confidence_by_type = DEFAULT_MIN_CONFIDENCE_BY_TYPE
    args.min_confidence_by_type = {
        **DEFAULT_MIN_CONFIDENCE_BY_TYPE,
        **{str(key).lower(): float(value) for key, value in confidence_by_type.items()},
    }
    # Homography support
    args.use_homography = not bool(getattr(args, "no_homography", False))
    if not args.use_homography:
        # Allow calibration.json to set use_homography: false
        args.use_homography = bool(calibration.get("use_homography", True)) and args.use_homography
    else:
        args.use_homography = bool(calibration.get("use_homography", True))
    route_delta_m_arg = getattr(args, "route_min_delta_m", None)
    args.route_min_delta_m = max(
        0.001,
        float(route_delta_m_arg if route_delta_m_arg is not None else calibration.get("route_min_delta_m", 0.75)),
    )
    return args


def fetch_json(url: str, timeout: float = 1.0) -> dict[str, Any] | None:
    try:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        print(f"[WARN] No pude leer {url}: {exc}")
        return None
    except ValueError as exc:
        print(f"[WARN] Respuesta JSON invalida desde {url}: {exc}")
        return None

    if not isinstance(payload, dict):
        print(f"[WARN] {url} no devolvio un objeto JSON.")
        return None
    return payload


def sanitize_id(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value))


def normalize_vehicle_type(value: Any) -> str:
    vehicle_type = str(value or "car").lower()
    return TYPE_ALIASES.get(vehicle_type, vehicle_type)


def physical_identity(vehicle: dict[str, Any]) -> tuple[str, str, str]:
    vehicle_type = normalize_vehicle_type(vehicle.get("type", "car"))
    raw_id = vehicle.get("id")
    if raw_id is None or raw_id == "":
        center = bbox_center(vehicle)
        raw_id = f"anon_{round(center[0])}_{round(center[1])}" if center is not None else "anon"
    physical_id = sanitize_id(raw_id)
    return vehicle_type, physical_id, f"{vehicle_type}:{physical_id}"


def confidence_value(vehicle: dict[str, Any]) -> float:
    try:
        return float(vehicle.get("confidence", 1.0))
    except (TypeError, ValueError):
        return 1.0


def should_accept_detection(vehicle: dict[str, Any], args: argparse.Namespace) -> tuple[bool, str]:
    vehicle_type = normalize_vehicle_type(vehicle.get("type", "car"))
    if vehicle_type not in SUMO_TYPES:
        return False, f"tipo_no_soportado:{vehicle_type}"

    threshold = args.min_confidence
    if threshold is None:
        threshold = args.min_confidence_by_type.get(vehicle_type, 0.25)

    confidence = confidence_value(vehicle)
    if confidence < threshold:
        return False, f"confianza_baja:{vehicle_type}:{confidence:.3f}<{threshold:.3f}"

    if bbox_center(vehicle) is None:
        return False, "bbox_invalido"

    return True, "ok"


def bbox_center(vehicle: dict[str, Any]) -> tuple[float, float] | None:
    bbox = vehicle.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(coord) for coord in bbox)
    except (TypeError, ValueError):
        return None
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0


def pixel_to_sumo(
    center_x_px: float,
    center_y_px: float,
    *,
    frame_height: float,
    pixels_per_meter: float,
    origin_x: float,
    origin_y: float,
) -> tuple[float, float]:
    world_x = origin_x + (center_x_px / pixels_per_meter)
    world_y = origin_y + ((frame_height - center_y_px) / pixels_per_meter)
    return world_x, world_y


# ---------------------------------------------------------------------------
# Homography support
# ---------------------------------------------------------------------------

def validate_homography_matrix(H: Any) -> bool:
    """Return True if H is a well-formed 3×3 homography matrix (list[list[float]])."""
    try:
        if not isinstance(H, list) or len(H) != 3:
            return False
        for row in H:
            if not isinstance(row, list) or len(row) != 3:
                return False
            for val in row:
                float(val)
        return True
    except (TypeError, ValueError):
        return False


def apply_homography(cx_px: float, cy_px: float, H: list[list[float]]) -> tuple[float, float] | None:
    """Project image pixel (cx_px, cy_px) to world coordinates via 3×3 projective matrix H.

    Computes: [X, Y, W]^T = H · [cx_px, cy_px, 1]^T,  result = (X/W, Y/W).
    Returns None when the denominator is near-zero (degenerate projection).
    """
    try:
        denom = H[2][0] * cx_px + H[2][1] * cy_px + H[2][2]
        if abs(denom) < 0.05:
            return None
        world_x = (H[0][0] * cx_px + H[0][1] * cy_px + H[0][2]) / denom
        world_y = (H[1][0] * cx_px + H[1][1] * cy_px + H[1][2]) / denom
        return world_x, world_y
    except (TypeError, IndexError, ValueError):
        return None


def extract_homography(payload: dict[str, Any]) -> list[list[float]] | None:
    """Return the validated homography_matrix from the API payload, or None."""
    H = payload.get("homography_matrix")
    if H is None:
        return None
    if not validate_homography_matrix(H):
        print("[WARN] homography_matrix en el payload es invalido; ignorado.")
        return None
    return H


def route_from_bbox(vehicle: dict[str, Any], frame_width: float, frame_height: float, fallback: str) -> str:
    center = bbox_center(vehicle)
    if center is None:
        return fallback

    cx, cy = center
    if cx < frame_width * 0.33:
        return "west_east"
    if cx > frame_width * 0.66:
        return "east_west"
    if cy < frame_height * 0.50:
        return "north_south"
    return "south_north"


def append_track_observation(
    track_history: dict[str, list[tuple[float, float, float]]],
    track_key: str,
    vehicle: dict[str, Any],
    now_wall: float,
    limit: int = 8,
    world_pos: tuple[float, float] | None = None,
) -> None:
    """Append a position observation for *track_key*.

    If *world_pos* is provided (homography-projected coordinates), it is stored
    instead of the raw pixel centre.  Caller is responsible for tracking which
    coordinate space is in use (see *track_coord_type* in run()).
    """
    if world_pos is not None:
        pos_x, pos_y = world_pos
    else:
        center = bbox_center(vehicle)
        if center is None:
            return
        pos_x, pos_y = center
    history = track_history.setdefault(track_key, [])
    history.append((now_wall, pos_x, pos_y))
    if len(history) > limit:
        del history[:-limit]


def route_from_delta(dx: float, dy: float, min_delta_px: float) -> str | None:
    if abs(dx) < min_delta_px and abs(dy) < min_delta_px:
        return None
    if abs(dx) >= abs(dy):
        return "west_east" if dx > 0 else "east_west"
    return "north_south" if dy > 0 else "south_north"


def route_from_track_history(
    track_history: dict[str, list[tuple[float, float, float]]],
    track_key: str,
    args: argparse.Namespace,
    min_delta_override: float | None = None,
) -> tuple[str | None, str]:
    """Infer a route from accumulated track observations.

    *min_delta_override* replaces args.route_min_delta_px when provided
    (used when track_history holds world coordinates instead of pixels).
    """
    min_delta = min_delta_override if min_delta_override is not None else args.route_min_delta_px
    history = track_history.get(track_key, [])
    if len(history) < 2:
        return None, f"esperando_movimiento:{len(history)}/{args.route_warmup_observations}"

    first = history[0]
    last = history[-1]
    dx = last[1] - first[1]
    dy = last[2] - first[2]
    route_id = route_from_delta(dx, dy, min_delta)
    if route_id is not None:
        return route_id, f"movimiento:{round(dx, 4)},{round(dy, 4)}"

    if len(history) < args.route_warmup_observations:
        return None, f"esperando_movimiento:{len(history)}/{args.route_warmup_observations}"
    return None, f"movimiento_insuficiente:{round(dx, 4)},{round(dy, 4)}"


def infer_route_for_track(
    vehicle: dict[str, Any],
    args: argparse.Namespace,
    route_cycle: itertools.cycle[str],
    track_history: dict[str, list[tuple[float, float, float]]],
    track_key: str,
    min_delta_override: float | None = None,
) -> tuple[str | None, str]:
    fallback_route = route_from_bbox(vehicle, args.frame_width, args.frame_height, next(route_cycle))
    if args.route_mode == "bbox":
        return fallback_route, "bbox"

    motion_route, reason = route_from_track_history(track_history, track_key, args, min_delta_override)
    if motion_route is not None:
        return motion_route, reason

    if reason.startswith("esperando_movimiento"):
        return None, reason

    return fallback_route, f"bbox_por_{reason}"


def speed_px_to_ms(vehicle: dict[str, Any], vehicle_type: str, args: argparse.Namespace) -> float:
    default = TYPE_DEFAULT_SPEED_MS.get(vehicle_type, 7.0)
    try:
        speed_px = float(vehicle.get("speed_px", 0.0))
    except (TypeError, ValueError):
        return default

    if speed_px <= 0 or args.pixels_per_meter <= 0:
        return default

    if args.speed_unit == "px_per_frame":
        speed_ms = (speed_px * args.detector_fps) / args.pixels_per_meter
    else:
        speed_ms = speed_px / args.pixels_per_meter

    max_speed = TYPE_MAX_SPEED_MS.get(vehicle_type, 13.9)
    return max(0.5, min(speed_ms, max_speed))


def apply_congestion_control(payload: dict[str, Any], args: argparse.Namespace) -> str:
    global _tls_last_phase, _tls_last_congestion_label

    congestion = str(payload.get("congestion", "LOW")).upper()
    total = int(payload.get("total", 0) or 0)

    try:
        phase = traci.trafficlight.getPhase(args.tls_id)
        sim_time = traci.simulation.getTime()
    except traci.TraCIException as exc:
        print(f"[WARN] No se pudo controlar semaforo {args.tls_id}: {exc}")
        return "tl_unavailable"

    # Modo CRITICAL: forzar fase verde de mayor prioridad y extender duración.
    # setPhaseDuration se llama repetidamente en este modo para mantener la emergencia.
    if congestion == "CRITICAL" or total >= 13:
        target_phase = args.green_phases[int(sim_time // 20) % len(args.green_phases)]
        if phase not in (target_phase, target_phase + 1):
            traci.trafficlight.setPhase(args.tls_id, target_phase)
            phase = target_phase
        traci.trafficlight.setPhaseDuration(args.tls_id, 45)
        _tls_last_phase = phase
        _tls_last_congestion_label = "tl_emergency"
        return "tl_emergency"

    # Determinar la duración objetivo según congestión
    if congestion == "HIGH" or total >= 8:
        target_duration = 35
        label = "tl_adaptive"
    elif congestion == "MEDIUM" or total >= 4:
        target_duration = 25
        label = "tl_normal"
    else:
        target_duration = 18
        label = "tl_green_wave"

    # Ajustar la duración SOLO al entrar en una nueva fase verde.
    # Antes se ajustaba también cuando cambiaba el label de congestión,
    # pero eso provoca que oscilaciones de ±1 vehículo alrededor del
    # umbral 8 (MEDIUM↔HIGH) reinicien el cronómetro cada 0.2 s y el
    # semáforo nunca avance de fase.
    if phase in args.green_phases:
        if phase != _tls_last_phase:
            traci.trafficlight.setPhaseDuration(args.tls_id, target_duration)
            _tls_last_phase = phase
            _tls_last_congestion_label = label
    else:
        # Fase amarilla: registrar para detectar el próximo cambio a verde
        _tls_last_phase = phase

    return label


def add_or_update_vehicle(
    vehicle: dict[str, Any],
    args: argparse.Namespace,
    route_id: str | None,
    track_to_sumo: dict[str, str],
    generation_by_track: dict[str, int],
    track_key: str,
) -> tuple[str | None, bool]:
    physical_type, physical_id, _ = physical_identity(vehicle)
    sumo_type = SUMO_TYPES.get(physical_type, "car")

    speed_ms = speed_px_to_ms(vehicle, sumo_type, args)
    active_ids = set(traci.vehicle.getIDList())
    loaded_ids = set(traci.simulation.getLoadedIDList())
    veh_id = track_to_sumo.get(track_key)

    if veh_id in active_ids:
        # No sobreescribir la velocidad: dejar que el car-following de SUMO
        # gestione el frenado en semáforo rojo y la aceleración en verde.
        # setSpeed(speed_ms) congelaría el vehículo si la cámara lo ve frenando.
        traci.vehicle.setSpeed(veh_id, -1)  # -1 = restaurar modelo interno
        maybe_sync_position(veh_id, vehicle, args)
        return veh_id, False

    if veh_id in loaded_ids:
        return veh_id, False

    if veh_id is not None:
        # The camera track is still visible, so do not spawn a second SUMO vehicle
        # even if the first one has already left its short route.
        return veh_id, False

    if route_id is None:
        return None, False

    generation = generation_by_track.get(track_key, 0) + 1
    generation_by_track[track_key] = generation
    veh_id = f"real_{sumo_type}_{physical_id}_{generation}"

    try:
        traci.vehicle.add(
            vehID=veh_id,
            routeID=route_id,
            typeID=sumo_type,
            depart="now",
            departLane="best",
            departPos="base",
            departSpeed=f"{speed_ms:.2f}",
        )
        traci.vehicle.setColor(veh_id, TYPE_COLORS.get(sumo_type, (255, 255, 255, 255)))
        track_to_sumo[track_key] = veh_id
        maybe_sync_position(veh_id, vehicle, args)
    except traci.TraCIException as exc:
        print(f"[WARN] No pude sincronizar {veh_id} en ruta {route_id}: {exc}")
        return None, False

    return veh_id, True


def maybe_sync_position(veh_id: str, vehicle: dict[str, Any], args: argparse.Namespace) -> None:
    if not args.sync_position:
        return

    center = bbox_center(vehicle)
    if center is None:
        return

    sumo_x, sumo_y = pixel_to_sumo(
        center[0],
        center[1],
        frame_height=args.frame_height,
        pixels_per_meter=args.pixels_per_meter,
        origin_x=args.origin_x,
        origin_y=args.origin_y,
    )
    try:
        traci.vehicle.moveToXY(veh_id, "", 0, sumo_x, sumo_y, angle=traci.constants.INVALID_DOUBLE_VALUE, keepRoute=2)
    except traci.TraCIException as exc:
        print(f"[WARN] moveToXY fallo para {veh_id}: {exc}")


def calibrated_vehicle_snapshot(
    payload: dict[str, Any],
    args: argparse.Namespace,
    track_history: dict[str, list[tuple[float, float, float]]] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    vehicles = payload.get("vehicles", [])
    if not isinstance(vehicles, list):
        return []

    snapshot = []
    for vehicle in vehicles[:limit]:
        if not isinstance(vehicle, dict):
            continue
        center = bbox_center(vehicle)
        vehicle_type, _, track_key = physical_identity(vehicle)
        sumo_type = SUMO_TYPES.get(vehicle_type, "car")
        try:
            speed_px = float(vehicle.get("speed_px", 0.0))
        except (TypeError, ValueError):
            speed_px = 0.0
        try:
            confidence = float(vehicle.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        converted: dict[str, Any] = {
            "id": vehicle.get("id"),
            "type": vehicle_type,
            "confidence": round(confidence, 3),
            "speed_px": round(speed_px, 3),
            "speed_ms": round(speed_px_to_ms(vehicle, sumo_type, args), 3),
        }
        if center is not None:
            x_m, y_m = pixel_to_sumo(
                center[0],
                center[1],
                frame_height=args.frame_height,
                pixels_per_meter=args.pixels_per_meter,
                origin_x=args.origin_x,
                origin_y=args.origin_y,
            )
            converted.update(
                {
                    "center_px": [round(center[0], 2), round(center[1], 2)],
                    "sumo_xy_m": [round(x_m, 3), round(y_m, 3)],
                    "route_guess_bbox": route_from_bbox(vehicle, args.frame_width, args.frame_height, "unknown"),
                }
            )
            if track_history is not None:
                # Usar el umbral en metros cuando track_history almacena coords
                # del mundo (homografía), para que el snapshot sea consistente
                # con la inferencia real de rutas.
                snap_delta = args.route_min_delta_m if getattr(args, "use_homography", False) else None
                motion_route, reason = route_from_track_history(track_history, track_key, args, snap_delta)
                converted.update(
                    {
                        "track_observations": len(track_history.get(track_key, [])),
                        "route_guess_motion": motion_route,
                        "route_reason": reason,
                    }
                )
        snapshot.append(converted)
    return snapshot


def collect_sumo_metrics(
    payload: dict[str, Any],
    injected: int,
    skipped: dict[str, int],
    route_sources: dict[str, int],
    tls_program: str,
    args: argparse.Namespace,
    track_history: dict[str, list[tuple[float, float, float]]],
) -> dict[str, Any]:
    active_ids = traci.vehicle.getIDList()
    speeds = [traci.vehicle.getSpeed(veh_id) for veh_id in active_ids]
    waiting = [traci.vehicle.getWaitingTime(veh_id) for veh_id in active_ids]

    return {
        "timestamp": time.time(),
        "sim_time": traci.simulation.getTime(),
        "calibration": {
            "file": str(Path(args.calibration)),
            "frame_width": args.frame_width,
            "frame_height": args.frame_height,
            "pixels_per_meter": args.pixels_per_meter,
            "detector_fps": args.detector_fps,
            "speed_unit": args.speed_unit,
            "origin_x": args.origin_x,
            "origin_y": args.origin_y,
            "use_homography": args.use_homography,
            "route_min_delta_m": args.route_min_delta_m,
            "homography_active": extract_homography(payload) is not None and args.use_homography,
            "sync_position": args.sync_position,
            "min_confidence": args.min_confidence,
            "min_confidence_by_type": args.min_confidence_by_type,
            "route_mode": args.route_mode,
            "route_warmup_observations": args.route_warmup_observations,
            "route_min_delta_px": args.route_min_delta_px,
            "tls_id": args.tls_id,
            "green_phases": list(args.green_phases),
        },
        "source": {
            "status_stream": payload.get("status_stream"),
            "total": payload.get("total", 0),
            "density": payload.get("density", 0),
            "congestion": payload.get("congestion", "UNKNOWN"),
            "counts": payload.get("counts", {}),
        },
        "sumo": {
            "active_vehicles": len(active_ids),
            "loaded_pending": len(traci.simulation.getLoadedIDList()),
            "arrived_this_step": len(traci.simulation.getArrivedIDList()),
            "mean_speed_ms": round(sum(speeds) / len(speeds), 3) if speeds else 0.0,
            "mean_waiting_s": round(sum(waiting) / len(waiting), 3) if waiting else 0.0,
            "tls_id": args.tls_id,
            "tls_phase": traci.trafficlight.getPhase(args.tls_id),
            "tls_program": tls_program,
            "injected_this_poll": injected,
            "skipped_this_poll": skipped,
            "route_sources_this_poll": route_sources,
        },
        "calibrated_vehicles": calibrated_vehicle_snapshot(payload, args, track_history),
    }


def write_metrics(path: Path, metrics: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")


def print_status(metrics: dict[str, Any]) -> None:
    source = metrics["source"]
    sumo = metrics["sumo"]
    print(
        "[SUMO] "
        f"api_total={source['total']} density={source['density']} congestion={source['congestion']} "
        f"tls={sumo['tls_program']} injected={sumo['injected_this_poll']} "
        f"skipped={sumo['skipped_this_poll']} "
        f"routes={sumo['route_sources_this_poll']} "
        f"active={sumo['active_vehicles']} pending={sumo['loaded_pending']} "
        f"mean_speed={sumo['mean_speed_ms']}m/s"
    )


def run() -> None:
    args = parse_args()
    sumo_binary = checkBinary("sumo" if args.nogui else "sumo-gui")
    sumo_cmd = [sumo_binary, "-c", args.sumo_config, "--step-length", str(args.step_length)]
    if not args.nogui:
        sumo_cmd.append("--start")

    route_cycle = itertools.cycle(ROUTES)
    track_to_sumo: dict[str, str] = {}
    generation_by_track: dict[str, int] = {}
    last_seen_by_track: dict[str, float] = {}
    track_history: dict[str, list[tuple[float, float, float]]] = {}
    track_coord_type: dict[str, str] = {}  # "world" | "px" — guards against mixed-unit history
    metrics_file = Path(args.metrics_file)
    last_poll_wall = 0.0

    print(f"[INFO] Dev B TraCI middleware")
    print(f"[INFO] SUMO: {' '.join(sumo_cmd)}")
    print(f"[INFO] API: {args.endpoint}")
    print(
        "[INFO] Calibration: "
        f"{args.pixels_per_meter}px/m, frame={args.frame_width}x{args.frame_height}, "
        f"speed_unit={args.speed_unit}, sync_position={args.sync_position}"
    )
    print(f"[INFO] Homography: use_homography={args.use_homography}, route_min_delta_m={args.route_min_delta_m}")
    print(f"[INFO] Confidence filters: {args.min_confidence_by_type}")
    print(f"[INFO] Traffic light: id={args.tls_id}, green_phases={args.green_phases}")
    print(
        "[INFO] Route inference: "
        f"mode={args.route_mode}, warmup={args.route_warmup_observations}, "
        f"min_delta_px={args.route_min_delta_px} / min_delta_m={args.route_min_delta_m}"
    )
    print(f"[INFO] Metrics: {metrics_file}")

    traci.start(sumo_cmd, port=args.traci_port)

    try:
        while args.duration <= 0 or traci.simulation.getTime() < args.duration:
            step_started = time.monotonic()
            now_wall = time.monotonic()

            if now_wall - last_poll_wall >= args.poll_interval:
                payload = fetch_json(args.endpoint)
                last_poll_wall = now_wall
                if payload:
                    tls_program = apply_congestion_control(payload, args)
                    vehicles = payload.get("vehicles", [])
                    injected = 0
                    skipped: dict[str, int] = {}
                    route_sources: dict[str, int] = {}

                    # Extract homography matrix once per poll (shared across all vehicles).
                    homography = extract_homography(payload) if args.use_homography else None
                    using_world = homography is not None

                    if isinstance(vehicles, list):
                        for vehicle in vehicles:
                            if not isinstance(vehicle, dict):
                                continue
                            accepted, reason = should_accept_detection(vehicle, args)
                            if not accepted:
                                skipped[reason] = skipped.get(reason, 0) + 1
                                continue

                            _, _, track_key = physical_identity(vehicle)
                            last_seen_by_track[track_key] = now_wall

                            # Compute world position from homography when available.
                            world_pos: tuple[float, float] | None = None
                            if using_world:
                                center = bbox_center(vehicle)
                                if center is not None:
                                    world_pos = apply_homography(center[0], center[1], homography)  # type: ignore[arg-type]

                            # Guard against mixed-unit history if homography availability changes.
                            current_coord = "world" if world_pos is not None else "px"
                            if track_key in track_coord_type and track_coord_type[track_key] != current_coord:
                                track_history.pop(track_key, None)
                            track_coord_type[track_key] = current_coord

                            append_track_observation(track_history, track_key, vehicle, now_wall, world_pos=world_pos)

                            if injected >= args.max_add_per_poll and track_key not in track_to_sumo:
                                continue

                            min_delta = args.route_min_delta_m if using_world else None
                            route_id, route_reason = infer_route_for_track(
                                vehicle, args, route_cycle, track_history, track_key, min_delta_override=min_delta
                            )
                            if route_id is None and track_key not in track_to_sumo:
                                skipped[route_reason] = skipped.get(route_reason, 0) + 1
                                continue
                            route_sources[route_reason] = route_sources.get(route_reason, 0) + 1

                            _, created = add_or_update_vehicle(
                                vehicle, args, route_id, track_to_sumo, generation_by_track, track_key
                            )
                            if created:
                                injected += 1

                    stale_before = now_wall - args.track_timeout

                    # Eliminar de SUMO SOLO los vehículos que nunca se movieron
                    # (falsos positivos atascados en departPos). A los que ya están
                    # circulando o esperando en el semáforo los dejamos completar
                    # su ruta -- SUMO los retira solo al llegar al final del edge.
                    # Antes eliminábamos a todos los stale, lo que mataba vehículos
                    # detenidos en rojo cuyo track se perdía momentáneamente o que
                    # cambiaba de ID al reiniciar el video en loop.
                    stale_tracks = {t for t, seen in last_seen_by_track.items() if seen < stale_before}
                    # Tracks de vehículos que dejamos vivos en SUMO (ya se movieron).
                    # Su entrada en track_to_sumo se conserva para que, si el tracker
                    # reasigna el mismo ID, no se cree un vehículo duplicado.
                    preserved_tracks: set[str] = set()
                    if stale_tracks:
                        active_ids = set(traci.vehicle.getIDList())
                        for stale_track in stale_tracks:
                            veh_id = track_to_sumo.get(stale_track)
                            if not veh_id or veh_id not in active_ids:
                                continue
                            try:
                                distance = traci.vehicle.getDistance(veh_id)
                            except traci.TraCIException:
                                continue
                            if distance < 1.0:
                                # Falso positivo: nunca avanzó → eliminar de SUMO
                                try:
                                    traci.vehicle.remove(veh_id)
                                except traci.TraCIException:
                                    pass
                            else:
                                # Ya está circulando o esperando en el semáforo.
                                # Conservar el mapeo para evitar duplicados si el
                                # tracker recupera el mismo ID.
                                preserved_tracks.add(stale_track)

                    last_seen_by_track = {
                        track: seen for track, seen in last_seen_by_track.items() if seen >= stale_before
                    }
                    # Limpiar track_to_sumo sólo para tracks sin vehículo activo.
                    # Los preserved_tracks mantienen su entrada hasta que SUMO
                    # retire el vehículo al completar la ruta.
                    track_to_sumo = {
                        track: veh_id for track, veh_id in track_to_sumo.items()
                        if track in last_seen_by_track or track in preserved_tracks
                    }
                    track_history = {
                        track: history for track, history in track_history.items() if track in last_seen_by_track
                    }
                    track_coord_type = {
                        track: coord for track, coord in track_coord_type.items() if track in last_seen_by_track
                    }

                    metrics = collect_sumo_metrics(payload, injected, skipped, route_sources, tls_program, args, track_history)
                    write_metrics(metrics_file, metrics)
                    print_status(metrics)

            traci.simulationStep()

            # Limpiar track_to_sumo para vehículos que ya completaron su ruta
            # y salieron de la red en este paso. Esto libera los preserved_tracks
            # y evita que bloqueen una futura inyección si el mismo ID vuelve.
            arrived_veh_ids = set(traci.simulation.getArrivedIDList())
            if arrived_veh_ids:
                track_to_sumo = {
                    t: v for t, v in track_to_sumo.items() if v not in arrived_veh_ids
                }

            if not args.no_realtime:
                elapsed = time.monotonic() - step_started
                time.sleep(max(0.0, args.step_length - elapsed))
    except KeyboardInterrupt:
        print("\n[INFO] Simulacion detenida por usuario.")
    finally:
        traci.close()


if __name__ == "__main__":
    run()
