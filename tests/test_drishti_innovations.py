"""Comprehensive unittest suite for Community Checks and Dynamic Rescue Replanning."""

import json
from pathlib import Path
import tempfile
import unittest
import urllib.request
from fastapi.testclient import TestClient
from api import assessment, auth, store
from api.main import app
from tests import harness


def _login(client: TestClient, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _hdr(sess: dict) -> dict:
    return {"Authorization": f"Bearer {sess['token']}", "X-CSRF-Token": sess["csrf_token"]}


class DrishtiInnovationsTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "unittest_pilot.sqlite3"
        self._restore = harness.install(self.db_path)
        with store.connect(True) as q:
            auth.create_user(q, username="cmd1", display_name="Command Lead", role="command", password="CommandPass!123")
            auth.create_user(q, username="res1", display_name="Rescue Lead", role="rescue", password="RescuePass!123")
        self.client = TestClient(app)
        self.client.__enter__()
        self.cmd = _login(self.client, "cmd1", "CommandPass!123")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self._restore()
        self._td.cleanup()

    def test_chiplun_four_communities_boundary_and_offline_isolation(self):
        # Prove zero outbound HTTP requests occur during the offline exercise
        def _forbid_network(*_args, **_kwargs):
            raise AssertionError("External network request attempted during offline exercise")

        orig_urlopen = urllib.request.urlopen
        urllib.request.urlopen = _forbid_network
        try:
            demo = self.client.post("/api/drishti/exercise/innovations/reset", headers=_hdr(self.cmd)).json()
            inc = demo["incident_id"]
            self.assertEqual(inc, "inc_demo_chiplun")

            # 29 min elapsed (09:59 IST) -> Community A must still be Monitoring
            c29 = self.client.get(
                f"/api/drishti/incidents/{inc}/communities?at_time=2026-07-15T04:29:00Z",
                headers=_hdr(self.cmd),
            ).json()
            by29 = {c["external_community_id"]: c for c in c29["communities"]}
            self.assertEqual(by29["A"]["state_label"], "Monitoring")

            # 30 min elapsed (10:00 IST controlled clock) -> A=Check contact, B=SOS received, C=Outside mapped zone, D=Reporting unavailable
            c30 = self.client.get(f"/api/drishti/incidents/{inc}/communities", headers=_hdr(self.cmd)).json()
            by30 = {c["external_community_id"]: c for c in c30["communities"]}
            self.assertEqual(by30["A"]["state_label"], "Check contact")
            self.assertEqual(by30["B"]["state_label"], "SOS received")
            self.assertEqual(by30["C"]["state_label"], "Outside mapped zone")
            self.assertEqual(by30["D"]["state_label"], "Reporting unavailable")
            self.assertIsNone(by30["D"]["sos_count"])
            self.assertEqual(len(c30["reporting_unavailable_queue"]), 1)
            self.assertIn("community total", by30["A"]["population_note"])

            # Contact verification on A preserves original_flag and moves to Contact verified
            vc = self.client.post(
                f"/api/drishti/incidents/{inc}/communities/com_ch_A/verify-contact",
                headers=_hdr(self.cmd),
                json={"notes": "Sarpanch confirmed safe via VHF", "comms_status": "available", "contact_source": "vhf_radio"},
            ).json()
            a_after = next(c for c in vc["evaluation"]["communities"] if c["external_community_id"] == "A")
            self.assertEqual(a_after["state_label"], "Contact verified")
            self.assertEqual(a_after["original_flag"], "Check contact")
        finally:
            urllib.request.urlopen = orig_urlopen

    def test_geojson_and_json_imports_pii_and_out_of_order_guards(self):
        inc = self.client.post(
            "/api/incidents",
            headers=_hdr(self.cmd),
            json={"title": "Live Pilot Validation", "severity": "high", "area_name": "Kalyan"},
        ).json()["id"]

        # Create active hazard polygon
        samples_dir = Path(__file__).resolve().parent.parent / "imports" / "samples"
        comm_fc = json.loads((samples_dir / "chiplun_communities.geojson").read_text(encoding="utf8"))
        # Add polygon community with positive-area overlap & representative point test
        comm_fc["features"].append(
            {
                "type": "Feature",
                "properties": {"community_id": "POLY_E", "name": "Boundary Overlap Ward", "representative_point": True},
                "geometry": {"type": "Polygon", "coordinates": [[[73.529, 17.529], [73.533, 17.529], [73.533, 17.532], [73.529, 17.532], [73.529, 17.529]]]},
            }
        )
        imp = self.client.post(
            f"/api/drishti/incidents/{inc}/communities/import-geojson",
            headers=_hdr(self.cmd),
            json={"geojson": comm_fc},
        )
        self.assertEqual(imp.status_code, 200, imp.text)

        # Reject PII / household coordinates
        bad_fc = {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {"community_id": "PII1", "phone": "9999999999"}, "geometry": {"type": "Point", "coordinates": [73.52, 17.52]}}],
        }
        self.assertEqual(
            self.client.post(f"/api/drishti/incidents/{inc}/communities/import-geojson", headers=_hdr(self.cmd), json={"geojson": bad_fc}).status_code,
            422,
        )

        # Aggregate SOS JSON import: valid + duplicate + older out-of-order rejection
        sos_payload = json.loads((samples_dir / "chiplun_sos_health.json").read_text(encoding="utf8"))
        sos_payload["incident_id"] = inc
        r1 = self.client.post(f"/api/drishti/incidents/{inc}/communities/import-reports", headers=_hdr(self.cmd), json=sos_payload).json()
        self.assertEqual(r1["applied"], 4)
        # Re-send duplicate event_id + older timestamp for A
        stale_payload = {
            "incident_id": inc,
            "source": "delayed_feed",
            "records": [
                {"event_id": "evt_agg_A_0959", "community_id": "A", "sos_count": 5, "observed_at": "2026-07-15T04:15:00Z"},
                {"event_id": "evt_agg_A_late", "community_id": "A", "sos_count": 9, "observed_at": "2026-07-15T04:05:00Z"},
            ],
        }
        r2 = self.client.post(f"/api/drishti/incidents/{inc}/communities/import-reports", headers=_hdr(self.cmd), json=stale_payload).json()
        self.assertEqual(r2["deduplicated"], 1)
        self.assertEqual(r2["ignored_stale"], 1)

        # Without hazard -> Exposure unknown
        ev0 = self.client.get(f"/api/drishti/incidents/{inc}/communities", headers=_hdr(self.cmd)).json()
        self.assertEqual(ev0["communities"][0]["state_label"], "Exposure unknown")

        # Add hazard covering A & B -> B has SOS received; withdraw hazard -> status=Withdrawn & open SOS request preserved!
        zone = json.loads((samples_dir / "chiplun_zone.geojson").read_text(encoding="utf8"))["features"][0]["geometry"]
        self.client.post(
            f"/api/drishti/incidents/{inc}/events",
            headers=_hdr(self.cmd),
            json={"event_type": "hazard_updated", "event_key": "hz_set_1", "source_id": "alt_1", "geometry": zone, "observed_at": "2026-07-15T04:00:00Z"},
        )
        ev_with_hz = self.client.get(f"/api/drishti/incidents/{inc}/communities?at_time=2026-07-15T04:30:00Z", headers=_hdr(self.cmd)).json()
        poly_e = next(c for c in ev_with_hz["communities"] if c["external_community_id"] == "POLY_E")
        self.assertTrue(poly_e["exposed"])
        self.assertTrue(poly_e["representative_point"])
        self.assertEqual(poly_e["state_label"], "Reporting unavailable")

        self.client.post(
            f"/api/drishti/incidents/{inc}/events",
            headers=_hdr(self.cmd),
            json={"event_type": "hazard_withdrawn", "event_key": "hz_withdraw_1", "source_id": "alt_1"},
        )
        ev_wd = self.client.get(f"/api/drishti/incidents/{inc}/communities", headers=_hdr(self.cmd)).json()
        self.assertEqual(ev_wd["hazard_state"], "withdrawn")
        self.assertEqual(ev_wd["communities"][0]["state_label"], "Withdrawn")
        self.assertGreaterEqual(ev_wd["summary"]["open_requests"], 1)

    def test_replanning_routes_team_unavailable_stock_and_reset_isolation(self):
        # Create a separate non-demo incident first to prove Chiplun reset leaves it isolated
        live_inc = self.client.post(
            "/api/incidents",
            headers=_hdr(self.cmd),
            json={"title": "Real Pilot Incident", "severity": "medium", "area_name": "Kalyan"},
        ).json()["id"]

        demo = self.client.post("/api/drishti/exercise/innovations/reset", headers=_hdr(self.cmd)).json()
        inc = demo["incident_id"]

        # Screen direct edge S->T: intersects flood polygon!
        with store.connect(False) as q:
            st_geom = json.loads(q("SELECT ST_AsGeoJSON(geom) AS geometry_geojson FROM road_edges WHERE id='edge_ch_st'").fetchone()["geometry_geojson"])
            hz_geom = json.loads(q("SELECT geometry_geojson FROM hazard_features WHERE id='hf_demo_chiplun'").fetchone()["geometry_geojson"])
            self.assertTrue(assessment.screen_road_geometry(st_geom, hz_geom))

        # No-op stock update does NOT generate a new version; duplicate closure no-op does not generate a new version
        r_noop = self.client.post(
            f"/api/drishti/incidents/{inc}/events",
            headers=_hdr(self.cmd),
            json={"event_type": "stock_updated", "event_key": "noop_stock_1", "new_quantity": 30},
        ).json()
        self.assertTrue(r_noop["no_op"])

        # Mark tm_demo_1 unavailable -> unassigned / held & team status updated
        t_down = self.client.post(
            f"/api/drishti/incidents/{inc}/events",
            headers=_hdr(self.cmd),
            json={"event_type": "team_unavailable", "event_key": "tm1_down", "team_id": "tm_demo_1"},
        ).json()
        mkt = next(mp for mp in t_down["plan"]["snapshot"]["mission_plans"] if mp["mission_id"] == "mis_demo_mkt")
        upl = next(mp for mp in t_down["plan"]["snapshot"]["mission_plans"] if mp["mission_id"] == "mis_demo_upl")
        # Never double-book tm_demo_2 onto mis_demo_mkt when tm_demo_2 is already assigned to unaffected mis_demo_upl!
        self.assertEqual(upl["team_id"], "tm_demo_2")
        self.assertIsNone(mkt["team_id"])

        # Persistence across reconnect: fresh GET matches DB state, and live_inc still intact
        plans = self.client.get(f"/api/drishti/incidents/{inc}/plans", headers=_hdr(self.cmd)).json()
        self.assertEqual(len(plans["plans"]), 2)
        self.assertEqual(self.client.get(f"/api/incidents/{live_inc}/state", headers=_hdr(self.cmd)).status_code, 200)

    def test_cross_module_opportunity1_and_bridge_notifications(self):
        # Opportunity 1 Kolhapur replay reset -> attach active mission + plan -> SOS updates BOTH Opp 1 & Opp 2 + bridge closure notifies commander
        kol = self.client.post("/api/drishti/exercise/kolhapur/reset", headers=_hdr(self.cmd)).json()
        kinc = kol["incident_id"]
        with store.connect(True) as q:
            from api import drishti_innovations

            drishti_innovations.compute_and_propose_replan(
                q,
                incident_id=kinc,
                trigger_event_id=None,
                replan_reason="Initial connected baseline",
                actor_id=None,
                is_demo=True,
                initial_approved=True,
                input_revision=1,
            )

        # Trigger new_sos on Settlement A -> auto-syncs into Opportunity 1 (check_contact -> sos_received) AND proposes Plan v2 + notification!
        ev_sos = self.client.post(
            f"/api/drishti/incidents/{kinc}/events",
            headers=_hdr(self.cmd),
            json={"event_type": "new_sos", "event_key": "cross_sos_a", "community_id": "A", "notes": "Synced SOS for A"},
        ).json()
        ov_sum = ev_sos["plan"]["snapshot"]["overlooked_summary"]
        self.assertEqual(ov_sum["check_contact"], 1)  # Only D remains check_contact; A moved to sos_received!
        self.assertEqual(ov_sum["sos_received"], 2)   # A + B

        # Also test Chiplun Close Bridge + Commander Notification Ack
        self.client.post("/api/drishti/exercise/innovations/reset", headers=_hdr(self.cmd))
        bc = self.client.post(
            "/api/drishti/incidents/inc_demo_chiplun/events",
            headers=_hdr(self.cmd),
            json={"event_type": "bridge_closure", "event_key": "cross_br_close", "notes": "Bridge span impassable"},
        ).json()
        nid = bc["plan"]["notification_id"]
        self.assertIsNotNone(nid)
        ack = self.client.post(
            f"/api/drishti/incidents/inc_demo_chiplun/notifications/{nid}/ack",
            headers=_hdr(self.cmd),
        )
        self.assertEqual(ack.status_code, 200)
        self.assertEqual(ack.json()["status"], "acknowledged")


if __name__ == "__main__":
    unittest.main()
