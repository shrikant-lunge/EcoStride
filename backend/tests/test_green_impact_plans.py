import sys
import types
import unittest
from unittest.mock import patch


class _ScheduleJob:
    @property
    def hours(self):
        return self

    def do(self, *_args, **_kwargs):
        return self


class _ScheduleModule(types.ModuleType):
    def every(self, *_args, **_kwargs):
        return _ScheduleJob()

    def run_pending(self):
        return None


sys.modules.setdefault("schedule", _ScheduleModule("schedule"))

from backend.app import app


class _PlanReference:
    def __init__(self):
        self.saved = None

    def get(self):
        return {}

    def push(self):
        return self

    @property
    def key(self):
        return "plan-id"

    def set(self, value):
        self.saved = value


class GreenImpactPlantationPlanTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.reference = _PlanReference()

    def test_requires_reviewer_claim(self):
        with patch("backend.app.get_reviewer_identity", return_value=None):
            response = self.client.post(
                "/api/green-impact/plantation-plans",
                json={"species": "Neem", "planStatus": "proposed"},
            )
        self.assertEqual(response.status_code, 403)

    def test_accepts_reviewer_claim_and_stores_minimal_plan(self):
        with patch("backend.app.get_reviewer_identity", return_value={"uid": "reviewer-1", "role": "reviewer"}), \
             patch("firebase_admin.db.reference", return_value=self.reference):
            response = self.client.post(
                "/api/green-impact/plantation-plans",
                json={
                    "species": "Neem",
                    "provisionalQuantity": 10,
                    "siteSuitabilityNotes": "Requires local expert review.",
                    "planStatus": "proposed",
                    "corridorId": "corridor-1",
                },
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["plan"]["sourceType"], "preliminary_plantation_plan")
        self.assertEqual(self.reference.saved["species"], "Neem")
        self.assertNotIn("exposureScore", self.reference.saved)

    def test_rejects_invalid_quantity(self):
        with patch("backend.app.get_reviewer_identity", return_value={"uid": "reviewer-1", "role": "reviewer"}), \
             patch("firebase_admin.db.reference", return_value=self.reference):
            response = self.client.post(
                "/api/green-impact/plantation-plans",
                json={"species": "Neem", "planStatus": "proposed", "provisionalQuantity": -1},
            )
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.reference.saved)


if __name__ == "__main__":
    unittest.main()
