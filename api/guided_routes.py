"""FastAPI router for DRISHTI PS24 Kalyan-Titwala Guided Exercise, Manual Comparison, Latency Benchmarks, and SACHET ingest."""

from __future__ import annotations

import csv
import io
import json
import math
import platform
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from . import auth, guided_exercise as gx, store
from .providers import sachet

router = APIRouter(prefix="/api", tags=["ps24_guided_exercise"])


def _notify_run(q, run_id: str, event_type: str, version: int):
    row = store.publish_outbox(
        q,
        event_type=event_type,
        scope_type="staff",
        scope_id=run_id,
        entity_type="exercise_run",
        entity_id=run_id,
        entity_version=version,
        payload={"run_id": run_id},
    )
    from .main import HUB

    HUB.notify(
        [
            {
                "id": int(row["id"]),
                "event_uid": row["event_uid"],
                "event_type": event_type,
                "scope_type": "staff",
                "scope_id": run_id,
                "entity_type": "exercise_run",
                "entity_id": run_id,
                "entity_version": version,
                "created_at": str(row["created_at"]),
            }
        ]
    )


class CreateRunIn(BaseModel):
    mode: Literal["guided_exercise", "manual_comparison"] = "guided_exercise"
    branch: Literal["detour", "no_route"] = "detour"
    parent_run_id: str | None = None
    incident_id: str | None = None
    model_config = ConfigDict(extra="forbid")


class BridgeObstructionIn(BaseModel):
    notes: str = Field("Judge simulated bridge obstruction on Kalyan-Titwala Bridge", min_length=2, max_length=400)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExerciseSosIn(BaseModel):
    settlement: Literal["West", "North", "East"]
    message: str = Field(min_length=2, max_length=500)
    language: Literal["en", "mr", "hi"] = "en"
    danger_reported: bool = False
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DecisionIn(BaseModel):
    gate_key: str = Field(min_length=2, max_length=60)
    decision: Literal["approve", "edit", "reject", "defer"]
    rationale: str = Field(min_length=2, max_length=500)
    expected_proposal_version: int = Field(ge=1)
    expected_graph_version: int | None = Field(None, ge=1)
    expected_inventory_version: int | None = Field(None, ge=1)
    hold_assignments: bool = False
    verification_outcome: Literal["observed", "contradicted", "unknown"] | None = None
    manual_allocation: dict[str, int] | None = None
    manual_east_rescue_route: list[str] | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LatencyAckIn(BaseModel):
    metric_name: str = Field(min_length=2, max_length=80)
    correlation_id: str = Field(min_length=2, max_length=80)
    duration_ms: float | None = Field(None, ge=0)
    details: dict[str, Any] | None = None
    model_config = ConfigDict(extra="forbid")


class ReportingWindowIn(BaseModel):
    reporting_window_complete: bool = True
    intake_healthy: bool = True
    model_config = ConfigDict(extra="forbid")


class SachetIngestIn(BaseModel):
    xml_text: str = Field(min_length=10, max_length=500000)
    source_url: str | None = Field(None, max_length=300)
    is_exercise: bool = False
    model_config = ConfigDict(extra="forbid")


@router.get("/exercise/preflight")
def exercise_preflight(branch: Literal["detour", "no_route"] = Query("detour"), user=Depends(auth.current_user)):
    return gx.run_preflight(branch=branch)


@router.get("/exercise/runs")
def list_exercise_runs(user=Depends(auth.current_user)):
    with store.connect(False) as q:
        rows = q(
            """SELECT id, scenario_id, scenario_version, mode, branch, play_state, current_beat,
                      pending_gate_key, parent_run_id, graph_version, inventory_version, evidence_version,
                      proposal_version, scenario_time_utc, started_at, completed_at, is_exercise, created_at
               FROM exercise_runs ORDER BY created_at DESC LIMIT 50"""
        ).fetchall()
    return {"runs": [dict(r) for r in rows]}


@router.post("/exercise/runs")
def create_exercise_run(body: CreateRunIn, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(True) as q:
        view = gx.create_run(
            q,
            actor_user=user,
            mode=body.mode,
            branch=body.branch,
            parent_run_id=body.parent_run_id,
            incident_id=body.incident_id,
        )
        _notify_run(q, view["id"], "exercise.run_created", view["proposal_version"])
    return view


@router.get("/exercise/runs/{run_id}")
def get_exercise_run(run_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        try:
            return gx.get_run_view(q, run_id, role=user["role"])
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc


@router.post("/exercise/runs/{run_id}/step")
def step_exercise_run(run_id: str, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(True) as q:
        try:
            view = gx.step_beat(q, run_id=run_id, actor_user=user)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from exc
        _notify_run(q, run_id, "exercise.updated", view["proposal_version"])
    return view


@router.post("/exercise/runs/{run_id}/bridge-obstruction")
def trigger_bridge_obstruction(run_id: str, body: BridgeObstructionIn, user=Depends(auth.require_roles("admin", "command", "rescue"))):
    with store.connect(True) as q:
        try:
            view = gx.simulate_bridge_obstruction(q, run_id=run_id, actor_user=user, notes=body.notes)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        _notify_run(q, run_id, "exercise.bridge_pending", view["proposal_version"])
    return view


@router.post("/exercise/runs/{run_id}/citizen-sos")
def submit_exercise_sos(run_id: str, body: ExerciseSosIn):
    """Public/judge isolated exercise SOS endpoint (never touches live emergency intake)."""
    with store.connect(True) as q:
        try:
            res = gx.submit_exercise_citizen_sos(
                q,
                run_id=run_id,
                settlement=body.settlement,
                message=body.message,
                language=body.language,
                danger_reported=body.danger_reported,
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        _notify_run(q, run_id, "exercise.sos_received", res["run"]["evidence_version"])
    return res


@router.post("/exercise/runs/{run_id}/toggle-reporting-window")
def toggle_reporting_window(run_id: str, body: ReportingWindowIn, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(True) as q:
        try:
            run = gx._load_run(q, run_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        state = json.loads(run["state_json"])
        state["reporting_window_complete"] = body.reporting_window_complete
        state["intake_healthy"] = body.intake_healthy
        state["settlements"] = gx._recompute_exposure(state)
        gx._save_run(q, run_id, state, evidence_version=int(run["evidence_version"]) + 1)
        gx._append_event(
            q,
            run=run,
            beat=int(run["current_beat"]),
            event_type="exercise.reporting_window_updated",
            actor_user_id=user["id"],
            actor_role=user["role"],
            summary=f"Reporting window complete={body.reporting_window_complete}, intake_healthy={body.intake_healthy}.",
        )
        view = gx.get_run_view(q, run_id, role=user["role"])
        _notify_run(q, run_id, "exercise.updated", view["evidence_version"])
    return view


@router.post("/exercise/runs/{run_id}/decide")
def decide_exercise_gate(run_id: str, body: DecisionIn, user=Depends(auth.require_roles("admin", "command", "rescue", "resources"))):
    with store.connect(True) as q:
        try:
            view = gx.record_human_decision(
                q,
                run_id=run_id,
                actor_user=user,
                gate_key=body.gate_key,
                decision=body.decision,
                rationale=body.rationale,
                expected_proposal_version=body.expected_proposal_version,
                expected_graph_version=body.expected_graph_version,
                expected_inventory_version=body.expected_inventory_version,
                hold_assignments=body.hold_assignments,
                verification_outcome=body.verification_outcome,
                manual_allocation=body.manual_allocation,
                manual_east_rescue_route=body.manual_east_rescue_route,
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except OverflowError as exc:
            raise HTTPException(409, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        _notify_run(q, run_id, f"exercise.decision.{body.gate_key}", view["proposal_version"])
    return view


@router.post("/exercise/runs/{run_id}/latency-ack")
def ack_latency(run_id: str, body: LatencyAckIn, user=Depends(auth.current_user)):
    with store.connect(True) as q:
        return gx.record_latency_ack(
            q,
            run_id=run_id,
            metric_name=body.metric_name,
            correlation_id=body.correlation_id,
            client_role=user["role"],
            duration_ms=body.duration_ms,
            details=body.details,
        )


@router.get("/exercise/runs/{run_id}/compare")
def compare_exercise_runs(run_id: str, manual_run_id: str | None = Query(None), user=Depends(auth.current_user)):
    with store.connect(False) as q:
        try:
            assisted = gx.get_run_view(q, run_id, role=user["role"])
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        manual = None
        if manual_run_id:
            try:
                manual = gx.get_run_view(q, manual_run_id, role=user["role"])
            except KeyError:
                manual = None
        else:
            mrow = q(
                "SELECT id FROM exercise_runs WHERE mode='manual_comparison' AND branch=%s ORDER BY created_at DESC LIMIT 1",
                (assisted["branch"],),
            ).fetchone()
            if mrow:
                manual = gx.get_run_view(q, mrow["id"], role=user["role"])
    return gx.compare_runs(assisted, manual)


@router.get("/exercise/runs/{run_id}/export")
def export_exercise_run(run_id: str, format: Literal["json", "csv"] = Query("json"), user=Depends(auth.current_user)):
    with store.connect(False) as q:
        try:
            view = gx.get_run_view(q, run_id, role=user["role"])
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    # Strip any potentially sensitive fields (keep strictly anonymized exercise record)
    anonymized_events = [
        {
            "seq": e["seq"],
            "beat": e["beat"],
            "event_type": e["event_type"],
            "actor_role": e["actor_role"],
            "observed_at": str(e["observed_at"]) if e.get("observed_at") else None,
            "scenario_time": str(e["scenario_time"]),
            "received_at": str(e["received_at"]),
            "elapsed_ms": e["elapsed_ms"],
            "summary": e["summary"],
        }
        for e in view["events"]
    ]
    if format == "csv":
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=["seq", "beat", "event_type", "actor_role", "observed_at", "scenario_time", "received_at", "elapsed_ms", "summary"])
        writer.writeheader()
        writer.writerows(anonymized_events)
        return PlainTextResponse(buf.getvalue(), media_type="text/csv")

    return {
        "manifest": {
            "run_id": view["id"],
            "scenario_id": view["scenario_id"],
            "scenario_version": view["scenario_version"],
            "mode": view["mode"],
            "branch": view["branch"],
            "watermark": view["watermark"],
            "issuer": view["issuer"],
            "area_crs": gx.AREA_CRS,
            "is_exercise": True,
        },
        "limitations": [
            "Rehearsal cannot establish lives saved, field arrival times, flood detection accuracy, or superiority to SACHET.",
            "Simulated polygons and vehicle width limits are marked training-only.",
            "Human waiting times are measured separately from compute latency.",
        ],
        "metrics": view["metrics"],
        "decisions": view["decisions"],
        "timeline": anonymized_events,
    }


@router.post("/exercise/benchmark")
def run_latency_benchmark(
    trials: int = Query(30, ge=5, le=100),
    branch: Literal["detour", "no_route"] = Query("detour"),
    user=Depends(auth.require_roles("admin", "command")),
):
    """Run n repeatable warm-run engineering latency trials (route + OR-Tools allocation)."""
    # Cold start measurement
    t_cold0 = time.perf_counter()
    gx.compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="rescue_4x4", branch=branch, closed_edges=set(gx.BRIDGE_EDGE_IDS))
    gx.solve_fair_supply_allocation(demands={"West": 30, "North": 30, "East": 30}, accessible={"West": True, "North": True, "East": False}, travel_cost_min={"West": 4, "North": 11, "East": 26}, total_stock=60)
    cold_start_ms = round((time.perf_counter() - t_cold0) * 1000.0, 2)

    route_samples: list[float] = []
    combined_samples: list[float] = []
    failures = 0
    for _ in range(trials):
        try:
            t0 = time.perf_counter()
            r_res = gx.compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="rescue_4x4", branch=branch, closed_edges=set(gx.BRIDGE_EDGE_IDS))
            r_trk = gx.compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="supply_truck", branch=branch, closed_edges=set(gx.BRIDGE_EDGE_IDS))
            t_route = (time.perf_counter() - t0) * 1000.0
            route_samples.append(round(t_route, 3))
            gx.solve_fair_supply_allocation(
                demands={"West": 30, "North": 30, "East": 30},
                accessible={"West": True, "North": True, "East": bool(r_trk["ok"])},
                travel_cost_min={"West": 4, "North": 11, "East": r_trk.get("estimated_minutes") or 999},
                total_stock=60,
            )
            combined_samples.append(round((time.perf_counter() - t0) * 1000.0, 3))
            assert not any(e in gx.BRIDGE_EDGE_IDS for e in r_res.get("edges", []))
        except Exception:
            failures += 1

    def stats(arr: list[float]) -> dict[str, Any]:
        if not arr:
            return {"n": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
        s = sorted(arr)
        p50 = s[len(s) // 2]
        p95_idx = min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)
        return {"n": len(s), "p50_ms": p50, "p95_ms": s[p95_idx], "max_ms": s[-1], "method": "nearest-rank"}

    return {
        "trials_requested": trials,
        "branch": branch,
        "failures": failures,
        "cold_start_ms": cold_start_ms,
        "cache_status": "warm_in_memory_graph",
        "graph_nodes": len(gx.GRAPH_NODES),
        "graph_edges": len(gx.GRAPH_EDGES),
        "hardware": platform.processor() or platform.machine(),
        "network": "local_compute_only_no_external_calls",
        "route_replan": stats(route_samples),
        "combined_route_and_allocation": stats(combined_samples),
        "targets": {"route_proposal_p95_ms": 2000, "combined_proposal_p95_ms": 5000},
        "exploratory": trials < 30,
    }


@router.post("/sources/sachet/ingest")
def ingest_sachet_xml(body: SachetIngestIn, user=Depends(auth.require_roles("admin", "command"))):
    try:
        alerts = sachet.parse_rss_or_cap_feed(body.xml_text, source_url=body.source_url, is_exercise=body.is_exercise)
    except Exception as exc:
        raise HTTPException(422, f"Invalid CAP/RSS XML: {exc}") from exc
    with store.connect(True) as q:
        res = sachet.persist_sachet_alerts(q, alerts)
    return {"parsed": len(alerts), **res, "is_exercise": body.is_exercise}
