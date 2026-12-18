"""Automated unittest suite for Opportunity 3 Multi-Source Emergency Verification."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient
from api import auth, store
from api.main import app
from api.sos_verify import nlp
from tests import harness


def _hdr(sess: dict) -> dict:
    return {"Authorization": f"Bearer {sess['token']}", "X-CSRF-Token": sess["csrf_token"]}


class SosVerificationTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self._restore = harness.install(Path(self._td.name) / "sos_unit.sqlite3")
        with store.connect(True) as q:
            auth.create_user(q, username="cmd1", display_name="Command", role="command", password="CommandPass!123")
        self.client = TestClient(app)
        self.client.__enter__()
        self.cmd = self.client.post("/api/auth/login", json={"username": "cmd1", "password": "CommandPass!123"}).json()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self._restore()
        self._td.cleanup()

    def test_multilingual_nlp_negation_uncertainty_and_cross_script_duplicates(self):
        mr = nlp.extract_sos_info("पाणी घरात वाढलं आहे, छतावर अडकलो आहोत, खाण्याची गरज नाही.")
        self.assertEqual(mr["detected_language"], "mr")
        self.assertIn("evacuation", mr["emergency_types"])
        self.assertIn("food_water", mr["negations_detected"])
        self.assertNotIn("food_water", mr["emergency_types"])

        unc = nlp.extract_sos_info("Maybe road blocked near school, shayad pani bhar gaya hai", danger_reported=True)
        self.assertIn("maybe", unc["uncertainty_flags"])
        self.assertEqual(unc["urgency"], "critical")  # Danger flag never lowered by uncertainty

        sim = nlp.semantic_similarity_score(
            "पाणी खूप वाढलं आहे, आम्ही छतावर अडकलो आहोत",
            "Pani bahut badh gaya hai chhat par log fanse hain",
        )
        self.assertGreaterEqual(sim, 0.42)

    def test_urgent_visibility_with_unavailable_imagery_weather_and_conflict(self):
        inc = self.client.post(
            "/api/incidents",
            headers=_hdr(self.cmd),
            json={"title": "Empty SOS No-Imagery Check", "severity": "critical", "area_name": "Kalyan"},
        ).json()["id"]

        # No satellite, no weather, no location -> urgent SOS still remains visible in urgent_queue and NOT dismissed!
        r1 = self.client.post(
            f"/api/drishti/incidents/{inc}/sos",
            headers=_hdr(self.cmd),
            json={"message": "Urgent medical help required immediately!", "danger_reported": True},
        ).json()
        self.assertEqual(r1["verification_category"], "insufficient_information")
        self.assertIsNone(r1["confidence_pct"])

        # Flag conflicting evidence -> urgent SOS remains in urgent_queue!
        r_conf = self.client.post(
            f"/api/drishti/incidents/{inc}/sos/{r1['report_id']}/verify",
            headers=_hdr(self.cmd),
            json={"action": "flag_conflicting", "notes": "Patrol could not locate caller on initial street sweep"},
        ).json()
        self.assertEqual(r_conf["verification_category"], "conflicting_evidence")

        listing = self.client.get(f"/api/drishti/incidents/{inc}/sos", headers=_hdr(self.cmd)).json()
        self.assertEqual(len(listing["urgent_queue"]), 1)
        self.assertEqual(listing["source_availability"]["satellite"], "Unavailable")
        self.assertEqual(listing["source_availability"]["weather"], "Unavailable")


if __name__ == "__main__":
    unittest.main()
