#!/usr/bin/env python3
"""Build a balanced SUMO net by joining close TLS nodes and trimming one long arm."""

from __future__ import annotations

import math
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SIM = ROOT / "sim"
JOINED_NET = SIM / "mapint_joined.net.xml"
BALANCED_NET = SIM / "mapint_balanced.net.xml"
TARGET_LONG_ARM_M = 125.0
LONG_EDGE = "1077779460"
LONG_EDGE_REVERSE = "-1077779460"
LONG_ARM_END_JUNCTION = "9881772066"
LONG_ARM_INTERNAL_EDGE = ":9881772066_0"


def run_netconvert() -> None:
    subprocess.run(
        [
            "netconvert",
            "--osm-files",
            str(SIM / "mapint.osm"),
            "--tls.join",
            "--tls.join-dist",
            "25",
            "--junctions.join",
            "--junctions.join-dist",
            "8",
            "-o",
            str(JOINED_NET),
        ],
        check=True,
    )


def parse_shape(value: str) -> list[tuple[float, float]]:
    return [tuple(map(float, point.split(","))) for point in value.split()]


def format_shape(points: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in points)


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def shape_length(points: list[tuple[float, float]]) -> float:
    return sum(dist(a, b) for a, b in zip(points, points[1:]))


def interpolate(a: tuple[float, float], b: tuple[float, float], ratio: float) -> tuple[float, float]:
    return a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio


def trim_from_start(points: list[tuple[float, float]], target: float) -> list[tuple[float, float]]:
    if len(points) < 2:
        return points

    kept = [points[0]]
    walked = 0.0
    for a, b in zip(points, points[1:]):
        segment = dist(a, b)
        if walked + segment >= target:
            ratio = (target - walked) / segment if segment else 0
            kept.append(interpolate(a, b, ratio))
            return kept
        kept.append(b)
        walked += segment
    return kept


def trim_to_end(points: list[tuple[float, float]], target: float) -> list[tuple[float, float]]:
    return list(reversed(trim_from_start(list(reversed(points)), target)))


def set_lane_shape(lane: ET.Element, points: list[tuple[float, float]]) -> None:
    lane.set("shape", format_shape(points))
    lane.set("length", f"{shape_length(points):.2f}")


def find_edge(root: ET.Element, edge_id: str) -> ET.Element:
    for edge in root.findall("edge"):
        if edge.get("id") == edge_id:
            return edge
    raise RuntimeError(f"Missing edge {edge_id}")


def find_junction(root: ET.Element, junction_id: str) -> ET.Element:
    for junction in root.findall("junction"):
        if junction.get("id") == junction_id:
            return junction
    raise RuntimeError(f"Missing junction {junction_id}")


def trim_long_arm(root: ET.Element) -> None:
    forward = find_edge(root, LONG_EDGE)
    reverse = find_edge(root, LONG_EDGE_REVERSE)

    forward_shape = trim_from_start(parse_shape(forward.get("shape", "")), TARGET_LONG_ARM_M)
    reverse_shape = trim_to_end(parse_shape(reverse.get("shape", "")), TARGET_LONG_ARM_M)
    forward.set("shape", format_shape(forward_shape))
    reverse.set("shape", format_shape(reverse_shape))

    for lane in forward.findall("lane"):
        set_lane_shape(lane, trim_from_start(parse_shape(lane.get("shape", "")), TARGET_LONG_ARM_M))
    for lane in reverse.findall("lane"):
        set_lane_shape(lane, trim_to_end(parse_shape(lane.get("shape", "")), TARGET_LONG_ARM_M))

    junction = find_junction(root, LONG_ARM_END_JUNCTION)
    endpoint = forward_shape[-1]
    junction.set("x", f"{endpoint[0]:.2f}")
    junction.set("y", f"{endpoint[1]:.2f}")
    junction.set(
        "shape",
        format_shape(
            [
                (endpoint[0] - 1.6, endpoint[1] - 1.6),
                (endpoint[0] + 1.6, endpoint[1] - 1.6),
                (endpoint[0] + 1.6, endpoint[1] + 1.6),
                (endpoint[0] - 1.6, endpoint[1] + 1.6),
            ]
        ),
    )

    try:
        internal = find_edge(root, LONG_ARM_INTERNAL_EDGE).find("lane")
        forward_lane = forward.findall("lane")[1]
        reverse_lane = reverse.findall("lane")[1]
        start = parse_shape(forward_lane.get("shape", ""))[-1]
        end = parse_shape(reverse_lane.get("shape", ""))[0]
        midpoint = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0 + 1.2)
        set_lane_shape(internal, [start, midpoint, end])
    except (IndexError, AttributeError):
        pass


def update_boundary(root: ET.Element) -> None:
    points: list[tuple[float, float]] = []

    for element in root.iter():
        shape = element.get("shape")
        if shape:
            points.extend(parse_shape(shape))
        if element.tag == "junction" and element.get("x") is not None and element.get("y") is not None:
            points.append((float(element.get("x", "0")), float(element.get("y", "0"))))

    min_x = min(x for x, _ in points)
    max_x = max(x for x, _ in points)
    min_y = min(y for _, y in points)
    max_y = max(y for _, y in points)
    location = root.find("location")
    if location is not None:
        location.set("convBoundary", f"{min_x:.2f},{min_y:.2f},{max_x:.2f},{max_y:.2f}")


def main() -> None:
    run_netconvert()
    tree = ET.parse(JOINED_NET)
    root = tree.getroot()
    trim_long_arm(root)
    update_boundary(root)
    tree.write(BALANCED_NET, encoding="UTF-8", xml_declaration=True)
    print(f"Wrote {BALANCED_NET}")


if __name__ == "__main__":
    main()
