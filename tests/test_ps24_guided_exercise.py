"""Comprehensive verification tests for DRISHTI PS24 Kalyan-Titwala Guided Exercise & SACHET CAP adapter."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from api import auth, guided_exercise as gx, store
from api.main import app
from api.providers import sachet
from tests import harness

SAMPLE_CAP_ALERT = """<?xml version="1.0" encoding="UTF-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
  <identifier>MH-THANE-2026-001</identifier>
  <sender>sdma-maharashtra-test@example.invalid</sender>
  <sent>2026-07-15T10:00:00+05:30</sent>
  <status>Actual</status>
  <msgType>Alert</msgType>
  <scope>Public</scope>
  <info>
    <language>en-IN</language>
    <urgency>Expected</urgency>
    <severity>Moderate</severity>
    <certainty>Likely</certainty>
    <effective>2026-07-15T10:00:00+05:30</effective>
    <expires>2026-12-31T23:59:00+05:30</expires>
    <headline>Heavy rain alert for Thane district</headline>
    <description>Context advisory only.</description>
    <instruction>Follow local authority instructions.</instruction>
    <area>
      <areaDesc>Thane, Maharashtra</areaDesc>
      <polygon>19.20,73.10 19.30,73.10 19.30,73.22 19.20,73.22 19.20,73.10</polygon>
    </area>
  </info>
</alert>"""

SAMPLE_CAP_CANCEL = """<?xml version="1.0" encoding="UTF-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
  <identifier>MH-THANE-2026-002</identifier>
  <sender>sdma-maharashtra-test@example.invalid</sender>
  <sent>2026-07-15T12:00:00+05:30</sent>
  <status>Actual</status>
  <msgType>Cancel</msgType>
  <references>sdma-maharashtra-test@example.invalid,MH-THANE-2026-001,2026-07-15T10:00:00+05:30</references>
</alert>"""


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    d = r.json()
    return {"Authorization": f"Bearer {d['token']}", "X-CSRF-Token": d["csrf_token"]}


class TestPS24GuidedExercise(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        db_path = Path(self._tmp.name) / "ps24.sqlite3"
        self._restore = harness.install(db_path)
        with store.connect(True) as q:
            auth.create_user(q, username="cmd_ps24", display_name="Command Officer", role="command", password="CommandPass!123")
            auth.create_user(q, username="res_ps24", display_name="Rescue Lead", role="rescue", password="RescuePass!123")
            auth.create_user(q, username="sup_ps24", display_name="Resources Officer", role="resources", password="SupplyPass!123")
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self._restore()
        self._tmp.cleanup()

    def test_sachet_cap_parse_dedup_and_cancel(self):
        cmd = _login(self.client, "cmd_ps24", "CommandPass!123")
        # HTML response must fail honestly
        bad = self.client.post("/api/sources/sachet/ingest", headers=cmd, json={"xml_text": "<!DOCTYPE html><html><body>Portal</body></html>"})
        self.assertEqual(bad.status_code, 422)

        # Ingest alert twice -> second deduplicated
        r1 = self.client.post("/api/sources/sachet/ingest", headers=cmd, json={"xml_text": SAMPLE_CAP_ALERT, "is_exercise": False})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["inserted"], 1)
        r2 = self.client.post("/api/sources/sachet/ingest", headers=cmd, json={"xml_text": SAMPLE_CAP_ALERT, "is_exercise": False})
        self.assertEqual(r2.json()["deduplicated"], 1)

        st = self.client.get("/api/sources/status", headers=cmd).json()
        self.assertEqual(st["providers"]["sachet"]["live_state"], "ok")

        # Cancel alert -> active drops to 0, state becomes no_active_alert
        r3 = self.client.post("/api/sources/sachet/ingest", headers=cmd, json={"xml_text": SAMPLE_CAP_CANCEL, "is_exercise": False})
        self.assertEqual(r3.json()["cancelled"], 1)
        st2 = self.client.get("/api/sources/status", headers=cmd).json()
        self.assertEqual(st2["providers"]["sachet"]["live_state"], "no_active_alert")

    def test_preflight_exposure_routing_and_ortools_fairness(self):
        pf_detour = gx.run_preflight(branch="detour")
        self.assertTrue(pf_detour["ok"], pf_detour)
        self.assertTrue(pf_detour["east_preview"]["flagged"])
        self.assertGreaterEqual(pf_detour["east_preview"]["coverage_pct"], 80.0)
        self.assertGreaterEqual(pf_detour["east_preview"]["overlap_pct"], 30.0)

        pf_no_route = gx.run_preflight(branch="no_route")
        self.assertTrue(pf_no_route["ok"], pf_no_route)

        # Direct no-route verification
        r_res_nr = gx.compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="rescue_4x4", branch="no_route", closed_edges=set(gx.BRIDGE_EDGE_IDS))
        self.assertFalse(r_res_nr["ok"])
        self.assertEqual(r_res_nr["status"], "No verified road route")

    def test_full_10_beat_bridge_event_and_human_safeguards(self):
        cmd = _login(self.client, "cmd_ps24", "CommandPass!123")
        res = _login(self.client, "res_ps24", "RescuePass!123")
        sup = _login(self.client, "sup_ps24", "SupplyPass!123")

        # Start guided exercise
        run = self.client.post("/api/exercise/runs", headers=cmd, json={"mode": "guided_exercise", "branch": "detour"}).json()
        rid = run["id"]

        # Beats 1..4 automatic
        for expected_beat in (1, 2, 3, 4):
            run = self.client.post(f"/api/exercise/runs/{rid}/step", headers=cmd).json()
            self.assertEqual(run["current_beat"], expected_beat)

        # Beat 5 highlights East and pauses for human review
        run = self.client.post(f"/api/exercise/runs/{rid}/step", headers=cmd).json()
        self.assertEqual(run["current_beat"], 5)
        self.assertEqual(run["play_state"], "waiting_human")
        east = next(s for s in run["settlements"] if s["name"] == "East")
        self.assertEqual(east["flag"], "Possible flood exposure · no recent SOS received · verification suggested")

        # Automatic step MUST NOT bypass human gate!
        self.assertEqual(self.client.post(f"/api/exercise/runs/{rid}/step", headers=cmd).status_code, 409)

        # Incomplete reporting window -> "Reporting status unknown"
        toggled = self.client.post(f"/api/exercise/runs/{rid}/toggle-reporting-window", headers=cmd, json={"reporting_window_complete": False, "intake_healthy": True}).json()
        east_inc = next(s for s in toggled["settlements"] if s["name"] == "East")
        self.assertEqual(east_inc["flag"], "Reporting status unknown")
        self.client.post(f"/api/exercise/runs/{rid}/toggle-reporting-window", headers=cmd, json={"reporting_window_complete": True, "intake_healthy": True})

        # Command reviews gap
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=cmd, json={"gate_key": "review_coverage_gap", "decision": "approve", "rationale": "East meets coverage rule", "expected_proposal_version": run["proposal_version"]}).json()

        # Beat 6: send verification (resources role MUST be rejected 403)
        run = self.client.post(f"/api/exercise/runs/{rid}/step", headers=cmd).json()
        self.assertEqual(
            self.client.post(f"/api/exercise/runs/{rid}/decide", headers=sup, json={"gate_key": "send_verification", "decision": "approve", "rationale": "Unauthorized attempt", "expected_proposal_version": run["proposal_version"]}).status_code,
            403,
        )
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=cmd, json={"gate_key": "send_verification", "decision": "approve", "rationale": "Dispatching check request", "expected_proposal_version": run["proposal_version"]}).json()
        # Rescue verifies East as observed
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=res, json={"gate_key": "rescue_verify_field", "decision": "approve", "rationale": "Visual water check complete", "expected_proposal_version": run["proposal_version"], "verification_outcome": "observed"}).json()
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=cmd, json={"gate_key": "review_verification", "decision": "approve", "rationale": "Reviewed rescue finding", "expected_proposal_version": run["proposal_version"]}).json()

        # Beat 7: Initial plan computed by OR-Tools -> 20/20/20
        run = self.client.post(f"/api/exercise/runs/{rid}/step", headers=cmd).json()
        self.assertEqual(run["initial_allocation"]["allocations"], {"East": 20, "North": 20, "West": 20})
        self.assertEqual(run["initial_allocation"]["confirmed_delivered"], 0)

        # Role isolation: Rescue & Resources do NOT receive private citizen SOS text
        res_view = self.client.get(f"/api/exercise/runs/{rid}", headers=res).json()
        sup_view = self.client.get(f"/api/exercise/runs/{rid}", headers=sup).json()
        self.assertEqual(res_view["sos_reports"], [])
        self.assertEqual(sup_view["sos_reports"], [])

        # All 3 roles approve initial plan
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=cmd, json={"gate_key": "initial_command_approve", "decision": "approve", "rationale": "Initial plan ok", "expected_proposal_version": run["proposal_version"]}).json()
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=res, json={"gate_key": "initial_rescue_accept", "decision": "approve", "rationale": "Rescue ready", "expected_proposal_version": run["proposal_version"]}).json()
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=sup, json={"gate_key": "initial_resources_approve", "decision": "approve", "rationale": "Reserve 60 kits", "expected_proposal_version": run["proposal_version"]}).json()
        self.assertEqual(run["committed_reservation"]["allocations"], {"East": 20, "North": 20, "West": 20})

        # Beat 8: Judge simulates bridge obstruction -> PENDING only, zero closed edges, booking retained!
        stale_prop_v = run["proposal_version"]
        run = self.client.post(f"/api/exercise/runs/{rid}/bridge-obstruction", headers=cmd, json={"notes": "Judge simulated obstruction"}).json()
        self.assertTrue(run["conflicted_guidance"])
        self.assertEqual(run["closed_edges"], [])
        self.assertEqual(run["committed_reservation"]["total_reserved"], 60)

        # Stale proposal_version MUST fail with 409!
        self.assertEqual(
            self.client.post(f"/api/exercise/runs/{rid}/decide", headers=cmd, json={"gate_key": "confirm_bridge_closure", "decision": "approve", "rationale": "Stale click", "expected_proposal_version": stale_prop_v}).status_code,
            409,
        )

        # Command explicitly confirms bridge closure with hold_assignments=True -> BOTH directed edges closed!
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=cmd, json={"gate_key": "confirm_bridge_closure", "decision": "approve", "rationale": "Confirmed bridge submerged", "expected_proposal_version": run["proposal_version"], "hold_assignments": True}).json()
        self.assertEqual(set(run["closed_edges"]), set(gx.BRIDGE_EDGE_IDS))
        self.assertTrue(run["committed_reservation"]["unavailable_for_dispatch"])
        self.assertEqual(run["committed_reservation"]["total_reserved"], 60)  # Never auto-released!
        self.assertTrue(run["revised_routes"]["east_rescue"]["ok"])  # 4x4 detour exists
        self.assertFalse(run["revised_routes"]["east_truck"]["ok"])  # Heavy truck blocked
        self.assertEqual(run["revised_allocation"]["allocations"], {"East": 0, "North": 30, "West": 30})
        self.assertEqual(run["revised_allocation"]["unmet_demand"]["East"], 30)
        self.assertEqual(run["metrics"]["route_conflicts"], 0)

        # All 3 roles complete revised plan
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=cmd, json={"gate_key": "revised_command_approve", "decision": "approve", "rationale": "Revised route approved", "expected_proposal_version": run["proposal_version"]}).json()
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=res, json={"gate_key": "revised_rescue_ack", "decision": "approve", "rationale": "Detour accepted", "expected_proposal_version": run["proposal_version"]}).json()
        run = self.client.post(f"/api/exercise/runs/{rid}/decide", headers=sup, json={"gate_key": "revised_resources_approve", "decision": "approve", "rationale": "Atomic replacement 30/30/0", "expected_proposal_version": run["proposal_version"]}).json()
        self.assertEqual(run["committed_reservation"]["allocations"], {"East": 0, "North": 30, "West": 30})
        self.assertIsNotNone(run["metrics"]["coordination_time_ms"])
        self.assertIsNotNone(run["metrics"]["approved_response_plan_time_ms"])

        # Beat 10: Exports & Restart preserves previous history
        exp_json = self.client.get(f"/api/exercise/runs/{rid}/export?format=json", headers=cmd)
        self.assertEqual(exp_json.status_code, 200)
        exp_csv = self.client.get(f"/api/exercise/runs/{rid}/export?format=csv", headers=cmd)
        self.assertEqual(exp_csv.status_code, 200)
        self.assertIn("seq,beat,event_type", exp_csv.text)

        # Comparison with no manual run displays "Comparison not measured"
        cmp_empty = self.client.get(f"/api/exercise/runs/{rid}/compare", headers=cmd).json()
        self.assertEqual(cmp_empty["status"], "Comparison not measured")

        # n=30 warm-run engineering latency benchmark
        bench = self.client.post("/api/exercise/benchmark?trials=30&branch=detour", headers=cmd).json()
        self.assertEqual(bench["failures"], 0)
        self.assertEqual(bench["route_replan"]["n"], 30)
        self.assertLess(bench["route_replan"]["p95_ms"], 2000.0)
        self.assertLess(bench["combined_route_and_allocation"]["p95_ms"], 5000.0)

        # Restart creates fresh run preserving old run audit history
        run2 = self.client.post("/api/exercise/runs", headers=cmd, json={"mode": "guided_exercise", "branch": "no_route", "parent_run_id": rid}).json()
        self.assertNotEqual(run2["id"], rid)
        old_check = self.client.get(f"/api/exercise/runs/{rid}", headers=cmd).json()
        self.assertGreater(len(old_check["decisions"]), 5)


if __name__ == "__main__":
    unittest.main()
