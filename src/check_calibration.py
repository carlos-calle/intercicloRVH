#!/usr/bin/env python3
"""Check pixel-to-meter calibration against the live /detections endpoint."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from traci_middleware import (
    DEFAULT_CALIBRATION_FILE,
    DEFAULT_ENDPOINT,
    ROOT,
    SUMO_TYPES,
    append_track_observation,
    apply_calibration,
    apply_homography,
    bbox_center,
    extract_homography,
    fetch_json,
    pixel_to_sumo,
    physical_identity,
    route_from_bbox,
    route_from_track_history,
    speed_px_to_ms,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Print calibrated positions and speeds from /detections.")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="Traffic Gemelo /detections URL.")
    parser.add_argument("--calibration", default=str(DEFAULT_CALIBRATION_FILE), help="Calibration JSON file.")
    parser.add_argument("--samples", type=int, default=5, help="Number of API snapshots to read.")
    parser.add_argument("--interval", type=float, default=0.5, help="Seconds between samples.")
    parser.add_argument("--frame-width", type=float, default=None)
    parser.add_argument("--frame-height", type=float, default=None)
    parser.add_argument("--pixels-per-meter", type=float, default=None)
    parser.add_argument("--detector-fps", type=float, default=None)
    parser.add_argument("--speed-unit", choices=("px_per_second", "px_per_frame"), default=None)
    parser.add_argument("--origin-x", type=float, default=None)
    parser.add_argument("--origin-y", type=float, default=None)
    parser.add_argument("--output", default=str(ROOT / "runtime" / "calibration_sample.json"))
    parser.add_argument("--sync-position", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--tls-id", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--route-mode", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--route-warmup-observations", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--route-min-delta-px", type=float, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--min-confidence", type=float, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--no-homography", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--route-min-delta-m", type=float, default=None, help=argparse.SUPPRESS)
    return apply_calibration(parser.parse_args())


def convert_vehicle(
    vehicle: dict,
    args: argparse.Namespace,
    track_history: dict[str, list[tuple[float, float, float]]] | None = None,
    homography: list[list[float]] | None = None,
    track_coord_type: dict[str, str] | None = None,
) -> dict:
    vehicle_type = str(vehicle.get("type", "car")).lower()
    sumo_type = SUMO_TYPES.get(vehicle_type, "car")
    center = bbox_center(vehicle)
    result = {
        "id": vehicle.get("id"),
        "type": vehicle_type,
        "confidence": vehicle.get("confidence"),
        "speed_px": vehicle.get("speed_px"),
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
        result["center_px"] = [round(center[0], 2), round(center[1], 2)]
        result["sumo_xy_m"] = [round(x_m, 3), round(y_m, 3)]
        result["route_guess_bbox"] = route_from_bbox(vehicle, args.frame_width, args.frame_height, "unknown")

        # Show homography world position when available.
        if homography is not None and args.use_homography:
            world_pos = apply_homography(center[0], center[1], homography)
            result["homography_world_xy"] = (
                [round(world_pos[0], 4), round(world_pos[1], 4)] if world_pos is not None else None
            )

        if track_history is not None:
            _, _, track_key = physical_identity(vehicle)
            using_world = track_coord_type is not None and track_coord_type.get(track_key) == "world"
            min_delta_override = args.route_min_delta_m if using_world else None
            motion_route, reason = route_from_track_history(track_history, track_key, args, min_delta_override)
            result["track_observations"] = len(track_history.get(track_key, []))
            result["track_coord_type"] = track_coord_type.get(track_key) if track_coord_type else None
            result["route_guess_motion"] = motion_route
            result["route_reason"] = reason

    return result


def main() -> None:
    args = parse_args()
    snapshots = []
    track_history: dict[str, list[tuple[float, float, float]]] = {}
    track_coord_type: dict[str, str] = {}

    print(
        "Calibration: "
        f"{args.pixels_per_meter}px/m | frame={args.frame_width}x{args.frame_height} | "
        f"speed_unit={args.speed_unit} | use_homography={args.use_homography}"
    )

    for sample in range(1, args.samples + 1):
        payload = fetch_json(args.endpoint)
        if not payload:
            time.sleep(args.interval)
            continue

        homography = extract_homography(payload) if args.use_homography else None
        using_world = homography is not None

        vehicles = payload.get("vehicles", [])
        now_wall = time.monotonic()
        converted = []
        for vehicle in vehicles:
            if not isinstance(vehicle, dict):
                continue
            _, _, track_key = physical_identity(vehicle)

            world_pos = None
            if using_world:
                center = bbox_center(vehicle)
                if center is not None:
                    world_pos = apply_homography(center[0], center[1], homography)  # type: ignore[arg-type]

            current_coord = "world" if world_pos is not None else "px"
            if track_key in track_coord_type and track_coord_type[track_key] != current_coord:
                track_history.pop(track_key, None)
            track_coord_type[track_key] = current_coord

            append_track_observation(track_history, track_key, vehicle, now_wall, world_pos=world_pos)
            converted.append(convert_vehicle(vehicle, args, track_history, homography, track_coord_type))
        snapshot = {
            "timestamp": payload.get("timestamp"),
            "sample": sample,
            "current_map": payload.get("current_map"),
            "source": payload.get("source"),
            "status_stream": payload.get("status_stream"),
            "homography_active": homography is not None and args.use_homography,
            "total": payload.get("total"),
            "density": payload.get("density"),
            "congestion": payload.get("congestion"),
            "vehicles": converted,
        }
        snapshots.append(snapshot)

        print(
            f"\nSample {sample}: map={snapshot['current_map'] or '-'} "
            f"source={snapshot['source'] or '-'} total={snapshot['total']} "
            f"congestion={snapshot['congestion']} homography={snapshot['homography_active']}"
        )
        print("id    type        center_px          sumo_xy_m          speed_ms  route_motion  route_bbox")
        for vehicle in converted[:10]:
            print(
                f"{str(vehicle.get('id')):<5} "
                f"{vehicle.get('type', ''):<11} "
                f"{str(vehicle.get('center_px', '-')):<18} "
                f"{str(vehicle.get('sumo_xy_m', '-')):<18} "
                f"{vehicle.get('speed_ms', 0):<8} "
                f"{str(vehicle.get('route_guess_motion') or '-'):<13} "
                f"{vehicle.get('route_guess_bbox', '-')}"
            )

        time.sleep(args.interval)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(snapshots, indent=2), encoding="utf-8")
    print(f"\nWrote {output}")


if __name__ == "__main__":
    main()
