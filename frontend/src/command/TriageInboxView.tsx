import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Check, Search } from "lucide-react";
import {
  api,
  type CitizenReportItem,
  type TriageQueueItem,
  type TriageQueuePayload,
} from "../client";
import {
  filterAndSortTriageItems,
  formatDurationCompact,
  isUncertainLocation,
  type TriageFilterOptions,
} from "./commandLogic";

export function TriageInboxView({
  incidentId,
  initialQueue,
  incidentReports,
  unassignedReports,
  selectedCaseId,
  filters,
  onFiltersChange,
  onOpenCase,
  onChanged,
  onErr,
  onBackToOverview,
}: {
  incidentId: string;
  initialQueue?: TriageQueuePayload | null;
  incidentReports: CitizenReportItem[];
  unassignedReports: CitizenReportItem[];
  selectedCaseId: string;
  filters: TriageFilterOptions;
  onFiltersChange: (next: TriageFilterOptions) => void;
  onOpenCase: (reportId: string) => void;
  onChanged: () => Promise<void>;
  onErr: (msg: string) => void;
  onBackToOverview: () => void;
}) {
  const [queue, setQueue] = useState<TriageQueuePayload | null>(initialQueue || null);
  const [loading, setLoading] = useState(false);
  const listScrollRef = useRef<HTMLDivElement | null>(null);
  const savedScrollTopRef = useRef(0);

  const loadQueue = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api<TriageQueuePayload>(`incidents/${encodeURIComponent(incidentId)}/queue?limit=200`);
      setQueue(res);
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Failed to load triage queue");
    } finally {
      setLoading(false);
    }
  }, [incidentId, onErr]);

  useEffect(() => {
    void loadQueue();
  }, [loadQueue]);

  useEffect(() => {
    if (initialQueue && !queue) setQueue(initialQueue);
  }, [initialQueue, queue]);

  // Restore scroll position after queue refresh so rows never jump under active clicks
  useEffect(() => {
    if (listScrollRef.current && savedScrollTopRef.current > 0) {
      listScrollRef.current.scrollTop = savedScrollTopRef.current;
    }
  }, [queue]);

  const combinedItems = useMemo<TriageQueueItem[]>(() => {
    if (queue) {
      const byId = new Map<string, TriageQueueItem>();
      for (const it of [...queue.immediate_alerts, ...queue.unassessed.items, ...queue.reviewed.items]) {
        if (!byId.has(it.id)) byId.set(it.id, it);
      }
      return Array.from(byId.values());
    }
    return [...unassignedReports, ...incidentReports].map((r) => ({
      id: r.id,
      incident_id: r.incident_id,
      help_type: r.help_type,
      additional_needs: [],
      message: r.message,
      source_language: "unknown",
      submission_channel: "web",
      headcount: r.headcount,
      danger_reported: r.danger_reported,
      location_mode: r.location_mode,
      landmark: r.landmark,
      latitude: r.latitude,
      longitude: r.longitude,
      accuracy_m: r.accuracy_m,
      onset_at: r.observed_at,
      status: r.status,
      received_at: r.received_at,
      waiting_started_at: r.received_at,
      waiting_seconds: Math.max(0, Math.round((Date.now() - Date.parse(r.received_at)) / 1000)),
      reopened_count: 0,
      is_overdue: false,
      overdue_status: "normal",
      ai_label: r.ai_label,
      ai_confidence: r.ai_confidence,
      version: r.version,
      queue_reason: r.danger_reported ? "Immediate danger reported" : "Pending review",
      duplicate_suggestions: r.duplicate_suggestions,
      attention_required: { flag: r.danger_reported, reason: r.danger_reported ? "Immediate danger reported" : "Standard", acknowledged: false },
      confirmed_rescue_priority: { label: r.human_label || "Unreviewed", second_review_required: false },
      evidence_status: { state: r.status, missing_info: r.latitude == null ? ["coordinates"] : [], corroborating_count: 0, classification: "reported" },
      operational_feasibility: { status: "Pending mission check", missing_checks: [] },
    }));
  }, [incidentReports, queue, unassignedReports]);

  const totalReturned = combinedItems.length;
  const serverTotal = (queue?.unassessed.total ?? 0) + (queue?.reviewed.total ?? 0);
  const isCapped = serverTotal > totalReturned || totalReturned >= 50;

  const countsInView = useMemo(() => {
    const unreviewed = combinedItems.filter((it) => !it.confirmed_rescue_priority.reviewed_at).length;
    const immediateDanger = combinedItems.filter((it) => it.danger_reported && it.status !== "resolved").length;
    const uncertainLoc = combinedItems.filter((it) => isUncertainLocation(it)).length;
    const waitingVerification = combinedItems.filter(
      (it) => it.evidence_status.missing_info.length > 0 || it.status === "received" || it.status === "submitted",
    ).length;
    return { unreviewed, immediateDanger, uncertainLoc, waitingVerification };
  }, [combinedItems]);

  const visibleRows = useMemo(
    () => filterAndSortTriageItems(combinedItems, filters),
    [combinedItems, filters],
  );

  const activeFilterTags = [
    filters.dangerOnly ? "Danger only" : "",
    filters.unreviewedOnly ? "Unreviewed only" : "",
    filters.uncertainLocationOnly ? "Location uncertain" : "",
    filters.search.trim() ? `Query: "${filters.search.trim()}"` : "",
  ].filter(Boolean);

  return (
    <div className="space-y-4">
      <section className="panel space-y-4">
        <div className="row">
          <div>
            <h2>Rescue triage dashboard</h2>
            <p className="text-sm text-slate-600 m-0">
              Operational review inbox (not clinical triage). Unknown location, missing translation, or connectivity never lowers citizen danger priority.
            </p>
          </div>
          <div className="flex gap-2">
            <button type="button" className="text-sm" onClick={() => void loadQueue()}>
              {loading ? "Refreshing…" : "Refresh queue"}
            </button>
            <button type="button" className="text-sm" onClick={onBackToOverview}>
              Back to Command overview
            </button>
          </div>
        </div>

        {/* 4 Summary Counts Labeled Explicitly "in view" */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <span className="text-slate-600 block">Unreviewed ({isCapped ? "in view" : "loaded"})</span>
            <strong className="text-xl text-[#122F40]">{countsInView.unreviewed}</strong>
          </div>
          <div className="rounded-xl border border-rose-300 bg-rose-50 p-3">
            <span className="text-[#B42318] font-medium block">Immediate danger reported ({isCapped ? "in view" : "loaded"})</span>
            <strong className="text-xl text-[#B42318]">{countsInView.immediateDanger}</strong>
          </div>
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3">
            <span className="text-amber-950 font-medium block">Location uncertain ({isCapped ? "in view" : "loaded"})</span>
            <strong className="text-xl text-[#122F40]">{countsInView.uncertainLoc}</strong>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <span className="text-slate-600 block">Waiting verification ({isCapped ? "in view" : "loaded"})</span>
            <strong className="text-xl text-[#122F40]">{countsInView.waitingVerification}</strong>
          </div>
        </div>

        {isCapped && (
          <div className="text-xs text-slate-600">
            Counts reflect the loaded triage slice ({totalReturned} rows in view{serverTotal > totalReturned ? ` of ${serverTotal}` : ""}; endpoint samples up to 200 reports), not a guaranteed global incident total.
          </div>
        )}

        {/* Search, Filter & Deliberate Secondary Sort Controls */}
        <div className="grid md:grid-cols-12 gap-3 items-end">
          <label className="md:col-span-5 text-xs">
            <span>Search triage inbox</span>
            <div className="flex items-center gap-2">
              <Search size={15} className="text-slate-500 shrink-0" aria-hidden="true" />
              <input
                value={filters.search}
                onChange={(e) => onFiltersChange({ ...filters, search: e.target.value })}
                placeholder="Search message, translation, landmark, need…"
              />
            </div>
          </label>

          <label className="md:col-span-3 text-xs">
            <span>Ordering</span>
            <select
              value={filters.sortMode}
              onChange={(e) => onFiltersChange({ ...filters, sortMode: e.target.value as TriageFilterOptions["sortMode"] })}
            >
              <option value="official">Official triage order</option>
              <option value="waiting_longest">Secondary: Waiting longest</option>
              <option value="urgent_first">Secondary: Danger reported first</option>
            </select>
          </label>

          <div className="md:col-span-4 flex flex-wrap gap-1.5" role="group" aria-label="Triage filters">
            <button
              type="button"
              aria-pressed={filters.dangerOnly}
              className={`min-h-[40px] px-2.5 text-xs ${filters.dangerOnly ? "primary" : ""}`}
              onClick={() => onFiltersChange({ ...filters, dangerOnly: !filters.dangerOnly })}
            >
              Danger only
            </button>
            <button
              type="button"
              aria-pressed={filters.unreviewedOnly}
              className={`min-h-[40px] px-2.5 text-xs ${filters.unreviewedOnly ? "primary" : ""}`}
              onClick={() => onFiltersChange({ ...filters, unreviewedOnly: !filters.unreviewedOnly })}
            >
              Unreviewed
            </button>
            <button
              type="button"
              aria-pressed={filters.uncertainLocationOnly}
              className={`min-h-[40px] px-2.5 text-xs ${filters.uncertainLocationOnly ? "primary" : ""}`}
              onClick={() => onFiltersChange({ ...filters, uncertainLocationOnly: !filters.uncertainLocationOnly })}
            >
              Uncertain location
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <label className="inline-flex items-center gap-2 font-normal">
            <input
              type="checkbox"
              checked={filters.keepUrgentDiscoverable}
              onChange={(e) => onFiltersChange({ ...filters, keepUrgentDiscoverable: e.target.checked })}
            />
            <span>Keep urgent unreviewed reports discoverable when filtering</span>
          </label>
          {activeFilterTags.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-semibold text-amber-900">Active filters: {activeFilterTags.join(" · ")}</span>
              <button
                type="button"
                className="min-h-[32px] px-2 text-xs"
                onClick={() =>
                  onFiltersChange({
                    search: "",
                    dangerOnly: false,
                    unreviewedOnly: false,
                    uncertainLocationOnly: false,
                    keepUrgentDiscoverable: true,
                    sortMode: "official",
                  })
                }
              >
                Reset
              </button>
            </div>
          )}
        </div>

        {/* Dense Accessible Inbox */}
        <div
          ref={listScrollRef}
          onScroll={(e) => {
            savedScrollTopRef.current = e.currentTarget.scrollTop;
          }}
          className="space-y-2 max-h-[620px] overflow-y-auto"
          role="list"
          aria-label="Triage queue items"
        >
          {visibleRows.length === 0 ? (
            <div className="notice text-sm">No reports match the active triage filters.</div>
          ) : (
            visibleRows.map((item) => {
              const uncertainLoc = isUncertainLocation(item);
              const urgencyWord = item.danger_reported
                ? "Immediate danger"
                : item.confirmed_rescue_priority.priority
                  ? item.confirmed_rescue_priority.priority
                  : "Unrated";
              const isSel = item.id === selectedCaseId;

              return (
                <article
                  key={item.id}
                  className={`rounded-xl border p-3 transition-colors ${
                    isSel
                      ? "border-[#006B60] bg-[#E6F2F0]"
                      : item.danger_reported
                        ? "border-rose-300 bg-rose-50/40"
                        : "border-slate-200 bg-white"
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <button
                      type="button"
                      onClick={() => onOpenCase(item.id)}
                      className="flex-1 text-left border-0 bg-transparent p-0 hover:bg-transparent min-h-[44px] space-y-1.5"
                    >
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span
                          className={`px-2 py-0.5 rounded-full font-bold uppercase ${
                            item.danger_reported ? "bg-rose-100 text-[#B42318]" : "bg-slate-100 text-[#122F40]"
                          }`}
                        >
                          {urgencyWord}
                        </span>
                        <strong className="text-sm text-[#122F40] capitalize">{item.help_type.replace("_", " ")}</strong>
                        {item.danger_reported && (
                          <span className="inline-flex items-center gap-1 text-[#B42318] font-bold">
                            <AlertTriangle size={13} aria-hidden="true" /> Danger flagged
                          </span>
                        )}
                        <span className="chip">Wait: {formatDurationCompact(item.waiting_seconds)}</span>
                        <span className="chip">
                          {uncertainLoc ? "Location uncertain" : `${item.location_mode}${item.accuracy_m != null ? ` ±${item.accuracy_m}m` : ""}`}
                        </span>
                      </div>

                      <p className="text-sm text-[#122F40] m-0 break-words">{item.message}</p>

                      <div className="grid sm:grid-cols-4 gap-2 text-xs text-slate-600">
                        <div>
                          <strong>Evidence:</strong> {item.evidence_status.classification} ({item.ai_label ? `Model suggestion: ${item.ai_label}` : "Model unavailable"})
                        </div>
                        <div>
                          <strong>Access:</strong> {item.operational_feasibility.status}
                        </div>
                        <div>
                          <strong>Location:</strong> {item.landmark || (item.latitude != null ? "Pinned coordinates" : "Missing")}
                        </div>
                        <div>
                          <strong>Responsible team:</strong> {item.operational_feasibility.escalated_owner_id || "Unassigned"}
                        </div>
                      </div>
                    </button>

                    <div className="flex flex-col gap-1.5 shrink-0">
                      {!item.acknowledged_at && (
                        <button
                          type="button"
                          className="min-h-[36px] px-2.5 text-xs inline-flex items-center gap-1"
                          onClick={() =>
                            void api(`reports/${item.id}/acknowledge`, {
                              body: { expected_version: item.version, notes: "Acknowledged from Triage Inbox" },
                            })
                              .then(() => Promise.all([loadQueue(), onChanged()]))
                              .catch((ex) => onErr(ex instanceof Error ? ex.message : "Acknowledge failed"))
                          }
                        >
                          <Check size={13} aria-hidden="true" /> Ack
                        </button>
                      )}
                      <button type="button" className="primary min-h-[36px] px-2.5 text-xs" onClick={() => onOpenCase(item.id)}>
                        Review case
                      </button>
                    </div>
                  </div>
                </article>
              );
            })
          )}
        </div>
      </section>
    </div>
  );
}
