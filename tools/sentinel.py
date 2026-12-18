"""Optional CLI for Copernicus Sentinel-1 Catalog queries and GeoTIFF change analysis."""

import argparse
import json
from pathlib import Path
from api import store
from api.providers import sentinel


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bbox", required=True, help="min_lon,min_lat,max_lon,max_lat in WGS84")
    p.add_argument("--start", required=True, help="UTC ISO start, e.g. 2026-07-01T00:00:00Z")
    p.add_argument("--end", required=True, help="UTC ISO end, e.g. 2026-07-15T23:59:59Z")
    args = p.parse_args()

    cfg = store.settings()
    token = sentinel.get_oauth_token(
        cfg.get("COPERNICUS_CLIENT_ID", ""),
        cfg.get("COPERNICUS_CLIENT_SECRET", ""),
    )
    bbox = [float(x) for x in args.bbox.split(",")]
    features = sentinel.search_s1_grd_catalog(token, bbox=bbox, start_iso=args.start, end_iso=args.end)
    pair = sentinel.select_comparable_pair(features)
    if not pair:
        print("Insufficient evidence: no matching orbit/direction pair found.")
        return
    print(json.dumps({"before": pair[0]["id"], "after": pair[1]["id"]}, indent=2))


if __name__ == "__main__":
    main()
