import { useCallback, useEffect, useMemo, useState } from "react";
import { api, formatIST, getAuthToken } from "../client";
import { MapView } from "./MapView";
import { isValidWgs84Pair, type LayerId } from "./layerRegistry";

type EvidenceSourceDetail = {
  available: boolean;
  supports?: boolean;
  contradicts?: boolean;
  detail: string;
  observed_at?: string | null;
  detected_language?: string;
  emergency_types?: string[];
  negations_detected?: string[];
  uncertainty_flags?: string[];
  nearby_count?: number;
  possible_duplicate?: boolean;
};

type SosCard = {
  report_id: string;
  incident_id: string;
  status: string;
  original_message: string;
  help_type: string;
  headcount: number | null;
  danger_reported: boolean;
  landmark: string | null;
  latitude: number | null;
  longitude: number | null;
  location_mode: string | null;
  observed_at: string;
  received_at: string;
  offline_queued?: boolean;
  low_bandwidth?: boolean;
  client_queued_at?: string | null;
  has_audio?: boolean;
  audio?: {
    id: string;
    mime_type: string;
    byte_size: number;
    duration_s: number | null;
    url: string;
  } | null;
  detected_language: string;
  extracted: {
    original_message: string;
    detected_language: string;
    emergency_types: string[];
    negations_detected: string[];
    assistance_requirements: string[];
    reported_location: string | null;
    urgency: string;
    urgency_indicators: string[];
    uncertainty_flags: string[];
    extracted_timestamps: string[];
  };
  verification_category:
    | "confirmed_by_responder"
    | "supported_by_multiple_sources"
    | "unverified"
    | "conflicting_evidence"
    | "insufficient_information";
  verification_label: string;
  urgency: "critical" | "high" | "medium" | "low";
  possible_duplicate: boolean;
  duplicate_of_report_id: string | null;
  duplicate_cluster_id: string | null;
  duplicate_candidates: Array<{ report_id: string; distance_m: number | null; summary: string }>;
  nearby_report_ids: string[];
  evidence_sources: Record<string, EvidenceSourceDetail>;
  explanation_text: string;
  confidence_pct: null;
  responder_confirmed: boolean;
  responder_notes: string | null;
  responder_confirmed_at: string | null;
  human_review_status: string;
  review_rationale: string | null;
};

type SosPayload = {
  incident_id: string;
  urgent_queue: SosCard[];
  all_reports: SosCard[];
  timeline: Array<{
    id: string;
    report_id: string;
    event_type: string;
    previous_category: string | null;
    new_category: string | null;
    actor_role: string | null;
    details: Record<string, unknown>;
    created_at: string;
  }>;
  source_availability: {
    satellite: string;
    weather: string;
  };
  summary: {
    total: number;
    urgent_count: number;
    confirmed_by_responder: number;
    supported_by_multiple_sources: number;
    unverified: number;
    conflicting_evidence: number;
    insufficient_information: number;
    possible_duplicate: number;
  };
};

const CAT_BADGE: Record<string, string> = {
  confirmed_by_responder: "bg-emerald-100 text-emerald-900 border border-emerald-300",
  supported_by_multiple_sources: "bg-sky-100 text-sky-900 border border-sky-300",
  unverified: "bg-amber-100 text-amber-950 border border-amber-300",
  conflicting_evidence: "bg-rose-100 text-rose-900 border border-rose-300",
  insufficient_information: "bg-slate-100 text-slate-800 border border-slate-300",
};

const CAT_HEX: Record<string, string> = {
  confirmed_by_responder: "#059669",
  supported_by_multiple_sources: "#0284c7",
  unverified: "#d97706",
  conflicting_evidence: "#dc2626",
  insufficient_information: "#64748b",
};

function CitizenAudioPlayer({ reportId, durationS, byteSize }: { reportId: string; durationS?: number | null; byteSize?: number }) {
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    const token = getAuthToken();
    fetch(`/api/reports/${encodeURIComponent(reportId)}/audio`, {
      credentials: "same-origin",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((res) => {
        if (!res.ok) throw new Error(`Audio unavailable (${res.status})`);
        return res.blob();
      })
      .then((blob) => {
        if (!active) return;
        objUrl = URL.createObjectURL(blob);
        setAudioUrl(objUrl);
      })
      .catch((ex) => {
        if (active) setErr(ex instanceof Error ? ex.message : "Audio failed to load");
      });
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [reportId]);

  return (
    <div className="bg-sky-50 border border-sky-200 rounded p-2 space-y-1">
      <div className="font-semibold text-sky-950">
        Citizen Voice Attachment {durationS ? `(${durationS.toFixed(1)}s)` : ""} {byteSize ? `· ${(byteSize / 1024).toFixed(1)} KB` : ""}
      </div>
      {err && <div className="text-rose-700">{err}</div>}
      {audioUrl ? <audio controls className="w-full h-8" src={audioUrl} /> : !err && <div className="text-slate-600">Loading voice clip…</div>}
    </div>
  );
}

function SosLocationPlot({
  reports,
  selectedId,
  onSelect,
}: {
  reports: SosCard[];
  selectedId: string;
  onSelect: (id: string) => void;
}) {
  const located = reports.filter((r) => r.latitude != null && r.longitude != null);
  const minX = located.length ? Math.min(...located.map((r) => Number(r.longitude))) - 0.01 : 73.11;
  const maxX = located.length ? Math.max(...located.map((r) => Number(r.longitude))) + 0.01 : 73.22;
  const minY = located.length ? Math.min(...located.map((r) => Number(r.latitude))) - 0.01 : 19.22;
  const maxY = located.length ? Math.max(...located.map((r) => Number(r.latitude))) + 0.01 : 19.30;
  const W = 640;
  const H = 240;
  const px = (lon: number) => 30 + ((lon - minX) / Math.max(1e-6, maxX - minX)) * (W - 60);
  const py = (lat: number) => H - 30 - ((lat - minY) / Math.max(1e-6, maxY - minY)) * (H - 60);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-[240px] bg-slate-50 rounded-xl border border-slate-200" role="img" aria-label="Emergency SOS spatial verification plot">
      <rect x={0} y={0} width={W} height={H} fill="#f8fafc" />
      <text x={14} y={20} fontSize="11" fill="#475569" fontWeight="600">
        SOS Verification Location Plot (Lon/Lat) · No confidence % fabricated
      </text>
      {located.map((r) => {
        const cx = px(Number(r.longitude));
        const cy = py(Number(r.latitude));
        const sel = r.report_id === selectedId;
        return (
          <g key={r.report_id} className="cursor-pointer" onClick={() => onSelect(r.report_id)}>
            <circle cx={cx} cy={cy} r={sel ? 10 : 7.5} fill={CAT_HEX[r.verification_category] || "#64748b"} stroke="#ffffff" strokeWidth={2} />
            {r.possible_duplicate && <circle cx={cx} cy={cy} r={13} fill="none" stroke="#9333ea" strokeWidth={1.5} strokeDasharray="3 2" />}
            <text x={cx + 11} y={cy + 3} fontSize="10" fontWeight="700" fill="#0f172a">
              {r.landmark || r.report_id} ({r.urgency})
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function SosVerificationPanel({
  incidentId,
  incidentCenter,
  live = false,
  syncSeq = 0,
  refresh,
  onSelectIncident,
  onErr,
}: {
  incidentId: string;
  incidentCenter: { lat: number; lon: number; zoom: number };
  live?: boolean;
  syncSeq?: number;
  refresh: () => Promise<void>;
  onSelectIncident?: (incId: string) => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [data, setData] = useState<SosPayload | null>(null);
  const [selectedId, setSelectedId] = useState<string>("");
  const [filterCat, setFilterCat] = useState<string>("");
  const [busy, setBusy] = useState(false);

  // Submission form state (EN/HI/MR/Hinglish/Mixed)
  const [msg, setMsg] = useState("");
  const [landmark, setLandmark] = useState("");
  const [lat, setLat] = useState(String(incidentCenter.lat));
  const [lon, setLon] = useState(String(incidentCenter.lon));
  const [noLoc, setNoLoc] = useState(false);
  const [headcount, setHeadcount] = useState("");
  const [danger, setDanger] = useState(true);
  const [reviewNote, setReviewNote] = useState("");

  const loadSos = useCallback(async () => {
    try {
      const res = await api<SosPayload>(`drishti/incidents/${incidentId}/sos`);
      setData(res);
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Failed to load SOS verifications");
    }
  }, [incidentId, onErr]);

  useEffect(() => {
    void loadSos();
  }, [loadSos, syncSeq]);

  useEffect(() => {
    if (live) return;
    let active = true;
    const timer = window.setInterval(() => {
      if (active && document.visibilityState === "visible" && navigator.onLine) void loadSos();
    }, 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [live, loadSos]);

  async function runAction(fn: () => Promise<unknown>) {
    setBusy(true);
    onErr("");
    try {
      await fn();
      await loadSos();
      await refresh();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "SOS action failed");
    } finally {
      setBusy(false);
    }
  }

  const allReports = data?.all_reports || [];
  const filteredReports = filterCat
    ? filterCat === "possible_duplicate"
      ? allReports.filter((r) => r.possible_duplicate)
      : allReports.filter((r) => r.verification_category === filterCat)
    : allReports;

  const selected =
    allReports.find((r) => r.report_id === selectedId) ||
    data?.urgent_queue[0] ||
    allReports[0] ||
    null;

  const sosExtraLayers = useMemo<Partial<Record<LayerId, GeoJSON.FeatureCollection>>>(() => {
    const features: GeoJSON.Feature[] = filteredReports
      .filter((r) => isValidWgs84Pair(r.longitude, r.latitude))
      .map((r) => ({
        type: "Feature",
        id: r.report_id,
        geometry: { type: "Point", coordinates: [Number(r.longitude), Number(r.latitude)] },
        properties: {
          id: r.report_id,
          title: r.landmark || r.report_id,
          landmark: r.landmark,
          status: `${r.verification_label} (${r.urgency})`,
          danger_reported: r.urgency === "critical" || r.urgency === "high",
          observed_at: r.observed_at || r.received_at,
          source: "Multi-source SOS intake",
          next_action: "Compare evidence sources and confirm review status",
        },
      }));
    return { reports: { type: "FeatureCollection", features } };
  }, [filteredReports]);

  return (
    <div className="space-y-4">
      <section className="panel space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2>Multi-Source Emergency SOS Verification</h2>
            <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-950 text-xs font-semibold border border-amber-300">
              Urgency separate from verification · Never marks SOS fake
            </span>
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  const res = await api<{ incident_id: string }>("drishti/exercise/sos/reset", { method: "POST" });
                  setSelectedId("");
                  setFilterCat("");
                  if (onSelectIncident) await onSelectIncident(res.incident_id);
                })
              }
            >
              Load Multilingual SOS Exercise
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void runAction(() => api(`drishti/incidents/${incidentId}/sos/reassess`, { method: "POST" }))}
            >
              Reassess All Sources
            </button>
          </div>
        </div>

        {data && (
          <div className="flex flex-wrap gap-2 text-xs">
            <span className="pill">Satellite layer: {data.source_availability.satellite}</span>
            <span className="pill">Weather API/IMD: {data.source_availability.weather}</span>
            <button type="button" className={!filterCat ? "primary" : ""} onClick={() => setFilterCat("")}>
              All SOS ({data.summary.total})
            </button>
            <button type="button" className={filterCat === "confirmed_by_responder" ? "primary" : ""} onClick={() => setFilterCat("confirmed_by_responder")}>
              Responder confirmed: {data.summary.confirmed_by_responder}
            </button>
            <button type="button" className={filterCat === "supported_by_multiple_sources" ? "primary" : ""} onClick={() => setFilterCat("supported_by_multiple_sources")}>
              Multi-source: {data.summary.supported_by_multiple_sources}
            </button>
            <button type="button" className={filterCat === "unverified" ? "primary" : ""} onClick={() => setFilterCat("unverified")}>
              Unverified: {data.summary.unverified}
            </button>
            <button type="button" className={filterCat === "conflicting_evidence" ? "primary" : ""} onClick={() => setFilterCat("conflicting_evidence")}>
              Conflicting: {data.summary.conflicting_evidence}
            </button>
            <button type="button" className={filterCat === "insufficient_information" ? "primary" : ""} onClick={() => setFilterCat("insufficient_information")}>
              Insufficient info: {data.summary.insufficient_information}
            </button>
            <button type="button" className={filterCat === "possible_duplicate" ? "primary" : ""} onClick={() => setFilterCat("possible_duplicate")}>
              Possible duplicate flag: {data.summary.possible_duplicate}
            </button>
          </div>
        )}
      </section>

      <section className="panel bg-rose-50/70 border-rose-300 space-y-2">
        <div className="row">
          <h2 className="text-rose-950">Always-Visible Urgent SOS Queue ({data?.urgent_queue.length || 0})</h2>
          <span className="text-xs text-rose-900">
            Visible even when imagery/weather fail, location is incomplete, conflicting, or duplicate
          </span>
        </div>
        {!data?.urgent_queue.length ? (
          <div className="text-xs text-slate-600">No urgent SOS reports in this incident yet.</div>
        ) : (
          <div className="grid md:grid-cols-2 gap-2">
            {data.urgent_queue.map((u) => (
              <button
                key={u.report_id}
                type="button"
                onClick={() => setSelectedId(u.report_id)}
                className={`text-left border rounded-lg p-2.5 text-xs bg-white space-y-1 ${selected?.report_id === u.report_id ? "border-rose-600 ring-1 ring-rose-500" : "border-rose-200"}`}
              >
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <strong>
                    [{u.urgency.toUpperCase()}] {u.landmark || "Location pending confirmation"} ({u.detected_language})
                  </strong>
                  <div className="flex flex-wrap gap-1">
                    <span className={`px-2 py-0.5 rounded-full font-semibold ${CAT_BADGE[u.verification_category]}`}>
                      {u.verification_label}
                    </span>
                    {u.possible_duplicate && (
                      <span className="px-2 py-0.5 rounded-full bg-purple-100 text-purple-900 border border-purple-300 font-semibold">
                        Possible duplicate
                      </span>
                    )}
                  </div>
                </div>
                <div className="text-slate-800">{u.original_message}</div>
              </button>
            ))}
          </div>
        )}
      </section>

      <div className="grid lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2 space-y-4">
          <MapView
            viewport={incidentCenter}
            incidentId={incidentId}
            role="command"
            mode="exercise"
            extraLayers={sosExtraLayers}
            heightClass="h-[280px]"
            compact={true}
            title="SOS verification GIS map"
            onSelectFeatureUid={(uid) => {
              const rawId = uid.split(":").slice(1).join(":");
              if (rawId) setSelectedId(rawId);
            }}
            schematicLabel="Exercise schematic (non-geographic)"
            schematicSlot={<SosLocationPlot reports={filteredReports} selectedId={selected?.report_id || ""} onSelect={setSelectedId} />}
          />

          {selected && (
            <section className="panel space-y-3 text-xs">
              <div className="row">
                <div>
                  <h2>
                    6-Source Evidence Comparison · {selected.landmark || selected.report_id}
                  </h2>
                  <div className="text-slate-600">
                    Language: <strong>{selected.detected_language}</strong> · Urgency: <strong>{selected.urgency}</strong> · Verification confidence %: <strong>Not invented</strong>
                  </div>
                </div>
                <span className={`px-2.5 py-1 rounded-full font-semibold ${CAT_BADGE[selected.verification_category]}`}>
                  {selected.verification_label}
                </span>
              </div>

              <div className="bg-slate-50 border border-slate-200 rounded p-2.5 space-y-1">
                <div><strong>Original preserved text:</strong> {selected.original_message}</div>
                <div><strong>Extracted types:</strong> {selected.extracted.emergency_types.join(", ") || "general assistance"} · <strong>Requirements:</strong> {selected.extracted.assistance_requirements.join(", ")}</div>
                {selected.extracted.negations_detected.length > 0 && (
                  <div className="text-amber-900"><strong>Negation excluded:</strong> {selected.extracted.negations_detected.join(", ")}</div>
                )}
                {selected.extracted.uncertainty_flags.length > 0 && (
                  <div className="text-slate-700"><strong>Uncertainty cues:</strong> {selected.extracted.uncertainty_flags.join(", ")}</div>
                )}
                <div><strong>Rule explanation:</strong> {selected.explanation_text}</div>
                {(selected.offline_queued || selected.low_bandwidth) && (
                  <div className="text-slate-700">
                    <strong>Submission mode:</strong> {selected.offline_queued ? "Queued offline & synced" : "Direct"} {selected.low_bandwidth ? "· Low-bandwidth compact" : ""}
                    {selected.client_queued_at ? ` (device queued ${formatIST(selected.client_queued_at)})` : ""}
                  </div>
                )}
              </div>
              {selected.has_audio && selected.audio && (
                <CitizenAudioPlayer
                  reportId={selected.report_id}
                  durationS={selected.audio.duration_s}
                  byteSize={selected.audio.byte_size}
                />
              )}

              <div className="grid sm:grid-cols-2 gap-2">
                {Object.entries(selected.evidence_sources).map(([k, src]) => (
                  <div key={k} className="border border-slate-200 rounded p-2 space-y-0.5">
                    <div className="flex justify-between font-semibold">
                      <span>{k.replace(/^\d+_/, "").replace(/_/g, " ").toUpperCase()}</span>
                      <span className="pill">{src.available ? (src.supports ? "Supports" : "Available") : "Unavailable"}</span>
                    </div>
                    <div className="text-slate-700">{src.detail}</div>
                  </div>
                ))}
              </div>

              <div className="border-t border-slate-200 pt-2 space-y-2">
                <div className="flex flex-wrap gap-2 items-center">
                  <input
                    className="flex-1 min-w-[200px]"
                    placeholder="Responder confirmation or review rationale"
                    value={reviewNote}
                    onChange={(e) => setReviewNote(e.target.value)}
                  />
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={() =>
                      void runAction(() =>
                        api(`drishti/incidents/${incidentId}/sos/${selected.report_id}/verify`, {
                          body: {
                            action: "responder_confirm",
                            notes: reviewNote || "Authorised responder confirmed need on ground",
                          },
                        }),
                      )
                    }
                  >
                    Authorised Responder Confirm
                  </button>
                  <button
                    type="button"
                    className="warn"
                    disabled={busy}
                    onClick={() =>
                      void runAction(() =>
                        api(`drishti/incidents/${incidentId}/sos/${selected.report_id}/verify`, {
                          body: {
                            action: "flag_conflicting",
                            notes: reviewNote || "Conflicting ground information requires review",
                          },
                        }),
                      )
                    }
                  >
                    Flag Conflicting Evidence
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void runAction(() =>
                        api(`drishti/incidents/${incidentId}/sos/${selected.report_id}/verify`, {
                          body: {
                            action: "mark_reviewed",
                            notes: reviewNote || "Coordinator reviewed multi-source card",
                          },
                        }),
                      )
                    }
                  >
                    Mark Reviewed
                  </button>
                </div>
              </div>
            </section>
          )}
        </div>

        <aside className="space-y-4">
          <form
            className="panel space-y-2 text-xs"
            onSubmit={(e) => {
              e.preventDefault();
              void runAction(() =>
                api(`drishti/incidents/${incidentId}/sos`, {
                  body: {
                    message: msg,
                    landmark: landmark || null,
                    latitude: noLoc ? null : Number(lat),
                    longitude: noLoc ? null : Number(lon),
                    headcount: headcount === "" ? null : Number(headcount),
                    danger_reported: danger,
                  },
                }),
              ).then(() => {
                setMsg("");
                setLandmark("");
                setHeadcount("");
              });
            }}
          >
            <h2>Submit Multilingual Emergency SOS</h2>
            <textarea
              required
              rows={3}
              placeholder="Write SOS in English, Hindi, Marathi, Hinglish, or mixed text..."
              value={msg}
              onChange={(e) => setMsg(e.target.value)}
            />
            <input placeholder="Reported landmark / ward (opt.)" value={landmark} onChange={(e) => setLandmark(e.target.value)} />
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={noLoc} onChange={(e) => setNoLoc(e.target.checked)} />
              <span>Location unavailable / unknown coordinates</span>
            </label>
            {!noLoc && (
              <div className="grid grid-cols-2 gap-2">
                <input type="number" step="any" placeholder="Lat" value={lat} onChange={(e) => setLat(e.target.value)} />
                <input type="number" step="any" placeholder="Lon" value={lon} onChange={(e) => setLon(e.target.value)} />
              </div>
            )}
            <div className="grid grid-cols-2 gap-2 items-center">
              <input type="number" min={0} placeholder="Headcount (opt.)" value={headcount} onChange={(e) => setHeadcount(e.target.value)} />
              <label className="flex items-center gap-1">
                <input type="checkbox" checked={danger} onChange={(e) => setDanger(e.target.checked)} />
                <span>Immediate danger</span>
              </label>
            </div>
            <button className="primary w-full" disabled={busy}>
              Register &amp; Examine 6 Sources
            </button>
          </form>

          <section className="panel space-y-2 text-xs">
            <h2>Verification Activity Timeline</h2>
            <div className="space-y-2 max-h-[260px] overflow-y-auto">
              {(data?.timeline || []).map((ev) => (
                <div key={ev.id} className="bg-slate-50 border border-slate-100 rounded p-2">
                  <div className="font-semibold">
                    {ev.event_type} · {ev.new_category || "updated"}
                  </div>
                  <div className="text-slate-600">{formatIST(ev.created_at)}</div>
                </div>
              ))}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
