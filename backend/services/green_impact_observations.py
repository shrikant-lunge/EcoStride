"""Best-effort capture of modelled route exposure observations."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
from datetime import datetime, timezone
from os import getenv
from typing import Any, Dict, Iterable, Optional, Tuple

from firebase_admin import db as rtdb


LOGGER = logging.getLogger(__name__)
OBSERVATIONS_PATH = "greenImpact/routeObservations"
MAX_GEOMETRY_BYTES = 256 * 1024
DEFAULT_SIMPLIFICATION_TOLERANCE_METERS = 5.0
POLYLINE_PRECISION = 5


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_geometry(geometry: Any) -> bool:
    """Return whether geometry is a bounded GeoJSON LineString."""
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        return False

    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        return False

    for coordinate in coordinates:
        if (
            not isinstance(coordinate, (list, tuple))
            or len(coordinate) < 2
            or not _finite_number(coordinate[0])
            or not _finite_number(coordinate[1])
            or not -180 <= coordinate[0] <= 180
            or not -90 <= coordinate[1] <= 90
        ):
            return False

    try:
        return len(json.dumps(geometry, separators=(",", ":")).encode("utf-8")) <= MAX_GEOMETRY_BYTES
    except (TypeError, ValueError):
        return False


def _point_segment_distance(point: Tuple[float, float], start: Tuple[float, float], end: Tuple[float, float]) -> float:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    if dx == 0 and dy == 0:
        return math.hypot(point[0] - start[0], point[1] - start[1])

    position = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / (dx * dx + dy * dy)
    position = max(0.0, min(1.0, position))
    projection = (start[0] + position * dx, start[1] + position * dy)
    return math.hypot(point[0] - projection[0], point[1] - projection[1])


def simplify_coordinates(coordinates: list, tolerance_meters: float) -> list:
    """Simplify GeoJSON coordinates using Douglas–Peucker in local metres."""
    if not _finite_number(tolerance_meters) or tolerance_meters <= 0:
        raise ValueError("Simplification tolerance must be a positive finite number")
    if len(coordinates) <= 2:
        return [list(point[:2]) for point in coordinates]

    latitude_origin = sum(point[1] for point in coordinates) / len(coordinates)
    metres_per_degree_latitude = 111320.0
    metres_per_degree_longitude = metres_per_degree_latitude * math.cos(math.radians(latitude_origin))
    projected = [
        (point[0] * metres_per_degree_longitude, point[1] * metres_per_degree_latitude)
        for point in coordinates
    ]

    def simplify(points: list) -> list:
        if len(points) <= 2:
            return points

        split_index = None
        greatest_distance = tolerance_meters
        for index in range(1, len(points) - 1):
            distance = _point_segment_distance(points[index], points[0], points[-1])
            if distance > greatest_distance:
                greatest_distance = distance
                split_index = index

        if split_index is None:
            return [points[0], points[-1]]
        return simplify(points[:split_index + 1])[:-1] + simplify(points[split_index:])

    simplified_projected = simplify(projected)
    return [
        [point[0] / metres_per_degree_longitude, point[1] / metres_per_degree_latitude]
        for point in simplified_projected
    ]


def encode_polyline(coordinates: list, precision: int = POLYLINE_PRECISION) -> str:
    """Encode GeoJSON [longitude, latitude] coordinates as an encoded polyline."""
    factor = 10 ** precision
    previous_latitude = 0
    previous_longitude = 0
    encoded = []

    for longitude, latitude in coordinates:
        latitude_value = int(round(latitude * factor))
        longitude_value = int(round(longitude * factor))
        for value in (latitude_value - previous_latitude, longitude_value - previous_longitude):
            value = ~(value << 1) if value < 0 else value << 1
            while value >= 0x20:
                encoded.append(chr(((value & 0x1F) | 0x20) + 63))
                value >>= 5
            encoded.append(chr(value + 63))
        previous_latitude = latitude_value
        previous_longitude = longitude_value

    return "".join(encoded)


def decode_polyline(encoded: Any, precision: int = POLYLINE_PRECISION) -> list:
    """Decode an encoded polyline into GeoJSON [longitude, latitude] coordinates."""
    if not isinstance(encoded, str) or not encoded:
        raise ValueError("Encoded polyline must be a non-empty string")
    if not isinstance(precision, int) or precision < 0:
        raise ValueError("Polyline precision must be a non-negative integer")

    factor = 10 ** precision
    index = 0
    latitude = 0
    longitude = 0
    coordinates = []

    while index < len(encoded):
        values = []
        for _ in range(2):
            result = 0
            shift = 0
            while True:
                if index >= len(encoded):
                    raise ValueError("Truncated encoded polyline")
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
                if shift > 30:
                    raise ValueError("Invalid encoded polyline")
            values.append(~(result >> 1) if result & 1 else result >> 1)

        latitude += values[0]
        longitude += values[1]
        coordinates.append([longitude / factor, latitude / factor])

    geometry = {"type": "LineString", "coordinates": coordinates}
    if not validate_geometry(geometry):
        raise ValueError("Decoded polyline is not a valid GeoJSON LineString")
    return coordinates


def _optimise_geometry(geometry: Dict[str, Any]) -> Dict[str, Any]:
    tolerance = float(getenv(
        "GREEN_IMPACT_GEOMETRY_TOLERANCE_METERS",
        str(DEFAULT_SIMPLIFICATION_TOLERANCE_METERS),
    ))
    original_coordinates = geometry["coordinates"]
    simplified_coordinates = simplify_coordinates(original_coordinates, tolerance)
    encoded = encode_polyline(simplified_coordinates)
    decoded_coordinates = decode_polyline(encoded, POLYLINE_PRECISION)
    if not validate_geometry({"type": "LineString", "coordinates": decoded_coordinates}):
        raise ValueError("Optimised route geometry failed validation")

    return {
        "type": "LineString",
        "encoding": "google_encoded_polyline",
        "precision": POLYLINE_PRECISION,
        "coordinates": encoded,
        "pointCount": len(simplified_coordinates),
        "simplificationToleranceMeters": tolerance,
    }


def select_max_exposure_route(routes: Iterable[Dict[str, Any]]) -> Optional[Tuple[int, Dict[str, Any]]]:
    """Select the first valid route with the maximum exposure score.

    Iteration order is the existing route order, so ties use the existing
    deterministic order without changing route ranking or labels.
    """
    selected = None
    selected_score = None

    for index, route in enumerate(routes or []):
        if not isinstance(route, dict):
            continue
        score = route.get("aqi_exposure_score")
        if not _finite_number(score) or not validate_geometry(route.get("geometry")):
            continue
        if selected_score is None or score > selected_score:
            selected = (index, route)
            selected_score = score

    return selected


def build_observation(routes: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Build the minimal server-side observation from existing route results."""
    selected = select_max_exposure_route(routes)
    if selected is None:
        return None

    route_index, route = selected
    geometry = route["geometry"]
    score = route["aqi_exposure_score"]
    identity_payload = {
        "routeIndex": route_index,
        "geometry": geometry,
        "exposureScore": score,
    }
    observation_id = hashlib.sha256(
        json.dumps(identity_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "id": observation_id,
        "routeIndex": route_index,
        "geometry": _optimise_geometry(geometry),
        "exposureScore": score,
        "sourceType": "modelled_route_exposure",
        "observedAt": int(datetime.now(timezone.utc).timestamp() * 1000),
        "processingStatus": "pending",
    }


def persist_observation(observation: Dict[str, Any], database=rtdb) -> bool:
    """Write an observation once; return False for any persistence failure."""
    try:
        observation_ref = database.reference(OBSERVATIONS_PATH).child(observation["id"])
        observation_ref.transaction(lambda current: current or observation)
        return True
    except Exception as error:
        LOGGER.warning(
            "Green Impact observation persistence failed: %s",
            type(error).__name__,
        )
        return False


def _persist_and_aggregate(observation: Dict[str, Any], database: Any) -> None:
    if not persist_observation(observation, database):
        return
    try:
        from backend.services.green_impact_aggregation import aggregate_from_firebase

        aggregate_from_firebase(database=database)
    except Exception as error:
        LOGGER.warning(
            "Green Impact aggregation failed after observation: %s",
            type(error).__name__,
        )


def capture_observation_async(routes: Iterable[Dict[str, Any]], database=rtdb) -> bool:
    """Schedule non-blocking observation persistence and aggregate recomputation."""
    observation = build_observation(routes)
    if observation is None:
        return False

    worker = threading.Thread(
        target=_persist_and_aggregate,
        args=(observation, database),
        name="green-impact-observation",
        daemon=True,
    )
    worker.start()
    return True
