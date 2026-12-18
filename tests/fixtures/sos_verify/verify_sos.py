"""Acceptance verification script for Opportunity 3 (Multi-Source Emergency SOS Verification).

NOTE: DRISHTI-SOS/fixtures/ and original verify_sos.py were absent on disk;
this self-contained synthetic acceptance suite exercises multilingual NLP (EN/HI/MR/Hinglish/Mixed),
negation, uncertainty, 6-source spatial/weather/GIS/cluster/responder verification, independent duplicate flags,
critical safety rules, and Opportunity 1 + 2 + 3 interconnection end-to-end.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from api import auth, drishti_innovations, store  # noqa: E402
from api.main import app  # noqa: E402
from tests import harness  # noqa: E402


def _hdr(sess: dict) -> dict:
    return {"Authorization": f"Bearer {sess['token']}", "X-CSRF-Token": sess["csrf_token"]}


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        restore = harness.install(Path(td) / "sos_verify.sqlite3")
        try:
            with store.connect(True) as q:
                auth.create_user(q, username="cmd1", display_name="Commander", role="command", password="CommandPass!123")
                auth.create_user(q, username="sup1", display_name="Supplies Only", role="resources", password="SupplyPass!123")

            with TestClient(app) as client:
                cmd = client.post("/api/auth/login", json={"username": "cmd1", "password": "CommandPass!123"}).json()
                sup = client.post("/api/auth/login", json={"username": "sup1", "password": "SupplyPass!123"}).json()

                # 1. Reset isolated multilingual SOS exercise -> verify all categories + safety rules
                res = client.post("/api/drishti/exercise/sos/reset", headers=_hdr(cmd))
                assert res.status_code == 200, res.text
                out = res.json()
                inc = out["incident_id"]
                assert out["summary"]["total"] == 5
                assert out["summary"]["confirmed_by_responder"] >= 1
                assert out["summary"]["supported_by_multiple_sources"] >= 1
                assert out["summary"]["unverified"] >= 1
                assert out["summary"]["insufficient_information"] >= 1
                assert out["summary"]["possible_duplicate"] >= 1

                # Urgent SOS with missing location / insufficient info MUST still be in always-visible urgent_queue!
                no_loc_urgent = next(c for c in out["urgent_queue"] if c["location_mode"] == "unknown")
                assert no_loc_urgent["verification_category"] == "insufficient_information"
                assert no_loc_urgent["confidence_pct"] is None

                # Marathi + Hinglish pair -> both preserved separately (NEVER deleted/merged!), Hinglish flagged possible_duplicate
                dup_hinglish = next(c for c in out["all_reports"] if c["detected_language"] == "hinglish")
                assert dup_hinglish["possible_duplicate"] is True
                assert dup_hinglish["duplicate_of_report_id"] is not None
                assert any(c["detected_language"] == "mixed" and c["verification_category"] == "unverified" for c in out["all_reports"])

                # Hindi report negated food ("खाने की जरूरत नहीं") -> medical_emergency extracted, food_water excluded!
                hi_card = next(c for c in out["all_reports"] if c["detected_language"] == "hi")
                assert "medical_emergency" in hi_card["extracted"]["emergency_types"]
                assert "food_water" in hi_card["extracted"]["negations_detected"]
                assert "food_water" not in hi_card["extracted"]["emergency_types"]

                # Non-responder/resources role cannot perform ground confirmation (HTTP 403)!
                r_forbid = client.post(
                    f"/api/drishti/incidents/{inc}/sos/{no_loc_urgent['report_id']}/verify",
                    headers=_hdr(sup),
                    json={"action": "responder_confirm", "notes": "Unauthorized attempt"},
                )
                assert r_forbid.status_code == 403

                # 2. Verify full 3-module interconnection: Kolhapur (Opp 1) + Rescue Plan (Opp 2) + SOS Submit (Opp 3)
                kol = client.post("/api/drishti/exercise/kolhapur/reset", headers=_hdr(cmd)).json()
                kinc = kol["incident_id"]
                with store.connect(True) as q:
                    drishti_innovations.compute_and_propose_replan(
                        q,
                        incident_id=kinc,
                        trigger_event_id=None,
                        replan_reason="Connected baseline plan",
                        actor_id=None,
                        is_demo=True,
                        initial_approved=True,
                        input_revision=1,
                    )
                # Submit SOS in the northern flooded half of Settlement A -> GeoTIFF raster sample supports Flood + Opp 1 A turns sos_received + Opp 2 proposes Plan v2 + Commander Notif created!
                a_ring = kol["communities"][0]["geometry"]["coordinates"][0]
                a_lons = [p[0] for p in a_ring]
                a_lats = [p[1] for p in a_ring]
                sos_lon = sum(a_lons) / len(a_lons)
                sos_lat = min(a_lats) + 0.75 * (max(a_lats) - min(a_lats))
                sos_resp = client.post(
                    f"/api/drishti/incidents/{kinc}/sos",
                    headers=_hdr(cmd),
                    json={
                        "message": "पाणी घरात शिरलं आहे, Shiroli Ward A येथे त्वरित मदत हवी आहे!",
                        "landmark": "Shiroli Ward A",
                        "latitude": sos_lat,
                        "longitude": sos_lon,
                        "danger_reported": True,
                    },
                ).json()
                assert sos_resp["evidence_sources"]["2_sentinel1_flood"]["supports"] is True
                ov_after = client.get(f"/api/drishti/incidents/{kinc}/communities", headers=_hdr(cmd)).json()
                assert next(c for c in ov_after["communities"] if c["community_id"] == "A")["state"] == "sos_received"
                plans_after = client.get(f"/api/drishti/incidents/{kinc}/plans", headers=_hdr(cmd)).json()
                assert len(plans_after["plans"]) == 2 and plans_after["plans"][0]["status"] == "proposed"
                assert len([n for n in plans_after["notifications"] if n["status"] == "unread"]) >= 1
                print("PASS  SOS Verification (EN/HI/MR/Hinglish/Mixed, negation, Sentinel-1 pixel check, duplicate flag, Opp 1+2+3 sync)")
        finally:
            restore()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
