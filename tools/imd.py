"""Optional CLI for validating and importing authorized IMD AWS JSON files into PostGIS."""

import argparse
import json
from pathlib import Path
from api import store
from api.providers import imd


def extract(data, station: str):
    rows = [r for r in imd.parse_aws_rows(data) if str(r["ID"]) == str(station)]
    if not rows:
        raise ValueError("No observation with this ID. List station IDs first.")
    latest = max(rows, key=lambda r: f"{r['DATE']}T{r['TIME']}")
    return imd.validate_aws_observation(latest, provider_label="imd")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    inp = p.add_mutually_exclusive_group(required=True)
    inp.add_argument("--file", type=Path)
    inp.add_argument("--fetch", action="store_true")
    p.add_argument("--station", help="Exact station ID. Omit to list stations.")
    p.add_argument("--header", choices=("Authorization", "X-API-Key"), default="Authorization")
    args = p.parse_args()

    if args.file:
        data = json.loads(args.file.read_text(encoding="utf-8-sig"))
        rows = imd.parse_aws_rows(data)
        if not args.station:
            for k, v in sorted({str(r["ID"]): str(r["STATION"]) for r in rows}.items()):
                print(k, v)
            return
        obs = extract(data, args.station)
        items = [obs]
    else:
        cfg = store.settings()
        val = cfg.get("IMD_HEADER_VALUE", "").strip()
        items = imd.fetch_imd_aws(
            header_name=args.header,
            header_value=val,
            state_id=int(cfg.get("IMD_STATE_ID", "21")),
            station_id=args.station,
        )

    store.check_ready()
    with store.connect(True) as q:
        created = 0
        for obs in items:
            _, is_new = imd.store_observation(q, obs)
            created += int(is_new)
    print(f"Stored {created} new IMD observation(s).")


if __name__ == "__main__":
    main()
