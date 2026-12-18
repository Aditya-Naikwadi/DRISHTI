"""Single database-backed background worker for external acquisition, tile inference, and freshness tracking."""

from datetime import timedelta
import json
import logging
import os
import random
import socket
import time
from pathlib import Path
from . import assessment, routing, store, water_ai
from .providers import imd, sentinel

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [worker] %(message)s",
)
log = logging.getLogger("drishti.worker")


def ensure_default_jobs(q):
    now = store.utcnow_iso()
    for job_key, provider in [
        ("imd_aws_poll", "imd"),
        ("open_meteo_poll", "open_meteo"),
        ("sentinel1_catalog_poll", "sentinel1"),
    ]:
        q(
            """INSERT INTO worker_jobs (id, job_key, provider, status, attempts, next_run_at, updated_at)
               VALUES (%s, %s, %s, 'idle', 0, %s, %s)
               ON CONFLICT (job_key) DO NOTHING""",
            (store.new_id("job"), job_key, provider, now, now),
        )


def mark_stale_observations(q):
    now_iso = store.utcnow_iso()
    q(
        """UPDATE source_observations
           SET status='stale'
           WHERE status='ok' AND valid_until IS NOT NULL AND valid_until <= %s""",
        (now_iso,),
    )


def run_imd_job(cfg: dict) -> dict:
    if cfg.get("IMD_ENABLED", "false").lower() != "true":
        return {"status": "disabled", "message": "IMD_ENABLED is not set to true."}
    val = cfg.get("IMD_HEADER_VALUE", "").strip()
    if not val:
        return {"status": "unavailable", "message": "Not configured: IMD_HEADER_VALUE missing."}
    header_name = cfg.get("IMD_HEADER_NAME", "Authorization").strip() or "Authorization"
    state_id = int(cfg.get("IMD_STATE_ID", "21"))
    station_id = cfg.get("IMD_STATION_ID", "").strip() or None
    items = imd.fetch_imd_aws(header_name=header_name, header_value=val, state_id=state_id, station_id=station_id)
    inserted = 0
    with store.connect(True) as q:
        for obs in items:
            _, created = imd.store_observation(q, obs)
            if created:
                inserted += 1
        if inserted:
            store.publish_outbox(
                q,
                event_type="weather.updated",
                scope_type="staff",
                scope_id="all",
                entity_type="source_observation",
                entity_id="imd",
                entity_version=1,
                payload={"provider": "imd", "inserted": inserted},
            )
    return {"status": "succeeded", "inserted": inserted}


def run_open_meteo_job(cfg: dict) -> dict:
    if cfg.get("OPEN_METEO_ENABLED", "false").lower() != "true":
        return {"status": "disabled", "message": "OPEN_METEO_ENABLED is not set to true."}
    lat = float(cfg.get("MAP_CENTER_LAT", "19.239"))
    lon = float(cfg.get("MAP_CENTER_LON", "73.130"))
    item = imd.fetch_open_meteo_forecast(lat=lat, lon=lon, area_name=cfg.get("AOI_NAME", "Kalyan-Titwala AOI"))
    with store.connect(True) as q:
        wid, created = imd.store_weather_forecast(q, item)
        if created:
            store.publish_outbox(
                q,
                event_type="weather.updated",
                scope_type="staff",
                scope_id="all",
                entity_type="weather_forecast",
                entity_id=wid,
                entity_version=1,
                payload={"provider": "open_meteo"},
            )
    return {"status": "succeeded", "created": created}


def run_sentinel_job(cfg: dict) -> dict:
    if cfg.get("COPERNICUS_ENABLED", "false").lower() != "true":
        return {"status": "disabled", "message": "COPERNICUS_ENABLED is not set to true."}
    cid = cfg.get("COPERNICUS_CLIENT_ID", "").strip()
    csec = cfg.get("COPERNICUS_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        return {"status": "unavailable", "message": "Not configured: Copernicus OAuth credentials missing."}
    bbox = [float(x) for x in cfg.get("PILOT_BBOX", "73.08,19.19,73.18,19.29").split(",")]
    now = store.utcnow()
    start = (now - timedelta(days=21)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    token = sentinel.get_oauth_token(cid, csec)
    features = sentinel.search_s1_grd_catalog(token, bbox=bbox, start_iso=start, end_iso=end)
    with store.connect(True) as q:
        inserted = sentinel.persist_catalog_scenes(q, features)
        if inserted:
            store.publish_outbox(
                q,
                event_type="scene.ready",
                scope_type="staff",
                scope_id="all",
                entity_type="sentinel_scene",
                entity_id="catalog",
                entity_version=1,
                payload={"inserted": inserted},
            )
    pair = sentinel.select_comparable_pair(features)
    if not pair:
        return {"status": "succeeded", "message": "Insufficient evidence: no matching orbit/direction pair in catalog window."}
    return {"status": "succeeded", "pair_ids": [pair[0]["id"], pair[1]["id"]]}


def process_queued_tile_jobs(cfg: dict) -> int:
    """Process any queued 512x512 aligned tile inference jobs durably."""
    processed = 0
    tile_dir = Path(cfg.get("RASTER_TILE_DIR", str(store.ROOT / "artifacts" / "tiles")))
    cell_m = int(cfg.get("GRID_CELL_METRES", "250"))
    min_cov = float(cfg.get("MIN_COVERAGE_RATIO", "0.5"))
    with store.connect(False) as q:
        queued = q(
            "SELECT * FROM tile_jobs WHERE status='queued' ORDER BY queued_at ASC LIMIT 10"
        ).fetchall()
    for job in queued:
        t0 = time.perf_counter()
        with store.connect(True) as q:
            res = q("UPDATE tile_jobs SET status='running', started_at=%s WHERE id=%s AND status='queued'", (store.utcnow_iso(), job["id"]))
            if res.rowcount != 1:
                continue
        try:
            # Expect tile_path_vv JSON or path pair for staged inference
            meta = json.loads(job["tile_path_vv"])
            with store.connect(True) as q:
                out = water_ai.run_water_analysis_pair(
                    q,
                    area_key=meta.get("area_key", "default"),
                    ref_vv_path=Path(meta["ref_vv"]),
                    ref_vh_path=Path(meta["ref_vh"]) if meta.get("ref_vh") else None,
                    cur_vv_path=Path(meta["cur_vv"]),
                    cur_vh_path=Path(meta["cur_vh"]) if meta.get("cur_vh") else None,
                    captured_at=meta.get("captured_at"),
                    cell_size_m=cell_m,
                    min_coverage_ratio=min_cov,
                    tile_out_dir=tile_dir,
                    queued_at_monotonic=t0,
                )
                q(
                    "UPDATE tile_jobs SET analysis_id=%s, status='completed', completed_at=%s, timings_json=%s WHERE id=%s",
                    (out["analysis_id"], store.utcnow_iso(), json.dumps(out["timings"]), job["id"]),
                )
                store.publish_outbox(
                    q,
                    event_type="analysis.published",
                    scope_type="staff",
                    scope_id="all",
                    entity_type="water_analysis",
                    entity_id=out["analysis_id"],
                    entity_version=1,
                    payload={"new_water_km2": out["new_water_km2"]},
                )
            processed += 1
        except Exception as exc:
            with store.connect(True) as q:
                q(
                    "UPDATE tile_jobs SET status='failed', completed_at=%s, error_message=%s WHERE id=%s",
                    (store.utcnow_iso(), str(exc)[:500], job["id"]),
                )
    return processed


def process_queued_assessment_jobs(cfg: dict) -> int:
    """Process queued geospatial & damage assessment jobs with late-result supersession checks."""
    processed = 0
    with store.connect(False) as q:
        queued = q("SELECT * FROM assessment_jobs WHERE status='queued' ORDER BY queued_at ASC LIMIT 10").fetchall()

    for job in queued:
        t0 = time.perf_counter()
        with store.connect(True) as q:
            res = q("UPDATE assessment_jobs SET status='running', started_at=%s WHERE id=%s AND status='queued'", (store.utcnow_iso(), job["id"]))
            if res.rowcount != 1:
                continue
        try:
            payload = json.loads(job["payload_json"] or "{}")
            target_rev = payload.get("target_revision")
            with store.connect(True) as q:
                latest_done = q(
                    "SELECT id, revision, created_at FROM assessments WHERE incident_id=%s AND status='completed' ORDER BY revision DESC LIMIT 1",
                    (job["incident_id"],),
                ).fetchone()
                if latest_done and (
                    (target_rev is not None and int(latest_done["revision"]) >= int(target_rev))
                    or str(latest_done["created_at"]) > str(job["queued_at"])
                ):
                    q(
                        "UPDATE assessment_jobs SET status='superseded', completed_at=%s, error_message=%s WHERE id=%s",
                        (store.utcnow_iso(), f"Late worker result ignored; newer revision {latest_done['revision']} already committed.", job["id"]),
                    )
                    continue

                out = assessment.compute_and_persist_assessment(
                    q,
                    incident_id=job["incident_id"],
                    area_bbox=payload["area_bbox"],
                    time_start=payload["time_start"],
                    time_end=payload["time_end"],
                    actor_user_id=job["created_by"] or "worker",
                    actor_role="command",
                    assessment_id=job.get("assessment_id"),
                    revision=int(target_rev) if target_rev is not None else None,
                    water_analysis_id=payload.get("water_analysis_id"),
                )
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                q(
                    "UPDATE assessment_jobs SET assessment_id=%s, status='completed', completed_at=%s, timings_json=%s WHERE id=%s",
                    (out["id"], store.utcnow_iso(), json.dumps({"total_ms": elapsed_ms}), job["id"]),
                )
                store.publish_outbox(
                    q,
                    event_type="assessment.published",
                    scope_type="incident",
                    scope_id=job["incident_id"],
                    entity_type="assessment",
                    entity_id=out["id"],
                    entity_version=out["revision"],
                    payload={"revision": out["revision"], "covered_km2": out["covered_km2"], "new_water_km2": out["new_water_km2"]},
                )
            processed += 1
        except Exception as exc:
            with store.connect(True) as q:
                q(
                    "UPDATE assessment_jobs SET status='failed', completed_at=%s, error_message=%s WHERE id=%s",
                    (store.utcnow_iso(), str(exc)[:500], job["id"]),
                )
    return processed


def process_queued_route_jobs(cfg: dict) -> int:
    """Recompute routes in the background while discarding jobs invalidated by newer closures."""
    processed = 0
    with store.connect(False) as q:
        queued = q("SELECT * FROM route_jobs WHERE status='queued' ORDER BY queued_at ASC LIMIT 10").fetchall()

    for job in queued:
        with store.connect(True) as q:
            res = q("UPDATE route_jobs SET status='running', started_at=%s WHERE id=%s AND status='queued'", (store.utcnow_iso(), job["id"]))
            if res.rowcount != 1:
                continue
        try:
            payload = json.loads(job["payload_json"] or "{}")
            with store.connect(True) as q:
                newer_obs = q(
                    "SELECT id FROM road_observations WHERE observed_at > %s OR verified_at > %s LIMIT 1",
                    (job["queued_at"], job["queued_at"]),
                ).fetchone()
                if newer_obs:
                    q(
                        "UPDATE route_jobs SET status='superseded', completed_at=%s, error_message=%s WHERE id=%s",
                        (store.utcnow_iso(), "Obsolete replan job discarded after newer road closure or observation.", job["id"]),
                    )
                    continue
                route = routing.compute_route(
                    q,
                    origin_lat=float(payload["origin_lat"]),
                    origin_lon=float(payload["origin_lon"]),
                    dest_lat=float(payload["dest_lat"]),
                    dest_lon=float(payload["dest_lon"]),
                    vehicle_type=payload.get("vehicle_type", "any"),
                    mode=payload.get("mode", "road"),
                )
                if not route.get("ok"):
                    q(
                        "UPDATE route_jobs SET status='failed', completed_at=%s, error_message=%s WHERE id=%s",
                        (store.utcnow_iso(), route.get("reason", "No verified route")[:500], job["id"]),
                    )
                    continue
                saved = routing.save_route_version(q, mission_id=job["mission_id"], incident_id=job["incident_id"], route=route)
                q(
                    "UPDATE route_jobs SET status='completed', completed_at=%s, result_route_id=%s WHERE id=%s",
                    (store.utcnow_iso(), saved["id"], job["id"]),
                )
                store.publish_outbox(
                    q,
                    event_type="route.proposed",
                    scope_type="incident",
                    scope_id=job["incident_id"],
                    entity_type="route_version",
                    entity_id=saved["id"],
                    entity_version=saved["version_num"],
                    payload={"mission_id": job["mission_id"], "distance_m": saved["distance_m"], "rank_label": saved["rank_label"]},
                )
            processed += 1
        except Exception as exc:
            with store.connect(True) as q:
                q(
                    "UPDATE route_jobs SET status='failed', completed_at=%s, error_message=%s WHERE id=%s",
                    (store.utcnow_iso(), str(exc)[:500], job["id"]),
                )
    return processed


def run_once(worker_id: str | None = None):
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    cfg = store.settings()
    with store.connect(True) as q:
        ensure_default_jobs(q)
        mark_stale_observations(q)
        now = store.utcnow()
        now_iso = now.isoformat(timespec="milliseconds")
        jobs = q(
            """SELECT * FROM worker_jobs
               WHERE next_run_at <= %s AND (locked_until IS NULL OR locked_until <= %s)
               ORDER BY next_run_at ASC""",
            (now_iso, now_iso),
        ).fetchall()

        claimed = []
        lock_until = (now + timedelta(minutes=5)).isoformat(timespec="milliseconds")
        for job in jobs:
            res = q(
                """UPDATE worker_jobs
                   SET status='running', locked_by=%s, locked_until=%s, updated_at=%s
                   WHERE id=%s AND (locked_until IS NULL OR locked_until <= %s)""",
                (worker_id, lock_until, now_iso, job["id"], now_iso),
            )
            if res.rowcount == 1:
                claimed.append(job)

    for job in claimed:
        attempts = int(job["attempts"])
        try:
            if job["provider"] == "imd":
                outcome = run_imd_job(cfg)
            elif job["provider"] == "open_meteo":
                outcome = run_open_meteo_job(cfg)
            elif job["provider"] == "sentinel1":
                outcome = run_sentinel_job(cfg)
            else:
                outcome = {"status": "disabled"}

            next_dt = store.utcnow() + timedelta(minutes=int(cfg.get("WORKER_POLL_MINUTES", "15")))
            with store.connect(True) as q:
                st = outcome.get("status", "succeeded")
                if st not in ("idle", "running", "succeeded", "failed", "disabled"):
                    st = "failed"
                q(
                    """UPDATE worker_jobs
                       SET status=%s, locked_by=NULL, locked_until=NULL, attempts=0,
                           next_run_at=%s, last_error=%s, updated_at=%s
                       WHERE id=%s""",
                    (
                        st,
                        next_dt.isoformat(timespec="milliseconds"),
                        outcome.get("message") if st in ("failed", "disabled") else None,
                        store.utcnow_iso(),
                        job["id"],
                    ),
                )
        except Exception as exc:
            attempts += 1
            delay_s = min(3600, int(30 * (2 ** min(attempts, 6)) + random.uniform(0, 5)))
            next_dt = store.utcnow() + timedelta(seconds=delay_s)
            log.warning("Job %s failed (attempt %d): %s", job["job_key"], attempts, exc)
            with store.connect(True) as q:
                q(
                    """UPDATE worker_jobs
                       SET status='failed', locked_by=NULL, locked_until=NULL, attempts=%s,
                           next_run_at=%s, last_error=%s, updated_at=%s
                       WHERE id=%s""",
                    (
                        attempts,
                        next_dt.isoformat(timespec="milliseconds"),
                        str(exc)[:500],
                        store.utcnow_iso(),
                        job["id"],
                    ),
                )
    process_queued_tile_jobs(cfg)
    process_queued_assessment_jobs(cfg)
    process_queued_route_jobs(cfg)


def main():
    store.check_ready()
    interval = int(store.settings().get("WORKER_LOOP_SECONDS", "60"))
    log.info("DRISHTI worker started (poll interval %ss)", interval)
    while True:
        try:
            run_once()
        except Exception as exc:
            log.error("Worker loop error: %s", exc)
        time.sleep(interval)


if __name__ == "__main__":
    main()
