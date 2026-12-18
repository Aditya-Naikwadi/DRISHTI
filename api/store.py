"""PostgreSQL + PostGIS database layer for the DRISHTI pilot.

Requires DATABASE_URL pointing to PostgreSQL with PostGIS enabled.
No implicit SQLite or mock-data fallback exists in runtime code.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = ROOT / "migrations"
_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def settings():
    cfg = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return {**cfg, **os.environ}


def get_database_url():
    cfg = settings()
    url = cfg.get("DATABASE_URL", "").strip()
    if not url or not url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError(
            "DATABASE_URL must be configured as a PostgreSQL/PostGIS connection URI."
        )
    return url


def get_schema():
    schema = settings().get("PILOT_SCHEMA", "pilot").strip() or "pilot"
    if not _SCHEMA_RE.match(schema):
        raise RuntimeError("Invalid PILOT_SCHEMA identifier.")
    return schema


def utcnow():
    return datetime.now(timezone.utc)


def utcnow_iso():
    return utcnow().isoformat(timespec="milliseconds")


def new_id(prefix=""):
    token = secrets.token_hex(12)
    return f"{prefix}_{token}" if prefix else token


@contextmanager
def connect(write=False):
    import psycopg
    from psycopg.rows import dict_row

    url = get_database_url()
    schema = get_schema()
    con = psycopg.connect(url, row_factory=dict_row, connect_timeout=5)

    def query(sql, params=()):
        return con.execute(sql, params)

    try:
        con.execute(f"SET search_path TO {schema}, public")
        if not write:
            con.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield query
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def check_ready():
    with connect(False) as q:
        ext = q("SELECT 1 AS ok FROM pg_extension WHERE extname='postgis'").fetchone()
        if not ext:
            raise RuntimeError("PostGIS extension is not installed in the database.")
        tbl = q(
            "SELECT to_regclass(%s) AS reg", (f"{get_schema()}.schema_migrations",)
        ).fetchone()
        if not tbl or not tbl["reg"]:
            raise RuntimeError(
                "Pilot schema is not migrated. Run: python -m api.migrate"
            )
    return True


def record_audit(
    q,
    *,
    actor_user_id,
    actor_role,
    incident_id,
    action,
    entity_type,
    entity_id,
    rationale=None,
    details=None,
):
    q(
        """INSERT INTO audit_logs
           (id, actor_user_id, actor_role, incident_id, action, entity_type, entity_id, rationale, details_json, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            new_id("aud"),
            actor_user_id,
            actor_role,
            incident_id,
            action,
            entity_type,
            entity_id,
            rationale,
            json.dumps(details or {}, default=str),
            utcnow_iso(),
        ),
    )


def publish_outbox(
    q,
    *,
    event_type,
    scope_type,
    scope_id,
    entity_type,
    entity_id,
    entity_version,
    payload=None,
):
    uid = new_id("evt")
    now_iso = utcnow_iso()
    row = q(
        """INSERT INTO outbox_events
           (event_uid, event_type, scope_type, scope_id, entity_type, entity_id, entity_version, payload_json, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           RETURNING id, event_uid, created_at""",
        (
            uid,
            event_type,
            scope_type,
            scope_id,
            entity_type,
            entity_id,
            int(entity_version),
            json.dumps(payload or {}, default=str),
            now_iso,
        ),
    ).fetchone()
    return row
