import { useState } from "react";
import { AlertTriangle, CheckCircle2, Crosshair, MapPin, ShieldAlert, Trash2 } from "lucide-react";
import { formatIST } from "../client";
import {
  deleteHazardObservation,
  loadHazardObservations,
  saveHazardObservation,
  type CitizenHazardKind,
  type CitizenHazardObservation,
} from "./citizenLogic";
import { ErrorState } from "../shared";

const HAZARD_LABELS: Record<CitizenHazardKind, string> = {
  flooded_road: "Flooded road",
  blocked_road: "Blocked road",
  damaged_bridge: "Damaged bridge",
  landslide: "Landslide",
  other: "Other road or infrastructure hazard",
};

export function CitizenHazardView({
  onBack,
  onTransferToEmergencyReport,
}: {
  onBack: () => void;
  onTransferToEmergencyReport: (prefill: { landmark: string; lat: number | null; lon: number | null; description: string }) => void;
}) {
  const [kind, setKind] = useState<CitizenHazardKind>("flooded_road");
  const [landmark, setLandmark] = useState("");
  const [coords, setCoords] = useState<{ lat: number; lon: number } | null>(null);
  const [observedAt, setObservedAt] = useState(() => new Date().toISOString().slice(0, 16));
  const [description, setDescription] = useState("");
  const [personallyObserved, setPersonallyObserved] = useState(true);
  const [step, setStep] = useState<"edit" | "review">("edit");
  const [err, setErr] = useState("");
  const [savedMsg, setSavedMsg] = useState("");
  const [gpsStatus, setGpsStatus] = useState("");
  const [savedDrafts, setSavedDrafts] = useState<CitizenHazardObservation[]>(() => loadHazardObservations());

  const handleGpsTap = () => {
    setGpsStatus("");
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      setGpsStatus("Device GPS unavailable. Describe a landmark safely instead.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setCoords({
          lat: Number(pos.coords.latitude.toFixed(6)),
          lon: Number(pos.coords.longitude.toFixed(6)),
        });
        setGpsStatus(`Optional pin recorded (${pos.coords.latitude.toFixed(5)}, ${pos.coords.longitude.toFixed(5)}).`);
      },
      (geoErr) => {
        setGpsStatus(`Location permission denied or unavailable (${geoErr.message}). Use a landmark instead.`);
      },
      { enableHighAccuracy: true, timeout: 8000 },
    );
  };

  const handleEnterReview = (e: React.FormEvent) => {
    e.preventDefault();
    setErr("");
    setSavedMsg("");
    if (!landmark.trim() && !coords) {
      setErr("Enter a safe landmark or opt-in coordinate so reviewers know where to inspect.");
      return;
    }
    if (!description.trim()) {
      setErr("Enter a brief description of what you observed.");
      return;
    }
    setStep("review");
  };

  const handleSaveLocalDraft = () => {
    const now = new Date().toISOString();
    const record: CitizenHazardObservation = {
      id: `haz_loc_${Date.now().toString(36)}`,
      hazardKind: kind,
      landmark: landmark.trim(),
      latitude: coords?.lat ?? null,
      longitude: coords?.lon ?? null,
      observedAt: observedAt ? new Date(observedAt).toISOString() : now,
      description: description.trim(),
      personallyObserved,
      status: "unverified_local_draft",
      createdAt: now,
    };
    const next = saveHazardObservation(record);
    setSavedDrafts(next);
    setSavedMsg(
      "Saved locally on this device as an unverified hazard draft. Public citizen road-closure submission is not active, so this has NOT been sent to the road service and does NOT close any road.",
    );
    setStep("edit");
    setLandmark("");
    setDescription("");
    setCoords(null);
  };

  return (
    <section className="panel max-w-2xl mx-auto space-y-4" aria-label="Report a road or infrastructure hazard">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <p className="eyebrow m-0">Unverified citizen observation</p>
          <h1 className="text-xl m-0">Report a road or infrastructure hazard</h1>
        </div>
        <button type="button" onClick={onBack} className="text-sm">
          Back
        </button>
      </div>

      <div className="rounded-xl border-2 border-amber-400 bg-amber-50 p-3.5 text-sm text-amber-950 space-y-1">
        <div className="font-semibold flex items-center gap-2">
          <AlertTriangle size={17} className="shrink-0 text-amber-800" aria-hidden="true" />
          <span>Stay back — never approach a hazard to verify or take photos</span>
        </div>
        <p className="m-0 text-xs">
          A citizen observation stays marked <strong>Unverified citizen observation</strong> until an authorized staff inspection checks it. It cannot close a road or invalidate routes by itself.
        </p>
      </div>

      <ErrorState message={err} onDismiss={() => setErr("")} />

      {savedMsg && (
        <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950 flex items-start gap-2">
          <CheckCircle2 size={17} className="shrink-0 mt-0.5 text-amber-800" aria-hidden="true" />
          <span>{savedMsg}</span>
        </div>
      )}

      {step === "edit" ? (
        <form className="space-y-4" onSubmit={handleEnterReview} noValidate>
          <label>
            <span>Hazard type</span>
            <select value={kind} onChange={(e) => setKind(e.target.value as CitizenHazardKind)}>
              {(Object.entries(HAZARD_LABELS) as Array<[CitizenHazardKind, string]>).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </label>

          <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
            <label>
              <span>Landmark or road section</span>
              <input
                maxLength={200}
                placeholder="e.g. Approach ramp before Kalyan East bridge"
                value={landmark}
                onChange={(e) => setLandmark(e.target.value)}
              />
            </label>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className="text-sm inline-flex items-center gap-1.5" onClick={handleGpsTap}>
                <Crosshair size={15} aria-hidden="true" />
                <span>Attach current GPS pin (optional)</span>
              </button>
              {coords && (
                <button type="button" className="text-xs warn" onClick={() => setCoords(null)}>
                  Clear pin
                </button>
              )}
            </div>
            {gpsStatus && <small className="block text-slate-700">{gpsStatus}</small>}
          </div>

          <label>
            <span>When did you observe this?</span>
            <input type="datetime-local" value={observedAt} onChange={(e) => setObservedAt(e.target.value)} />
          </label>

          <label>
            <span>Short description (safe observation only)</span>
            <textarea
              required
              rows={3}
              maxLength={500}
              placeholder="e.g. Knee-deep water across two lanes from safe roadside view"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>

          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={personallyObserved}
              onChange={(e) => setPersonallyObserved(e.target.checked)}
            />
            <span>I personally observed this hazard (rather than passing on a rumor)</span>
          </label>

          <button type="submit" className="primary w-full min-h-[50px]">
            Review observation
          </button>
        </form>
      ) : (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-300 bg-slate-50 p-4 space-y-2 text-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <strong>Review hazard observation</strong>
              <span className="chip text-xs">Unverified citizen observation</span>
            </div>
            <div>Type: <strong>{HAZARD_LABELS[kind]}</strong></div>
            <div>
              Location: <strong>{landmark || "Pin only"}</strong>
              {coords ? ` (${coords.lat}, ${coords.lon})` : ""}
            </div>
            <div>Observed: {formatIST(observedAt ? new Date(observedAt).toISOString() : new Date().toISOString())}</div>
            <div>Personally observed: <strong>{personallyObserved ? "Yes" : "Reported from another source"}</strong></div>
            <div>Description: {description}</div>
          </div>

          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
            <strong>Missing public hazard connector:</strong> This pilot has no public unauthenticated road-closure endpoint. Saving below keeps a local unverified draft (it will NOT claim the road was closed or received by road control), or you can send an urgent help request via Citizen intake.
          </div>

          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => setStep("edit")}>
              Edit details
            </button>
            <button type="button" className="primary" onClick={handleSaveLocalDraft}>
              Save local hazard draft (not sent)
            </button>
            <button
              type="button"
              onClick={() =>
                onTransferToEmergencyReport({
                  landmark: landmark.trim(),
                  lat: coords?.lat ?? null,
                  lon: coords?.lon ?? null,
                  description: `[Unverified ${HAZARD_LABELS[kind]}] ${description.trim()}`,
                })
              }
            >
              Open in Emergency Report instead
            </button>
          </div>
        </div>
      )}

      {savedDrafts.length > 0 && (
        <div className="border-t border-slate-200 pt-3 space-y-2">
          <h2 className="text-base m-0">Local unverified hazard drafts ({savedDrafts.length})</h2>
          {savedDrafts.map((item) => (
            <div key={item.id} className="rounded-xl border border-slate-200 bg-white p-3 text-xs space-y-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong>{HAZARD_LABELS[item.hazardKind]}</strong>
                <span className="chip">Unverified citizen observation · Local draft only</span>
              </div>
              <div>
                <MapPin size={12} className="inline mr-1" aria-hidden="true" />
                {item.landmark || `${item.latitude}, ${item.longitude}`} · {formatIST(item.observedAt)}
              </div>
              <p className="m-0 text-slate-800">{item.description}</p>
              <div className="flex gap-2 pt-1">
                <button
                  type="button"
                  className="text-xs warn inline-flex items-center gap-1 min-h-[38px] px-2.5"
                  onClick={() => setSavedDrafts(deleteHazardObservation(item.id))}
                >
                  <Trash2 size={13} aria-hidden="true" />
                  <span>Delete local draft</span>
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="text-xs text-slate-600 flex items-center gap-1.5">
        <ShieldAlert size={14} aria-hidden="true" />
        <span>No automatic emergency call or automated road closure occurs from this form.</span>
      </div>
    </section>
  );
}
