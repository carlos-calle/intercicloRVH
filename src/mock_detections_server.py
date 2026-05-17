#!/usr/bin/env python3
"""Small local API that mimics the YOLO/OpenCV detection endpoint."""

from __future__ import annotations

import json
import random
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


VEHICLE_TYPES = ("car", "car", "car", "bus", "truck", "motorcycle", "bicycle")
CONGESTION = ("LOW", "MEDIUM", "HIGH", "CRITICAL")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/detections":
            self.send_response(404)
            self.end_headers()
            return

        rng = random.Random(int(time.time() // 2))
        total = rng.randint(3, 14)
        vehicles = []
        counts = {vehicle_type: 0 for vehicle_type in ("bicycle", "bus", "car", "motorcycle", "truck")}

        for index in range(total):
            vehicle_type = rng.choice(VEHICLE_TYPES)
            counts[vehicle_type] += 1
            x1 = rng.randint(80, 1680)
            y1 = rng.randint(200, 800)
            width = rng.randint(60, 200)
            height = rng.randint(50, 160)
            vehicles.append(
                {
                    "bbox": [x1, y1, x1 + width, y1 + height],
                    "confidence": round(rng.uniform(0.28, 0.91), 3),
                    "id": index + 100,
                    "speed_px": round(rng.uniform(10, 320), 2),
                    "type": vehicle_type,
                }
            )

        payload = {
            "congestion": CONGESTION[min(total // 4, 3)],
            "counts": counts,
            "density": round(min(1.0, total / 20), 2),
            "status_stream": "mock",
            "timestamp": time.time(),
            "total": total,
            "vehicles": vehicles,
        }

        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 5001), Handler)
    print("Mock detections on http://127.0.0.1:5001/detections")
    server.serve_forever()


if __name__ == "__main__":
    main()
