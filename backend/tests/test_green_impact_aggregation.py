import unittest

from backend.services.green_impact_aggregation import (
    aggregate_observations,
    persist_aggregates,
    segments_match,
)
from backend.services.green_impact_observations import encode_polyline


def observation(identifier, coordinates, score=80, source="modelled_route_exposure", timestamp=1000):
    return {
        "id": identifier,
        "exposureScore": score,
        "sourceType": source,
        "observedAt": timestamp,
        "geometry": {
            "type": "LineString",
            "encoding": "google_encoded_polyline",
            "precision": 5,
            "coordinates": encode_polyline(coordinates),
        },
    }


class GreenImpactAggregationTests(unittest.TestCase):
    def test_same_segment_and_reversed_segment_are_grouped(self):
        observations = [
            observation("a", [[77.0, 20.0], [77.001, 20.0]], 80, timestamp=1000),
            observation("b", [[77.00101, 20.0], [77.00001, 20.0]], 100, timestamp=2000),
        ]

        aggregates = aggregate_observations(observations, threshold=2)

        self.assertEqual(len(aggregates), 1)
        self.assertEqual(aggregates[0]["observationCount"], 2)
        self.assertEqual(aggregates[0]["meanExposureScore"], 90)
        self.assertEqual(aggregates[0]["evidenceStatus"], "repeated_candidate")
        self.assertEqual(aggregates[0]["firstObservedAt"], 1000)
        self.assertEqual(aggregates[0]["lastObservedAt"], 2000)

    def test_threshold_marks_insufficient_evidence(self):
        aggregates = aggregate_observations(
            [observation("a", [[77.0, 20.0], [77.001, 20.0]])],
            threshold=5,
        )

        self.assertEqual(aggregates[0]["evidenceStatus"], "insufficient_evidence")

    def test_reprocessing_is_idempotent(self):
        observations = [
            observation("a", [[77.0, 20.0], [77.001, 20.0]], timestamp=1000),
            observation("b", [[77.0, 20.0], [77.001, 20.0]], timestamp=2000),
        ]

        first = aggregate_observations(observations, threshold=2)
        second = aggregate_observations(list(reversed(observations)), threshold=2)

        self.assertEqual(
            [(item["segmentId"], item["observationCount"], item["meanExposureScore"]) for item in first],
            [(item["segmentId"], item["observationCount"], item["meanExposureScore"]) for item in second],
        )

    def test_nearby_parallel_road_remains_separate(self):
        first = {
            "start": [77.0, 20.0],
            "end": [77.001, 20.0],
            "sourceType": "modelled_route_exposure",
            "exposureScore": 80,
        }
        parallel = {
            "start": [77.0, 20.0004],
            "end": [77.001, 20.0004],
            "sourceType": "modelled_route_exposure",
            "exposureScore": 80,
        }

        self.assertFalse(segments_match(first, parallel))

    def test_different_evidence_types_are_separate(self):
        observations = [
            observation("model", [[77.0, 20.0], [77.001, 20.0]], source="modelled_route_exposure"),
            observation("sensor", [[77.0, 20.0], [77.001, 20.0]], source="sensor_observation"),
        ]

        aggregates = aggregate_observations(observations)

        self.assertEqual(len(aggregates), 2)
        self.assertEqual({item["sourceType"] for item in aggregates}, {"modelled_route_exposure", "sensor_observation"})

    def test_persistence_replaces_aggregate_set(self):
        class FakeReference:
            def __init__(self):
                self.value = None

            def set(self, value):
                self.value = value

        class FakeDatabase:
            def __init__(self):
                self.reference_value = FakeReference()

            def reference(self, _path):
                return self.reference_value

        database = FakeDatabase()
        aggregate = aggregate_observations([
            observation("a", [[77.0, 20.0], [77.001, 20.0]])
        ])[0]

        self.assertTrue(persist_aggregates([aggregate], database))
        self.assertEqual(database.reference_value.value[aggregate["segmentId"]], aggregate)


if __name__ == "__main__":
    unittest.main()
