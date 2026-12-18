"""Versioned ML report triage loader and offline incident/time-split training CLI.

Never fits on synthetic fixtures at startup. If no approved model exists,
reports 'Model unavailable' cleanly while manual triage remains fully functional.
"""

import argparse
import json
from pathlib import Path
import re
import joblib
from . import store

DEFAULT_THRESHOLD = 0.35
URGENT_CLASSES = {"evacuation", "medical"}
NEED_CATEGORIES = ("evacuation", "medical_request", "food", "water", "shelter", "blocked_access")
_NEGATION_PATTERNS = re.compile(r"\b(no|not|never|nahi|nako|naahi|नहीं|नाही|नको)\b", re.IGNORECASE)
_INJECTION_PATTERNS = re.compile(r"(ignore previous|system prompt|execute tool|override policy)", re.IGNORECASE)


def extract_need_cues(text: str) -> dict:
    """Safe negation-aware heuristic cue extractor for evaluation view only (untrusted input)."""
    raw = text or ""
    if _INJECTION_PATTERNS.search(raw):
        return {
            "suggested_needs": [],
            "abstained": True,
            "spans": [],
            "reason": "Untrusted command-like phrase ignored; abstained for human review.",
        }
    cue_map = {
        "evacuation": ("evacuate", "trapped", "rescue", "boat", "अडकलो", "बचाव", "फंसे", "स्थलांतर"),
        "medical_request": ("medical", "injured", "ambulance", "dialysis", "medicine", "वैद्यकीय", "जखमी", "चिकित्सा"),
        "food": ("food", "ration", "hungry", "अन्न", "भोजन", "जेवण"),
        "water": ("drinking water", "thirsty", "पिण्याचे पाणी", "पाणी", "पानी"),
        "shelter": ("shelter", "camp", "roof", "निवारा", "आश्रय"),
        "blocked_access": ("bridge", "blocked", "collapsed", "road closed", "पूल", "रस्ता बंद", "सड़क बंद"),
    }
    lowered = raw.lower()
    clauses = re.split(r"[.,;!?\n]+", lowered)
    suggested = []
    spans = []
    for cat, kws in cue_map.items():
        for cl in clauses:
            for kw in kws:
                if kw in cl:
                    if _NEGATION_PATTERNS.search(cl) and cat in ("evacuation",):
                        continue
                    if cat not in suggested:
                        suggested.append(cat)
                    spans.append({"need": cat, "span": cl.strip()[:80]})
                    break
    return {
        "suggested_needs": suggested,
        "abstained": len(suggested) == 0,
        "spans": spans[:6],
        "reason": "Extracted non-binding text spans for reviewer inspection only." if suggested else "Abstained: insufficient clear non-negated cues.",
    }


def _detect_script(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text or ""):
        return "devanagari"
    if re.search(r"[A-Za-z]", text or ""):
        return "latin"
    return "other"


def _active_model_record(q):
    return q(
        """SELECT id, version, model_path, metrics_json, trained_at, sample_count, approved_at
           FROM model_runs
           WHERE status='active' AND (hazard_type='report_triage' OR model_path LIKE %s)
           ORDER BY approved_at DESC LIMIT 1""",
        ("%.joblib",),
    ).fetchone()


def get_model_status(q):
    row = _active_model_record(q)
    if not row:
        return {
            "status": "Model unavailable",
            "version": None,
            "evaluated": False,
            "metrics": None,
        }
    p = Path(row["model_path"])
    if not p.is_file():
        return {
            "status": "Model unavailable",
            "version": row["version"],
            "evaluated": False,
            "metrics": None,
            "reason": "Approved model artifact file missing on disk.",
        }
    metrics = json.loads(row["metrics_json"] or "{}")
    return {
        "status": "Active",
        "version": row["version"],
        "trained_at": row["trained_at"],
        "approved_at": row["approved_at"],
        "sample_count": row["sample_count"],
        "evaluated": bool(metrics and metrics.get("status") != "Not evaluated"),
        "metrics": metrics,
    }


def predict_report(q, text: str, threshold: float = DEFAULT_THRESHOLD) -> dict:
    row = _active_model_record(q)
    if not row or not Path(row["model_path"]).is_file():
        return {
            "available": False,
            "label": None,
            "confidence": None,
            "reason": "Model unavailable",
            "model_version": None,
        }
    try:
        bundle = joblib.load(row["model_path"])
        pipe = bundle["pipeline"]
        vec = pipe[0]
    except Exception:
        return {
            "available": False,
            "label": None,
            "confidence": None,
            "reason": "Model unavailable",
            "model_version": row["version"],
        }
    if vec.transform([text]).nnz == 0:
        return {
            "available": True,
            "label": "abstain",
            "confidence": 0.0,
            "reason": "No matching vocabulary features; abstained for human review.",
            "model_version": row["version"],
        }
    probs = pipe.predict_proba([text])[0]
    idx = int(probs.argmax())
    conf = float(probs[idx])
    label = str(pipe.classes_[idx]) if conf >= threshold else "abstain"
    # Extract matching n-gram cues for explainability
    feat_names = vec.get_feature_names_out()
    transformed = vec.transform([text])
    top_terms = []
    if transformed.nnz > 0:
        coef = pipe[1].coef_[idx] if len(pipe.classes_) > 2 else pipe[1].coef_[0]
        pairs = [
            (float(transformed[0, j] * coef[j]), str(feat_names[j]).strip())
            for j in transformed.indices
        ]
        pairs.sort(reverse=True)
        top_terms = [t for score, t in pairs[:4] if score > 0 and t]
    reason = (
        f"Matched cues: {', '.join(top_terms)}"
        if label != "abstain" and top_terms
        else "Low confidence; abstained for human review."
    )
    return {
        "available": True,
        "label": label,
        "confidence": round(conf, 4),
        "reason": reason,
        "model_version": row["version"],
    }


def evaluate_predictions(y_true, y_pred, texts, channels=None, threshold_abstain="abstain"):
    if not y_true:
        return {"status": "Not evaluated", "sample_count": 0}
    classes = sorted(set(y_true))
    per_class = {}
    for cls in classes:
        total = sum(1 for y in y_true if y == cls)
        tp = sum(1 for y, p in zip(y_true, y_pred) if y == cls and p == cls)
        pred_pos = sum(1 for p in y_pred if p == cls)
        per_class[cls] = {
            "recall": round(tp / total, 4) if total else 0.0,
            "precision": round(tp / pred_pos, 4) if pred_pos else None,
            "support": total,
        }
    urgent_total = sum(1 for y in y_true if y in URGENT_CLASSES)
    urgent_tp = sum(1 for y, p in zip(y_true, y_pred) if y in URGENT_CLASSES and p in URGENT_CLASSES)
    urgent_fn = sum(
        1
        for y, p in zip(y_true, y_pred)
        if y in URGENT_CLASSES and p not in URGENT_CLASSES
    )
    abstentions = sum(1 for p in y_pred if p == threshold_abstain)
    by_script = {}
    for script in ("latin", "devanagari", "other"):
        sub = [(y, p) for y, p, t in zip(y_true, y_pred, texts) if _detect_script(t) == script]
        if sub:
            correct = sum(1 for y, p in sub if y == p)
            abst = sum(1 for _, p in sub if p == threshold_abstain)
            by_script[script] = {
                "sample_count": len(sub),
                "accuracy": round(correct / len(sub), 4),
                "abstention_rate": round(abst / len(sub), 4),
            }
    return {
        "status": "Evaluated",
        "sample_count": len(y_true),
        "class_recall": per_class,
        "urgent_recall": round(urgent_tp / urgent_total, 4) if urgent_total else None,
        "urgent_false_negatives": urgent_fn,
        "urgent_total": urgent_total,
        "abstentions": abstentions,
        "cross_language": by_script,
    }


def train_candidate(records: list[dict], version: str, out_dir: Path, threshold: float = DEFAULT_THRESHOLD):
    """Train offline on reviewed records split by incident_id and chronological time."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    usable = [
        r
        for r in records
        if r.get("human_label") and r.get("message")
    ]
    if len(usable) < 8:
        raise ValueError("Need at least 8 human-labeled records to train a candidate model.")
    # Sort chronologically and hold out the most recent incident(s) / tail 25% without leakage
    usable.sort(key=lambda r: str(r.get("received_at") or ""))
    incidents = []
    for r in usable:
        inc = r.get("incident_id") or r.get("id")
        if inc not in incidents:
            incidents.append(inc)
    if len(incidents) >= 2:
        split_idx = max(1, int(len(incidents) * 0.75))
        train_incs = set(incidents[:split_idx])
        train_rows = [r for r in usable if (r.get("incident_id") or r.get("id")) in train_incs]
        test_rows = [r for r in usable if (r.get("incident_id") or r.get("id")) not in train_incs]
    else:
        cut = max(1, int(len(usable) * 0.75))
        train_rows = usable[:cut]
        test_rows = usable[cut:]

    train_texts = [r["message"] for r in train_rows]
    train_labels = [r["human_label"] for r in train_rows]
    if len(set(train_labels)) < 2:
        raise ValueError("Training split requires at least 2 distinct labels.")

    pipe = make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True),
        LogisticRegression(C=4, max_iter=500, random_state=42),
    )
    pipe.fit(train_texts, train_labels)

    if test_rows:
        test_texts = [r["message"] for r in test_rows]
        test_labels = [r["human_label"] for r in test_rows]
        preds = []
        for t in test_texts:
            if pipe[0].transform([t]).nnz == 0:
                preds.append("abstain")
            else:
                pr = pipe.predict_proba([t])[0]
                idx = int(pr.argmax())
                preds.append(str(pipe.classes_[idx]) if pr[idx] >= threshold else "abstain")
        metrics = evaluate_predictions(test_labels, preds, test_texts)
    else:
        metrics = {"status": "Not evaluated", "sample_count": 0}

    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / f"triage_{version}.joblib"
    joblib.dump({"pipeline": pipe, "version": version}, model_path)
    return model_path, len(train_rows), metrics


def main():
    parser = argparse.ArgumentParser(description="Offline ML training and model promotion CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_tr = sub.add_parser("train", help="Train candidate model from human-reviewed DB reports")
    p_tr.add_argument("--version", required=True)
    p_tr.add_argument("--out-dir", type=Path, default=store.ROOT / "artifacts" / "models")

    p_pr = sub.add_parser("promote", help="Approve and activate a candidate model version")
    p_pr.add_argument("--version", required=True)
    p_pr.add_argument("--username", required=True)

    p_rb = sub.add_parser("rollback", help="Roll back to a previously archived model version")
    p_rb.add_argument("--version", required=True)
    p_rb.add_argument("--username", required=True)

    args = parser.parse_args()
    if args.cmd == "train":
        with store.connect(True) as q:
            rows = q(
                """SELECT id, incident_id, message, human_label, received_at
                   FROM citizen_reports WHERE human_label IS NOT NULL"""
            ).fetchall()
            path, count, metrics = train_candidate(rows, args.version, args.out_dir)
            mid = store.new_id("mod")
            q(
                """INSERT INTO model_runs (id, version, model_path, status, hazard_type, trained_at, sample_count, metrics_json)
                   VALUES (%s, %s, %s, 'candidate', 'report_triage', %s, %s, %s)""",
                (mid, args.version, str(path), store.utcnow_iso(), count, json.dumps(metrics)),
            )
            print(json.dumps({"version": args.version, "model_path": str(path), "metrics": metrics}, indent=2))
    elif args.cmd in ("promote", "rollback"):
        with store.connect(True) as q:
            u = q("SELECT id FROM users WHERE username=%s AND is_active=TRUE", (args.username.lower(),)).fetchone()
            if not u:
                raise SystemExit("Approving user not found.")
            target = q("SELECT id FROM model_runs WHERE version=%s", (args.version,)).fetchone()
            if not target:
                raise SystemExit("Model version not found.")
            now = store.utcnow_iso()
            q(
                "UPDATE model_runs SET status='archived' WHERE status='active' AND (hazard_type='report_triage' OR model_path LIKE %s)",
                ("%.joblib",),
            )
            q(
                "UPDATE model_runs SET status='active', approved_by=%s, approved_at=%s WHERE version=%s",
                (u["id"], now, args.version),
            )
            store.record_audit(
                q,
                actor_user_id=u["id"],
                actor_role="admin",
                incident_id=None,
                action=f"model.{args.cmd}",
                entity_type="model_run",
                entity_id=target["id"],
                details={"version": args.version},
            )
        print(f"Model {args.version} is now active.")


if __name__ == "__main__":
    main()
