"""Database persistence, task deduplication, and Kolhapur offline replay loader."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
from .. import store
from . import logic, spatial, validation

ROOT = Path(__file__).resolve().parent.parent.parent
KOLHAPUR_DIR = ROOT / "tests" / "fixtures" / "kolhapur_replay"


def get_storage_mode() -> str:
    # Real Postgres deployments set DATABASE_URL and never downgrade silently
    return "sqlite_isolated_exercise" if os.environ.get("DRISHTI_SQLITE_TEST") == "1" or store.connect.__module__.startswith("tests") else "postgresql+postgis"


def _upsert_open_task(q, *, incident_id: str, community_id: str, state: str, reason: str, now_iso: str) -> str | None:
    existing = q(
        "SELECT id, task_type FROM overlooked_tasks WHERE incident_id=%s AND community_id=%s AND status='open' LIMIT 1",
        (incident_id, community_id),
    ).fetchone()
    if state in ("check_contact", "reporting_unavailable", "manual_review"):
        ttype = "contact_welfare_check" if state == "check_contact" else ("restore_feed_and_contact" if state == "reporting_unavailable" else "manual_adjudication")
        if existing:
            q("UPDATE overlooked_tasks SET task_type=%s, reason=%s, updated_at=%s WHERE id=%s", (ttype, reason, now_iso, existing["id"]))
            return existing["id"]
        tid = store.new_id("otk")
        q(
            """INSERT INTO overlooked_tasks (id, incident_id, community_id, task_type, status, reason, created_at, updated_at)
               VALUES (%s,%s,%s,%s,'open',%s,%s,%s)""",
            (tid, incident_id, community_id, ttype, reason, now_iso, now_iso),
        )
        return tid
    elif existing:
        q("UPDATE overlooked_tasks SET status='completed', updated_at=%s WHERE id=%s", (now_iso, existing["id"]))
    return None


def ingest_evidence(
    q,
    *,
    incident_id: str,
    evidence_type: str,
    payload: dict,
    data_mode: str,
    actor_id: str,
) -> dict:
    """Validate and persist one of the six independent evidence inputs idempotently."""
    if data_mode not in validation.ALLOWED_DATA_MODES:
        raise ValueError(f"Invalid data_mode: {data_mode}")
    now_iso = store.utcnow_iso()
    imported_count = 0
    dedup_count = 0

    if evidence_type == "flood_raster":
        path = validation.validate_raster_file(
            payload["file_path"],
            class_map=payload.get("class_map") or {"1": "flood", "0": "non_flood", "255": "ignore"},
            is_context_only=bool(payload.get("is_context_only", False)),
        )
        rec_id = str(payload.get("record_id") or path.name)
        src = str(payload.get("source") or "authorized_raster_import")
        dup = q("SELECT id FROM flood_raster_layers WHERE incident_id=%s AND source=%s AND record_id=%s", (incident_id, src, rec_id)).fetchone()
        if dup:
            return {"evidence_type": evidence_type, "imported": 0, "deduplicated": 1, "id": dup["id"]}
        band = int(payload.get("band") or 1)
        class_map = payload.get("class_map") or {"1": "flood", "0": "non_flood", "255": "ignore"}
        is_ctx = bool(payload.get("is_context_only", False))
        meta = spatial.inspect_flood_raster(path, band=band, class_map=class_map, is_context_only=is_ctx)
        priv_path, digest = validation.stage_private_raster(path, incident_id=incident_id, record_id=rec_id)
        obs_dt = validation.parse_utc(payload["observed_at"], field_name="observed_at").isoformat(timespec="seconds")
        val_dt = validation.optional_utc(payload.get("valid_until"), field_name="valid_until")
        bbox_str = json.dumps(meta["bbox_geojson"])
        rid = store.new_id("fras")
        q(
            """INSERT INTO flood_raster_layers
               (id, incident_id, source, record_id, data_mode, observed_at, imported_at, valid_until, provenance,
                crs, band, class_map_json, nodata_value, is_context_only, review_status, file_path_private, file_sha256, bbox_geojson, geom)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
            (
                rid,
                incident_id,
                src,
                rec_id,
                data_mode,
                obs_dt,
                now_iso,
                val_dt.isoformat(timespec="seconds") if val_dt else None,
                str(payload.get("provenance") or src),
                meta["crs"],
                band,
                json.dumps(class_map),
                meta["nodata"],
                is_ctx,
                str(payload.get("review_status") or "reviewed"),
                str(priv_path),
                digest,
                bbox_str,
                bbox_str,
            ),
        )
        imported_count = 1

    elif evidence_type == "settlements_geojson":
        fc = payload.get("geojson") or payload
        if not isinstance(fc, dict) or fc.get("type") != "FeatureCollection":
            raise ValueError("Settlements import must be a GeoJSON FeatureCollection.")
        feats = fc.get("features") or []
        obs_iso = validation.parse_utc(payload.get("observed_at") or now_iso, field_name="observed_at").isoformat(timespec="seconds")
        for idx, feat in enumerate(feats):
            s = validation.validate_settlement_feature(feat, idx)
            g_str = json.dumps(s["geometry"])
            existing = q("SELECT id FROM settlement_features WHERE incident_id=%s AND community_id=%s", (incident_id, s["community_id"])).fetchone()
            if existing:
                q(
                    """UPDATE settlement_features
                       SET name=%s, population_total=%s, source=%s, reference_year=%s, representative_point=%s,
                           geometry_geojson=%s, geom=ST_SetSRID(ST_GeomFromGeoJSON(%s),4326), imported_at=%s
                       WHERE id=%s""",
                    (s["name"], s["population_total"], s["source"], s["reference_year"], s["representative_point"], g_str, g_str, now_iso, existing["id"]),
                )
            else:
                q(
                    """INSERT INTO settlement_features
                       (id, incident_id, community_id, name, population_total, source, reference_year, representative_point,
                        data_mode, observed_at, imported_at, provenance, geometry_geojson, geom)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
                    (store.new_id("stf"), incident_id, s["community_id"], s["name"], s["population_total"], s["source"], s["reference_year"], s["representative_point"], data_mode, obs_iso, now_iso, s["source"], g_str, g_str),
                )
            imported_count += 1

    elif evidence_type == "sos_reports":
        recs = payload.get("records") or ([payload] if payload.get("event_id") else [])
        default_src = str(payload.get("source") or "authorized_sos_feed")
        settlements = [dict(r) for r in q("SELECT * FROM settlement_features WHERE incident_id=%s", (incident_id,)).fetchall()]
        parsed = [validation.validate_sos_record(r, idx, default_source=default_src) for idx, r in enumerate(recs)]
        located = spatial.locate_sos_reports_to_settlements(parsed, settlements)
        for rep in located:
            dup = q("SELECT id, status FROM overlooked_sos_reports WHERE incident_id=%s AND source=%s AND event_id=%s", (incident_id, rep["source"], rep["event_id"])).fetchone()
            if dup:
                if dup["status"] != rep["status"]:
                    q("UPDATE overlooked_sos_reports SET status=%s, observed_at=%s WHERE id=%s", (rep["status"], rep["observed_at"], dup["id"]))
                    imported_count += 1
                else:
                    dedup_count += 1
                continue
            g_str = json.dumps(rep["geometry"]) if rep.get("geometry") else None
            q(
                """INSERT INTO overlooked_sos_reports
                   (id, incident_id, source, event_id, community_id, ambiguous_match, conflict_quarantined, conflict_reason,
                    status, data_mode, observed_at, imported_at, provenance, latitude, longitude, geometry_geojson, geom)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
                (
                    store.new_id("ovsos"),
                    incident_id,
                    rep["source"],
                    rep["event_id"],
                    rep["assigned_community_id"],
                    rep["ambiguous_match"],
                    rep["ambiguous_match"],
                    rep["conflict_reason"],
                    rep["status"],
                    data_mode,
                    rep["observed_at"],
                    now_iso,
                    rep["provenance"],
                    rep["latitude"],
                    rep["longitude"],
                    g_str,
                    g_str,
                ),
            )
            imported_count += 1

    elif evidence_type == "team_observations":
        recs = payload.get("records") or ([payload] if payload.get("community_id") else [])
        default_src = str(payload.get("source") or "field_team")
        for idx, r in enumerate(recs):
            t = validation.validate_team_observation(r, idx, default_source=default_src)
            dup = q("SELECT id FROM overlooked_team_observations WHERE incident_id=%s AND source=%s AND record_id=%s", (incident_id, t["source"], t["record_id"])).fetchone()
            if dup:
                dedup_count += 1
                continue
            q(
                """INSERT INTO overlooked_team_observations
                   (id, incident_id, source, record_id, community_id, team_id, verified_status, scope, outcome, notes,
                    data_mode, observed_at, imported_at, valid_until, provenance, latitude, longitude, geom)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326))""",
                (store.new_id("ovtm"), incident_id, t["source"], t["record_id"], t["community_id"], t["team_id"], t["verified_status"], t["scope"], t["outcome"], t["notes"], data_mode, t["observed_at"], now_iso, t["valid_until"], t["provenance"], t["latitude"], t["longitude"], t["longitude"], t["latitude"]),
            )
            imported_count += 1

    elif evidence_type == "comms_status":
        recs = payload.get("records") or ([payload] if payload.get("community_id") else [])
        default_src = str(payload.get("source") or "comms_monitor")
        for idx, r in enumerate(recs):
            c = validation.validate_comms_record(r, idx, default_source=default_src)
            dup = q("SELECT id FROM overlooked_comms_status WHERE incident_id=%s AND source=%s AND record_id=%s", (incident_id, c["source"], c["record_id"])).fetchone()
            if dup:
                dedup_count += 1
                continue
            q(
                """INSERT INTO overlooked_comms_status
                   (id, incident_id, source, record_id, community_id, local_connectivity, feed_health, heartbeat_at,
                    coverage_window_ok, data_mode, observed_at, imported_at, valid_until, provenance)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (store.new_id("ovcm"), incident_id, c["source"], c["record_id"], c["community_id"], c["local_connectivity"], c["feed_health"], c["heartbeat_at"], c["coverage_window_ok"], data_mode, c["observed_at"], now_iso, c["valid_until"], c["provenance"]),
            )
            imported_count += 1

    elif evidence_type == "evacuations":
        recs = payload.get("records") or ([payload] if payload.get("community_id") else [])
        default_src = str(payload.get("source") or "evacuation_register")
        for idx, r in enumerate(recs):
            e = validation.validate_evacuation_record(r, idx, default_source=default_src)
            dup = q("SELECT id FROM overlooked_evacuations WHERE incident_id=%s AND source=%s AND record_id=%s", (incident_id, e["source"], e["record_id"])).fetchone()
            if dup:
                dedup_count += 1
                continue
            q(
                """INSERT INTO overlooked_evacuations
                   (id, incident_id, source, record_id, community_id, scope, status, recorded_count, verified,
                    data_mode, observed_at, imported_at, valid_until, provenance)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (store.new_id("ovev"), incident_id, e["source"], e["record_id"], e["community_id"], e["scope"], e["status"], e["recorded_count"], e["verified"], data_mode, e["observed_at"], now_iso, e["valid_until"], e["provenance"]),
            )
            imported_count += 1
    else:
        raise ValueError(f"Unsupported evidence_type: {evidence_type}")

    store.record_audit(
        q,
        actor_user_id=actor_id,
        actor_role="command",
        incident_id=incident_id,
        action=f"drishti.overlooked.ingest.{evidence_type}",
        entity_type="incident",
        entity_id=incident_id,
        rationale=f"Ingested {imported_count} record(s), deduplicated {dedup_count} ({data_mode})",
    )
    return {"evidence_type": evidence_type, "imported": imported_count, "deduplicated": dedup_count}


def run_assessment(
    q,
    *,
    incident_id: str,
    as_of_utc: str | None = None,
    policy: dict | None = None,
    state_filter: str | None = None,
    data_mode_filter: str | None = None,
) -> dict:
    """Execute deterministic 6-input geospatial assessment, persist results & unique open tasks."""
    clk = q("SELECT * FROM incident_exercise_clocks WHERE incident_id=%s", (incident_id,)).fetchone()
    if as_of_utc:
        as_of_dt = validation.parse_utc(as_of_utc, field_name="as_of_utc")
    elif clk and clk.get("controlled_now_utc"):
        as_of_dt = validation.parse_utc(clk["controlled_now_utc"], field_name="controlled_now_utc")
    else:
        as_of_dt = store.utcnow()

    exp_dt = validation.optional_utc(clk["exposure_started_utc"]) if (clk and clk.get("exposure_started_utc")) else None
    settlements = [
        dict(r)
        for r in q(
            "SELECT * FROM settlement_features WHERE incident_id=%s ORDER BY community_id ASC",
            (incident_id,),
        ).fetchall()
    ]

    raster_row = q(
        """SELECT * FROM flood_raster_layers
           WHERE incident_id=%s AND is_context_only=FALSE
           ORDER BY observed_at DESC, imported_at DESC LIMIT 1""",
        (incident_id,),
    ).fetchone()
    raster_meta = dict(raster_row) if raster_row else None
    if exp_dt is None and raster_meta:
        exp_dt = validation.optional_utc(raster_meta["observed_at"])

    raster_stats_map: dict[str, dict] = {}
    if raster_meta and settlements:
        cmap = json.loads(raster_meta["class_map_json"])
        flood_val = next((int(k) for k, v in cmap.items() if v == "flood"), 1)
        dry_val = next((int(k) for k, v in cmap.items() if v == "non_flood"), 0)
        ign_val = next((int(k) for k, v in cmap.items() if v == "ignore"), 255)
        raster_stats_map = spatial.analyze_settlements_against_raster(
            settlements,
            raster_path=Path(raster_meta["file_path_private"]),
            band=int(raster_meta["band"]),
            flood_value=flood_val,
            non_flood_value=dry_val,
            ignore_value=ign_val,
        )

    sos_all = [dict(r) for r in q("SELECT * FROM overlooked_sos_reports WHERE incident_id=%s ORDER BY observed_at DESC", (incident_id,)).fetchall()]
    team_all = [dict(r) for r in q("SELECT * FROM overlooked_team_observations WHERE incident_id=%s ORDER BY observed_at DESC", (incident_id,)).fetchall()]
    comms_all = [dict(r) for r in q("SELECT * FROM overlooked_comms_status WHERE incident_id=%s ORDER BY observed_at DESC", (incident_id,)).fetchall()]
    evac_all = [dict(r) for r in q("SELECT * FROM overlooked_evacuations WHERE incident_id=%s ORDER BY observed_at DESC", (incident_id,)).fetchall()]

    now_iso = store.utcnow_iso()
    computed_list: list[dict] = []

    for s in settlements:
        cid = s["community_id"]
        if data_mode_filter and s["data_mode"] != data_mode_filter:
            continue
        sos_c = [r for r in sos_all if r.get("community_id") == cid]
        tm_c = [t for t in team_all if t["community_id"] == cid]
        cm_c = next((c for c in comms_all if c["community_id"] == cid and validation.parse_utc(c["observed_at"]) <= as_of_dt), None)
        ev_c = [e for e in evac_all if e["community_id"] == cid]

        res = logic.assess_settlement(
            settlement=s,
            raster_meta=raster_meta,
            raster_stats=raster_stats_map.get(cid),
            sos_reports=sos_c,
            team_observations=tm_c,
            comms_record=cm_c,
            evacuations=ev_c,
            as_of_dt=as_of_dt,
            exposure_started_dt=exp_dt,
            policy=policy,
        )
        tid = _upsert_open_task(q, incident_id=incident_id, community_id=cid, state=res["state"], reason=res["next_action"], now_iso=now_iso)
        res["task_id"] = tid
        res["geometry"] = json.loads(s["geometry_geojson"])
        res["data_mode"] = s["data_mode"]
        computed_list.append(res)

        q("DELETE FROM overlooked_assessments WHERE incident_id=%s AND community_id=%s", (incident_id, cid))
        q(
            """INSERT INTO overlooked_assessments
               (id, incident_id, community_id, as_of_utc, computed_at, data_mode, state, exposure_state, reporting_state,
                comms_state, contact_state, evacuation_state, estimated_trapped, total_cells, valid_cells, flood_cells,
                valid_coverage_pct, flooded_fraction, proximity_m, raster_observation_age_min, threshold_checks_json,
                reasons_json, card_text, next_action, task_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                store.new_id("ovas"),
                incident_id,
                cid,
                res["as_of_utc"],
                now_iso,
                s["data_mode"],
                res["state"],
                res["exposure_state"],
                res["reporting_state"],
                res["comms_state"],
                res["contact_state"],
                res["evacuation_state"],
                res["total_cells"],
                res["valid_cells"],
                res["flood_cells"],
                res["valid_coverage_pct"],
                res["flooded_fraction"],
                res["proximity_m"],
                res["raster_observation_age_min"],
                json.dumps(res["threshold_checks"]),
                json.dumps(res["reasons"]),
                res["card_text"],
                res["next_action"],
                tid,
            ),
        )

    counts = {
        "total": len(computed_list),
        "check_contact": sum(1 for c in computed_list if c["state"] == "check_contact"),
        "reporting_unavailable": sum(1 for c in computed_list if c["state"] == "reporting_unavailable"),
        "sos_received": sum(1 for c in computed_list if c["state"] == "sos_received"),
        "contact_verified": sum(1 for c in computed_list if c["state"] == "contact_verified"),
        "evacuation_recorded": sum(1 for c in computed_list if c["state"] == "evacuation_recorded"),
        "monitoring": sum(1 for c in computed_list if c["state"] == "monitoring"),
        "below_demo_threshold": sum(1 for c in computed_list if c["state"] == "below_demo_threshold"),
        "exposure_unknown": sum(1 for c in computed_list if c["state"] == "exposure_unknown"),
        "manual_review": sum(1 for c in computed_list if c["state"] == "manual_review"),
        "open_requests": sum(1 for c in computed_list if c["state"] == "sos_received"),
        "exposed": sum(1 for c in computed_list if c["exposure_state"] == "exposed"),
    }
    filtered = [c for c in computed_list if not state_filter or c["state"] == state_filter]
    return {
        "incident_id": incident_id,
        "storage_mode": get_storage_mode(),
        "as_of_utc": as_of_dt.isoformat(timespec="seconds"),
        "as_of_ist": validation.format_ist(as_of_dt),
        "estimated_trapped": None,
        "policy": {**logic.DEFAULT_EXERCISE_POLICY, **(policy or {})},
        "raster_layer": (
            {
                "id": raster_meta["id"],
                "source": raster_meta["source"],
                "observed_at": str(raster_meta["observed_at"]),
                "observed_at_ist": validation.format_ist(validation.parse_utc(raster_meta["observed_at"])),
                "crs": raster_meta["crs"],
                "bbox_geojson": json.loads(raster_meta["bbox_geojson"]),
            }
            if raster_meta
            else None
        ),
        "summary": counts,
        "communities": filtered,
        "rule_basis": "Rule-based decision support only · Never infers casualties or trapped counts",
    }


def reset_kolhapur_replay(q, *, actor_id: str, actor_role: str) -> dict:
    """Reset ONLY the isolated synthetic Kolhapur replay incident without touching live or Chiplun incidents."""
    manifest = json.loads((KOLHAPUR_DIR / "manifest.json").read_text(encoding="utf8"))
    inc_id = manifest["incident_id"]
    now_iso = store.utcnow_iso()

    for tbl in (
        "overlooked_assessments",
        "overlooked_tasks",
        "overlooked_evacuations",
        "overlooked_comms_status",
        "overlooked_team_observations",
        "overlooked_sos_reports",
        "settlement_features",
        "flood_raster_layers",
        "incident_exercise_clocks",
    ):
        q(f"DELETE FROM {tbl} WHERE incident_id=%s", (inc_id,))
    q("DELETE FROM incidents WHERE id=%s", (inc_id,))

    q(
        """INSERT INTO incidents
           (id, title, hazard_type, area_name, center_lat, center_lon, severity, status, created_by, created_at, updated_at, version)
           VALUES (%s,%s,'flood','Kolhapur Panchganga (Replay Substitution)',16.7050,74.2200,'critical','active',%s,%s,%s,1)""",
        (inc_id, manifest["title"], actor_id, now_iso, now_iso),
    )
    q(
        """INSERT INTO incident_exercise_clocks
           (incident_id, controlled_now_utc, exposure_started_utc, input_revision, silence_minutes, heartbeat_freshness_minutes, is_exercise, updated_at)
           VALUES (%s,%s,%s,1,30,5,TRUE,%s)""",
        (inc_id, manifest["as_of_utc"], manifest["incident_started_utc"], now_iso),
    )

    for u in q("SELECT id, role FROM users WHERE is_active=TRUE").fetchall():
        mrole = "command" if u["role"] == "admin" else u["role"]
        q(
            "INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (incident_id, user_id) DO NOTHING",
            (store.new_id("mem"), inc_id, u["id"], mrole, now_iso),
        )

    ingest_evidence(
        q,
        incident_id=inc_id,
        evidence_type="settlements_geojson",
        payload={"geojson": json.loads((KOLHAPUR_DIR / "settlements.geojson").read_text(encoding="utf8")), "observed_at": manifest["incident_started_utc"]},
        data_mode="replay",
        actor_id=actor_id,
    )
    ingest_evidence(
        q,
        incident_id=inc_id,
        evidence_type="flood_raster",
        payload={
            "file_path": str(KOLHAPUR_DIR / manifest["flood_raster"]["file"]),
            "source": manifest["flood_raster"]["source"],
            "record_id": "kolhapur_gfm_replay_1",
            "observed_at": manifest["flood_raster"]["observed_at"],
            "band": manifest["flood_raster"]["band"],
            "class_map": manifest["flood_raster"]["class_map"],
        },
        data_mode="replay",
        actor_id=actor_id,
    )
    # Stage paired VV/VH TIFF strictly as context_only metadata (never usable as pixel mask!)
    ingest_evidence(
        q,
        incident_id=inc_id,
        evidence_type="flood_raster",
        payload={
            "file_path": str(KOLHAPUR_DIR / manifest["vv_vh_context"]["file"]),
            "source": "sentinel1_vv_vh_context",
            "record_id": "kolhapur_vv_vh_ctx_1",
            "observed_at": manifest["vv_vh_context"]["observed_at"],
            "band": 1,
            "is_context_only": True,
        },
        data_mode="replay",
        actor_id=actor_id,
    )
    ingest_evidence(
        q,
        incident_id=inc_id,
        evidence_type="sos_reports",
        payload=json.loads((KOLHAPUR_DIR / "sos_reports.json").read_text(encoding="utf8")),
        data_mode="replay",
        actor_id=actor_id,
    )
    ingest_evidence(
        q,
        incident_id=inc_id,
        evidence_type="team_observations",
        payload=json.loads((KOLHAPUR_DIR / "team_observations.json").read_text(encoding="utf8")),
        data_mode="replay",
        actor_id=actor_id,
    )
    ingest_evidence(
        q,
        incident_id=inc_id,
        evidence_type="comms_status",
        payload=json.loads((KOLHAPUR_DIR / "comms_status.json").read_text(encoding="utf8")),
        data_mode="replay",
        actor_id=actor_id,
    )
    ingest_evidence(
        q,
        incident_id=inc_id,
        evidence_type="evacuations",
        payload=json.loads((KOLHAPUR_DIR / "evacuations.json").read_text(encoding="utf8")),
        data_mode="replay",
        actor_id=actor_id,
    )
    res = run_assessment(q, incident_id=inc_id, as_of_utc=manifest["as_of_utc"], policy=manifest["exercise_thresholds"])
    store.record_audit(
        q,
        actor_user_id=actor_id,
        actor_role=actor_role,
        incident_id=inc_id,
        action="drishti.kolhapur_replay_reset",
        entity_type="incident",
        entity_id=inc_id,
        rationale=manifest["substitution_note"],
    )
    return {**res, "synthetic_substitution": True, "substitution_note": manifest["substitution_note"]}
