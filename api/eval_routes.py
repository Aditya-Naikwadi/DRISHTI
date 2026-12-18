"""Cross-module Decision Inspector, Policy Version Registry, and Evaluation Dashboard endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from . import auth, evaluation, store

router = APIRouter(prefix="/api", tags=["evaluation"])


@router.get("/incidents/{incident_id}/policies")
def get_incident_policies(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        return evaluation.list_incident_policies(q, incident_id=incident_id)


@router.get("/incidents/{incident_id}/decision-inspector/{entity_type}/{entity_id}")
def get_decision_inspector(incident_id: str, entity_type: str, entity_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        res = evaluation.inspect_decision(q, incident_id=incident_id, entity_type=entity_type, entity_id=entity_id)
        if not res:
            raise HTTPException(404, f"Decision entity {entity_type}/{entity_id} not found in incident")
        return res


@router.get("/incidents/{incident_id}/evaluation")
def get_incident_evaluation(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        metrics = evaluation.compute_cross_module_evaluation(q, incident_id=incident_id)
        history = [
            dict(r)
            for r in q(
                "SELECT id, tab_mode, cutoff_at, baseline_metrics_json, paired_diffs_json, created_at FROM evaluation_runs WHERE incident_id=%s ORDER BY created_at DESC LIMIT 10",
                (incident_id,),
            ).fetchall()
        ]
        return {"live_operational": metrics, "shadow_history": history}


@router.post("/incidents/{incident_id}/evaluation/compare-baseline")
def run_shadow_comparison(incident_id: str, user=Depends(auth.require_roles("admin", "command", "resources"))):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        res = evaluation.compare_against_shadow_baseline(q, incident_id=incident_id, actor_id=user["id"])
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=incident_id,
            action="evaluation.shadow_compared",
            entity_type="evaluation_run",
            entity_id=res["evaluation_run_id"],
        )
        return res
