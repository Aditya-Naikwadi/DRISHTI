"""30-tile 512x512 aligned VV+VH PyTorch U-Net pipeline benchmark (test-only harness)."""

import json
import os
from pathlib import Path
import platform
import statistics
import tempfile
import time
import numpy as np
import rasterio
from rasterio.transform import from_origin
from api import store, water_ai
from tests import harness


def _write_geotiff(path: Path, data: np.ndarray, *, x0: float, y0: float):
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[1],
        height=data.shape[0],
        count=1,
        dtype="float32",
        crs="EPSG:32643",
        transform=from_origin(x0, y0, 10.0, 10.0),
        nodata=-9999.0,
    ) as dst:
        dst.write(data.astype(np.float32), 1)


def run_benchmark(n_tiles: int = 30) -> dict:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        restore = harness.install(tmp / "bench.sqlite3")
        try:
            # Cold-start model save & initial load
            t_cold0 = time.perf_counter()
            model = water_ai.WaterUNet(in_channels=2, base=16)
            model_path = tmp / "water_unet_bench.pt"
            sha = water_ai.save_water_model(model, model_path, version="bench_v1")
            with store.connect(True) as q:
                q(
                    """INSERT INTO model_runs (id, version, model_path, status, hazard_type, checksum_sha256, trained_at, sample_count, metrics_json, approved_at)
                       VALUES ('mod_b1', 'bench_v1', %s, 'active', 'flood', %s, %s, 1, '{}', %s)""",
                    (str(model_path), sha, store.utcnow_iso(), store.utcnow_iso()),
                )
                water_ai._MODEL_CACHE.clear()
                water_ai.load_pinned_model(q, version="bench_v1")
            cold_start_ms = round((time.perf_counter() - t_cold0) * 1000.0, 2)

            # Prepare 30 distinct 512x512 aligned (ref_vv, ref_vh, cur_vv, cur_vh) tiles
            rng = np.random.default_rng(24)
            tile_dir = tmp / "tiles"
            tile_dir.mkdir()
            records = []
            for i in range(n_tiles):
                base_x = 300000.0 + i * 5120.0
                base_y = 2130000.0
                ref_vv = rng.normal(-10.0, 2.0, (512, 512)).astype(np.float32)
                ref_vh = rng.normal(-16.0, 2.0, (512, 512)).astype(np.float32)
                cur_vv = ref_vv.copy()
                cur_vh = ref_vh.copy()
                # Distinct flooded block per tile so no two tiles are identical
                r0, r1 = 50 + (i * 5) % 200, 180 + (i * 5) % 200
                cur_vv[r0:r1, 100:260] = -22.5
                cur_vh[r0:r1, 100:260] = -28.0

                p_rv = tmp / f"t{i}_rv.tif"
                p_rh = tmp / f"t{i}_rh.tif"
                p_cv = tmp / f"t{i}_cv.tif"
                p_ch = tmp / f"t{i}_ch.tif"
                _write_geotiff(p_rv, ref_vv, x0=base_x, y0=base_y)
                _write_geotiff(p_rh, ref_vh, x0=base_x, y0=base_y)
                _write_geotiff(p_cv, cur_vv, x0=base_x, y0=base_y)
                _write_geotiff(p_ch, cur_vh, x0=base_x, y0=base_y)

                queued_t = time.perf_counter()
                with store.connect(True) as q:
                    out = water_ai.run_water_analysis_pair(
                        q,
                        area_key=f"tile_{i}",
                        ref_vv_path=p_rv,
                        ref_vh_path=p_rh,
                        cur_vv_path=p_cv,
                        cur_vh_path=p_ch,
                        cell_size_m=250,
                        tile_out_dir=tile_dir,
                        queued_at_monotonic=queued_t,
                    )
                records.append(out["timings"])

            totals = sorted(r["total_ms"] for r in records)
            infs = sorted(r["inference_ms"] for r in records)
            posts = sorted(r["postprocess_ms"] for r in records)
            pers = sorted(r["persistence_ms"] for r in records)
            p50 = round(statistics.median(totals), 2)
            p95 = round(totals[int(0.95 * len(totals)) - 1], 2)
            worst = round(totals[-1], 2)
            misses = sum(1 for t in totals if t > 5000.0)
            return {
                "hardware": {
                    "platform": platform.platform(),
                    "processor": platform.processor(),
                    "cpu_count": os.cpu_count(),
                    "torch_threads": water_ai.torch.get_num_threads(),
                },
                "tile_size": "512x512x2 (VV + VH, ref + cur pair)",
                "sample_count": len(records),
                "cold_start_ms": cold_start_ms,
                "total_p50_ms": p50,
                "total_p95_ms": p95,
                "total_worst_ms": worst,
                "inference_p50_ms": round(statistics.median(infs), 2),
                "postprocess_p50_ms": round(statistics.median(posts), 2),
                "persistence_p50_ms": round(statistics.median(pers), 2),
                "target_ms": 5000.0,
                "misses_above_5000ms": misses,
            }
        finally:
            restore()


if __name__ == "__main__":
    print(json.dumps(run_benchmark(30), indent=2))
