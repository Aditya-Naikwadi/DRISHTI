"""Spatial analysis using Rasterio, GeoPandas, and Shapely (bounded windows, pixel-centre inclusion)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import geopandas as gpd
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.windows import from_bounds
from shapely.geometry import Point, box, mapping, shape


def inspect_flood_raster(tif_path: Path, *, band: int = 1, class_map: dict | None = None, is_context_only: bool = False) -> dict:
    """Validate GeoTIFF CRS, bounds, resolution, dtype, and reject uncalibrated/context rasters as masks."""
    with rasterio.open(tif_path) as src:
        if src.crs is None:
            raise ValueError(f"GeoTIFF {tif_path.name} has unknown/missing CRS; valid CRS required.")
        if band < 1 or band > src.count:
            raise ValueError(f"Requested band {band} out of range for raster with {src.count} band(s).")
        if not is_context_only:
            # Reject floating-point backscatter TIFFs if no discrete flood mask mapping is present
            dtype_str = str(src.dtypes[band - 1]).lower()
            if dtype_str.startswith("float") and not class_map:
                raise ValueError(f"Float raster ({dtype_str}) is raw backscatter/continuous data, not a classified flood mask.")

        bbox_proj = box(*src.bounds)
        bbox_wgs = gpd.GeoSeries([bbox_proj], crs=src.crs).to_crs("EPSG:4326").iloc[0]
        return {
            "crs": str(src.crs),
            "width": int(src.width),
            "height": int(src.height),
            "count": int(src.count),
            "nodata": float(src.nodata) if src.nodata is not None else None,
            "res_x": abs(float(src.res[0])),
            "res_y": abs(float(src.res[1])),
            "bbox_geojson": mapping(bbox_wgs),
            "sha256": hashlib.sha256(tif_path.read_bytes()).hexdigest(),
        }


def analyze_settlements_against_raster(
    settlements: list[dict],
    *,
    raster_path: Path,
    band: int = 1,
    flood_value: int = 1,
    non_flood_value: int = 0,
    ignore_value: int | None = 255,
) -> dict[str, dict]:
    """Compute exact per-settlement cell coverage, flood fraction, uncertainty, and proximity via Rasterio + GeoPandas."""
    results: dict[str, dict] = {}
    if not settlements:
        return results

    with rasterio.open(raster_path) as src:
        if src.crs is None:
            raise ValueError("Flood raster lacks valid CRS.")
        nodata = src.nodata
        raster_poly_proj = box(*src.bounds)
        cell_w, cell_h = abs(float(src.res[0])), abs(float(src.res[1]))
        cell_area = cell_w * cell_h if cell_w > 0 and cell_h > 0 else None

        # Reproject all settlements to raster CRS with GeoPandas in one vectorized transform
        geoms_wgs = [shape(s["geometry"] if isinstance(s.get("geometry"), dict) else json.loads(s["geometry_geojson"])) for s in settlements]
        gdf_proj = gpd.GeoDataFrame(
            {"community_id": [s["community_id"] for s in settlements]},
            geometry=geoms_wgs,
            crs="EPSG:4326",
        ).to_crs(src.crs)

        # Also build UTM geometry for metric distance calculations when raster CRS is geographic
        utm_crs = src.crs if not src.crs.is_geographic else gdf_proj.to_crs("EPSG:4326").estimate_utm_crs()
        gdf_metric = gdf_proj if gdf_proj.crs == utm_crs else gdf_proj.to_crs(utm_crs)

        # Gather flood polygons/points envelope in metric CRS only if needed for proximity distance when settlement has 0 flood cells
        flood_pts_cache = None

        for idx, s in enumerate(settlements):
            cid = s["community_id"]
            geom_proj = gdf_proj.geometry.iloc[idx]
            geom_metric = gdf_metric.geometry.iloc[idx]

            inter_extent = geom_proj.intersection(raster_poly_proj)
            outside_area = max(0.0, geom_proj.area - inter_extent.area)
            outside_cells = int(round(outside_area / cell_area)) if (cell_area and outside_area > 0.0) else 0

            inside_cells = 0
            valid_cells = 0
            flood_cells = 0
            dry_cells = 0

            if not inter_extent.is_empty and inter_extent.area > 0:
                minx, miny, maxx, maxy = inter_extent.bounds
                win = from_bounds(minx, miny, maxx, maxy, transform=src.transform)
                col_off = max(0, int(np.floor(win.col_off)))
                row_off = max(0, int(np.floor(win.row_off)))
                col_end = min(src.width, int(np.ceil(win.col_off + win.width)))
                row_end = min(src.height, int(np.ceil(win.row_off + win.height)))
                w_cols = max(0, col_end - col_off)
                w_rows = max(0, row_end - row_off)

                if w_cols > 0 and w_rows > 0:
                    clipped_win = rasterio.windows.Window(col_off, row_off, w_cols, w_rows)
                    win_transform = src.window_transform(clipped_win)
                    arr = src.read(band, window=clipped_win, resampling=Resampling.nearest)
                    # Exact pixel-centre inclusion: all_touched=False
                    in_poly = geometry_mask(
                        [mapping(geom_proj)],
                        out_shape=arr.shape,
                        transform=win_transform,
                        invert=True,
                        all_touched=False,
                    )
                    inside_vals = arr[in_poly]
                    inside_cells = int(inside_vals.size)
                    if inside_cells > 0:
                        ignore_mask = np.zeros(inside_vals.shape, dtype=bool)
                        if nodata is not None:
                            ignore_mask |= inside_vals == nodata
                        if ignore_value is not None:
                            ignore_mask |= inside_vals == ignore_value
                        valid_vals = inside_vals[~ignore_mask]
                        valid_cells = int(valid_vals.size)
                        flood_cells = int(np.sum(valid_vals == flood_value))
                        dry_cells = int(np.sum(valid_vals == non_flood_value))

            total_cells = inside_cells + outside_cells
            small_polygon_uncertain = total_cells == 0 and geom_proj.area > 0
            valid_coverage_pct = round((100.0 * valid_cells) / total_cells, 2) if total_cells > 0 else 0.0
            flooded_fraction = round(flood_cells / valid_cells, 4) if valid_cells > 0 else None

            proximity_m: float | None = None
            if flood_cells == 0:
                if flood_pts_cache is None:
                    full_arr = src.read(band, resampling=Resampling.nearest)
                    ys, xs = np.where(full_arr == flood_value)
                    if len(xs) > 0:
                        # Convert flood pixel centres cleanly to metric CRS for nearest distance
                        lon_proj, lat_proj = rasterio.transform.xy(src.transform, ys, xs, offset="center")
                        pts_proj = gpd.GeoSeries([Point(x, y) for x, y in zip(lon_proj, lat_proj)], crs=src.crs)
                        pts_metric = pts_proj if pts_proj.crs == utm_crs else pts_proj.to_crs(utm_crs)
                        flood_pts_cache = pts_metric.union_all()
                    else:
                        flood_pts_cache = False
                if flood_pts_cache:
                    proximity_m = round(float(geom_metric.distance(flood_pts_cache)), 1)

            results[cid] = {
                "community_id": cid,
                "total_cells": int(total_cells),
                "inside_cells": int(inside_cells),
                "outside_cells": int(outside_cells),
                "valid_cells": int(valid_cells),
                "flood_cells": int(flood_cells),
                "dry_cells": int(dry_cells),
                "valid_coverage_pct": valid_coverage_pct,
                "flooded_fraction": flooded_fraction,
                "small_polygon_uncertain": small_polygon_uncertain,
                "proximity_m": proximity_m,
                "area_m2": round(float(geom_metric.area), 1),
            }
    return results


def locate_sos_reports_to_settlements(sos_rows: list[dict], settlements: list[dict]) -> list[dict]:
    """Match anonymised SOS points using Shapely covers(); quarantine ambiguous multi-matches cleanly."""
    if not sos_rows:
        return []
    poly_map = {
        s["community_id"]: shape(s["geometry"] if isinstance(s.get("geometry"), dict) else json.loads(s["geometry_geojson"]))
        for s in settlements
    }
    out = []
    for rep in sos_rows:
        matched_cids: list[str] = []
        lat, lon = rep.get("latitude"), rep.get("longitude")
        if lat is not None and lon is not None:
            pt = Point(float(lon), float(lat))
            for cid, poly in poly_map.items():
                if poly.covers(pt):
                    matched_cids.append(cid)

        declared_cid = rep.get("community_id")
        ambiguous = len(matched_cids) > 1 or (
            bool(declared_cid) and bool(matched_cids) and declared_cid not in matched_cids
        )
        assigned_cid = None if ambiguous else (matched_cids[0] if matched_cids else declared_cid)
        out.append(
            {
                **rep,
                "matched_cids": matched_cids,
                "assigned_community_id": assigned_cid,
                "ambiguous_match": ambiguous,
                "conflict_reason": (
                    f"Point covers multiple polygons {matched_cids}"
                    if len(matched_cids) > 1
                    else (f"Declared community_id={declared_cid} disagrees with polygon match {matched_cids}" if ambiguous else None)
                ),
            }
        )
    return out
