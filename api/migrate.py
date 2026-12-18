"""Reversible PostgreSQL/PostGIS schema migration runner for DRISHTI pilot."""

import argparse
from pathlib import Path
import re
from . import store

MIGRATIONS_DIR = store.MIGRATIONS_DIR


def list_migrations():
    if not MIGRATIONS_DIR.exists():
        return []
    files = sorted(
        p
        for p in MIGRATIONS_DIR.glob("*.sql")
        if not p.name.endswith(".down.sql") and re.match(r"^\d+_", p.name)
    )
    return [(p.stem, p) for p in files]


def validate_sql_pair(version, up_path):
    down_path = up_path.with_name(f"{version}.down.sql")
    if not down_path.exists():
        raise FileNotFoundError(f"Missing rollback script: {down_path}")
    up_sql = up_path.read_text(encoding="utf8").strip()
    down_sql = down_path.read_text(encoding="utf8").strip()
    if not up_sql or not down_sql:
        raise ValueError(f"Empty migration or rollback file for {version}")
    return up_sql, down_sql


def apply_migrations(dry_run=False):
    migrations = list_migrations()
    if not migrations:
        print("No migrations found.")
        return []
    validated = []
    for version, path in migrations:
        up_sql, down_sql = validate_sql_pair(version, path)
        validated.append((version, path, up_sql, down_sql))
    if dry_run:
        for version, path, up_sql, _ in validated:
            stmts = [s.strip() for s in up_sql.split(";") if s.strip()]
            print(f"[DRY-RUN] {version} ({path.name}): {len(stmts)} statements validated, rollback present.")
        return [v for v, *_ in validated]

    import psycopg

    url = store.get_database_url()
    schema = store.get_schema()
    applied = []
    with psycopg.connect(url) as con:
        con.execute("CREATE EXTENSION IF NOT EXISTS postgis")
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        con.execute(f"SET search_path TO {schema}, public")
        con.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
        )
        done = {
            r[0] for r in con.execute("SELECT version FROM schema_migrations").fetchall()
        }
        for version, path, up_sql, _ in validated:
            if version in done:
                continue
            sql = up_sql.replace("pilot.", f"{schema}.").replace("SCHEMA IF NOT EXISTS pilot", f"SCHEMA IF NOT EXISTS {schema}").replace("TO pilot, public", f"TO {schema}, public")
            con.execute(sql)
            con.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT (version) DO NOTHING",
                (version,),
            )
            applied.append(version)
            print(f"Applied migration: {version}")
        con.commit()
    if not applied:
        print("Database already up to date.")
    return applied


def rollback_migration(version, dry_run=False):
    up_path = MIGRATIONS_DIR / f"{version}.sql"
    down_path = MIGRATIONS_DIR / f"{version}.down.sql"
    if not down_path.exists():
        raise FileNotFoundError(f"Rollback file not found: {down_path}")
    down_sql = down_path.read_text(encoding="utf8").strip()
    if dry_run:
        stmts = [s.strip() for s in down_sql.split(";") if s.strip()]
        print(f"[DRY-RUN] Rollback {version} ({down_path.name}): {len(stmts)} statements validated.")
        return version

    import psycopg

    url = store.get_database_url()
    schema = store.get_schema()
    with psycopg.connect(url) as con:
        con.execute(f"SET search_path TO {schema}, public")
        sql = down_sql.replace("TO pilot, public", f"TO {schema}, public").replace("SCHEMA IF EXISTS pilot", f"SCHEMA IF EXISTS {schema}")
        con.execute(sql)
        con.commit()
    print(f"Rolled back migration: {version}")
    return version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Validate migrations without touching the DB")
    parser.add_argument("--down", metavar="VERSION", help="Roll back a specific migration version")
    args = parser.parse_args()
    if args.down:
        rollback_migration(args.down, dry_run=args.dry_run)
    else:
        apply_migrations(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
