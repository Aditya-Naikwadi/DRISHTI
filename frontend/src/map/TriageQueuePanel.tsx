import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Check, Link2, RotateCcw, Split } from "lucide-react";
import {
  api,
  formatIST,
  type TriageMetricsPayload,
  type TriageQueueItem,
  type TriageQueuePayload,
} from "../client";

export function TriageQueuePanel({
  incidentId,
  initialQueue,
  onChanged,
  onErr,
}: {
  incidentId: string;
  initialQueue?: TriageQueuePayload | null;
  onChanged: () => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [queue, setQueue] = useState<TriageQueuePayload | null>(initialQueue || null);
  const [metrics, setMetrics] = useState<TriageMetricsPayload | null>(null);
  const [unassessedCur, setUnassessedCur] = useState<string | null>(null);
  const [reviewedCur, setReviewedCur] = useState<string | null>(null);

  useEffect(() => {
    if (initialQueue && !unassessedCur && !reviewedCur) {
      setQueue(initialQueue);
    }
  }, [initialQueue, unassessedCur, reviewedCur]);

  const loadQueuePage = useCallback(
    async (uCur: string | null, rCur: string | null) => {
      const params = new URLSearchParams({ limit: "25" });
      if (uCur) params.set("unassessed_cursor", uCur);
      if (rCur) params.set("reviewed_cursor", rCur);
      const qRes = await api<TriageQueuePayload>(`incidents/${encodeURIComponent(incidentId)}/queue?${params.toString()}`);
      setQueue(qRes);
      const mRes = await api<TriageMetricsPayload>(`incidents/${encodeURIComponent(incidentId)}/triage-metrics`);
      setMetrics(mRes);
    },
    [incidentId],
  );

  useEffect(() => {
    void loadQueuePage(unassessedCur, reviewedCur).catch(() => {});
  }, [loadQueuePage, unassessedCur, reviewedCur]);

  async function act(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await loadQueuePage(unassessedCur, reviewedCur);
      await onChanged();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Queue action failed");
    }
  }

  function renderFourColumns(r: TriageQueueItem) {
    return (
      <article key={r.id} className="rounded-xl border border-slate-200 p-3 space-y-2 text-xs">
        <div className="row">
          <div className="flex flex-wrap gap-1.5 items-center">
            <strong className="capitalize">{r.help_type.replace("_", " ")}</strong>
            <span className="chip">{r.status}</span>
            <span className="chip">{r.source_language}</span>
            <span className="chip">{r.submission_channel}</span>
            {r.reopened_count > 0 && <span className="chip">Reopened x{r.reopened_count}</span>}
          </div>
          <span className="text-slate-500">Wait: {Math.round(r.waiting_seconds / 60)}m · {r.overdue_status}</span>
        </div>

        <p className="text-sm break-words">{r.message}</p>
        {r.translated_text && <div className="text-slate-600">Translation ({r.translation_source || "provided"}): {r.translated_text}</div>}
        {r.accessibility_support && <div className="text-teal-800">Accessibility needed: {r.accessibility_support}</div>}
        <div className="text-slate-600">Why ordered here: {r.queue_reason}</div>

        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-2 pt-1 border-t border-slate-100">
          <div className="rounded-lg bg-slate-50 p-2">
            <div className="font-semibold text-slate-700">1. Attention required</div>
            <div className={r.attention_required.flag ? "text-rose-800 font-semibold" : "text-slate-600"}>
              {r.attention_required.flag ? "ALERT" : "Standard"}
            </div>
            <div>{r.attention_required.reason}</div>
          </div>

          <div className="rounded-lg bg-slate-50 p-2">
            <div className="font-semibold text-slate-700">2. Confirmed priority</div>
            <div>{r.confirmed_rescue_priority.label}</div>
            {r.confirmed_rescue_priority.second_review_required && (
              <div className="text-amber-800 font-semibold">Downgrade needs 2nd review</div>
            )}
            {r.confirmed_rescue_priority.reason && <div>{r.confirmed_rescue_priority.reason}</div>}
          </div>

          <div className="rounded-lg bg-slate-50 p-2">
            <div className="font-semibold text-slate-700">3. Evidence status</div>
            <div>{r.evidence_status.state} ({r.evidence_status.classification})</div>
            <div>Missing: {r.evidence_status.missing_info.length ? r.evidence_status.missing_info.join(", ") : "None"}</div>
            <div>Model: {r.ai_label || "Model unavailable"}</div>
          </div>

          <div className="rounded-lg bg-slate-50 p-2">
            <div className="font-semibold text-slate-700">4. Operational feasibility</div>
            <div>{r.operational_feasibility.status}</div>
            {r.operational_feasibility.missing_checks.length > 0 && (
              <div>Checks: {r.operational_feasibility.missing_checks.join(", ")}</div>
            )}
          </div>
        </div>

        <div className="flex flex-wrap gap-1.5 pt-1">
          {!r.acknowledged_at && (
            <button
              className="text-xs inline-flex items-center gap-1"
              onClick={() =>
                void act(() =>
                  api(`reports/${r.id}/acknowledge`, {
                    body: { expected_version: r.version, notes: "Operator acknowledged receipt" },
                  }),
                )
              }
            >
              <Check size={12} /> Acknowledge
            </button>
          )}
          {(["critical", "high", "medium", "low"] as const).map((p) => (
            <button
              key={p}
              className={p === "critical" ? "warn text-xs" : "text-xs"}
              onClick={() =>
                void act(() =>
                  api(`reports/${r.id}/review`, {
                    body: {
                      incident_id: incidentId,
                      confirmed_priority: p,
                      expected_version: r.version,
                      second_review: r.confirmed_rescue_priority.second_review_required,
                      rationale: `Operational priority set to ${p} by Command`,
                      status: "reviewed",
                    },
                  }),
                )
              }
            >
              Set {p}
            </button>
          ))}
          {r.status === "resolved" && (
            <button
              className="text-xs inline-flex items-center gap-1"
              onClick={() =>
                void act(() =>
                  api(`reports/${r.id}/reopen`, {
                    body: { expected_version: r.version, rationale: "Reopened after new follow-up" },
                  }),
                )
              }
            >
              <RotateCcw size={12} /> Reopen
            </button>
          )}
          {r.duplicate_suggestions && r.duplicate_suggestions.length > 0 && (
            <button
              className="text-xs inline-flex items-center gap-1"
              onClick={() =>
                void act(() =>
                  api(`reports/${r.id}/links`, {
                    body: {
                      incident_id: incidentId,
                      related_report_ids: [r.duplicate_suggestions![0].report_id],
                      link_status: "confirmed",
                      rationale: r.duplicate_suggestions![0].reason,
                    },
                  }),
                )
              }
            >
              <Link2 size={12} /> Link suggested duplicate
            </button>
          )}
          {r.group && (
            <button
              className="text-xs inline-flex items-center gap-1"
              onClick={() =>
                void act(() =>
                  api(`report-groups/${r.group!.group_id}/split`, {
                    body: { report_id: r.id, rationale: "Separated after manual verification" },
                  }),
                )
              }
            >
              <Split size={12} /> Split from group
            </button>
          )}
        </div>
        <small className="block text-slate-500">
          Received: {formatIST(r.received_at)} · Waiting since: {formatIST(r.waiting_started_at)}
        </small>
      </article>
    );
  }

  return (
    <section className="panel space-y-4">
      <div className="row">
        <div>
          <h2>Rescue request triage &amp; prioritization queue</h2>
          <small className="text-slate-600">
            Operational coordination only (not clinical triage). Sorted strictly without language, device, or headcount bias.
          </small>
        </div>
        <div className="flex flex-wrap gap-1.5 text-xs">
          <span className="chip">Unresolved: {queue?.counts.total_unresolved ?? 0}</span>
          <span className="chip">Immediate alerts: {queue?.counts.immediate_alert_count ?? 0}</span>
          <span className="chip">Awaiting ack: {queue?.counts.awaiting_contact_count ?? 0}</span>
          <span className="chip">Unlocated: {queue?.counts.unlocated_count ?? 0}</span>
          <span className="chip">Held: {queue?.counts.held_count ?? 0}</span>
        </div>
      </div>

      {queue && queue.immediate_alerts.length > 0 && (
        <div className="rounded-xl border border-rose-300 bg-rose-50 p-3 space-y-2">
          <strong className="text-xs uppercase text-rose-900 inline-flex items-center gap-1.5">
            <AlertTriangle size={14} /> Persistent immediate unresolved alerts ({queue.immediate_alerts.length})
          </strong>
          <div className="space-y-1 text-xs">
            {queue.immediate_alerts.slice(0, 5).map((al) => (
              <div key={al.id} className="row">
                <span>
                  <strong>{al.help_type}</strong> · {al.message.slice(0, 90)} ({al.queue_reason})
                </span>
                {!al.acknowledged_at && (
                  <button
                    className="warn text-xs"
                    onClick={() =>
                      void act(() =>
                        api(`reports/${al.id}/acknowledge`, {
                          body: { expected_version: al.version, notes: "Alert acknowledged in persistent banner" },
                        }),
                      )
                    }
                  >
                    Acknowledge alert
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="grid lg:grid-cols-2 gap-4">
        <div className="space-y-2">
          <div className="row">
            <h3>Unassessed queue ({queue?.unassessed.total ?? 0})</h3>
            <div className="flex gap-1">
              {unassessedCur && (
                <button className="text-xs" onClick={() => setUnassessedCur(null)}>
                  First page
                </button>
              )}
              {queue?.unassessed.next_cursor && (
                <button className="text-xs" onClick={() => setUnassessedCur(queue.unassessed.next_cursor || null)}>
                  Next page
                </button>
              )}
            </div>
          </div>
          {!queue?.unassessed.items.length ? (
            <div className="notice">No unassessed reports waiting.</div>
          ) : (
            <div className="space-y-2 max-h-[34rem] overflow-auto">
              {queue.unassessed.items.map(renderFourColumns)}
            </div>
          )}
        </div>

        <div className="space-y-2">
          <div className="row">
            <h3>Reviewed queue ({queue?.reviewed.total ?? 0})</h3>
            <div className="flex gap-1">
              {reviewedCur && (
                <button className="text-xs" onClick={() => setReviewedCur(null)}>
                  First page
                </button>
              )}
              {queue?.reviewed.next_cursor && (
                <button className="text-xs" onClick={() => setReviewedCur(queue.reviewed.next_cursor || null)}>
                  Next page
                </button>
              )}
            </div>
          </div>
          {!queue?.reviewed.items.length ? (
            <div className="notice">No reviewed reports yet.</div>
          ) : (
            <div className="space-y-2 max-h-[34rem] overflow-auto">
              {queue.reviewed.items.map(renderFourColumns)}
            </div>
          )}
        </div>
      </div>

      {metrics && (
        <div className="border-t border-slate-100 pt-2 text-xs text-slate-600 flex flex-wrap gap-3">
          <span>Samples: {metrics.queue_metrics.sample_count}</span>
          <span>Ack median/p90: {metrics.queue_metrics.receipt_to_ack_median_s ?? "—"}s / {metrics.queue_metrics.receipt_to_ack_p90_s ?? "—"}s</span>
          <span>Review median/p90: {metrics.queue_metrics.receipt_to_review_median_s ?? "—"}s / {metrics.queue_metrics.receipt_to_review_p90_s ?? "—"}s</span>
          <span>Groups: {metrics.queue_metrics.duplicate_groups_count} · False splits: {metrics.queue_metrics.false_merge_splits_count}</span>
          <span>Missed urgent: {metrics.queue_metrics.missed_urgent_flags_count}</span>
        </div>
      )}
    </section>
  );
}
