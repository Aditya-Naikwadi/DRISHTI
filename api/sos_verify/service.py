"""SOS Verification orchestration, cross-module Opp 1/2/3 synchronization, and isolated exercise."""

from __future__ import annotations

import hashlib
import json
import secrets
from .. import store
from . import evidence, nlp

URGENCY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def _record_verif_event(
    q,
    *,
    report_id: str,
    incident_id: str,
    event_type: str,
    previous_category: str | None,
    new_category: str | None,
    actor_id: str | None,
    actor_role: str | None,
    details: dict,
    now_iso: str,
):
    q(
        """INSERT INTO sos_verification_events
           (id, report_id, incident_id, event_type, previous_category, new_category, actor_id, actor_role, details_json, created_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            store.new_id("svevt"),
            report_id,
            incident_id,
            event_type,
            previous_category,
            new_category,
            actor_id,
            actor_role,
            json.dumps(details),
            now_iso,
        ),
    )


def verify_single_report(
    q,
    *,
    report: dict,
    incident_id: str,
    actor_id: str | None = None,
    actor_role: str | None = None,
    propagate: bool = True,
) -> dict:
    """Run multilingual NLP, examine all 6 evidence sources, persist verification, and sync Opp 1 & 2 cleanly."""
    now_iso = store.utcnow_iso()
    existing = q("SELECT * FROM sos_verifications WHERE report_id=%s", (report["id"],)).fetchone()
    existing_dict = dict(existing) if existing else None

    extracted = nlp.extract_sos_info(
        report.get("message") or "",
        landmark=report.get("landmark"),
        help_type=report.get("help_type"),
        danger_reported=bool(report.get("danger_reported")),
        observed_at=str(report.get("observed_at") or report.get("received_at") or now_iso),
    )
    ev = evidence.evaluate_sos_evidence(
        q,
        report=report,
        incident_id=incident_id,
        extracted=extracted,
        existing_verif=existing_dict,
    )

    dup_cluster = (
        f"dclus_{min(report['id'], ev['duplicate_of_report_id'])}"
        if ev["duplicate_of_report_id"]
        else None
    )
    prev_cat = existing_dict["verification_category"] if existing_dict else None
    new_cat = ev["verification_category"]

    if existing_dict:
        q(
            """UPDATE sos_verifications
               SET detected_language=%s, extracted_json=%s, verification_category=%s, urgency=%s,
                   possible_duplicate=%s, duplicate_of_report_id=%s, duplicate_cluster_id=%s,
                   duplicate_candidates_json=%s, nearby_report_ids_json=%s, evidence_summary_json=%s,
                   explanation_text=%s, updated_at=%s
               WHERE id=%s""",
            (
                extracted["detected_language"],
                json.dumps(extracted),
                new_cat,
                extracted["urgency"],
                ev["possible_duplicate"],
                ev["duplicate_of_report_id"],
                dup_cluster,
                json.dumps(ev["duplicate_candidates"]),
                json.dumps(ev["nearby_report_ids"]),
                json.dumps(ev["evidence_sources"]),
                ev["explanation_text"],
                now_iso,
                existing_dict["id"],
            ),
        )
        verif_id = existing_dict["id"]
    else:
        verif_id = store.new_id("sosv")
        q(
            """INSERT INTO sos_verifications
               (id, report_id, incident_id, detected_language, extracted_json, verification_category, urgency,
                possible_duplicate, duplicate_of_report_id, duplicate_cluster_id, duplicate_candidates_json,
                nearby_report_ids_json, evidence_summary_json, explanation_text, responder_confirmed,
                human_review_status, created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)""",
            (
                verif_id,
                report["id"],
                incident_id,
                extracted["detected_language"],
                json.dumps(extracted),
                new_cat,
                extracted["urgency"],
                ev["possible_duplicate"],
                ev["duplicate_of_report_id"],
                dup_cluster,
                json.dumps(ev["duplicate_candidates"]),
                json.dumps(ev["nearby_report_ids"]),
                json.dumps(ev["evidence_sources"]),
                ev["explanation_text"],
                ev["responder_confirmed"],
                now_iso,
                now_iso,
            ),
        )

    if prev_cat != new_cat:
        _record_verif_event(
            q,
            report_id=report["id"],
            incident_id=incident_id,
            event_type="sos_evaluated" if prev_cat is None else "verification_category_changed",
            previous_category=prev_cat,
            new_category=new_cat,
            actor_id=actor_id,
            actor_role=actor_role,
            details={"urgency": extracted["urgency"], "possible_duplicate": ev["possible_duplicate"]},
            now_iso=now_iso,
        )

    if propagate:
        _propagate_to_opp1_and_opp2(
            q,
            incident_id=incident_id,
            report=report,
            extracted=extracted,
            ev=ev,
            verif_category=new_cat,
            is_material=(prev_cat is None or prev_cat != new_cat or extracted["urgency"] in ("critical", "high")),
            actor_id=actor_id,
            now_iso=now_iso,
        )

    return build_sos_card(
        q,
        report_id=report["id"],
        incident_id=incident_id,
    )


def _propagate_to_opp1_and_opp2(
    q,
    *,
    incident_id: str,
    report: dict,
    extracted: dict,
    ev: dict,
    verif_category: str,
    is_material: bool,
    actor_id: str | None,
    now_iso: str,
):
    """Non-recursive synchronization: Opp 3 SOS -> Opp 1 communities -> Opp 2 replanning & commander alert."""
    # 1 & 2. Update affected community SOS records & reassess Opportunity 1 when settlements exist
    if q("SELECT COUNT(*) AS c FROM settlement_features WHERE incident_id=%s", (incident_id,)).fetchone()["c"] > 0:
        from ..overlooked import store_repo as ov_repo

        ov_repo.ingest_evidence(
            q,
            incident_id=incident_id,
            evidence_type="sos_reports",
            payload={
                "source": "sos_verification_intake",
                "event_id": f"sosv_{report['id']}",
                "community_id": ev.get("matched_community_id"),
                "status": "open" if report.get("status") != "resolved" else "resolved",
                "observed_at": str(report.get("observed_at") or report.get("received_at") or now_iso),
                "latitude": report.get("latitude"),
                "longitude": report.get("longitude"),
            },
            data_mode="exercise",
            actor_id=actor_id or "system",
        )
        ov_repo.run_assessment(q, incident_id=incident_id)

    # Also update legacy communities summary if present
    if q("SELECT COUNT(*) AS c FROM communities WHERE incident_id=%s", (incident_id,)).fetchone()["c"] > 0:
        from .. import drishti_innovations

        drishti_innovations.evaluate_communities(q, incident_id=incident_id)

    # 3, 4 & 5. Update rescue plan priority/replan if active plans exist and condition changed materially
    if is_material and q("SELECT COUNT(*) AS c FROM rescue_plans WHERE incident_id=%s", (incident_id,)).fetchone()["c"] > 0:
        from .. import drishti_innovations

        drishti_innovations.compute_and_propose_replan(
            q,
            incident_id=incident_id,
            trigger_event_id=None,
            replan_reason=f"Emergency SOS ({extracted['urgency']}, {evidence.CATEGORY_LABELS[verif_category]}): {report.get('landmark') or report['id']}",
            actor_id=actor_id,
            is_demo=True,
            initial_approved=False,
        )

    # 6. Commander / Emergency notification when urgent or confirmed without duplicate spam
    if is_material and (extracted["urgency"] in ("critical", "high") or verif_category in ("confirmed_by_responder", "conflicting_evidence")):
        existing_not = q(
            "SELECT id FROM commander_notifications WHERE incident_id=%s AND title=%s AND status='unread'",
            (incident_id, f"Urgent SOS {report['id']} ({extracted['urgency']})"),
        ).fetchone()
        if not existing_not:
            q(
                """INSERT INTO commander_notifications
                   (id, incident_id, plan_id, plan_version, trigger_event_id, severity, title, message,
                    affected_missions_json, status, created_at)
                   VALUES (%s,%s,NULL,NULL,NULL,%s,%s,%s,'[]','unread',%s)""",
                (
                    store.new_id("cnot"),
                    incident_id,
                    "critical" if extracted["urgency"] == "critical" else "high",
                    f"Urgent SOS {report['id']} ({extracted['urgency']})",
                    f"{evidence.CATEGORY_LABELS[verif_category]}: {(report.get('message') or '')[:140]}",
                    now_iso,
                ),
            )


def submit_and_verify_sos(
    q,
    *,
    incident_id: str,
    message: str,
    help_type: str = "evacuation",
    landmark: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    headcount: int | None = None,
    danger_reported: bool = False,
    observed_at: str | None = None,
    idempotency_key: str | None = None,
    actor_id: str | None = None,
    actor_role: str | None = None,
) -> dict:
    """Create citizen_reports entry (preserving original message & null/unknown counts) and verify."""
    ekey = idempotency_key or store.new_id("idem")
    dup_rep = q("SELECT * FROM citizen_reports WHERE idempotency_key=%s", (ekey,)).fetchone()
    if dup_rep:
        card = build_sos_card(q, report_id=dup_rep["id"], incident_id=incident_id)
        return {"idempotent_replay": True, **card}

    clk = q("SELECT controlled_now_utc FROM incident_exercise_clocks WHERE incident_id=%s", (incident_id,)).fetchone()
    now_iso = store.utcnow_iso()
    obs_ts = observed_at or (str(clk["controlled_now_utc"]) if (clk and clk.get("controlled_now_utc")) else now_iso)
    rep_id = store.new_id("rep")
    sec_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
    loc_mode = "pin" if (latitude is not None and longitude is not None) else ("landmark" if landmark else "unknown")

    if latitude is not None and longitude is not None:
        q(
            """INSERT INTO citizen_reports
               (id, idempotency_key, tracking_hash, incident_id, help_type, message, headcount, danger_reported,
                location_mode, landmark, latitude, longitude, geom, observed_at, status, waiting_started_at, received_at, version)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326),%s,'received',%s,%s,1)""",
            (rep_id, ekey, sec_hash, incident_id, help_type, message, headcount, danger_reported, loc_mode, landmark, latitude, longitude, longitude, latitude, obs_ts, obs_ts, now_iso),
        )
    else:
        q(
            """INSERT INTO citizen_reports
               (id, idempotency_key, tracking_hash, incident_id, help_type, message, headcount, danger_reported,
                location_mode, landmark, latitude, longitude, geom, observed_at, status, waiting_started_at, received_at, version)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,NULL,NULL,%s,'received',%s,%s,1)""",
            (rep_id, ekey, sec_hash, incident_id, help_type, message, headcount, danger_reported, loc_mode, landmark, obs_ts, obs_ts, now_iso),
        )

    rep_row = dict(q("SELECT * FROM citizen_reports WHERE id=%s", (rep_id,)).fetchone())
    card = verify_single_report(q, report=rep_row, incident_id=incident_id, actor_id=actor_id, actor_role=actor_role, propagate=True)
    return {"idempotent_replay": False, **card}


def build_sos_card(q, *, report_id: str, incident_id: str) -> dict:
    rep = dict(q("SELECT * FROM citizen_reports WHERE id=%s", (report_id,)).fetchone())
    v = dict(q("SELECT * FROM sos_verifications WHERE report_id=%s", (report_id,)).fetchone())
    cat = v["verification_category"]
    audio_row = q(
        "SELECT id, mime_type, byte_size, duration_s, sha256, created_at FROM citizen_report_audio WHERE report_id=%s ORDER BY created_at DESC LIMIT 1",
        (report_id,),
    ).fetchone()
    audio_meta = (
        {
            "id": audio_row["id"],
            "mime_type": audio_row["mime_type"],
            "byte_size": int(audio_row["byte_size"]),
            "duration_s": float(audio_row["duration_s"]) if audio_row.get("duration_s") is not None else None,
            "sha256": audio_row["sha256"],
            "created_at": str(audio_row["created_at"]),
            "url": f"/api/reports/{report_id}/audio",
        }
        if audio_row
        else None
    )
    return {
        "report_id": rep["id"],
        "incident_id": incident_id,
        "status": rep["status"],
        "original_message": rep["message"],
        "help_type": rep["help_type"],
        "headcount": rep.get("headcount"),
        "danger_reported": bool(rep.get("danger_reported")),
        "landmark": rep.get("landmark"),
        "latitude": rep.get("latitude"),
        "longitude": rep.get("longitude"),
        "location_mode": rep.get("location_mode"),
        "observed_at": str(rep.get("observed_at") or rep["received_at"]),
        "received_at": str(rep["received_at"]),
        "offline_queued": bool(rep.get("offline_queued")),
        "low_bandwidth": bool(rep.get("low_bandwidth")),
        "client_queued_at": str(rep["client_queued_at"]) if rep.get("client_queued_at") else None,
        "has_audio": bool(audio_meta),
        "audio": audio_meta,
        "detected_language": v["detected_language"],
        "extracted": json.loads(v["extracted_json"]),
        "verification_category": cat,
        "verification_label": evidence.CATEGORY_LABELS[cat],
        "urgency": v["urgency"],
        "possible_duplicate": bool(v["possible_duplicate"]),
        "duplicate_of_report_id": v.get("duplicate_of_report_id"),
        "duplicate_cluster_id": v.get("duplicate_cluster_id"),
        "duplicate_candidates": json.loads(v["duplicate_candidates_json"]),
        "nearby_report_ids": json.loads(v["nearby_report_ids_json"]),
        "evidence_sources": json.loads(v["evidence_summary_json"]),
        "explanation_text": v["explanation_text"],
        "confidence_pct": None,
        "responder_confirmed": bool(v["responder_confirmed"]),
        "responder_notes": v.get("responder_notes"),
        "responder_confirmed_at": str(v["responder_confirmed_at"]) if v.get("responder_confirmed_at") else None,
        "human_review_status": v["human_review_status"],
        "review_rationale": v.get("review_rationale"),
        "updated_at": str(v["updated_at"]),
    }


def list_incident_sos(q, *, incident_id: str) -> dict:
    reps = [
        dict(r)
        for r in q(
            "SELECT * FROM citizen_reports WHERE incident_id=%s ORDER BY received_at DESC",
            (incident_id,),
        ).fetchall()
    ]
    for r in reps:
        if not q("SELECT id FROM sos_verifications WHERE report_id=%s", (r["id"],)).fetchone():
            verify_single_report(q, report=r, incident_id=incident_id, propagate=False)

    cards = [build_sos_card(q, report_id=r["id"], incident_id=incident_id) for r in reps]
    # Always sort urgent queue cleanly so critical/high remain visible regardless of verification/duplicate flags
    urgent_queue = sorted(
        [c for c in cards if c["urgency"] in ("critical", "high") or c["danger_reported"]],
        key=lambda c: (-URGENCY_ORDER.get(c["urgency"], 0), c["received_at"], c["report_id"]),
    )
    events = [
        {**dict(e), "details": json.loads(e["details_json"])}
        for e in q("SELECT * FROM sos_verification_events WHERE incident_id=%s ORDER BY created_at DESC LIMIT 40", (incident_id,)).fetchall()
    ]

    sat_cnt = q("SELECT COUNT(*) AS c FROM flood_raster_layers WHERE incident_id=%s AND is_context_only=FALSE", (incident_id,)).fetchone()["c"]
    haz_cnt = q("SELECT COUNT(*) AS c FROM hazard_features WHERE incident_id=%s AND review_status IN ('reviewed','confirmed')", (incident_id,)).fetchone()["c"]
    wx_cnt = q("SELECT COUNT(*) AS c FROM source_observations WHERE observation_type IN ('weather','warning','rainfall') AND status='ok'").fetchone()["c"]

    return {
        "incident_id": incident_id,
        "urgent_queue": urgent_queue,
        "all_reports": cards,
        "timeline": events,
        "source_availability": {
            "satellite": "Available" if (sat_cnt or haz_cnt) else "Unavailable",
            "weather": "Available" if wx_cnt else "Unavailable",
        },
        "summary": {
            "total": len(cards),
            "urgent_count": len(urgent_queue),
            "confirmed_by_responder": sum(1 for c in cards if c["verification_category"] == "confirmed_by_responder"),
            "supported_by_multiple_sources": sum(1 for c in cards if c["verification_category"] == "supported_by_multiple_sources"),
            "unverified": sum(1 for c in cards if c["verification_category"] == "unverified"),
            "conflicting_evidence": sum(1 for c in cards if c["verification_category"] == "conflicting_evidence"),
            "insufficient_information": sum(1 for c in cards if c["verification_category"] == "insufficient_information"),
            "possible_duplicate": sum(1 for c in cards if c["possible_duplicate"]),
        },
    }


def record_human_verification(
    q,
    *,
    incident_id: str,
    report_id: str,
    action: str,
    notes: str,
    actor_id: str,
    actor_role: str,
) -> dict:
    """Authorized responder ground confirmation, conflicting flag, or manual escalation (never auto-closes)."""
    now_iso = store.utcnow_iso()
    existing = q("SELECT * FROM sos_verifications WHERE report_id=%s AND incident_id=%s FOR UPDATE", (report_id, incident_id)).fetchone()
    if not existing:
        raise ValueError("SOS report verification record not found in incident.")

    prev_cat = existing["verification_category"]
    if action == "responder_confirm":
        if actor_role not in ("admin", "command", "rescue"):
            raise PermissionError("Only authorised responders/commanders can confirm SOS on ground.")
        q(
            """UPDATE sos_verifications
               SET responder_confirmed=TRUE, responder_id=%s, responder_notes=%s, responder_confirmed_at=%s,
                   verification_category='confirmed_by_responder', human_review_status='reviewed',
                   reviewed_by=%s, reviewed_at=%s, review_rationale=%s,
                   explanation_text=%s, updated_at=%s
               WHERE id=%s""",
            (actor_id, notes, now_iso, actor_id, now_iso, notes, f"Confirmed by authorised responder ({actor_role}): {notes}", now_iso, existing["id"]),
        )
        new_cat = "confirmed_by_responder"
    elif action == "flag_conflicting":
        q(
            """UPDATE sos_verifications
               SET verification_category='conflicting_evidence', human_review_status='escalated',
                   reviewed_by=%s, reviewed_at=%s, review_rationale=%s,
                   explanation_text=%s, updated_at=%s
               WHERE id=%s""",
            (actor_id, now_iso, notes, f"Flagged conflicting evidence by reviewer: {notes}", now_iso, existing["id"]),
        )
        new_cat = "conflicting_evidence"
    else:
        q(
            """UPDATE sos_verifications
               SET human_review_status='reviewed', reviewed_by=%s, reviewed_at=%s, review_rationale=%s, updated_at=%s
               WHERE id=%s""",
            (actor_id, now_iso, notes, now_iso, existing["id"]),
        )
        new_cat = prev_cat

    _record_verif_event(
        q,
        report_id=report_id,
        incident_id=incident_id,
        event_type=f"human_{action}",
        previous_category=prev_cat,
        new_category=new_cat,
        actor_id=actor_id,
        actor_role=actor_role,
        details={"notes": notes},
        now_iso=now_iso,
    )
    store.record_audit(
        q,
        actor_user_id=actor_id,
        actor_role=actor_role,
        incident_id=incident_id,
        action=f"drishti.sos.{action}",
        entity_type="citizen_report",
        entity_id=report_id,
        rationale=notes,
    )

    rep_row = dict(q("SELECT * FROM citizen_reports WHERE id=%s", (report_id,)).fetchone())
    extracted = json.loads(existing["extracted_json"])
    ev = evidence.evaluate_sos_evidence(q, report=rep_row, incident_id=incident_id, extracted=extracted, existing_verif=dict(q("SELECT * FROM sos_verifications WHERE report_id=%s", (report_id,)).fetchone()))
    _propagate_to_opp1_and_opp2(
        q,
        incident_id=incident_id,
        report=rep_row,
        extracted=extracted,
        ev=ev,
        verif_category=new_cat,
        is_material=(prev_cat != new_cat),
        actor_id=actor_id,
        now_iso=now_iso,
    )
    return build_sos_card(q, report_id=report_id, incident_id=incident_id)


def reset_sos_exercise(q, *, actor_id: str, actor_role: str) -> dict:
    """Reset strictly isolated multilingual SOS Verification exercise covering all 6 verification categories."""
    now_iso = "2026-07-22T04:30:00+00:00"
    inc_id = "inc_demo_sos_verify"
    for tbl in ("sos_verification_events", "sos_verifications", "commander_notifications", "hazard_features", "citizen_reports"):
        q(f"DELETE FROM {tbl} WHERE incident_id=%s", (inc_id,))
    q("DELETE FROM source_observations WHERE id='obs_imd_sos_ex'")
    q("DELETE FROM incidents WHERE id=%s", (inc_id,))

    q(
        """INSERT INTO incidents
           (id, title, hazard_type, area_name, center_lat, center_lon, severity, status, created_by, created_at, updated_at, version)
           VALUES (%s,'[DEMO ONLY] Multi-Source SOS Verification Exercise','flood','Kalyan-Titwala Synthetic',19.2400,73.1300,'critical','active',%s,%s,%s,1)""",
        (inc_id, actor_id, now_iso, now_iso),
    )
    for u in q("SELECT id, role FROM users WHERE is_active=TRUE").fetchall():
        mrole = "command" if u["role"] == "admin" else u["role"]
        q(
            "INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (incident_id, user_id) DO NOTHING",
            (store.new_id("mem"), inc_id, u["id"], mrole, now_iso),
        )
    q(
        "INSERT INTO hazard_features (id, incident_id, hazard_type, source_type, source_id, source_hash, classification, method, method_version, crs, unit, observed_at, review_status, reviewed_by, reviewed_at, review_rationale, geometry_geojson, geom, version, created_by, created_at) VALUES ('hf_sos_ex',%s,'flood','manual_polygon','sos_ex_poly','h','human_confirmed','ex','1.0','EPSG:4326','polygon',%s,'confirmed',%s,%s,'Reviewed Flood',%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),1,%s,%s)",
        (
            inc_id,
            now_iso,
            actor_id,
            now_iso,
            json.dumps({"type": "Polygon", "coordinates": [[[73.125, 19.235], [73.138, 19.235], [73.138, 19.248], [73.125, 19.248], [73.125, 19.235]]]}),
            json.dumps({"type": "Polygon", "coordinates": [[[73.125, 19.235], [73.138, 19.235], [73.138, 19.248], [73.125, 19.248], [73.125, 19.235]]]}),
            actor_id,
            now_iso,
        ),
    )
    q(
        "INSERT INTO source_observations (id, provider, source_record_id, record_hash, observation_type, status, observed_at, fetched_at, payload_json) VALUES ('obs_imd_sos_ex','manual_import','kalyan_warn_1','h_wx','weather','ok',%s,%s,'{\"rainfall_mm\": 145, \"severity\": \"red\"}')",
        (now_iso, now_iso),
    )

    # 1. Marathi urgent inside flood+rain -> supported_by_multiple_sources
    c1 = submit_and_verify_sos(
        q,
        incident_id=inc_id,
        message="पाणी खूप वाढलं आहे, आम्ही 6 जण छतावर अडकलो आहोत, तातडीने मदत करा!",
        landmark="Near Kalyan River Bank",
        latitude=19.2410,
        longitude=73.1310,
        headcount=6,
        danger_reported=True,
        observed_at=now_iso,
        idempotency_key="sos_ex_mr_1",
        actor_id=actor_id,
        actor_role=actor_role,
    )
    # 2. Hinglish semantic duplicate of #1 -> possible_duplicate=True (independent flag!)
    submit_and_verify_sos(
        q,
        incident_id=inc_id,
        message="Bhai pani bahut badh gaya hai chhat par 6 log fanse hain jaldi bachao",
        landmark="Near Kalyan River Bank",
        latitude=19.2412,
        longitude=73.1312,
        headcount=6,
        danger_reported=True,
        observed_at=now_iso,
        idempotency_key="sos_ex_hinglish_dup_2",
        actor_id=actor_id,
        actor_role=actor_role,
    )
    # 3. Hindi urgent medical with negation of food -> confirmed by responder below
    c3 = submit_and_verify_sos(
        q,
        incident_id=inc_id,
        message="तुरंत एम्बुलेंस चाहिए, बुजुर्ग मरीज घायल हैं। खाने की जरूरत नहीं है।",
        landmark="Titwala Temple Road",
        latitude=19.2850,
        longitude=73.2050,
        headcount=2,
        danger_reported=True,
        observed_at=now_iso,
        idempotency_key="sos_ex_hi_3",
        actor_id=actor_id,
        actor_role=actor_role,
    )
    record_human_verification(
        q,
        incident_id=inc_id,
        report_id=c3["report_id"],
        action="responder_confirm",
        notes="Paramedic patrol reached Titwala Temple Road and confirmed elderly patient transport needed.",
        actor_id=actor_id,
        actor_role=actor_role,
    )
    # 4. Mixed Devanagari+Latin unverified report outside polygon -> unverified
    submit_and_verify_sos(
        q,
        incident_id=inc_id,
        message="Shayad पुल बंद आहे near Murbad Chowk, road waterlogging reported",
        landmark="Murbad Chowk",
        latitude=19.2550,
        longitude=73.1650,
        danger_reported=False,
        observed_at=now_iso,
        idempotency_key="sos_ex_mixed_4",
        actor_id=actor_id,
        actor_role=actor_role,
    )
    # 5. Text-only no-location urgent SOS -> insufficient_information (still remains in urgent_queue!)
    submit_and_verify_sos(
        q,
        incident_id=inc_id,
        message="SOS pregnant woman stuck without power, maybe road blocked",
        landmark=None,
        latitude=None,
        longitude=None,
        danger_reported=True,
        observed_at=now_iso,
        idempotency_key="sos_ex_noloc_5",
        actor_id=actor_id,
        actor_role=actor_role,
    )

    out = list_incident_sos(q, incident_id=inc_id)
    return {**out, "sample_report_id": c1["report_id"]}
