import math
import unittest
from unittest.mock import Mock, patch

from backend.services.green_impact_observations import (
    build_observation,
    decode_polyline,
    encode_polyline,
    persist_observation,
    _persist_and_aggregate,
    select_max_exposure_route,
    simplify_coordinates,
    validate_geometry,
)


def geometry(*coordinates):
    return {"type": "LineString", "coordinates": list(coordinates)}


class GreenImpactObservationTests(unittest.TestCase):
    def test_selects_maximum_score_from_existing_routes(self):
        routes = [
            {"aqi_exposure_score": 40, "geometry": geometry([77, 20], [77.1, 20.1])},
            {"aqi_exposure_score": 90, "geometry": geometry([77, 20], [77.2, 20.2])},
            {"aqi_exposure_score": 70, "geometry": geometry([77, 20], [77.3, 20.3])},
        ]

        selected = select_max_exposure_route(routes)

        self.assertEqual(selected, (1, routes[1]))

    def test_persistence_triggers_best_effort_aggregation(self):
        database = Mock()
        database.reference.return_value.child.return_value.transaction.return_value = None
        with patch(
            "backend.services.green_impact_aggregation.aggregate_from_firebase"
        ) as aggregate:
            _persist_and_aggregate(
                {
                    "id": "observation-1",
                    "geometry": geometry([77, 20], [77.1, 20.1]),
                    "exposureScore": 90,
                },
                database,
            )
        aggregate.assert_called_once_with(database=database)

    def test_tie_keeps_existing_route_order(self):
        routes = [
            {"aqi_exposure_score": 90, "geometry": geometry([77, 20], [77.1, 20.1])},
            {"aqi_exposure_score": 90, "geometry": geometry([77, 20], [77.2, 20.2])},
        ]

        selected = select_max_exposure_route(routes)

        self.assertEqual(selected, (0, routes[0]))

    def test_invalid_scores_and_geometry_are_skipped(self):
        routes = [
            {"aqi_exposure_score": None, "geometry": geometry([77, 20], [77.1, 20.1])},
            {"aqi_exposure_score": math.nan, "geometry": geometry([77, 20], [77.1, 20.1])},
            {"aqi_exposure_score": 99, "geometry": {"type": "Point", "coordinates": [77, 20]}},
            {"aqi_exposure_score": 80, "geometry": geometry([77, 20], [77.1, 20.1])},
        ]

        selected = select_max_exposure_route(routes)

        self.assertEqual(selected, (3, routes[3]))
        self.assertIsNone(select_max_exposure_route(routes[:3]))

    def test_geometry_validation_rejects_bad_coordinates(self):
        self.assertTrue(validate_geometry(geometry([77, 20], [77.1, 20.1])))
        self.assertFalse(validate_geometry(geometry([181, 20], [77.1, 20.1])))
        self.assertFalse(validate_geometry(geometry([77, 20])))
        self.assertFalse(validate_geometry({"type": "LineString", "coordinates": [[77, math.inf], [77.1, 20.1]]}))

    def test_observation_is_idempotent_for_same_route(self):
        routes = [{"aqi_exposure_score": 90, "geometry": geometry([77, 20], [77.1, 20.1])}]
        first = build_observation(routes)
        second = build_observation(routes)

        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["geometry"], second["geometry"])

    def test_polyline_round_trip_preserves_coordinate_order(self):
        coordinates = [[77.0, 20.0], [77.00123, 20.00234], [77.00345, 20.00111]]

        decoded = decode_polyline(encode_polyline(coordinates))

        for expected, actual in zip(coordinates, decoded):
            self.assertAlmostEqual(expected[0], actual[0], places=5)
            self.assertAlmostEqual(expected[1], actual[1], places=5)

    def test_simplification_preserves_endpoints_and_tolerance(self):
        coordinates = [
            [77.0, 20.0],
            [77.0001, 20.00005],
            [77.0002, 20.0001],
            [77.0003, 20.0003],
            [77.0004, 20.0004],
        ]

        simplified = simplify_coordinates(coordinates, 5)

        self.assertEqual(simplified[0], coordinates[0])
        self.assertEqual(simplified[-1], coordinates[-1])
        self.assertLessEqual(len(simplified), len(coordinates))

    def test_observation_stores_encoded_simplified_geometry(self):
        observation = build_observation([
            {
                "aqi_exposure_score": 90,
                "geometry": geometry(
                    [77.0, 20.0],
                    [77.0001, 20.00005],
                    [77.0002, 20.0001],
                    [77.001, 20.001],
                ),
            }
        ])

        stored_geometry = observation["geometry"]
        decoded = decode_polyline(stored_geometry["coordinates"], stored_geometry["precision"])
        self.assertEqual(stored_geometry["encoding"], "google_encoded_polyline")
        self.assertEqual(stored_geometry["pointCount"], len(decoded))
        self.assertEqual(stored_geometry["type"], "LineString")
        self.assertTrue(validate_geometry({"type": "LineString", "coordinates": decoded}))

    def test_duplicate_persistence_keeps_existing_observation(self):
        class FakeReference:
            def __init__(self):
                self.value = None
                self.calls = 0

            def child(self, _observation_id):
                return self

            def transaction(self, callback):
                self.calls += 1
                self.value = callback(self.value)

        class FakeDatabase:
            def __init__(self):
                self.reference_value = FakeReference()

            def reference(self, _path):
                return self.reference_value

        database = FakeDatabase()
        observation = build_observation(
            [{"aqi_exposure_score": 90, "geometry": geometry([77, 20], [77.1, 20.1])}]
        )

        self.assertTrue(persist_observation(observation, database))
        first_value = database.reference_value.value
        self.assertTrue(persist_observation(observation, database))

        self.assertEqual(database.reference_value.calls, 2)
        self.assertEqual(database.reference_value.value, first_value)

    def test_firebase_failure_is_reported_without_raising(self):
        database = Mock()
        database.reference.side_effect = RuntimeError("Firebase unavailable")
        observation = build_observation(
            [{"aqi_exposure_score": 90, "geometry": geometry([77, 20], [77.1, 20.1])}]
        )

        self.assertFalse(persist_observation(observation, database))


if __name__ == "__main__":
    unittest.main()
