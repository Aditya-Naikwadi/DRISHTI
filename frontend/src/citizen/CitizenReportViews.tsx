import { useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Edit3,
  Plus,
  RefreshCcw,
  Trash2,
} from "lucide-react";
import { formatIST, shortLocalRef, type CitizenDraft } from "../client";
import { ConfirmDialog, EmptyState, ErrorState } from "../shared";
import {
  deliveryStatusLabel,
  getDeliveryStatus,
  privacySafeLocationLabel,
  rescueStatusSummary,
  sortReportsPendingFirst,
} from "./citizenLogic";

export type ReportsListFilter = "all" | "pending" | "received";

export function CitizenReportsList({
  rows,
  filter,
  onFilterChange,
  onOpenDetail,
  onNewReport,
  onRetryDraft,
  onOpenQueue,
  busy,
}: {
  rows: CitizenDraft[];
  filter: ReportsListFilter;
  onFilterChange: (next: ReportsListFilter) => void;
  onOpenDetail: (idempotencyKey: string) => void;
  onNewReport: () => void;
  onRetryDraft: (idempotencyKey: string) => void;
  onOpenQueue: () => void;
  busy: boolean;
}) {
  const ordered = sortReportsPendingFirst(rows);
  const pendingRows = ordered.filter((r) => !r.report_id);
  const receivedRows = ordered.filter((r) => Boolean(r.report_id));
  const filtered = filter === "pending" ? pendingRows : filter === "received" ? receivedRows : ordered;

  return (
    <section className="panel space-y-4" aria-label="My reports">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="eyebrow m-0">Private browser receipt log</p>
          <h1 className="text-xl m-0">My reports ({rows.length})</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={onOpenQueue} className="text-sm">
            Offline queue ({pendingRows.length})
          </button>
          <button type="button" onClick={onNewReport} className="primary text-sm inline-flex items-center gap-1.5">
            <Plus size={16} aria-hidden="true" />
            <span>New report</span>
          </button>
        </div>
      </div>

      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Filter saved reports">
        {(
          [
            ["all", `All (${rows.length})`],
            ["pending", `Pending (${pendingRows.length})`],
            ["received", `Received (${receivedRows.length})`],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={filter === key}
            onClick={() => onFilterChange(key)}
            className={`min-h-[44px] text-sm px-3 ${filter === key ? "primary" : ""}`}
          >
            {label}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title={filter === "pending" ? "No pending reports" : filter === "received" ? "No received reports yet" : "No saved reports on this device"}
          detail="Reports saved or submitted from this browser stay listed here privately without revealing message text in previews."
          actionLabel="Start a new emergency report"
          onAction={onNewReport}
        />
      ) : (
        <div className="space-y-3" aria-live="polite">
          {filtered.map((r) => {
            const deliv = getDeliveryStatus(r);
            const delivLabel = deliveryStatusLabel(deliv);
            const rescue = rescueStatusSummary(r);
            const refLabel = shortLocalRef(r);

            return (
              <article
                key={r.idempotency_key}
                className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <strong className="capitalize text-base text-[#122F40]">
                      {r.help_type.replace("_", " ")}
                    </strong>
                    <span className="text-xs font-mono bg-slate-100 border border-slate-200 rounded px-2 py-0.5 text-slate-700">
                      {refLabel}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5 text-xs">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-semibold border ${
                        deliv === "received"
                          ? "bg-[#E6F2F0] text-[#006B60] border-teal-300"
                          : deliv === "rejected"
                            ? "bg-rose-50 text-[#B42318] border-rose-300"
                            : "bg-amber-50 text-amber-950 border-amber-300"
                      }`}
                    >
                      {deliv === "received" ? <CheckCircle2 size={12} /> : <Clock size={12} />}
                      {delivLabel}
                    </span>
                    {r.report_id && (
                      <span
                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 font-semibold border ${
                          rescue.tone === "urgent"
                            ? "bg-rose-50 text-[#B42318] border-rose-300"
                            : rescue.tone === "ok"
                              ? "bg-sky-50 text-sky-900 border-sky-300"
                              : "bg-slate-100 text-[#122F40] border-slate-300"
                        }`}
                      >
                        {rescue.label}
                      </span>
                    )}
                  </div>
                </div>

                <div className="text-xs text-slate-700 flex flex-wrap gap-x-3 gap-y-1">
                  <span>Location: {privacySafeLocationLabel(r)}</span>
                  <span>Saved: {formatIST(r.created_at)}</span>
                  {r.danger_reported && <span className="font-semibold text-[#B42318]">Immediate danger flagged</span>}
                </div>

                <div className="flex flex-wrap gap-2 pt-1">
                  <button type="button" className="text-sm" onClick={() => onOpenDetail(r.idempotency_key)}>
                    Inspect receipt &amp; updates
                  </button>
                  {(deliv === "saved_local" || deliv === "unconfirmed") && (
                    <button
                      type="button"
                      className="primary text-sm"
                      disabled={busy}
                      onClick={() => onRetryDraft(r.idempotency_key)}
                    >
                      Retry send
                    </button>
                  )}
                  {deliv === "rejected" && (
                    <button type="button" className="warn text-sm" onClick={onOpenQueue}>
                      Review validation error
                    </button>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

export function CitizenReceiptDetail({
  draft,
  online,
  busy,
  onBack,
  onRefreshStatus,
  onRetrySend,
  onRemoveLocal,
}: {
  draft: CitizenDraft | null;
  online: boolean;
  busy: boolean;
  onBack: () => void;
  onRefreshStatus: (idempotencyKey: string) => Promise<{ ok: boolean; error?: string }>;
  onRetrySend: (idempotencyKey: string) => void;
  onRemoveLocal: (idempotencyKey: string) => Promise<void>;
}) {
  const [refreshErr, setRefreshErr] = useState("");
  const [staleFromRefresh, setStaleFromRefresh] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [checking, setChecking] = useState(false);

  if (!draft) {
    return (
      <section className="panel space-y-4">
        <EmptyState
          title="No report selected"
          detail="Choose a saved report from My reports to inspect its private delivery and rescue updates."
          actionLabel="Back to My reports"
          onAction={onBack}
        />
      </section>
    );
  }

  const deliv = getDeliveryStatus(draft);
  const delivLabel = deliveryStatusLabel(deliv);
  const rescue = rescueStatusSummary(draft);
  const refLabel = shortLocalRef(draft);
  const isHeld = draft.assignment_status === "held" || draft.mission_status === "held";

  const handleManualRefresh = async () => {
    setRefreshErr("");
    setChecking(true);
    try {
      const res = await onRefreshStatus(draft.idempotency_key);
      if (!res.ok) {
        setStaleFromRefresh(true);
        setRefreshErr(res.error || "Could not refresh status from server. Showing last confirmed snapshot.");
      } else {
        setStaleFromRefresh(false);
      }
    } finally {
      setChecking(false);
    }
  };

  return (
    <section className="panel space-y-5" aria-label="Receipt and status timeline">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
        <div className="space-y-0.5">
          <p className="eyebrow m-0">Private local receipt · {refLabel}</p>
          <h1 className="text-xl capitalize m-0">{draft.help_type.replace("_", " ")}</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-sm">
            <ArrowLeft size={16} aria-hidden="true" />
            <span>Back to list</span>
          </button>
          <button
            type="button"
            disabled={checking || busy}
            onClick={() => void handleManualRefresh()}
            className="primary inline-flex items-center gap-1.5 text-sm"
          >
            <RefreshCcw size={15} aria-hidden="true" />
            <span>{checking ? "Checking…" : "Refresh status"}</span>
          </button>
        </div>
      </div>

      {refreshErr && (
        <ErrorState
          message={refreshErr}
          retryLabel="Retry refresh"
          onRetry={() => void handleManualRefresh()}
          onDismiss={() => setRefreshErr("")}
        />
      )}

      {staleFromRefresh && (
        <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
          Stale confirmation: refresh failed ({online ? "server error" : "offline"}). Previous confirmed status is preserved below (last checked {formatIST(draft.last_checked_at)}).
        </div>
      )}

      {isHeld && (
        <div role="alert" className="rounded-xl border-2 border-[#B42318] bg-rose-50 p-4 text-[#B42318] space-y-1">
          <div className="font-semibold flex items-center gap-2">
            <AlertTriangle size={18} aria-hidden="true" />
            <span>Rescue assignment currently HELD</span>
          </div>
          <p className="text-sm m-0 text-[#122F40]">
            {draft.held_reason ||
              "The assigned crew is held because a route or field safety check needs Command review. This is not an ETA and teams are not proceeding until cleared."}
          </p>
        </div>
      )}

      <div className="grid md:grid-cols-2 gap-4">
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2.5">
          <h2 className="text-base m-0">Report delivery</h2>
          <div className="text-sm">
            Delivery status: <strong>{delivLabel}</strong>
          </div>
          <ul className="text-xs text-slate-700 space-y-1.5 list-disc pl-4 m-0">
            <li>Saved on this device: {formatIST(draft.created_at)}</li>
            {draft.last_attempt_at && <li>Last send attempt: {formatIST(draft.last_attempt_at)} (attempts: {draft.retry_count || 0})</li>}
            {draft.received_at && <li>Acknowledged by server ({draft.report_id}): {formatIST(draft.received_at)}</li>}
            {draft.rejected_reason && <li className="text-[#B42318]">Server rejected: {draft.rejected_reason}</li>}
          </ul>
          {!draft.report_id && deliv !== "rejected" && (
            <button type="button" className="primary text-sm" disabled={busy} onClick={() => onRetrySend(draft.idempotency_key)}>
              Retry sending this receipt
            </button>
          )}
        </div>

        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2.5">
          <h2 className="text-base m-0">Rescue updates</h2>
          <div className="text-sm">
            Current task state: <strong>{rescue.label}</strong>
          </div>
          <p className="text-xs text-slate-700 m-0">{rescue.detail}</p>
          <ul className="text-xs text-slate-700 space-y-1.5 list-disc pl-4 m-0">
            {draft.received_at ? (
              <li>Received at intake desk: {formatIST(draft.received_at)}</li>
            ) : (
              <li>Not received by desk yet; rescue status unavailable.</li>
            )}
            {draft.acknowledged_at && <li>Desk acknowledged: {formatIST(draft.acknowledged_at)}</li>}
            {draft.reviewed_at && <li>Operator reviewed: {formatIST(draft.reviewed_at)}</li>}
            {draft.mission_status && <li>Mission status: {draft.mission_status}</li>}
            {draft.assignment_status && <li>Assignment status: {draft.assignment_status}</li>}
            <li>Last checked with server: {draft.last_checked_at ? formatIST(draft.last_checked_at) : "Using received timestamp"}</li>
          </ul>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2 text-sm">
        <h2 className="text-base m-0">Original report summary</h2>
        <p className="m-0 break-words text-[#122F40]">{draft.message}</p>
        <div className="text-xs text-slate-700 flex flex-wrap gap-x-4 gap-y-1">
          <span>Who needs help: {draft.who_needs_help === "other" ? "Someone else" : draft.who_needs_help === "unknown" ? "Unknown" : "Self / group"}</span>
          <span>Location mode: {draft.location_mode}{draft.landmark ? ` (${draft.landmark})` : ""}</span>
          <span>Immediate danger flag: {draft.danger_reported ? "Reported" : "Not reported (not an all-clear)"}</span>
          {draft.headcount != null && <span>People reported: {draft.headcount}</span>}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-3">
        <small className="text-slate-600">
          Private tracking key stays only in this device&apos;s IndexedDB and never appears in links.
        </small>
        <button
          type="button"
          className="warn text-sm inline-flex items-center gap-1.5"
          onClick={() => setConfirmRemove(true)}
        >
          <Trash2 size={15} aria-hidden="true" />
          <span>Remove from this device</span>
        </button>
      </div>

      <ConfirmDialog
        open={confirmRemove}
        title="Remove this report from this device?"
        message={
          draft.report_id
            ? "Removing deletes your local copy and private tracking receipt from this browser. It CANNOT cancel or withdraw the report already received at the desk."
            : "This unsent local report will be permanently deleted from this browser."
        }
        confirmLabel="Remove local copy"
        destructive={true}
        onCancel={() => setConfirmRemove(false)}
        onConfirm={() => {
          setConfirmRemove(false);
          void onRemoveLocal(draft.idempotency_key);
        }}
      />
    </section>
  );
}

export function CitizenOfflineQueue({
  rows,
  online,
  busy,
  retryingKeys,
  storageError,
  onBack,
  onRetryAll,
  onRetryOne,
  onEditDraft,
  onDiscardOne,
}: {
  rows: CitizenDraft[];
  online: boolean;
  busy: boolean;
  retryingKeys: ReadonlySet<string>;
  storageError: string;
  onBack: () => void;
  onRetryAll: () => void;
  onRetryOne: (idempotencyKey: string) => void;
  onEditDraft: (draft: CitizenDraft, asNewCopy?: boolean) => void;
  onDiscardOne: (idempotencyKey: string) => Promise<void>;
}) {
  const [discardTarget, setDiscardTarget] = useState<CitizenDraft | null>(null);
  const queueItems = sortReportsPendingFirst(rows).filter((r) => !r.report_id);

  return (
    <section className="panel space-y-4" aria-label="Offline queue and retry">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <p className="eyebrow m-0">Resilient submission queue</p>
          <h1 className="text-xl m-0">Offline queue &amp; retry ({queueItems.length})</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={onBack} className="text-sm inline-flex items-center gap-1.5">
            <ArrowLeft size={16} aria-hidden="true" />
            <span>Back</span>
          </button>
          {queueItems.length > 0 && (
            <button type="button" className="primary text-sm inline-flex items-center gap-1.5" disabled={busy || !online} onClick={onRetryAll}>
              <RefreshCcw size={15} aria-hidden="true" />
              <span>Retry eligible items</span>
            </button>
          )}
        </div>
      </div>

      {storageError && (
        <ErrorState message={`Local browser storage warning: ${storageError}. Keep this page open until delivery succeeds.`} />
      )}

      <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
        Queued reports remain saved on this device and send automatically when connectivity returns <strong>while this app is open</strong>. Submissions with an uncertain network outcome keep their original payload locked so retries never create duplicates. Rejected items never block valid queued reports.
      </div>

      {queueItems.length === 0 ? (
        <EmptyState
          title="No pending or failed uploads"
          detail="All saved reports from this device have been acknowledged by the server, or none have been created yet."
        />
      ) : (
        <div className="space-y-3">
          {queueItems.map((item) => {
            const deliv = getDeliveryStatus(item);
            const isRetrying = retryingKeys.has(item.idempotency_key);
            const isLocked = Boolean(item.payload_locked || deliv === "unconfirmed");
            const isRejected = deliv === "rejected";

            return (
              <article key={item.idempotency_key} className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <strong className="capitalize">{item.help_type.replace("_", " ")}</strong>
                    <span className="text-xs font-mono bg-slate-100 px-2 py-0.5 rounded">{shortLocalRef(item)}</span>
                  </div>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-xs font-semibold border ${
                      isRejected
                        ? "bg-rose-50 text-[#B42318] border-rose-300"
                        : "bg-amber-50 text-amber-950 border-amber-300"
                    }`}
                  >
                    {deliveryStatusLabel(deliv)}
                  </span>
                </div>

                <div className="text-xs text-slate-700 space-y-1">
                  <div>Saved: {formatIST(item.created_at)} · Attempts: {item.retry_count || 0}</div>
                  {item.last_attempt_at && <div>Last attempt: {formatIST(item.last_attempt_at)}</div>}
                  {item.rejected_reason && (
                    <div className="text-[#B42318] font-medium">
                      Validation rejection (skipped in auto-retry): {item.rejected_reason}
                    </div>
                  )}
                  {!item.rejected_reason && item.last_error && (
                    <div className="text-amber-950">Failure reason: {item.last_error}</div>
                  )}
                  {isLocked && !isRejected && (
                    <div className="text-slate-600">
                      Payload locked to original receipt key while delivery outcome is unconfirmed.
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap gap-2 pt-1">
                  {!isRejected && (
                    <button
                      type="button"
                      className="primary text-sm"
                      disabled={isRetrying || !online}
                      onClick={() => onRetryOne(item.idempotency_key)}
                    >
                      {isRetrying ? "Sending…" : "Retry"}
                    </button>
                  )}
                  {!isLocked && !isRejected && (
                    <button
                      type="button"
                      className="text-sm inline-flex items-center gap-1"
                      onClick={() => onEditDraft(item, false)}
                    >
                      <Edit3 size={14} aria-hidden="true" />
                      <span>Edit draft</span>
                    </button>
                  )}
                  {isRejected && (
                    <button
                      type="button"
                      className="primary text-sm inline-flex items-center gap-1"
                      onClick={() => onEditDraft(item, true)}
                    >
                      <Edit3 size={14} aria-hidden="true" />
                      <span>Fix as new report</span>
                    </button>
                  )}
                  <button
                    type="button"
                    className="warn text-sm"
                    disabled={isRetrying}
                    onClick={() => setDiscardTarget(item)}
                  >
                    Discard
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(discardTarget)}
        title="Discard queued local report?"
        message={
          discardTarget && getDeliveryStatus(discardTarget) === "unconfirmed"
            ? "A prior network attempt may already have reached the server under this receipt key. Discarding deletes the local copy and cannot cancel a received request."
            : "This unsent local draft will be permanently removed from this browser."
        }
        confirmLabel="Discard report"
        destructive={true}
        onCancel={() => setDiscardTarget(null)}
        onConfirm={() => {
          if (!discardTarget) return;
          const t = discardTarget;
          setDiscardTarget(null);
          void onDiscardOne(t.idempotency_key);
        }}
      />
    </section>
  );
}
