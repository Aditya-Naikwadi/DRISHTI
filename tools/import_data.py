"""Optional CLI for manual validated imports of weather, OSM roads, and Sentinel-1 GeoTIFF pairs into PostGIS."""

import argparse
import json
from pathlib import Path
from api import store
from api.providers import imd, osm, sentinel


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kind", choices=("weather", "warning", "roads", "radar"))
    p.add_argument("file", type=Path)
    p.add_argument("--current", type=Path, help="Later GeoTIFF for radar change")
    p.add_argument("--before-time", help="Earlier acquisition UTC ISO timestamp")
    p.add_argument("--after-time", help="Later acquisition UTC ISO timestamp")
    p.add_argument("--date", help="Snapshot date YYYY-MM-DD (for roads)")
    p.add_argument("--threshold-db", type=float, default=-17.0)
    args = p.parse_args()

    store.check_ready()
    with store.connect(True) as q:
        if args.kind == "weather":
            data = json.loads(args.file.read_text(encoding="utf8"))
            obs = imd.validate_rainfall_1h(data, provider_label="manual_import")
            oid, created = imd.store_observation(q, obs)
            print(f"Weather observation {oid} (new={created})")
        elif args.kind == "warning":
            data = json.loads(args.file.read_text(encoding="utf8"))
            obs = imd.validate_warning(data, provider_label="manual_import")
            oid, created = imd.store_observation(q, obs)
            print(f"Warning observation {oid} (new={created})")
        elif args.kind == "roads":
            if not args.date:
                p.error("--date YYYY-MM-DD is required for roads")
            data = json.loads(args.file.read_text(encoding="utf8"))
            res = osm.import_osm_network(q, data, snapshot_date=args.date, provider="manual_import")
            print(json.dumps(res))
        elif args.kind == "radar":
            if not args.current or not args.before_time or not args.after_time:
                p.error("--current, --before-time, and --after-time are required for radar")
            obs = sentinel.compute_radar_change(
                args.file,
                args.current,
                threshold_db=args.threshold_db,
                before_time=args.before_time,
                after_time=args.after_time,
                provider="manual_import",
            )
            oid, created = sentinel.store_sentinel_observation(q, obs)
            print(f"Radar observation {oid} (new={created})")


if __name__ == "__main__":
    main()
