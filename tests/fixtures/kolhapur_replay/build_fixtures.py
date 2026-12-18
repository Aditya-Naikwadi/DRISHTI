"""Generate clearly synthetic Kolhapur offline replay GeoTIFFs and 6-input JSON/GeoJSON fixtures.

NOTE: Provided DRISHTI-Check/fixtures/kolhapur_replay folder was absent from the repository;
this generator produces an equivalent synthetic dataset marked synthetic/historical for replay verification.
"""

from __future__ import annotations

import json
from pathlib import Path
import geopandas as gpd
import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

OUT_DIR = Path(__file__).resolve().parent


def _to_wgs84_geojson_coords(minx: float, miny: float, maxx: float, maxy: float) -> list:
    poly_utm = box(minx, miny, maxx, maxy)
    poly_wgs = gpd.GeoSeries([poly_utm], crs="EPSG:32643").to_crs("EPSG:4326").iloc[0]
    coords = [[round(x, 8), round(y, 8)] for x, y in poly_wgs.exterior.coords]
    return [coords]


def build_all() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    origin_e, origin_n = 415000.0, 1848000.0
    res = 10.0
    transform = from_origin(origin_e, origin_n, res, res)
    width, height = 200, 100

    # Classified GFM mask: 1 = flood, 0 = non_flood, 255 = ignore / nodata
    mask = np.zeros((height, width), dtype=np.uint8)
    mask[:, :] = 0

    def _box_rc(r0: int, c0: int, rows: int, cols: int) -> tuple[float, float, float, float]:
        minx = origin_e + c0 * res
        maxx = origin_e + (c0 + cols) * res
        maxy = origin_n - r0 * res
        miny = origin_n - (r0 + rows) * res
        return minx, miny, maxx, maxy

    def _fill_counts(r0: int, c0: int, rows: int, cols: int, flood_n: int, valid_n: int):
        total = rows * cols
        arr = np.full(total, 255, dtype=np.uint8)
        arr[:flood_n] = 1
        arr[flood_n:valid_n] = 0
        mask[r0 : r0 + rows, c0 : c0 + cols] = arr.reshape((rows, cols))

    # A: 3500 residents, 244 flood among 390 valid in 400-cell area -> check_contact
    _fill_counts(10, 10, 20, 20, flood_n=244, valid_n=390)
    # B: sos_received (200 flood / 390 valid / 400 total)
    _fill_counts(10, 35, 20, 20, flood_n=200, valid_n=390)
    # C: contact_verified (180 flood / 380 valid / 400 total)
    _fill_counts(10, 60, 20, 20, flood_n=180, valid_n=380)
    # D: check_contact (outage + partial evacuation)
    _fill_counts(10, 85, 20, 20, flood_n=210, valid_n=380)
    # E: evacuation_recorded (full verified evacuation)
    _fill_counts(10, 110, 20, 20, flood_n=220, valid_n=390)
    # F: exposure_unknown (all 255 ignore -> 0 valid pixels)
    _fill_counts(10, 135, 20, 20, flood_n=0, valid_n=0)
    # G: reporting_unavailable (200 flood / 390 valid, failed SOS feed)
    _fill_counts(40, 10, 20, 20, flood_n=200, valid_n=390)
    # H: below_demo_threshold (0 flood / 390 valid / 400 total)
    _fill_counts(40, 35, 20, 20, flood_n=0, valid_n=390)

    gfm_path = OUT_DIR / "gfm_flood_mask.tif"
    with rasterio.open(
        gfm_path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype="uint8",
        crs="EPSG:32643",
        transform=transform,
        nodata=255,
    ) as dst:
        dst.write(mask, 1)
        dst.update_tags(
            source="synthetic_sentinel1_gfm_replay",
            observed_at="2026-07-20T03:00:00Z",
            classes="1=flood,0=non_flood,255=ignore",
            synthetic="true",
        )

    # Paired VV/VH radar TIFF strictly for visual/context metadata (NOT a flood classification!)
    vv_vh_path = OUT_DIR / "s1_vv_vh_context.tif"
    vv = np.where(mask == 1, -18.5, -9.2).astype(np.float32)
    vh = np.where(mask == 1, -24.0, -15.4).astype(np.float32)
    with rasterio.open(
        vv_vh_path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=2,
        dtype="float32",
        crs="EPSG:32643",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(vv, 1)
        dst.write(vh, 2)
        dst.update_tags(context_only="true", bands="1=VV_dB,2=VH_dB", observed_at="2026-07-20T03:00:00Z")

    settlements_spec = [
        ("A", "Shiroli Ward A (Synthetic)", 3500, (10, 10, 20, 20)),
        ("B", "Prayag Chikhli B (Synthetic)", 1800, (10, 35, 20, 20)),
        ("C", "Haldi Kandalgaon C (Synthetic)", 1200, (10, 60, 20, 20)),
        ("D", "Ambewadi Outage Sector D (Synthetic)", 2100, (10, 85, 20, 20)),
        ("E", "Chikhli Evacuated Ward E (Synthetic)", 950, (10, 110, 20, 20)),
        ("F", "Masked Riverbed Pocket F (Synthetic)", 640, (10, 135, 20, 20)),
        ("G", "Nandwal Dark Feed Ward G (Synthetic)", 1400, (40, 10, 20, 20)),
        ("H", "Upland Dry Ridge H (Synthetic)", 880, (40, 35, 20, 20)),
    ]

    features = []
    centers = {}
    for cid, nm, pop, rc in settlements_spec:
        minx, miny, maxx, maxy = _box_rc(*rc)
        wgs_coords = _to_wgs84_geojson_coords(minx, miny, maxx, maxy)
        cx = sum(p[0] for p in wgs_coords[0][:-1]) / 4.0
        cy = sum(p[1] for p in wgs_coords[0][:-1]) / 4.0
        centers[cid] = (round(cx, 7), round(cy, 7))
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "community_id": cid,
                    "name": nm,
                    "population_total": pop,
                    "source": "synthetic_census_kolhapur_2021",
                    "reference_year": 2021,
                    "representative_point": False,
                },
                "geometry": {"type": "Polygon", "coordinates": wgs_coords},
            }
        )

    (OUT_DIR / "settlements.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "synthetic": True, "features": features}, indent=2),
        encoding="utf8",
    )

    # C. Emergency reports: B has 2 identical duplicate records (must count once!)
    bx, by = centers["B"]
    (OUT_DIR / "sos_reports.json").write_text(
        json.dumps(
            {
                "source": "synthetic_sos_gateway",
                "observed_at": "2026-07-20T04:20:00Z",
                "records": [
                    {
                        "event_id": "kol_sos_b_1",
                        "source": "synthetic_sos_gateway",
                        "community_id": "B",
                        "status": "open",
                        "observed_at": "2026-07-20T04:20:00Z",
                        "latitude": by,
                        "longitude": bx,
                    },
                    {
                        "event_id": "kol_sos_b_1",
                        "source": "synthetic_sos_gateway",
                        "community_id": "B",
                        "status": "open",
                        "observed_at": "2026-07-20T04:20:00Z",
                        "latitude": by,
                        "longitude": bx,
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf8",
    )

    # D. Team observations: C has fresh community-wide confirmed check; D has only single_household pre-check (must NOT clear!)
    cx_pt, cy_pt = centers["C"]
    dx_pt, dy_pt = centers["D"]
    (OUT_DIR / "team_observations.json").write_text(
        json.dumps(
            {
                "source": "synthetic_field_teams",
                "records": [
                    {
                        "record_id": "team_obs_c_1",
                        "community_id": "C",
                        "team_id": "tm_kol_alpha",
                        "verified_status": "verified",
                        "scope": "community_wide",
                        "outcome": "contact_confirmed",
                        "observed_at": "2026-07-20T04:18:00Z",
                        "notes": "Ward coordinator met gram panchayat officials across all lanes.",
                        "latitude": cy_pt,
                        "longitude": cx_pt,
                    },
                    {
                        "record_id": "team_obs_d_single",
                        "community_id": "D",
                        "team_id": "tm_kol_beta",
                        "verified_status": "verified",
                        "scope": "single_household",
                        "outcome": "contact_confirmed",
                        "observed_at": "2026-07-20T04:10:00Z",
                        "notes": "Spoke to one outer gate household only; rest of settlement unreachable.",
                        "latitude": dy_pt,
                        "longitude": dx_pt,
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf8",
    )

    # E. Communications: A=limited + healthy feed; D=outage + healthy central feed; G=available local + failed SOS feed
    comms_records = []
    for cid in ["A", "B", "C", "D", "E", "F", "G", "H"]:
        if cid == "A":
            lc, fh, hb = "limited", "healthy", "2026-07-20T04:29:00Z"
        elif cid == "D":
            lc, fh, hb = "outage", "healthy", "2026-07-20T04:28:00Z"
        elif cid == "G":
            lc, fh, hb = "available", "failed", "2026-07-20T04:05:00Z"
        else:
            lc, fh, hb = "available", "healthy", "2026-07-20T04:29:00Z"
        comms_records.append(
            {
                "record_id": f"comms_{cid}",
                "community_id": cid,
                "local_connectivity": lc,
                "feed_health": fh,
                "heartbeat_at": hb,
                "coverage_window_ok": fh == "healthy",
                "observed_at": hb,
            }
        )
    (OUT_DIR / "comms_status.json").write_text(
        json.dumps({"source": "synthetic_comms_monitor", "records": comms_records}, indent=2),
        encoding="utf8",
    )

    # F. Evacuation: D has partial evacuation (must NOT suppress check_contact); E has full community-wide evacuation
    (OUT_DIR / "evacuations.json").write_text(
        json.dumps(
            {
                "source": "synthetic_evac_register",
                "records": [
                    {
                        "record_id": "evac_d_partial",
                        "community_id": "D",
                        "scope": "partial",
                        "status": "partial",
                        "recorded_count": 450,
                        "verified": True,
                        "observed_at": "2026-07-20T04:05:00Z",
                    },
                    {
                        "record_id": "evac_e_full",
                        "community_id": "E",
                        "scope": "community_wide",
                        "status": "complete",
                        "recorded_count": 940,
                        "verified": True,
                        "observed_at": "2026-07-20T04:12:00Z",
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf8",
    )

    # Manifest with fixed replay clock (04:30:00Z = 10:00 IST, exposure started 03:30:00Z, flood mask 03:00:00Z)
    (OUT_DIR / "manifest.json").write_text(
        json.dumps(
            {
                "synthetic_substitution": True,
                "substitution_note": "Generated synthetic Kolhapur replay fixture because DRISHTI-Check/fixtures/kolhapur_replay was absent.",
                "incident_id": "inc_replay_kolhapur",
                "title": "[REPLAY · Synthetic Kolhapur Substitution] Panchganga Flood Assessment",
                "as_of_utc": "2026-07-20T04:30:00Z",
                "incident_started_utc": "2026-07-20T03:30:00Z",
                "flood_raster": {
                    "file": "gfm_flood_mask.tif",
                    "observed_at": "2026-07-20T03:00:00Z",
                    "band": 1,
                    "class_map": {"1": "flood", "0": "non_flood", "255": "ignore"},
                    "nodata": 255,
                    "source": "synthetic_s1_gfm_replay",
                },
                "vv_vh_context": {"file": "s1_vv_vh_context.tif", "observed_at": "2026-07-20T03:00:00Z"},
                "exercise_thresholds": {
                    "min_valid_coverage_pct": 80.0,
                    "min_flood_cells": 10,
                    "min_flooded_fraction": 0.10,
                    "max_observation_age_minutes": 360,
                    "review_window_minutes": 30,
                    "heartbeat_max_age_minutes": 5,
                    "comms_max_age_minutes": 30,
                },
            },
            indent=2,
        ),
        encoding="utf8",
    )

    (OUT_DIR / "expected.json").write_text(
        json.dumps(
            {
                "A": {"state": "check_contact", "population_total": 3500, "flood_cells": 244, "valid_cells": 390, "total_cells": 400, "estimated_trapped": None},
                "B": {"state": "sos_received", "unique_sos_count": 1, "estimated_trapped": None},
                "C": {"state": "contact_verified", "estimated_trapped": None},
                "D": {"state": "check_contact", "local_connectivity": "outage", "evacuation_state": "partial", "estimated_trapped": None},
                "E": {"state": "evacuation_recorded", "estimated_trapped": None},
                "F": {"state": "exposure_unknown", "valid_cells": 0, "flooded_fraction": None, "estimated_trapped": None},
                "G": {"state": "reporting_unavailable", "sos_count": None, "estimated_trapped": None},
                "H": {"state": "below_demo_threshold", "flood_cells": 0, "estimated_trapped": None},
            },
            indent=2,
        ),
        encoding="utf8",
    )
    print(f"Generated synthetic Kolhapur replay fixtures in {OUT_DIR}")


if __name__ == "__main__":
    build_all()
