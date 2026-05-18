#!/usr/bin/env python3
"""Collect and summarize live Traffic Gemelo detections for calibration."""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import requests
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENDPOINT = "http://10.24.163.61:5000/detections"
DEFAULT_VIDEO_FEED = "http://10.24.163.61:5000/video_feed"
DEFAULT_OUTPUT = ROOT / "runtime" / "detection_samples.jsonl"
DEFAULT_SUMMARY = ROOT / "runtime" / "detection_analysis.json"
DEFAULT_FRAME = ROOT / "runtime" / "video_frame.jpg"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sample /detections and summarize calibration signals.")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--video-feed", default=DEFAULT_VIDEO_FEED)
    parser.add_argument("--duration", type=float, default=45.0)
    parser.add_argument("--interval", type=float, default=0.2)
    parser.add_argument("--input", default=None, help="Existing JSONL sample file to analyze without polling.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--summary", default=str(DEFAULT_SUMMARY))
    parser.add_argument("--frame", default=str(DEFAULT_FRAME))
    parser.add_argument("--movement-min-delta-px", type=float, default=30.0)
    parser.add_argument("--no-frame", action="store_true")
    return parser.parse_args()


def fetch_json(endpoint: str) -> dict[str, Any] | None:
    try:
        response = requests.get(endpoint, timeout=1.0)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        print(f"[WARN] endpoint: {exc}")
        return None
    return payload if isinstance(payload, dict) else None


def capture_mjpeg_frame(url: str, output: Path) -> tuple[int, int] | None:
    try:
        with requests.get(url, stream=True, timeout=5.0) as response:
            response.raise_for_status()
            data = bytearray()
            started = False
            for chunk in response.iter_content(chunk_size=4096):
                if not chunk:
                    continue
                data.extend(chunk)
                if not started:
                    start = data.find(b"\xff\xd8")
                    if start >= 0:
                        del data[:start]
                        started = True
                if started:
                    end = data.find(b"\xff\xd9")
                    if end >= 0:
                        jpg = bytes(data[: end + 2])
                        output.parent.mkdir(parents=True, exist_ok=True)
                        output.write_bytes(jpg)
                        with Image.open(output) as image:
                            return image.size
    except (requests.RequestException, OSError) as exc:
        print(f"[WARN] video_feed: {exc}")
    return None


def bbox_center(vehicle: dict[str, Any]) -> tuple[float, float] | None:
    bbox = vehicle.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return None
    return (x1 + x2) / 2, (y1 + y2) / 2


def bbox_area(vehicle: dict[str, Any]) -> float | None:
    bbox = vehicle.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return None
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def route_from_center(cx: float, cy: float, width: float, height: float) -> str:
    if cx < width * 0.33:
        return "west_east"
    if cx > width * 0.66:
        return "east_west"
    if cy < height * 0.50:
        return "north_south"
    return "south_north"


def movement_from_delta(dx: float, dy: float, min_delta: float = 12.0) -> str:
    if abs(dx) < min_delta and abs(dy) < min_delta:
        return "stationary"
    if abs(dx) >= abs(dy):
        return "west_east" if dx > 0 else "east_west"
    return "north_south" if dy > 0 else "south_north"


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * pct)))
    return ordered[index]


def numeric_summary(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {
        "min": round(min(values), 3),
        "p25": round(percentile(values, 0.25) or 0, 3),
        "median": round(statistics.median(values), 3),
        "p75": round(percentile(values, 0.75) or 0, 3),
        "max": round(max(values), 3),
        "mean": round(statistics.mean(values), 3),
    }


def collect(args: argparse.Namespace) -> list[dict[str, Any]]:
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    samples: list[dict[str, Any]] = []
    end_at = time.monotonic() + args.duration

    with output.open("w", encoding="utf-8") as handle:
        while time.monotonic() < end_at:
            payload = fetch_json(args.endpoint)
            if payload:
                payload["_collected_at"] = time.time()
                samples.append(payload)
                handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
            time.sleep(args.interval)
    return samples


def load_samples(path: Path) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    payload = json.loads(line)
                    if isinstance(payload, dict):
                        samples.append(payload)
    except (OSError, ValueError) as exc:
        print(f"[WARN] input: {exc}")
    return samples


def frame_size_from_file(path: Path) -> tuple[int, int] | None:
    try:
        with Image.open(path) as image:
            return image.size
    except OSError:
        return None


def analyze(
    samples: list[dict[str, Any]],
    frame_size: tuple[int, int] | None,
    movement_min_delta_px: float,
) -> dict[str, Any]:
    type_conf: dict[str, list[float]] = defaultdict(list)
    type_speed: dict[str, list[float]] = defaultdict(list)
    type_area: dict[str, list[float]] = defaultdict(list)
    type_counter: Counter[str] = Counter()
    stream_counter: Counter[str] = Counter()
    map_counter: Counter[str] = Counter()
    source_counter: Counter[str] = Counter()
    homography_payloads = 0
    total_values: list[float] = []
    track_points: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    track_type: dict[str, str] = {}
    bbox_max_x = 0.0
    bbox_max_y = 0.0

    for sample in samples:
        stream_counter[str(sample.get("status_stream", "unknown"))] += 1
        map_counter[str(sample.get("current_map", "unknown"))] += 1
        source_counter[str(sample.get("source", "unknown"))] += 1
        if sample.get("homography_matrix") is not None:
            homography_payloads += 1
        try:
            total_values.append(float(sample.get("total", 0)))
        except (TypeError, ValueError):
            pass
        vehicles = sample.get("vehicles", [])
        if not isinstance(vehicles, list):
            continue
        for vehicle in vehicles:
            if not isinstance(vehicle, dict):
                continue
            vehicle_type = str(vehicle.get("type", "unknown")).lower()
            type_counter[vehicle_type] += 1
            try:
                type_conf[vehicle_type].append(float(vehicle.get("confidence", 1.0)))
            except (TypeError, ValueError):
                pass
            try:
                type_speed[vehicle_type].append(float(vehicle.get("speed_px", 0.0)))
            except (TypeError, ValueError):
                pass
            area = bbox_area(vehicle)
            if area is not None:
                type_area[vehicle_type].append(area)
            bbox = vehicle.get("bbox")
            if isinstance(bbox, list) and len(bbox) == 4:
                try:
                    bbox_max_x = max(bbox_max_x, float(bbox[2]))
                    bbox_max_y = max(bbox_max_y, float(bbox[3]))
                except (TypeError, ValueError):
                    pass
            center = bbox_center(vehicle)
            if center is None:
                continue
            track_key = f"{vehicle_type}:{vehicle.get('id')}"
            track_type[track_key] = vehicle_type
            track_points[track_key].append((float(sample.get("_collected_at", 0.0)), center[0], center[1]))

    width = frame_size[0] if frame_size else max(1920.0, bbox_max_x)
    height = frame_size[1] if frame_size else max(1080.0, bbox_max_y)
    track_summaries = []
    route_counter: Counter[str] = Counter()
    movement_counter: Counter[str] = Counter()
    route_vs_movement: Counter[str] = Counter()

    for track_key, points in track_points.items():
        if len(points) < 2:
            continue
        points.sort()
        first = points[0]
        last = points[-1]
        dx = last[1] - first[1]
        dy = last[2] - first[2]
        route_guess = route_from_center(first[1], first[2], width, height)
        movement = movement_from_delta(dx, dy, movement_min_delta_px)
        route_counter[route_guess] += 1
        movement_counter[movement] += 1
        route_vs_movement[f"{route_guess}->{movement}"] += 1
        track_summaries.append(
            {
                "track": track_key,
                "type": track_type.get(track_key),
                "observations": len(points),
                "duration_s": round(last[0] - first[0], 3),
                "start_center": [round(first[1], 2), round(first[2], 2)],
                "end_center": [round(last[1], 2), round(last[2], 2)],
                "delta_px": [round(dx, 2), round(dy, 2)],
                "route_guess": route_guess,
                "movement_guess": movement,
            }
        )

    return {
        "sample_count": len(samples),
        "frame_size": list(frame_size) if frame_size else None,
        "movement_min_delta_px": movement_min_delta_px,
        "bbox_max_seen": [round(bbox_max_x, 2), round(bbox_max_y, 2)],
        "stream_status_counts": dict(stream_counter),
        "map_counts": dict(map_counter),
        "source_counts": dict(source_counter),
        "homography_payloads": homography_payloads,
        "total_summary": numeric_summary(total_values),
        "type_counts": dict(type_counter),
        "type_confidence": {key: numeric_summary(values) for key, values in type_conf.items()},
        "type_speed_px": {key: numeric_summary(values) for key, values in type_speed.items()},
        "type_bbox_area_px2": {key: numeric_summary(values) for key, values in type_area.items()},
        "unique_tracks": len(track_points),
        "route_guess_counts_from_track_start": dict(route_counter),
        "movement_guess_counts": dict(movement_counter),
        "route_vs_movement_counts": dict(route_vs_movement),
        "longest_tracks": sorted(track_summaries, key=lambda item: item["observations"], reverse=True)[:25],
    }


def main() -> None:
    args = parse_args()
    if args.input:
        frame_size = None if args.no_frame else frame_size_from_file(Path(args.frame))
        samples = load_samples(Path(args.input))
        print(f"[INFO] Loaded {len(samples)} samples from {args.input}")
    else:
        frame_size = None if args.no_frame else capture_mjpeg_frame(args.video_feed, Path(args.frame))
        if frame_size:
            print(f"[INFO] Captured frame {Path(args.frame)} size={frame_size[0]}x{frame_size[1]}")
        samples = collect(args)
    summary = analyze(samples, frame_size, args.movement_min_delta_px)
    summary_path = Path(args.summary)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if not args.input:
        print(f"[INFO] Wrote samples to {args.output}")
    print(f"[INFO] Wrote summary to {args.summary}")


if __name__ == "__main__":
    main()
