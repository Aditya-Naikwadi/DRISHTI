import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Link2, Split } from "lucide-react";
import {
  ApiError,
  api,
  formatIST,
  type CitizenReportItem,
  type IncidentState,
  type TriageQueueItem,
} from "../client";
import { MapView } from "../map/MapView";
import { isValidWgs84Pair } from "../map/layerRegistry";
import { EmptyState, SourceBadge } from "../shared";
import { buildDuplicateComparison } from "./commandLogic";

export function CaseReviewView({
  state,
  unassigned,
  selectedCaseId,
  onSelectCaseId,
  refresh,
  onErr,
  onBackToTriage,
  onBackToOverview,
}: {
  state: IncidentState;
  unassigned: CitizenReportItem[];
  selectedCaseId: string;
  onSelectCaseId: (id: string) => void;
  refresh: () => Promise<void>;
  onErr: (msg: string) => void;
  onBackToTriage: () => void;
  onBackToOverview: () => void;
}) {
  const isExercise = state.incident.title.includes("[DEMO ONLY]") || state.incident.title.toLowerCase().includes("exercise");
  const triageItems = useMemo(() => {
    const tq = state.triage_queue;
    if (!tq) return [] as TriageQueueItem[];
    return [...tq.immediate_alerts, ...tq.unassessed.items, ...tq.reviewed.items];
  }, [state.triage_queue]);

  const allFlatReports = useMemo(() => [...unassigned, ...state.reports], [state.reports, unassigned]);

  const selectedTriage = useMemo(
    () => triageItems.find((i) => i.id === selectedCaseId) || triageItems[0] || null,
    [selectedCaseId, triageItems],
  );
  const selectedRaw = useMemo(
    () => allFlatReports.find((r) => r.id === (selectedTriage?.id || selectedCaseId)) || allFlatReports[0] || null,
    [allFlatReports, selectedCaseId, selectedTriage?.id],
  );

  const activeId = selectedTriage?.id || selectedRaw?.id || "";
  const activeVersion = selectedTriage?.version ?? selectedRaw?.version ?? 1;
  const activeMessage = selectedTriage?.message ?? selectedRaw?.message ?? "";
  const activeTranslation = selectedTriage?.translated_text || null;
  const activeDanger = selectedTriage?.danger_reported ?? selectedRaw?.danger_reported ?? false;
  const activeHelpType = selectedTriage?.help_type ?? selectedRaw?.help_type ?? "other";
  const activeLang = selectedTriage?.source_language || "unknown";
  const activeChannel = selectedTriage?.submission_channel || "citizen_web";
  const activeReceivedAt = selectedTriage?.received_at || selectedRaw?.received_at || null;
  const activeObservedAt = selectedTriage?.onset_at || selectedRaw?.observed_at || null;
  const activeLocMode = selectedTriage?.location_mode || selectedRaw?.location_mode || "unknown";
  const activeLandmark = selectedTriage?.landmark || selectedRaw?.landmark || null;
  const activeLat = selectedTriage?.latitude ?? selectedRaw?.latitude ?? null;
  const activeLon = selectedTriage?.longitude ?? selectedRaw?.longitude ?? null;
  const activeAcc = selectedTriage?.accuracy_m ?? selectedRaw?.accuracy_m ?? null;
  const activeAiLabel = selectedTriage?.ai_label ?? selectedRaw?.ai_label ?? null;
  const activeAiConf = selectedTriage?.ai_confidence ?? selectedRaw?.ai_confidence ?? null;
  const activeDuplicates = selectedTriage?.duplicate_suggestions || selectedRaw?.duplicate_suggestions || [];

  const [priorityChoice, setPriorityChoice] = useState<"critical" | "high" | "medium" | "low">("high");
  const [rationale, setRationale] = useState("Verified citizen intake details in Command review");
  const [linkMissionId, setLinkMissionId] = useState("");
  const [busy, setBusy] = useState(false);
  const [receipt, setReceipt] = useState<{
    action: string;
    reportId: string;
    status: string;
    priority?: string | null;
    version: number;
    at: string;
    note?: string;
  } | null>(null);
  const [conflictMsg, setConflictMsg] = useState("");

  useEffect(() => {
    setConflictMsg("");
    if (activeDanger) setPriorityChoice("critical");
  }, [activeId, activeDanger]);

  const exerciseMissions = useMemo(
    () =>
      isExercise
        ? state.missions.filter((m) =>
            m.title.toLowerCase().includes("school") ||
            m.title.toLowerCase().includes("mill") ||
            m.location_name.toLowerCase().includes("school") ||
            m.location_name.toLowerCase().includes("mill"),
          )
        : [],
    [isExercise, state.missions],
  );

  const hasValidCoords = isValidWgs84Pair(activeLon, activeLat);

  async function executeWithVersionGuard(actionLabel: string, fn: () => Promise<Record<string, unknown>>) {
    setBusy(true);
    setConflictMsg("");
    onErr("");
    try {
      const res = await fn();
      setReceipt({
        action: actionLabel,
        reportId: activeId,
        status: String(res.status || res.link_status || "updated"),
        priority: res.confirmed_priority ? String(res.confirmed_priority) : undefined,
        version: Number(res.version || activeVersion + 1),
        at: new Date().toISOString(),
        note: res.link_status ? "Group link recorded without creating an assignment." : "Review saved without creating an assignment.",
      });
      await refresh();
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 409) {
        setConflictMsg("Revision conflict (HTTP 409): This report was updated elsewhere. Refreshed queue; review changes before submitting.");
        await refresh();
      } else {
        onErr(ex instanceof Error ? ex.message : "Case decision failed");
      }
    } finally {
      setBusy(false);
    }
  }

  if (!activeId) {
    return (
      <EmptyState
        title="No citizen case loaded"
        detail="Select a report from the Rescue Triage Queue or Command intake ledger to inspect original text, provenance, and duplicate suggestions."
        actionLabel="Open Triage Queue"
        onAction={onBackToTriage}
      />
    );
  }

  return (
    <div className="space-y-4">
      <section className="panel space-y-3">
        <div className="row">
          <div>
            <h2>Case review &amp; duplicate verification</h2>
            <small className="text-slate-600">
              Reviewing record <strong>{activeId}</strong> (rev {activeVersion}) · Reviewing alone never creates a mission or dispatches a crew.
            </small>
          </div>
          <div className="flex flex-wrap gap-2">
            {allFlatReports.length > 1 && (
              <select
                aria-label="Switch case"
                value={activeId}
                onChange={(e) => onSelectCaseId(e.target.value)}
                className="w-auto min-w-[200px] text-xs"
              >
                {allFlatReports.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.help_type} · {r.landmark || r.id.slice(0, 8)} ({r.status})
                  </option>
                ))}
              </select>
            )}
            <button type="button" className="text-xs min-h-[40px]" onClick={onBackToTriage}>
              Back to Triage
            </button>
            <button type="button" className="text-xs min-h-[40px]" onClick={onBackToOverview}>
              Overview
            </button>
          </div>
        </div>

        {conflictMsg && (
          <div role="alert" className="rounded-xl border-2 border-[#B42318] bg-rose-50 p-3 text-xs text-[#B42318] font-semibold">
            {conflictMsg}
          </div>
        )}

        {receipt && (
          <div role="status" className="rounded-xl border border-[#006B60] bg-[#E6F2F0] p-3 text-xs space-y-1 text-[#122F40]">
            <div className="flex items-center gap-1.5 font-bold text-[#006B60]">
              <CheckCircle2 size={15} aria-hidden="true" />
              Decision receipt recorded · {receipt.action}
            </div>
            <div>
              Record: <strong>{receipt.reportId}</strong> · Status: <strong>{receipt.status}</strong>
              {receipt.priority ? ` · Priority: ${receipt.priority}` : ""} · New revision: <strong>rev {receipt.version}</strong> · {formatIST(receipt.at)}
            </div>
            {receipt.note && <div className="text-slate-700">{receipt.note}</div>}
          </div>
        )}

        {/* 1. Original Citizen Message FIRST + Separate Labelled Translation */}
        <div className="rounded-xl border-2 border-[#122F40] bg-white p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <strong className="uppercase tracking-wide text-[#122F40]">Original Citizen Message ({activeLang})</strong>
            {activeDanger && (
              <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2.5 py-0.5 text-xs font-bold text-[#B42318]">
                <AlertTriangle size={13} aria-hidden="true" /> IMMEDIATE DANGER REPORTED
              </span>
            )}
          </div>
          <p className="text-base font-medium text-[#122F40] m-0 break-words">{activeMessage}</p>
          {activeTranslation && (
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-xs text-slate-800">
              <strong>Separate translation ({selectedTriage?.translation_source || "provided"}):</strong> {activeTranslation}
            </div>
          )}
        </div>

        {/* 2. Separate Reported / Model Suggestion / Verified Fields */}
        <div className="grid md:grid-cols-3 gap-3 text-xs">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5">
            <div className="row">
              <strong>Reported (Citizen Input)</strong>
              <SourceBadge kind="reported" />
            </div>
            <div>Help type: <strong className="capitalize">{activeHelpType.replace("_", " ")}</strong></div>
            <div>Danger flag: <strong>{activeDanger ? "Reported yes" : "Not checked"}</strong></div>
            <div>Channel: {activeChannel}</div>
            <div>Submitted (IST): {formatIST(activeReceivedAt)}</div>
            <div>Observed (IST): {activeObservedAt ? formatIST(activeObservedAt) : "Not stated"}</div>
            <div>
              Location: {activeLocMode}
              {activeLandmark ? ` · ${activeLandmark}` : ""}
              {activeAcc != null ? ` (±${activeAcc} m)` : ""}
            </div>
            {selectedTriage?.evidence_status?.missing_info?.length ? (
              <div className="text-amber-950">Uncertainty / gaps: {selectedTriage.evidence_status.missing_info.join(", ")}</div>
            ) : null}
          </div>

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5">
            <div className="row">
              <strong>Model Suggestion (Advisory)</strong>
              <SourceBadge kind={activeAiLabel ? "derived" : "unavailable"} label={activeAiLabel ? "Advisory only" : "Unavailable"} />
            </div>
            <div>Suggested category: <strong>{activeAiLabel || "Model unavailable"}</strong></div>
            <div>Score: {activeAiConf != null ? `${Math.round(activeAiConf * 100)}%` : "—"}</div>
            <div className="text-slate-600">
              Advisory only. Never sets priority automatically, alters danger flags, or approves missions.
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5">
            <div className="row">
              <strong>Verified (Human Decisions)</strong>
              <SourceBadge
                kind={selectedTriage?.confirmed_rescue_priority?.reviewed_at ? "verified" : "unavailable"}
                label={selectedTriage?.confirmed_rescue_priority?.reviewed_at ? "Reviewed" : "Pending review"}
              />
            </div>
            <div>Current status: <strong>{selectedTriage?.status || selectedRaw?.status}</strong></div>
            <div>Confirmed priority: <strong>{selectedTriage?.confirmed_rescue_priority?.label || selectedRaw?.human_label || "Unreviewed"}</strong></div>
            <div>Reviewed at: {selectedTriage?.confirmed_rescue_priority?.reviewed_at ? formatIST(selectedTriage.confirmed_rescue_priority.reviewed_at) : "Not yet reviewed"}</div>
            <div>Reason: {selectedTriage?.confirmed_rescue_priority?.reason || selectedRaw?.review_rationale || "—"}</div>
          </div>
        </div>
      </section>

      {/* 3. Coordinate-Gated Map Evidence */}
      <section className="panel space-y-2">
        <h3>Map evidence</h3>
        {!hasValidCoords ? (
          <div className="notice text-xs">
            Map snippet omitted: this report has no permitted matching WGS84 coordinates ({activeLocMode}). Landmark details remain above without guessing a coordinate.
          </div>
        ) : (
          <MapView
            viewport={{ lat: Number(activeLat), lon: Number(activeLon), zoom: 14 }}
            incident={state.incident}
            incidentId={state.incident.id}
            role="command"
            mode={isExercise ? "exercise" : "live"}
            pin={{ lat: Number(activeLat), lon: Number(activeLon) }}
            heightClass="h-[260px]"
            compact={true}
            title="Case coordinate evidence map"
          />
        )}
      </section>

      {/* 4. Possible Duplicate Comparison */}
      {activeDuplicates.length > 0 && (
        <section className="panel space-y-3">
          <div>
            <h3>Possible duplicate comparison ({activeDuplicates.length})</h3>
            <p className="text-xs text-slate-600 m-0">
              Linking records shares mission status updates where linked. Individual citizen reports are never auto-merged or deleted, and exercise group sizes do not increase automatically.
            </p>
          </div>
          {activeDuplicates.map((sug) => {
            const cand = allFlatReports.find((r) => r.id === sug.report_id);
            const diff = buildDuplicateComparison(selectedRaw || selectedTriage!, cand, sug);
            return (
              <div key={sug.report_id} className="rounded-xl border border-amber-300 bg-amber-50/50 p-3 space-y-2 text-xs">
                <div className="row">
                  <strong>Suggested match: {diff.candidateId}</strong>
                  <span className="chip">{diff.distanceLabel} · {diff.timeDeltaLabel}</span>
                </div>
                <div className="grid md:grid-cols-2 gap-2">
                  <div className="rounded-lg bg-white border border-slate-200 p-2">
                    <div className="font-semibold text-slate-600">Current original</div>
                    <div className="text-sm text-[#122F40]">{activeMessage}</div>
                  </div>
                  <div className="rounded-lg bg-white border border-slate-200 p-2">
                    <div className="font-semibold text-slate-600">Candidate original</div>
                    <div className="text-sm text-[#122F40]">{diff.candidateMessage}</div>
                  </div>
                </div>
                <div><strong>Why suggested:</strong> {diff.reason}</div>
                <ul className="list-disc pl-4 m-0 text-slate-700">
                  {diff.differences.map((d, i) => (
                    <li key={i}>{d}</li>
                  ))}
                </ul>
                <div className="flex flex-wrap gap-2 pt-1">
                  <button
                    type="button"
                    disabled={busy}
                    className="min-h-[38px] px-3 text-xs inline-flex items-center gap-1"
                    onClick={() =>
                      void executeWithVersionGuard("Keep separate", () =>
                        api(`reports/${activeId}/links`, {
                          body: {
                            incident_id: state.incident.id,
                            related_report_ids: [sug.report_id],
                            link_status: "rejected",
                            rationale: "Verified separate incidents by Command operator",
                          },
                        }),
                      )
                    }
                  >
                    <Split size={14} aria-hidden="true" />
                    Keep separate
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    className="primary min-h-[38px] px-3 text-xs inline-flex items-center gap-1"
                    onClick={() =>
                      void executeWithVersionGuard("Link as verified group", () =>
                        api(`reports/${activeId}/links`, {
                          body: {
                            incident_id: state.incident.id,
                            related_report_ids: [sug.report_id],
                            link_status: "confirmed",
                            rationale: sug.reason,
                          },
                        }),
                      )
                    }
                  >
                    <Link2 size={14} aria-hidden="true" />
                    Link reviewed group
                  </button>
                </div>
              </div>
            );
          })}
        </section>
      )}

      {/* 5. Human Review Decision Form + Exercise School / Mill Link */}
      <section className="panel space-y-3">
        <h3>Record human review decision</h3>
        <div className="grid sm:grid-cols-3 gap-3 text-xs">
          <label>
            Confirmed operational priority
            <select value={priorityChoice} onChange={(e) => setPriorityChoice(e.target.value as typeof priorityChoice)}>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
          </label>
          <label className="sm:col-span-2">
            Reviewer rationale (audited with actor ID &amp; timestamp)
            <input value={rationale} onChange={(e) => setRationale(e.target.value)} />
          </label>
        </div>

        <div className="flex flex-wrap gap-2 items-center">
          <button
            type="button"
            disabled={busy || !rationale.trim()}
            className="primary text-sm"
            onClick={() =>
              void executeWithVersionGuard("Mark reviewed", () =>
                api(`reports/${activeId}/review`, {
                  body: {
                    incident_id: state.incident.id,
                    confirmed_priority: priorityChoice,
                    expected_version: activeVersion,
                    rationale: rationale.trim(),
                    status: "reviewed",
                  },
                }),
              )
            }
          >
            Mark reviewed
          </button>

          {isExercise && exerciseMissions.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 border-l border-slate-200 pl-3">
              <select
                aria-label="Exercise mission to link"
                value={linkMissionId || exerciseMissions[0].id}
                onChange={(e) => setLinkMissionId(e.target.value)}
                className="w-auto text-xs min-h-[40px]"
              >
                {exerciseMissions.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.title} ({m.location_name})
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={busy}
                className="text-xs min-h-[40px]"
                onClick={() => {
                  const mid = linkMissionId || exerciseMissions[0].id;
                  void executeWithVersionGuard("Link to Exercise Mission", () =>
                    api(`missions/${mid}/link-report`, {
                      body: {
                        report_id: activeId,
                        link_type: "primary",
                        rationale: "Linked during exercise check; status shared without altering group headcount.",
                      },
                    }),
                  );
                }}
              >
                Link to School / Mill (Exercise)
              </button>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
