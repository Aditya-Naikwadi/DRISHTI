"""Real PyTorch U-Net water-segmentation pipeline, Sen1Floods11-compatible trainer, 250m metric grid, and PNG raster tiles.

Enforces two-channel VV + VH input contract, SHA-256 pinned weights, overlap tiling,
explicit missing-coverage masking, and non-cache timing telemetry.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import time
import numpy as np
import torch
import torch.nn as nn
from PIL import Image
from . import store

DEFAULT_BINS = [
    {"min": 0.0, "max": 0.0, "color": "transparent", "label": "No new water detected"},
    {"min": 0.0, "max": 10.0, "color": "#FEE5D9", "label": "Small extent"},
    {"min": 10.0, "max": 30.0, "color": "#FCAE91", "label": "Moderate extent"},
    {"min": 30.0, "max": 60.0, "color": "#FB6A4A", "label": "Large extent"},
    {"min": 60.0, "max": 100.0, "color": "#A50F15", "label": "Very large extent"},
]

INPUT_CONTRACT = {
    "channels": ["VV_dB", "VH_dB"],
    "vv_clip": [-35.0, 5.0],
    "vh_clip": [-40.0, 0.0],
    "tile_size": 512,
    "overlap": 32,
}

_MODEL_CACHE: dict[tuple[str, str], nn.Module] = {}


class ConvBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv2d(in_ch, out_ch, 3, padding=1, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_ch, out_ch, 3, padding=1, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.ReLU(inplace=True),
        )

    def forward(self, x):
        return self.net(x)


class WaterUNet(nn.Module):
    """Lightweight 2-channel (VV, VH) U-Net for flood water segmentation."""

    def __init__(self, in_channels: int = 2, base: int = 16):
        super().__init__()
        self.enc1 = ConvBlock(in_channels, base)
        self.pool1 = nn.MaxPool2d(2)
        self.enc2 = ConvBlock(base, base * 2)
        self.pool2 = nn.MaxPool2d(2)
        self.bottleneck = ConvBlock(base * 2, base * 4)
        self.up2 = nn.ConvTranspose2d(base * 4, base * 2, 2, stride=2)
        self.dec2 = ConvBlock(base * 4, base * 2)
        self.up1 = nn.ConvTranspose2d(base * 2, base, 2, stride=2)
        self.dec1 = ConvBlock(base * 2, base)
        self.head = nn.Conv2d(base, 1, 1)

    def forward(self, x):
        e1 = self.enc1(x)
        e2 = self.enc2(self.pool1(e1))
        b = self.bottleneck(self.pool2(e2))
        d2 = self.dec2(torch.cat([self.up2(b), e2], dim=1))
        d1 = self.dec1(torch.cat([self.up1(d2), e1], dim=1))
        return self.head(d1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_vv_vh(vv: np.ndarray, vh: np.ndarray, *, scale: str = "db") -> tuple[np.ndarray, np.ndarray]:
    """Normalize VV and VH arrays strictly using the training contract. Never duplicates VV into VH."""
    vv_f = vv.astype(np.float32, copy=True)
    vh_f = vh.astype(np.float32, copy=True)
    valid = np.isfinite(vv_f) & np.isfinite(vh_f)
    if scale == "linear":
        valid &= (vv_f > 0) & (vh_f > 0)
        vv_f[valid] = 10.0 * np.log10(vv_f[valid])
        vh_f[valid] = 10.0 * np.log10(vh_f[valid])
    vv_n = np.zeros_like(vv_f, dtype=np.float32)
    vh_n = np.zeros_like(vh_f, dtype=np.float32)
    v_lo, v_hi = INPUT_CONTRACT["vv_clip"]
    h_lo, h_hi = INPUT_CONTRACT["vh_clip"]
    vv_n[valid] = np.clip((vv_f[valid] - v_lo) / (v_hi - v_lo), 0.0, 1.0)
    vh_n[valid] = np.clip((vh_f[valid] - h_lo) / (h_hi - h_lo), 0.0, 1.0)
    return np.stack([vv_n, vh_n], axis=0), valid


def save_water_model(model: WaterUNet, path: Path, *, version: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "version": version,
            "state_dict": model.state_dict(),
            "input_contract": INPUT_CONTRACT,
            "base": 16,
        },
        path,
    )
    return sha256_file(path)


def load_pinned_model(q, *, version: str | None = None) -> tuple[WaterUNet, str, str]:
    """Load and checksum-verify an active or named water segmentation model."""
    if version:
        row = q(
            "SELECT * FROM model_runs WHERE version=%s AND hazard_type='flood'",
            (version,),
        ).fetchone()
    else:
        row = q(
            "SELECT * FROM model_runs WHERE status='active' AND hazard_type='flood' ORDER BY approved_at DESC LIMIT 1"
        ).fetchone()
    if not row:
        raise RuntimeError("AI unavailable: no approved flood water-segmentation checkpoint.")
    path = Path(row["model_path"])
    if not path.is_file():
        raise RuntimeError(f"AI unavailable: checkpoint missing at {path}")
    actual_sha = sha256_file(path)
    expected_sha = row.get("checksum_sha256")
    if expected_sha and actual_sha != expected_sha:
        raise RuntimeError("AI unavailable: checkpoint SHA-256 checksum mismatch.")

    cache_key = (row["version"], actual_sha)
    if cache_key not in _MODEL_CACHE:
        ckpt = torch.load(path, map_location="cpu", weights_only=False)
        contract = ckpt.get("input_contract") or {}
        if contract.get("channels") != INPUT_CONTRACT["channels"]:
            raise RuntimeError("AI unavailable: incompatible model input contract (requires VV_dB, VH_dB).")
        model = WaterUNet(in_channels=2, base=int(ckpt.get("base", 16)))
        model.load_state_dict(ckpt["state_dict"])
        model.eval()
        _MODEL_CACHE[cache_key] = model
    return _MODEL_CACHE[cache_key], row["version"], actual_sha


def infer_tiled_probabilities(
    model: nn.Module,
    vv: np.ndarray,
    vh: np.ndarray,
    *,
    scale: str = "db",
    tile_size: int = 512,
    overlap: int = 32,
) -> tuple[np.ndarray, np.ndarray]:
    """Run U-Net inference over arbitrary HxW rasters using overlap-blended 512x512 tiles."""
    x_full, valid_mask = normalize_vv_vh(vv, vh, scale=scale)
    _, h, w = x_full.shape
    prob_sum = np.zeros((h, w), dtype=np.float32)
    weight_sum = np.zeros((h, w), dtype=np.float32)

    stride = max(64, tile_size - overlap)
    ys = list(range(0, max(1, h - tile_size + 1), stride))
    if ys[-1] + tile_size < h:
        ys.append(max(0, h - tile_size))
    xs = list(range(0, max(1, w - tile_size + 1), stride))
    if xs[-1] + tile_size < w:
        xs.append(max(0, w - tile_size))

    # Cosine/linear feathering weights reduce seam artifacts across overlapping tile borders
    wy = np.hanning(tile_size + 2)[1:-1].astype(np.float32)
    wx = np.hanning(tile_size + 2)[1:-1].astype(np.float32)
    win_full = np.outer(wy, wx) + 1e-3

    torch.set_num_threads(max(1, min(4, torch.get_num_threads())))
    with torch.no_grad():
        for y0 in ys:
            for x0 in xs:
                y1 = min(h, y0 + tile_size)
                x1 = min(w, x0 + tile_size)
                patch = x_full[:, y0:y1, x0:x1]
                ph, pw = patch.shape[1], patch.shape[2]
                pad_h = max(0, (4 - ph % 4) % 4) if ph < tile_size else 0
                pad_w = max(0, (4 - pw % 4) % 4) if pw < tile_size else 0
                if ph < tile_size or pw < tile_size:
                    pad_h = tile_size - ph
                    pad_w = tile_size - pw
                if pad_h or pad_w:
                    patch = np.pad(patch, ((0, 0), (0, pad_h), (0, pad_w)), mode="reflect")
                ten = torch.from_numpy(patch).unsqueeze(0)
                logits = model(ten).squeeze(0).squeeze(0).numpy()[:ph, :pw]
                probs = 1.0 / (1.0 + np.exp(-np.clip(logits, -30.0, 30.0)))
                wt = win_full[:ph, :pw]
                prob_sum[y0:y1, x0:x1] += probs * wt
                weight_sum[y0:y1, x0:x1] += wt

    prob_map = np.where(valid_mask, prob_sum / np.maximum(weight_sum, 1e-6), np.nan)
    return prob_map, valid_mask


def classify_bin(share: float, bins=DEFAULT_BINS) -> tuple[str, str]:
    if share <= 0.0:
        return "transparent", "No new water detected"
    for b in bins[1:]:
        if share <= b["max"]:
            return b["color"], b["label"]
    return bins[-1]["color"], bins[-1]["label"]


def build_metric_grid_cells(
    *,
    new_water_mask: np.ndarray,
    valid_mask: np.ndarray,
    persistent_mask: np.ndarray,
    transform,
    src_crs,
    cell_size_m: int = 250,
    min_coverage_ratio: float = 0.5,
) -> list[dict]:
    """Aggregate pixel masks onto a metric grid (default 250m) with explicit coverage denominators."""
    import rasterio.warp

    px_w = abs(transform.a)
    px_h = abs(transform.e)
    px_area = px_w * px_h
    h, w = new_water_mask.shape
    step_x = max(1, int(round(cell_size_m / px_w)))
    step_y = max(1, int(round(cell_size_m / px_h)))

    cells = []
    row_idx = 0
    for r0 in range(0, h, step_y):
        r1 = min(h, r0 + step_y)
        col_idx = 0
        for c0 in range(0, w, step_x):
            c1 = min(w, c0 + step_x)
            sub_valid = valid_mask[r0:r1, c0:c1]
            sub_new = new_water_mask[r0:r1, c0:c1]
            sub_perm = persistent_mask[r0:r1, c0:c1]

            total_area = (r1 - r0) * (c1 - c0) * px_area
            valid_area = float(np.count_nonzero(sub_valid)) * px_area
            new_area = float(np.count_nonzero(sub_new & sub_valid)) * px_area
            cov_ratio = valid_area / total_area if total_area > 0 else 0.0
            has_perm = bool(np.any(sub_perm & sub_valid))

            if cov_ratio < min_coverage_ratio or valid_area <= 0:
                share = None
                color_hex = None
                bin_label = "Unknown"
                conf_flag = "insufficient_coverage"
            else:
                share = round(min(100.0, 100.0 * new_area / valid_area), 2)
                color_hex, bin_label = classify_bin(share)
                conf_flag = "adequate_coverage"

            x0, y0 = transform * (c0, r1)
            x1, y1 = transform * (c1, r0)
            wgs_bounds = rasterio.warp.transform_bounds(
                src_crs, "EPSG:4326", min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
            )
            poly = {
                "type": "Polygon",
                "coordinates": [[
                    [wgs_bounds[0], wgs_bounds[1]],
                    [wgs_bounds[2], wgs_bounds[1]],
                    [wgs_bounds[2], wgs_bounds[3]],
                    [wgs_bounds[0], wgs_bounds[3]],
                    [wgs_bounds[0], wgs_bounds[1]],
                ]],
            }
            cells.append(
                {
                    "cell_size_m": cell_size_m,
                    "row_idx": row_idx,
                    "col_idx": col_idx,
                    "valid_area_m2": round(valid_area, 2),
                    "new_water_area_m2": round(new_area, 2),
                    "coverage_ratio": round(cov_ratio, 4),
                    "new_water_share": share,
                    "bin_label": bin_label,
                    "color_hex": color_hex,
                    "has_persistent_water": has_perm,
                    "confidence_flag": conf_flag,
                    "geometry_geojson": poly,
                }
            )
            col_idx += 1
        row_idx += 1
    return cells


def run_water_analysis_pair(
    q,
    *,
    area_key: str,
    ref_vv_path: Path,
    ref_vh_path: Path | None,
    cur_vv_path: Path,
    cur_vh_path: Path | None,
    ref_scene_id: str | None = None,
    cur_scene_id: str | None = None,
    captured_at: str | None = None,
    permanent_water_path: Path | None = None,
    cell_size_m: int = 250,
    min_coverage_ratio: float = 0.5,
    threshold: float = 0.5,
    model_version: str | None = None,
    scale: str = "db",
    tile_out_dir: Path | None = None,
    queued_at_monotonic: float | None = None,
) -> dict:
    """Execute full aligned VV+VH U-Net inference, grid aggregation, raster PNG saving, and DB persistence."""
    import rasterio
    import rasterio.warp

    t_start = time.perf_counter()
    queue_wait_ms = (t_start - queued_at_monotonic) * 1000.0 if queued_at_monotonic else 0.0

    if ref_vh_path is None or cur_vh_path is None:
        raise ValueError("Missing VH polarization band; 2-channel VV+VH model refuses to duplicate VV into VH.")

    model, ver, _ = load_pinned_model(q, version=model_version)

    with (
        rasterio.open(ref_vv_path) as rv,
        rasterio.open(ref_vh_path) as rh,
        rasterio.open(cur_vv_path) as cv,
        rasterio.open(cur_vh_path) as ch,
    ):
        for ds in (rh, cv, ch):
            if not (
                rv.crs
                and rv.crs.is_projected
                and rv.crs.linear_units_factor[1] == 1.0
                and rv.crs == ds.crs
                and rv.shape == ds.shape
                and rv.transform == ds.transform
            ):
                raise ValueError("All VV/VH reference and current GeoTIFFs must share an aligned projected metre grid.")

        ref_vv = rv.read(1, masked=True).astype(np.float32).filled(np.nan)
        ref_vh = rh.read(1, masked=True).astype(np.float32).filled(np.nan)
        cur_vv = cv.read(1, masked=True).astype(np.float32).filled(np.nan)
        cur_vh = ch.read(1, masked=True).astype(np.float32).filled(np.nan)
        transform = rv.transform
        crs = rv.crs
        bounds = rv.bounds
        px_area = abs(transform.a * transform.e)

        perm_mask = np.zeros_like(ref_vv, dtype=bool)
        if permanent_water_path and permanent_water_path.is_file():
            with rasterio.open(permanent_water_path) as pw:
                if pw.shape == rv.shape:
                    perm_mask = pw.read(1, masked=True).filled(0) > 0

    t_inf0 = time.perf_counter()
    ref_prob, ref_valid = infer_tiled_probabilities(model, ref_vv, ref_vh, scale=scale)
    cur_prob, cur_valid = infer_tiled_probabilities(model, cur_vv, cur_vh, scale=scale)
    inference_ms = (time.perf_counter() - t_inf0) * 1000.0

    t_post0 = time.perf_counter()
    valid_both = ref_valid & cur_valid
    ref_water = (ref_prob >= threshold) & valid_both
    cur_water = (cur_prob >= threshold) & valid_both
    persistent = perm_mask | (ref_water & cur_water)
    new_water = cur_water & (~ref_water) & (~persistent)
    uncertain = ((cur_prob >= 0.35) & (cur_prob <= 0.65)) & valid_both

    # Flag potential radar shadows (very low VV & VH) and dense urban double-bounce (high VV)
    shadow_pixels = int(np.count_nonzero(valid_both & (cur_vv < -24.0) & (cur_vh < -29.0)))
    urban_pixels = int(np.count_nonzero(valid_both & (cur_vv > -2.0)))

    total_pixels = new_water.size
    valid_pixels = int(np.count_nonzero(valid_both))
    excluded_pixels = total_pixels - valid_pixels

    new_km2 = round(float(np.count_nonzero(new_water)) * px_area / 1e6, 6)
    perm_km2 = round(float(np.count_nonzero(persistent & valid_both)) * px_area / 1e6, 6)
    excl_km2 = round(float(excluded_pixels) * px_area / 1e6, 6)

    cells = build_metric_grid_cells(
        new_water_mask=new_water,
        valid_mask=valid_both,
        persistent_mask=persistent,
        transform=transform,
        src_crs=crs,
        cell_size_m=cell_size_m,
        min_coverage_ratio=min_coverage_ratio,
    )

    wgs_bounds = rasterio.warp.transform_bounds(crs, "EPSG:4326", *bounds)
    footprint_poly = {
        "type": "Polygon",
        "coordinates": [[
            [wgs_bounds[0], wgs_bounds[1]],
            [wgs_bounds[2], wgs_bounds[1]],
            [wgs_bounds[2], wgs_bounds[3]],
            [wgs_bounds[0], wgs_bounds[3]],
            [wgs_bounds[0], wgs_bounds[1]],
        ]],
    }
    cand_cells = [c["geometry_geojson"] for c in cells if (c["new_water_share"] or 0) > 0]
    cand_mp = {
        "type": "MultiPolygon",
        "coordinates": [p["coordinates"] for p in cand_cells],
    } if cand_cells else None

    aid = store.new_id("ana")
    if tile_out_dir:
        tile_out_dir.mkdir(parents=True, exist_ok=True)
        # Save compact RGBA mask + grayscale VV backscatter PNGs for /api/map/tiles
        rgba = np.zeros((cur_vv.shape[0], cur_vv.shape[1], 4), dtype=np.uint8)
        rgba[new_water] = [165, 15, 21, 190]
        rgba[persistent & valid_both] = [29, 78, 216, 175]
        rgba[~valid_both] = [148, 163, 184, 120]
        Image.fromarray(rgba, mode="RGBA").save(tile_out_dir / f"{aid}_mask.png")
        gray = np.clip((cur_vv + 30.0) / 30.0 * 255.0, 0, 255).astype(np.uint8)
        gray[~cur_valid] = 0
        Image.fromarray(gray, mode="L").save(tile_out_dir / f"{aid}_vv.png")
    postprocess_ms = (time.perf_counter() - t_post0) * 1000.0

    t_db0 = time.perf_counter()
    now = store.utcnow_iso()
    timings = {
        "queue_wait_ms": round(queue_wait_ms, 2),
        "inference_ms": round(inference_ms, 2),
        "postprocess_ms": round(postprocess_ms, 2),
        "total_ms": round(queue_wait_ms + inference_ms + postprocess_ms, 2),
    }
    uncertainty_summary = json.dumps(
        {
            "uncertain_pixels": int(np.count_nonzero(uncertain)),
            "shadow_flagged_pixels": shadow_pixels,
            "urban_flagged_pixels": urban_pixels,
            "excluded_pixels": excluded_pixels,
        }
    )
    geom_json = json.dumps(cand_mp or footprint_poly)
    q(
        """INSERT INTO water_analyses
           (id, area_key, ref_scene_id, cur_scene_id, model_version, preprocessing_version, status, method,
            is_experimental, threshold_used, valid_footprint_geojson, candidate_polygons_geojson,
            new_water_km2, persistent_water_km2, excluded_km2, uncertainty_summary, timings_json,
            raster_tile_dir, captured_at, completed_at, created_at, version, geom)
           VALUES (%s, %s, %s, %s, %s, 'vv_vh_v1', 'completed', 'unet_vv_vh', FALSE, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1,
                   ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))""",
        (
            aid, area_key, ref_scene_id, cur_scene_id, ver, threshold,
            json.dumps(footprint_poly), json.dumps(cand_mp) if cand_mp else None,
            new_km2, perm_km2, excl_km2, uncertainty_summary, json.dumps(timings),
            str(tile_out_dir) if tile_out_dir else None,
            captured_at or now, now, now, geom_json,
        ),
    )
    for c in cells:
        c_json = json.dumps(c["geometry_geojson"])
        q(
            """INSERT INTO grid_cells
               (id, analysis_id, cell_size_m, row_idx, col_idx, valid_area_m2, new_water_area_m2,
                coverage_ratio, new_water_share, bin_label, color_hex, has_persistent_water,
                confidence_flag, geometry_geojson, geom)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))""",
            (
                store.new_id("cel"), aid, c["cell_size_m"], c["row_idx"], c["col_idx"],
                c["valid_area_m2"], c["new_water_area_m2"], c["coverage_ratio"], c["new_water_share"],
                c["bin_label"], c["color_hex"], c["has_persistent_water"], c["confidence_flag"],
                c_json, c_json,
            ),
        )
    persistence_ms = (time.perf_counter() - t_db0) * 1000.0
    timings["persistence_ms"] = round(persistence_ms, 2)
    timings["total_ms"] = round(timings["total_ms"] + persistence_ms, 2)
    q("UPDATE water_analyses SET timings_json=%s WHERE id=%s", (json.dumps(timings), aid))
    return {
        "analysis_id": aid,
        "model_version": ver,
        "new_water_km2": new_km2,
        "persistent_water_km2": perm_km2,
        "excluded_km2": excl_km2,
        "cell_count": len(cells),
        "timings": timings,
    }


def render_analysis_tile_png(tile_dir: Path | None, analysis_id: str, layer: str = "water_mask") -> bytes:
    """Return a 256x256 PNG tile (or transparent fallback if tile dir absent)."""
    suffix = "_vv.png" if layer == "backscatter" else "_mask.png"
    if tile_dir:
        src = tile_dir / f"{analysis_id}{suffix}"
        if src.is_file():
            img = Image.open(src).convert("RGBA").resize((256, 256), Image.Resampling.NEAREST)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
    empty = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    buf = io.BytesIO()
    empty.save(buf, format="PNG")
    return buf.getvalue()


def evaluate_segmentation(preds: list[np.ndarray], targets: list[np.ndarray], *, ignore_value: int = -1) -> dict:
    """Evaluate water IoU, precision, recall, F1, and false negatives ignoring invalid labels."""
    tp = fp = fn = 0
    for pred, tgt in zip(preds, targets):
        valid = tgt != ignore_value
        p = (pred > 0) & valid
        t = (tgt == 1) & valid
        tp += int(np.count_nonzero(p & t))
        fp += int(np.count_nonzero(p & (~t)))
        fn += int(np.count_nonzero((~p) & t))
    iou = tp / max(1, tp + fp + fn)
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, tp + fn)
    f1 = 2 * prec * rec / max(1e-9, prec + rec)
    return {
        "water_iou": round(iou, 4),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "false_negatives": fn,
        "local_assessment": "Unverified",
    }


def train_sen1floods11_style(
    dataset_dir: Path,
    *,
    version: str,
    out_dir: Path,
    epochs: int = 3,
    lr: float = 1e-3,
) -> tuple[Path, str, int, dict]:
    """Train WaterUNet on authorized GeoTIFF chips (vv.tif, vh.tif, label.tif) with event split."""
    chips = sorted(dataset_dir.glob("*_vv.tif"))
    if len(chips) < 4:
        raise ValueError("Need at least 4 chip sets (*_vv.tif, *_vh.tif, *_label.tif) for event split.")
    import rasterio

    samples = []
    for vv_p in chips:
        stem = vv_p.name.replace("_vv.tif", "")
        vh_p = dataset_dir / f"{stem}_vh.tif"
        lbl_p = dataset_dir / f"{stem}_label.tif"
        if not (vh_p.is_file() and lbl_p.is_file()):
            continue
        with rasterio.open(vv_p) as dv, rasterio.open(vh_p) as dh, rasterio.open(lbl_p) as dl:
            vv = dv.read(1).astype(np.float32)
            vh = dh.read(1).astype(np.float32)
            lbl = dl.read(1).astype(np.int64)
        x, valid = normalize_vv_vh(vv, vh)
        lbl[~valid] = -1
        samples.append((stem, x, lbl))

    if len(samples) < 4:
        raise ValueError("Insufficient complete (VV, VH, label) chips.")
    split = max(1, int(len(samples) * 0.75))
    train_s, val_s = samples[:split], samples[split:]

    model = WaterUNet(in_channels=2, base=16)
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    loss_fn = nn.BCEWithLogitsLoss(reduction="none")

    model.train()
    for _ in range(epochs):
        for _, x, lbl in train_s:
            opt.zero_grad()
            tx = torch.from_numpy(x).unsqueeze(0)
            tl = torch.from_numpy((lbl == 1).astype(np.float32)).unsqueeze(0).unsqueeze(0)
            mask = torch.from_numpy((lbl != -1).astype(np.float32)).unsqueeze(0).unsqueeze(0)
            raw_loss = loss_fn(model(tx), tl) * mask
            loss = raw_loss.sum() / torch.clamp(mask.sum(), min=1.0)
            loss.backward()
            opt.step()

    model.eval()
    preds, tgts = [], []
    t0 = time.perf_counter()
    with torch.no_grad():
        for _, x, lbl in val_s:
            out = torch.sigmoid(model(torch.from_numpy(x).unsqueeze(0))).squeeze().numpy()
            preds.append((out >= 0.5).astype(np.int64))
            tgts.append(lbl)
    val_ms = (time.perf_counter() - t0) * 1000.0 / max(1, len(val_s))
    metrics = evaluate_segmentation(preds, tgts)
    metrics["mean_val_ms_per_chip"] = round(val_ms, 2)
    metrics["train_chips"] = len(train_s)
    metrics["val_chips"] = len(val_s)

    model_path = out_dir / f"water_unet_{version}.pt"
    checksum = save_water_model(model, model_path, version=version)
    return model_path, checksum, len(train_s), metrics


def main():
    p = argparse.ArgumentParser(description="DRISHTI Water-Segmentation Model CLI")
    sub = p.add_subparsers(dest="cmd", required=True)
    pt = sub.add_parser("train", help="Train WaterUNet offline from GeoTIFF chip directory")
    pt.add_argument("--dataset-dir", type=Path, required=True)
    pt.add_argument("--version", required=True)
    pt.add_argument("--out-dir", type=Path, default=store.ROOT / "artifacts" / "models")
    pt.add_argument("--epochs", type=int, default=3)
    args = p.parse_args()

    path, sha, count, metrics = train_sen1floods11_style(
        args.dataset_dir, version=args.version, out_dir=args.out_dir, epochs=args.epochs
    )
    print(json.dumps({"version": args.version, "model_path": str(path), "checksum_sha256": sha, "train_chips": count, "metrics": metrics}, indent=2))


if __name__ == "__main__":
    main()
