"""Isolated test-only database harness.

Provides a temporary SQLite + PostGIS-function emulation adapter strictly for
running automated tests when no PostgreSQL/PostGIS daemon is available.
Never imported by runtime application modules.
"""

from contextlib import contextmanager
import json
import math
from pathlib import Path
import re
import sqlite3
from api import store


def _haversine_m(lon1, lat1, lon2, lat2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _parse_geom(val):
    if val is None:
        return None
    if isinstance(val, dict):
        return val
    try:
        return json.loads(val)
    except Exception:
        return None


def _st_makepoint(lon, lat):
    if lon is None or lat is None:
        return None
    return json.dumps({"type": "Point", "coordinates": [float(lon), float(lat)]})


def _st_setsrid(geom_json, _srid):
    return geom_json


def _st_geomfromgeojson(text):
    if not text:
        return None
    g = json.loads(text) if isinstance(text, str) else text
    return json.dumps(g)


def _st_asgeojson(geom_json):
    return geom_json


def _st_x(geom_json):
    g = _parse_geom(geom_json)
    if g and g.get("type") == "Point":
        return float(g["coordinates"][0])
    return None


def _st_y(geom_json):
    g = _parse_geom(geom_json)
    if g and g.get("type") == "Point":
        return float(g["coordinates"][1])
    return None


def _point_in_ring(lon, lat, ring):
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if ((y1 > lat) != (y2 > lat)) and (
            lon < (x2 - x1) * (lat - y1) / ((y2 - y1) or 1e-15) + x1
        ):
            inside = not inside
    return inside


def _coords_of(g):
    t = g.get("type")
    c = g.get("coordinates", [])
    if t == "Point":
        return [c]
    if t == "LineString":
        return c
    if t == "Polygon":
        return [pt for ring in c for pt in ring]
    if t == "MultiPolygon":
        return [pt for poly in c for ring in poly for pt in ring]
    return []


def _bbox(g):
    pts = _coords_of(g)
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _st_intersects(g1_json, g2_json):
    g1, g2 = _parse_geom(g1_json), _parse_geom(g2_json)
    if not g1 or not g2:
        return 0
    b1, b2 = _bbox(g1), _bbox(g2)
    if not b1 or not b2:
        return 0
    if b1[2] < b2[0] or b2[2] < b1[0] or b1[3] < b2[1] or b2[3] < b1[1]:
        return 0
    # Exact point-in-polygon when one side is a Point and the other is Polygon/MultiPolygon
    if g1.get("type") == "Point" and g2.get("type") == "Polygon":
        return 1 if _point_in_ring(g1["coordinates"][0], g1["coordinates"][1], g2["coordinates"][0]) else 0
    if g2.get("type") == "Point" and g1.get("type") == "Polygon":
        return 1 if _point_in_ring(g2["coordinates"][0], g2["coordinates"][1], g1["coordinates"][0]) else 0
    if g1.get("type") == "Point" and g2.get("type") == "MultiPolygon":
        return 1 if any(_point_in_ring(g1["coordinates"][0], g1["coordinates"][1], poly[0]) for poly in g2["coordinates"]) else 0
    if g2.get("type") == "Point" and g1.get("type") == "MultiPolygon":
        return 1 if any(_point_in_ring(g2["coordinates"][0], g2["coordinates"][1], poly[0]) for poly in g1["coordinates"]) else 0
    if (g1.get("type") == "LineString" and g2.get("type") in ("Polygon", "MultiPolygon")) or (
        g2.get("type") == "LineString" and g1.get("type") in ("Polygon", "MultiPolygon")
    ):
        from api import assessment

        line_g = g1 if g1.get("type") == "LineString" else g2
        poly_g = g2 if g1.get("type") == "LineString" else g1
        return 1 if assessment.screen_road_geometry(line_g, poly_g) else 0
    return 1


def _st_distance_m(g1_json, g2_json):
    g1, g2 = _parse_geom(g1_json), _parse_geom(g2_json)
    if not g1 or not g2:
        return None
    p1 = _coords_of(g1)[0]
    p2 = _coords_of(g2)[0]
    return _haversine_m(p1[0], p1[1], p2[0], p2[1])


def _st_dwithin_m(g1_json, g2_json, dist_m):
    d = _st_distance_m(g1_json, g2_json)
    return 1 if d is not None and d <= float(dist_m) else 0


def _translate_schema(sql):
    lines = []
    for line in sql.splitlines():
        s = line.strip()
        if (
            s.startswith("--")
            or s.startswith("CREATE EXTENSION")
            or s.startswith("CREATE SCHEMA")
            or s.startswith("SET search_path")
            or "USING GIST" in s
        ):
            continue
        lines.append(line)
    out = "\n".join(lines)
    out = re.sub(r"ADD COLUMN IF NOT EXISTS", "ADD COLUMN", out)
    out = re.sub(r"BIGSERIAL\s+PRIMARY\s+KEY", "INTEGER PRIMARY KEY AUTOINCREMENT", out)
    out = re.sub(r"TIMESTAMPTZ", "TEXT", out)
    out = re.sub(r"DOUBLE PRECISION", "REAL", out)
    out = re.sub(r"BOOLEAN", "INTEGER", out)
    out = re.sub(r"geometry\([^)]+\)", "TEXT", out)
    out = re.sub(r"\bDATE\b", "TEXT", out)
    out = re.sub(r"\bNOW\(\)", "CURRENT_TIMESTAMP", out)
    out = re.sub(r"DEFAULT TRUE", "DEFAULT 1", out)
    out = re.sub(r"DEFAULT FALSE", "DEFAULT 0", out)
    return out


def _translate_query(sql):
    q = sql.replace("%s", "?")
    q = re.sub(r"::geography\b", "", q)
    q = re.sub(r"::geometry\b", "", q)
    q = re.sub(r"\bFOR UPDATE\b", "", q)
    q = re.sub(r"\bNOW\(\)", "CURRENT_TIMESTAMP", q)
    q = re.sub(r"\bTRUE\b", "1", q)
    q = re.sub(r"\bFALSE\b", "0", q)
    return q


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def init_sqlite_schema(db_path: Path):
    migrations = sorted(
        p
        for p in store.MIGRATIONS_DIR.glob("*.sql")
        if not p.name.endswith(".down.sql") and re.match(r"^\d+_", p.name)
    )
    con = sqlite3.connect(str(db_path), timeout=15)
    try:
        for m in migrations:
            translated = _translate_schema(m.read_text(encoding="utf8"))
            con.executescript(translated)
            con.execute(
                "INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)",
                (m.stem,),
            )
        con.commit()
    finally:
        con.close()


def install(db_path: Path):
    """Monkeypatch api.store for isolated test execution on SQLite."""
    init_sqlite_schema(db_path)

    @contextmanager
    def test_connect(write=False):
        con = sqlite3.connect(str(db_path), timeout=15, check_same_thread=False)
        con.row_factory = _dict_factory
        con.execute("PRAGMA foreign_keys = ON")
        con.create_function("ST_MakePoint", 2, _st_makepoint)
        con.create_function("ST_SetSRID", 2, _st_setsrid)
        con.create_function("ST_GeomFromGeoJSON", 1, _st_geomfromgeojson)
        con.create_function("ST_AsGeoJSON", 1, _st_asgeojson)
        con.create_function("ST_X", 1, _st_x)
        con.create_function("ST_Y", 1, _st_y)
        con.create_function("ST_Intersects", 2, _st_intersects)
        con.create_function("ST_Distance", 2, _st_distance_m)
        con.create_function("ST_DWithin", 3, _st_dwithin_m)

        def query(sql, params=()):
            norm = tuple(
                1 if isinstance(p, bool) and p else 0 if isinstance(p, bool) else p
                for p in params
            )
            return con.execute(_translate_query(sql), norm)

        try:
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield query
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    orig_connect = store.connect
    orig_ready = store.check_ready
    store.connect = test_connect
    store.check_ready = lambda: True

    def restore():
        store.connect = orig_connect
        store.check_ready = orig_ready

    return restore
