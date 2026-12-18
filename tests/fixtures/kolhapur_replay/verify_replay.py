"""Offline verification script for the synthetic Kolhapur replay fixture (test target only)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from api import auth, store  # noqa: E402
from api.main import app  # noqa: E402
from tests import harness  # noqa: E402

FIX_DIR = Path(__file__).resolve().parent


def main() -> int:
    expected = json.loads((FIX_DIR / "expected.json").read_text(encoding="utf8"))
    with tempfile.TemporaryDirectory() as td:
        restore = harness.install(Path(td) / "kolhapur_verify.sqlite3")
        try:
            with store.connect(True) as q:
                auth.create_user(q, username="cmd1", display_name="Command Lead", role="command", password="CommandPass!123")
            with TestClient(app) as client:
                sess = client.post("/api/auth/login", json={"username": "cmd1", "password": "CommandPass!123"}).json()
                hdr = {"Authorization": f"Bearer {sess['token']}", "X-CSRF-Token": sess["csrf_token"]}
                res = client.post("/api/drishti/exercise/kolhapur/reset", headers=hdr)
                assert res.status_code == 200, res.text
                data = res.json()
                assert data["estimated_trapped"] is None
                by_id = {c["community_id"]: c for c in data["communities"]}
                for cid, exp in expected.items():
                    got = by_id[cid]
                    assert got["state"] == exp["state"], f"{cid}: expected {exp['state']}, got {got['state']}"
                    assert got["estimated_trapped"] is None
                    if "flood_cells" in exp:
                        assert got["flood_cells"] == exp["flood_cells"], f"{cid}: flood_cells {got['flood_cells']}"
                    if "valid_cells" in exp:
                        assert got["valid_cells"] == exp["valid_cells"], f"{cid}: valid_cells {got['valid_cells']}"
                    if "total_cells" in exp:
                        assert got["total_cells"] == exp["total_cells"], f"{cid}: total_cells {got['total_cells']}"
                    if "unique_sos_count" in exp:
                        assert got["sos_count"] == exp["unique_sos_count"], f"{cid}: sos {got['sos_count']}"
                    if "sos_count" in exp and exp["sos_count"] is None:
                        assert got["sos_count"] is None, f"{cid}: expected unknown sos_count=None"
                    if "flooded_fraction" in exp and exp["flooded_fraction"] is None:
                        assert got["flooded_fraction"] is None, f"{cid}: expected flooded_fraction=None"
                    if "local_connectivity" in exp:
                        assert got["comms_state"] == exp["local_connectivity"]
                    if "evacuation_state" in exp:
                        assert got["evacuation_state"] == exp["evacuation_state"]
                print("PASS  Kolhapur synthetic offline replay A..H matched expected.json cleanly")
        finally:
            restore()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
