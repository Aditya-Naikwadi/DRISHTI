"""Offline acceptance suite for Opportunity 6: Offline-First Emergency Communication (PWA + Audio + Cross-Module Sync)."""

from __future__ import annotations

from pathlib import Path
import secrets
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from api import auth, drishti_innovations, main, routing, store  # noqa: E402
from tests import harness  # noqa: E402


def _hdr(session: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {session['token']}", "X-CSRF-Token": session["csrf_token"]}


def run_offline_sos_acceptance() -> dict:
    created_audio_paths: list[Path] = []
    with tempfile.TemporaryDirectory() as td:
        restore = harness.install(Path(td) / "offline_sos.sqlite3")
        try:
            with store.connect(True) as q:
                auth.create_user(q, username="cmd_pwa", display_name="Command PWA", role="command", password="CmdPassword99!")
                res_uid = auth.create_user(q, username="res_pwa", display_name="Rescue PWA", role="rescue", password="ResPassword99!")
                auth.create_user(q, username="sup_pwa", display_name="Supply PWA", role="resources", password="SupPassword99!")

            with TestClient(main.app) as client:
                cmd = client.post("/api/auth/login", json={"username": "cmd_pwa", "password": "CmdPassword99!"}).json()
                res = client.post("/api/auth/login", json={"username": "res_pwa", "password": "ResPassword99!"}).json()
                sup = client.post("/api/auth/login", json={"username": "sup_pwa", "password": "SupPassword99!"}).json()

                # 1. Verify installable PWA assets & Service Worker headers
                mf = client.get("/manifest.webmanifest")
                assert mf.status_code == 200, mf.text
                mf_j = mf.json()
                assert mf_j["start_url"] == "/citizen" and mf_j["display"] == "standalone"
                sw = client.get("/sw.js")
                assert sw.status_code == 200 and sw.headers.get("service-worker-allowed") == "/", sw.headers
                assert "drishti-citizen-pwa-" in sw.text and "drishti-sos-sync" in sw.text
                assert client.get("/icons/icon-192.png").status_code == 200
                assert client.get("/icons/icon-512.png").status_code == 200
                assert client.get("/citizen").status_code == 200

                # Reset Chiplun exercise to obtain active communities, road graph, rescue plan, and stock
                rst = client.post("/api/drishti/exercise/innovations/reset", headers=_hdr(cmd))
                assert rst.status_code == 200, rst.text
                inc_id = rst.json()["incident_id"]
                assert client.post(f"/api/incidents/{inc_id}/members", headers=_hdr(cmd), json={"user_id": res_uid, "role": "rescue"}).status_code == 200

                with store.connect(True) as q:
                    q(
                        "INSERT INTO sites (id, incident_id, name, site_type, latitude, longitude, receiving_authorized, capacity, created_at) VALUES (%s,%s,%s,'shelter',19.242,73.138,TRUE,200,%s)",
                        ("site_pwa_1", inc_id, "Titwala Relief School", store.utcnow_iso()),
                    )
                    asg_before = q("SELECT COUNT(*) AS c FROM assignments WHERE incident_id=%s", (inc_id,)).fetchone()["c"]

                # 2. Public geo-cache contains verified site without any private citizen data
                gc = client.get("/api/citizen/geo-cache")
                assert gc.status_code == 200, gc.text
                gc_j = gc.json()
                assert any(s["name"] == "Titwala Relief School" for s in gc_j["sites"])
                assert "reports" not in gc_j and "phone" not in gc.text.lower()

                # 3. Urgent offline-queued Marathi SOS with GPS & voice unavailable (location_mode="unknown") + retry deduplication
                idem_1 = "off_" + secrets.token_hex(24)
                sec_1 = secrets.token_hex(32)
                sos_payload = {
                    "idempotency_key": idem_1,
                    "tracking_secret": sec_1,
                    "incident_id": inc_id,
                    "help_type": "evacuation",
                    "message": "पाणी घरात शिरले आहे, तात्काळ मदत हवी! (GPS unavailable offline submit)",
                    "headcount": None,
                    "danger_reported": True,
                    "location_mode": "unknown",
                    "submission_channel": "mobile",
                    "source_language": "mr",
                    "low_bandwidth": True,
                    "offline_queued": True,
                    "client_queued_at": "2026-12-19T00:10:00+00:00",
                }
                r1 = client.post("/api/reports", json=sos_payload)
                assert r1.status_code == 200, r1.text
                rep_id_1 = r1.json()["id"]

                # Simulate flaky network retries delivering exact same payload 3 times -> same report_id, no duplicates
                for _ in range(3):
                    dup = client.post("/api/reports", json=sos_payload)
                    assert dup.status_code == 200 and dup.json()["id"] == rep_id_1

                # Payload conflict on reused key must raise 409
                bad_dup = client.post("/api/reports", json={**sos_payload, "message": "Changed offline payload"})
                assert bad_dup.status_code == 409

                # 4. Separate voice audio attachment after urgent text SOS succeeds + retry deduplication + privacy checks
                audio_bytes = b"OggS\x00\x02fake_webm_opus_payload_for_offline_test"
                aud_key = f"aud_{idem_1}"
                a1 = client.post(
                    f"/api/reports/{rep_id_1}/audio",
                    data={"tracking_secret": sec_1, "idempotency_key": aud_key, "duration_s": "4.2"},
                    files={"file": ("voice.webm", audio_bytes, "audio/webm")},
                )
                assert a1.status_code == 200 and a1.json()["duplicate_skipped"] is False, a1.text
                with store.connect(False) as q:
                    arow = q("SELECT storage_path FROM citizen_report_audio WHERE report_id=%s", (rep_id_1,)).fetchone()
                    if arow:
                        created_audio_paths.append(Path(arow["storage_path"]))

                # Retry same audio chunk -> idempotent replay
                a2 = client.post(
                    f"/api/reports/{rep_id_1}/audio",
                    data={"tracking_secret": sec_1, "idempotency_key": aud_key, "duration_s": "4.2"},
                    files={"file": ("voice.webm", audio_bytes, "audio/webm")},
                )
                assert a2.status_code == 200 and a2.json()["duplicate_skipped"] is True

                # Wrong tracking secret rejected (403); non-audio rejected (415)
                assert (
                    client.post(
                        f"/api/reports/{rep_id_1}/audio",
                        data={"tracking_secret": secrets.token_hex(32), "idempotency_key": "aud_bad_" + secrets.token_hex(12)},
                        files={"file": ("v.webm", audio_bytes, "audio/webm")},
                    ).status_code
                    == 403
                )
                assert (
                    client.post(
                        f"/api/reports/{rep_id_1}/audio",
                        data={"tracking_secret": sec_1, "idempotency_key": "aud_badmime_" + secrets.token_hex(12)},
                        files={"file": ("v.txt", b"not audio", "text/plain")},
                    ).status_code
                    == 415
                )

                # Privacy check: Rescue and Resources cannot access citizen voice audio; Command can!
                assert client.get(f"/api/reports/{rep_id_1}/audio", headers=_hdr(res)).status_code == 403
                assert client.get(f"/api/reports/{rep_id_1}/audio", headers=_hdr(sup)).status_code == 403
                aud_dl = client.get(f"/api/reports/{rep_id_1}/audio", headers=_hdr(cmd))
                assert aud_dl.status_code == 200 and aud_dl.content == audio_bytes

                # 5. Cross-module check: SOS Verification card visible with audio + offline metadata + Opp 2 replan & commander alert
                sos_dash = client.get(f"/api/drishti/incidents/{inc_id}/sos", headers=_hdr(cmd))
                assert sos_dash.status_code == 200, sos_dash.text
                cards = sos_dash.json()["urgent_queue"]
                c1 = next(x for x in cards if x["report_id"] == rep_id_1)
                assert c1["offline_queued"] is True and c1["low_bandwidth"] is True
                assert c1["has_audio"] is True and c1["audio"]["byte_size"] == len(audio_bytes)
                assert c1["confidence_pct"] is None

                # Verify citizen stage tracking never invents dispatch
                trk = client.post("/api/track", json={"tracking_secret": sec_1})
                assert trk.status_code == 200
                trk_j = trk.json()
                assert trk_j["citizen_stage"] == "received" and "message" not in trk_j

                # Verify Command notifications / plans updated (Opp 2) without auto-dispatch
                plans = client.get(f"/api/drishti/incidents/{inc_id}/plans", headers=_hdr(cmd)).json()
                assert len(plans["notifications"]) >= 1
                with store.connect(False) as q:
                    asg_after = q("SELECT COUNT(*) AS c FROM assignments WHERE incident_id=%s", (inc_id,)).fetchone()["c"]
                    assert asg_after == asg_before
                    assert routing.compute_route_metrics(q, incident_id=inc_id) is not None

                return {
                    "report_id": rep_id_1,
                    "audio_bytes": len(audio_bytes),
                    "notifications": len(plans["notifications"]),
                    "geo_cache_sites": len(gc_j["sites"]),
                }
        finally:
            for p in created_audio_paths:
                if p.exists():
                    p.unlink()
            restore()


if __name__ == "__main__":
    out = run_offline_sos_acceptance()
    print("PASS  Offline-First SOS PWA (manifest, SW, offline retry idempotency, audio privacy, Opp 1/2/3 sync)", out)
