"""Deterministic prototype aggregation for modelled route observations."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from os import getenv
from typing import Any, Dict, Iterable, List, Optional, Tuple

from firebase_admin import db as rtdb

from backend.services.green_impact_observations import (
    OBSERVATIONS_PATH,
    decode_polyline,
    validate_geometry,
)


SEGMENTS_PATH = "greenImpact/roadSegments"
DEFAULT_OBSERVATION_THRESHOLD = 5
DEFAULT_MATCH_TOLERANCE_METERS = 25.0
DEFAULT_BEARING_TOLERANCE_DEGREES = 20.0


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _project(coordinate: List[float], latitude_origin: float) -> Tuple[float, float]:
    metres_per_degree = 111320.0
    return (
        coordinate[0] * metres_per_degree * math.cos(math.radians(latitude_origin)),
        coordinate[1] * metres_per_degree,
    )


def _distance(first: Tuple[float, float], second: Tuple[float, float]) -> float:
    return math.hypot(first[0] - second[0], first[1] - second[1])


def _bearing(start: Tuple[float, float], end: Tuple[float, float]) -> float:
    return math.degrees(math.atan2(end[0] - start[0], end[1] - start[1])) % 360


def _angular_difference(first: float, second: float) -> float:
    difference = abs(first - second) % 360
    return min(difference, 360 - difference)


def _segment_distance(point: Tuple[float, float], start: Tuple[float, float], end: Tuple[float, float]) -> float:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    if dx == 0 and dy == 0:
        return _distance(point, start)
    position = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / (dx * dx + dy * dy)
    position = max(0.0, min(1.0, position))
    projection = (start[0] + position * dx, start[1] + position * dy)
    return _distance(point, projection)


def _decode_observation_geometry(observation: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    geometry = observation.get("geometry")
    if not isinstance(geometry, dict):
        return None

    if geometry.get("encoding") == "google_encoded_polyline":
        try:
            coordinates = decode_polyline(geometry["coordinates"], geometry["precision"])
        except (KeyError, TypeError, ValueError):
            return None
        decoded = {"type": "LineString", "coordinates": coordinates}
    else:
        decoded = geometry

    return decoded if validate_geometry(decoded) else None


def _segments_for_observation(observation: Dict[str, Any]) -> List[Dict[str, Any]]:
    geometry = _decode_observation_geometry(observation)
    if geometry is None:
        return []

    coordinates = geometry["coordinates"]
    segments = []
    for index in range(len(coordinates) - 1):
        segments.append({
            "start": list(coordinates[index]),
            "end": list(coordinates[index + 1]),
            "observationId": observation.get("id"),
            "sourceType": observation.get("sourceType", "unknown"),
            "exposureScore": observation.get("exposureScore"),
            "observedAt": observation.get("observedAt"),
            "index": index,
        })
    return segments


def segments_match(
    first: Dict[str, Any],
    second: Dict[str, Any],
    tolerance_meters: float = DEFAULT_MATCH_TOLERANCE_METERS,
    bearing_tolerance_degrees: float = DEFAULT_BEARING_TOLERANCE_DEGREES,
) -> bool:
    """Match segments only when endpoints, bearing, length, and overlap agree."""
    if first.get("sourceType") != second.get("sourceType"):
        return False
    if not _finite(first.get("exposureScore")) or not _finite(second.get("exposureScore")):
        return False

    latitude_origin = (
        first["start"][1] + first["end"][1] + second["start"][1] + second["end"][1]
    ) / 4
    first_start, first_end = _project(first["start"], latitude_origin), _project(first["end"], latitude_origin)
    second_start, second_end = _project(second["start"], latitude_origin), _project(second["end"], latitude_origin)

    direct_endpoint_distance = max(
        _distance(first_start, second_start),
        _distance(first_end, second_end),
    )
    reverse_endpoint_distance = max(
        _distance(first_start, second_end),
        _distance(first_end, second_start),
    )
    reversed_match = reverse_endpoint_distance < direct_endpoint_distance
    endpoint_distance = min(direct_endpoint_distance, reverse_endpoint_distance)
    if endpoint_distance > tolerance_meters:
        return False

    first_bearing = _bearing(first_start, first_end)
    second_bearing = _bearing(second_start, second_end)
    if reversed_match:
        second_bearing = (second_bearing + 180) % 360
    if _angular_difference(first_bearing, second_bearing) > bearing_tolerance_degrees:
        return False

    first_length = _distance(first_start, first_end)
    second_length = _distance(second_start, second_end)
    if abs(first_length - second_length) > max(tolerance_meters, max(first_length, second_length) * 0.35):
        return False

    if reversed_match:
        second_start, second_end = second_end, second_start
    return max(
        _segment_distance(first_start, second_start, second_end),
        _segment_distance(first_end, second_start, second_end),
        _segment_distance(second_start, first_start, first_end),
        _segment_distance(second_end, first_start, first_end),
    ) <= tolerance_meters


def _segment_id(segment: Dict[str, Any]) -> str:
    identity = {
        "sourceType": segment["sourceType"],
        "start": [round(value, 6) for value in segment["start"]],
        "end": [round(value, 6) for value in segment["end"]],
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def aggregate_observations(
    observations: Iterable[Dict[str, Any]],
    threshold: int = DEFAULT_OBSERVATION_THRESHOLD,
    tolerance_meters: float = DEFAULT_MATCH_TOLERANCE_METERS,
) -> List[Dict[str, Any]]:
    """Recompute deterministic segment aggregates from the supplied observations."""
    if not isinstance(threshold, int) or threshold < 1:
        raise ValueError("Observation threshold must be a positive integer")
    if not _finite(tolerance_meters) or tolerance_meters <= 0:
        raise ValueError("Match tolerance must be positive and finite")

    groups: List[Dict[str, Any]] = []
    for observation in sorted(observations or [], key=lambda item: str(item.get("id", ""))):
        for segment in _segments_for_observation(observation):
            group = next(
                (candidate for candidate in groups if segments_match(candidate["representative"], segment, tolerance_meters)),
                None,
            )
            if group is None:
                groups.append({"representative": segment, "segments": [segment]})
            else:
                group["segments"].append(segment)

    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    aggregates = []
    for group in groups:
        segments = group["segments"]
        scores = [segment["exposureScore"] for segment in segments]
        timestamps = [segment["observedAt"] for segment in segments if _finite(segment.get("observedAt"))]
        observation_ids = sorted({segment["observationId"] for segment in segments if segment.get("observationId")})
        representative = group["representative"]
        aggregate = {
            "segmentId": _segment_id(representative),
            "geometry": {
                "type": "LineString",
                "coordinates": [representative["start"], representative["end"]],
            },
            "meanExposureScore": sum(scores) / len(scores),
            "observationCount": len(observation_ids),
            "firstObservedAt": min(timestamps) if timestamps else None,
            "lastObservedAt": max(timestamps) if timestamps else None,
            "sourceType": representative["sourceType"],
            "evidenceStatus": "repeated_candidate" if len(observation_ids) >= threshold else "insufficient_evidence",
            "aggregationVersion": "spatial-segment-v1",
            "updatedAt": now,
        }
        aggregates.append(aggregate)

    return sorted(aggregates, key=lambda item: item["segmentId"])


def persist_aggregates(aggregates: Iterable[Dict[str, Any]], database=rtdb) -> bool:
    """Replace the aggregate collection atomically for idempotent recomputation."""
    try:
        payload = {aggregate["segmentId"]: aggregate for aggregate in aggregates}
        database.reference(SEGMENTS_PATH).set(payload)
        return True
    except Exception:
        return False


def aggregate_from_firebase(database=rtdb, threshold: Optional[int] = None) -> List[Dict[str, Any]]:
    """Read observations, recompute aggregates, and persist the replacement set."""
    observations = database.reference(OBSERVATIONS_PATH).get() or {}
    configured_threshold = threshold or int(getenv(
        "GREEN_IMPACT_AGGREGATION_THRESHOLD",
        str(DEFAULT_OBSERVATION_THRESHOLD),
    ))
    aggregates = aggregate_observations(observations.values(), configured_threshold)
    if not persist_aggregates(aggregates, database):
        raise RuntimeError("Could not persist Green Impact aggregates")
    return aggregates
