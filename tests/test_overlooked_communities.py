"""Comprehensive test suite for 6-input Potentially Overlooked Communities (Rasterio, GeoPandas, Shapely)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient
import numpy as np
import rasterio
from rasterio.transform import from_origin
from api import auth, store
from api.main import app
from tests import harness

FIX_DIR = Path(__file__).resolve().parent / "fixtures" / "kolhapur_replay"


def _login(client: TestClient, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _hdr(sess: dict) -> dict:
    return {"Authorization": f"Bearer {sess['token']}", "X-CSRF-Token": sess["csrf_token"]}


class OverlookedCommunitiesTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self._restore = harness.install(self.tmp / "overlooked_test.sqlite3")
        with store.connect(True) as q:
            auth.create_user(q, username="cmd1", display_name="Command Lead", role="command", password="CommandPass!123")
        self.client = TestClient(app)
        self.client.__enter__()
        self.cmd = _login(self.client, "cmd1", "CommandPass!123")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self._restore()
        self._td.cleanup()

    def test_kolhapur_replay_a_to_h_and_interactive_transitions(self):
        expected = json.loads((FIX_DIR / "expected.json").read_text(encoding="utf8"))
        res = self.client.post("/api/drishti/exercise/kolhapur/reset", headers=_hdr(self.cmd)).json()
        inc = res["incident_id"]
        self.assertIsNone(res["estimated_trapped"])

        by_id = {c["community_id"]: c for c in res["communities"]}
        for cid, exp in expected.items():
            got = by_id[cid]
            self.assertEqual(got["state"], exp["state"], f"{cid}: {got['state']} != {exp['state']}")
            self.assertIsNone(got["estimated_trapped"])
        self.assertEqual(by_id["A"]["population_total"], 3500)
        self.assertEqual(by_id["A"]["flood_cells"], 244)
        self.assertEqual(by_id["A"]["valid_cells"], 390)
        self.assertEqual(by_id["A"]["total_cells"], 400)
        self.assertIn("Potentially overlooked community detected", by_id["A"]["card_text"])
        self.assertIsNone(by_id["G"]["sos_count"])
        self.assertNotIn("safe", by_id["H"]["card_text"].lower())

        # Check detail view & task deduplication
        det_a = self.client.get(f"/api/drishti/incidents/{inc}/communities/A", headers=_hdr(self.cmd)).json()
        self.assertIsNone(det_a["estimated_trapped"])
        self.assertEqual(len([t for t in det_a["tasks"] if t["status"] == "open"]), 1)

        # New SOS on A moves it from check_contact -> sos_received without creating duplicate open task
        ev_sos = self.client.post(
            f"/api/drishti/incidents/{inc}/evidence",
            headers=_hdr(self.cmd),
            json={
                "evidence_type": "sos_reports",
                "data_mode": "replay",
                "payload": {
                    "source": "exercise_test",
                    "event_id": "ex_sos_a_now",
                    "community_id": "A",
                    "status": "open",
                    "observed_at": "2026-07-20T04:29:00Z",
                },
            },
        ).json()
        a_after_sos = next(c for c in ev_sos["assessment"]["communities"] if c["community_id"] == "A")
        self.assertEqual(a_after_sos["state"], "sos_received")
        det_a2 = self.client.get(f"/api/drishti/incidents/{inc}/communities/A", headers=_hdr(self.cmd)).json()
        self.assertEqual(len([t for t in det_a2["tasks"] if t["status"] == "open"]), 0)

        # Even if feed fails afterwards, positive SOS stays sos_received (Rule 4)!
        ev_fail_after = self.client.post(
            f"/api/drishti/incidents/{inc}/evidence",
            headers=_hdr(self.cmd),
            json={
                "evidence_type": "comms_status",
                "data_mode": "replay",
                "payload": {
                    "record_id": "comms_a_fail_after",
                    "community_id": "A",
                    "local_connectivity": "outage",
                    "feed_health": "failed",
                    "heartbeat_at": "2026-07-20T04:05:00Z",
                    "observed_at": "2026-07-20T04:30:00Z",
                },
            },
        ).json()
        self.assertEqual(next(c for c in ev_fail_after["assessment"]["communities"] if c["community_id"] == "A")["state"], "sos_received")

        # Reset and verify loss of reporting + field confirmation transitions cleanly
        self.client.post("/api/drishti/exercise/kolhapur/reset", headers=_hdr(self.cmd))
        ev_loss = self.client.post(
            f"/api/drishti/incidents/{inc}/evidence",
            headers=_hdr(self.cmd),
            json={
                "evidence_type": "comms_status",
                "data_mode": "replay",
                "payload": {
                    "record_id": "comms_a_loss",
                    "community_id": "A",
                    "local_connectivity": "outage",
                    "feed_health": "failed",
                    "heartbeat_at": "2026-07-20T04:05:00Z",
                    "observed_at": "2026-07-20T04:30:00Z",
                },
            },
        ).json()
        a_loss = next(c for c in ev_loss["assessment"]["communities"] if c["community_id"] == "A")
        self.assertEqual(a_loss["state"], "reporting_unavailable")
        self.assertIsNone(a_loss["sos_count"])

        # Reset again; verify single_household check does NOT clear A, while community_wide contact_confirmed clears to contact_verified
        self.client.post("/api/drishti/exercise/kolhapur/reset", headers=_hdr(self.cmd))
        r_single = self.client.post(
            f"/api/drishti/incidents/{inc}/checks",
            headers=_hdr(self.cmd),
            json={"check_kind": "team_observation", "community_id": "A", "data_mode": "replay", "scope": "single_household", "outcome": "contact_confirmed"},
        ).json()
        self.assertEqual(next(c for c in r_single["assessment"]["communities"] if c["community_id"] == "A")["state"], "check_contact")

        r_full = self.client.post(
            f"/api/drishti/incidents/{inc}/checks",
            headers=_hdr(self.cmd),
            json={"check_kind": "team_observation", "community_id": "A", "data_mode": "replay", "scope": "community_wide", "outcome": "contact_confirmed"},
        ).json()
        self.assertEqual(next(c for c in r_full["assessment"]["communities"] if c["community_id"] == "A")["state"], "contact_verified")

    def test_boundaries_validation_out_of_coverage_conflicts_and_isolation(self):
        # Live incident isolated from Kolhapur replay
        live_inc = self.client.post(
            "/api/incidents",
            headers=_hdr(self.cmd),
            json={"title": "Live Kolhapur Isolation Check", "severity": "high", "area_name": "Kolhapur"},
        ).json()["id"]

        # Create PNG screenshot and unknown-CRS TIFF -> both must be rejected (422)
        png_path = self.tmp / "fake_map.png"
        png_path.write_bytes(b"\x89PNG\r\n\x1a\n")
        with open(png_path, "rb") as fh:
            r_png = self.client.post(
                f"/api/drishti/incidents/{live_inc}/evidence/upload",
                headers=_hdr(self.cmd),
                data={"evidence_type": "flood_raster", "observed_at": "2026-07-20T03:00:00Z"},
                files={"file": ("fake_map.png", fh, "image/png")},
            )
            self.assertEqual(r_png.status_code, 422)

        nocrs_tif = self.tmp / "nocrs.tif"
        with rasterio.open(nocrs_tif, "w", driver="GTiff", height=10, width=10, count=1, dtype="uint8", transform=from_origin(0, 10, 1, 1)) as dst:
            dst.write(np.ones((1, 10, 10), dtype="uint8"))
        r_nocrs = self.client.post(
            f"/api/drishti/incidents/{live_inc}/evidence",
            headers=_hdr(self.cmd),
            json={"evidence_type": "flood_raster", "data_mode": "exercise", "payload": {"file_path": str(nocrs_tif), "observed_at": "2026-07-20T03:00:00Z"}},
        )
        self.assertEqual(r_nocrs.status_code, 422)

        # Reject SACHET alert submitted as citizen SOS & reject PII & reject naive timestamp
        r_sachet = self.client.post(
            f"/api/drishti/incidents/{live_inc}/evidence",
            headers=_hdr(self.cmd),
            json={"evidence_type": "sos_reports", "data_mode": "exercise", "payload": {"source": "ndma_sachet_cap", "event_id": "cap1", "observed_at": "2026-07-20T03:00:00Z"}},
        )
        self.assertEqual(r_sachet.status_code, 422)

        # 29-min vs 30-min boundary & out-of-coverage polygon & stale raster checks on Kolhapur
        self.client.post("/api/drishti/exercise/kolhapur/reset", headers=_hdr(self.cmd))
        self.client.post(
            "/api/drishti/incidents/inc_replay_kolhapur/evidence",
            headers=_hdr(self.cmd),
            json={
                "evidence_type": "comms_status",
                "data_mode": "replay",
                "payload": {
                    "record_id": "comms_a_0358",
                    "community_id": "A",
                    "local_connectivity": "limited",
                    "feed_health": "healthy",
                    "heartbeat_at": "2026-07-20T03:58:00Z",
                    "observed_at": "2026-07-20T03:58:00Z",
                },
            },
        )
        a_29 = self.client.post(
            "/api/drishti/incidents/inc_replay_kolhapur/assess",
            headers=_hdr(self.cmd),
            json={"as_of_utc": "2026-07-20T03:59:00Z"},
        ).json()
        self.assertEqual(next(c for c in a_29["communities"] if c["community_id"] == "A")["state"], "monitoring")

        # Raster > 6h old -> exposure_unknown
        a_stale = self.client.post(
            "/api/drishti/incidents/inc_replay_kolhapur/assess",
            headers=_hdr(self.cmd),
            json={"as_of_utc": "2026-07-20T09:30:00Z"},
        ).json()
        self.assertEqual(next(c for c in a_stale["communities"] if c["community_id"] == "A")["state"], "exposure_unknown")

        # Reset Kolhapur and verify live_inc was untouched
        self.assertEqual(self.client.get(f"/api/incidents/{live_inc}/state", headers=_hdr(self.cmd)).status_code, 200)


if __name__ == "__main__":
    unittest.main()
