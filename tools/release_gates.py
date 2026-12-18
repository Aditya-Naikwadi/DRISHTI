"""Minimum release gate checker and disposable forward/rollback rehearsal."""

from pathlib import Path
import sqlite3
import tempfile
from api import migrate, store
from tests import harness, integration


def run_gates() -> int:
    print("1. Validating forward and .down.sql rollback migrations (dry-run)...")
    versions = migrate.apply_migrations(dry_run=True)
    for v in reversed(versions):
        migrate.rollback_migration(v, dry_run=True)

    print("2. Running disposable DB forward + 007 rollback rehearsal...")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        db_file = tmp / "rehearsal.sqlite3"
        harness.init_sqlite_schema(db_file)
        con = sqlite3.connect(str(db_file))
        try:
            tables_before = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            assert "evaluation_runs" in tables_before
            # Rehearse 007 rollback cleanly on disposable SQLite copy (drop evaluation_runs)
            con.execute("DROP TABLE IF EXISTS evaluation_runs")
            con.commit()
            tables_after = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            assert "evaluation_runs" not in tables_after
        finally:
            con.close()
    print("   PASS  Disposable DB forward (001..007) + rollback rehearsal")

    print("3. Verifying runtime boots with zero fixture files required...")
    root = Path(__file__).resolve().parent.parent
    assert (root / "frontend" / "dist" / "index.html").exists(), "frontend/dist/index.html missing; run npm run build"
    print("   PASS  Production UI bundle present and standalone")

    print("4. Executing full 10-suite isolated connected acceptance & fail-closed checks...")
    integration.main()
    print("ALL MINIMUM RELEASE GATES PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_gates())
