import { useState } from "react";
import { ArrowLeft, Check, Crosshair, Map as MapIcon, MapPin, Navigation } from "lucide-react";
import { formatIST, type CitizenGeoCache } from "../client";
import { MapView, type LocalLandmarkOption } from "../map/MapView";
import { fromGeoJsonPoint, toGeoJsonPoint, type CitizenFormDraft } from "./citizenLogic";

type PickerTab = "landmark" | "map" | "gps";

export function CitizenLocationPicker({
  form,
  geoCache,
  viewport,
  online,
  lowBandwidth,
  walkthroughActive,
  onApply,
  onCancel,
}: {
  form: CitizenFormDraft;
  geoCache: CitizenGeoCache | null;
  viewport: { lat: number; lon: number; zoom: number };
  online: boolean;
  lowBandwidth: boolean;
  walkthroughActive: boolean;
  onApply: (next: Pick<CitizenFormDraft, "locationMode" | "landmark" | "coords">) => void;
  onCancel: () => void;
}) {
  const [tab, setTab] = useState<PickerTab>(
    form.locationMode === "pin" ? "map" : form.locationMode === "gps" ? "gps" : "landmark",
  );
  const [draftMode, setDraftMode] = useState<CitizenFormDraft["locationMode"]>(form.locationMode);
  const [draftLandmark, setDraftLandmark] = useState(form.landmark);
  const [draftCoords, setDraftCoords] = useState(form.coords);
  const [gpsStatus, setGpsStatus] = useState("");
  const [gpsBusy, setGpsBusy] = useState(false);

  const cachedLandmarks: LocalLandmarkOption[] = [
    ...(geoCache?.sites || []).map((s) => ({
      id: s.id,
      label: s.name,
      lat: s.latitude,
      lon: s.longitude,
      kind: s.site_type,
    })),
    ...(geoCache?.communities || []).map((c) => ({
      id: c.community_id,
      label: c.name,
      lat: c.centroid_lat,
      lon: c.centroid_lon,
      kind: "Settlement",
    })),
  ];

  const handleRequestGps = () => {
    setGpsStatus("");
    if (typeof window !== "undefined" && !window.isSecureContext && location.hostname !== "127.0.0.1" && location.hostname !== "localhost") {
      setGpsStatus("Geolocation requires a secure (HTTPS) connection. Choose Landmark or Select on map.");
      return;
    }
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      setGpsStatus("Device geolocation is unavailable in this browser. Choose Landmark or Select on map.");
      return;
    }
    setGpsBusy(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGpsBusy(false);
        const geoPt = toGeoJsonPoint(pos.coords.latitude, pos.coords.longitude);
        const parsed = fromGeoJsonPoint(geoPt);
        const accuracy = Math.round(pos.coords.accuracy);
        const observed = new Date(pos.timestamp).toISOString();
        setDraftCoords({
          lat: parsed.lat,
          lon: parsed.lon,
          accuracy_m: accuracy,
          observed_at: observed,
        });
        setDraftMode("gps");
        setGpsStatus(
          accuracy > 200
            ? `GPS acquired with wide accuracy (±${accuracy} m). Adjust pin on map or add a landmark.`
            : `GPS location captured (±${accuracy} m).`,
        );
      },
      (err) => {
        setGpsBusy(false);
        setGpsStatus(
          `Location permission denied or timed out (${err.message}). Location remains optional — switch to Landmark or Unknown.`,
        );
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
    );
  };

  const nudgePin = (dLat: number, dLon: number) => {
    const base = draftCoords || {
      lat: viewport.lat,
      lon: viewport.lon,
      accuracy_m: null,
      observed_at: new Date().toISOString(),
    };
    const nextPt = toGeoJsonPoint(base.lat + dLat, base.lon + dLon);
    const { lat, lon } = fromGeoJsonPoint(nextPt);
    setDraftCoords({ lat, lon, accuracy_m: null, observed_at: new Date().toISOString() });
    setDraftMode("pin");
  };

  const canApply =
    draftMode === "unknown" ||
    (draftMode === "landmark" && draftLandmark.trim().length > 0) ||
    ((draftMode === "pin" || draftMode === "gps") && Boolean(draftCoords));

  return (
    <section
      className="panel min-h-[75vh] flex flex-col justify-between gap-4"
      role="region"
      aria-label="Incident location picker"
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
          <div>
            <p className="eyebrow m-0">Incident location picker</p>
            <h1 className="text-xl m-0">Where is help needed?</h1>
          </div>
          <button type="button" onClick={onCancel} className="inline-flex items-center gap-1.5">
            <ArrowLeft size={16} aria-hidden="true" />
            <span>Cancel</span>
          </button>
        </div>

        {form.whoNeedsHelp === "other" && (
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
            Reporting for someone else: verify this pin or landmark marks <strong>where help is needed</strong>, not your own current location unless you are at the scene.
          </div>
        )}

        {walkthroughActive && (
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
            Exercise / Walkthrough mode: geographic map is reference-only. Do not enter real household coordinates during an exercise.
          </div>
        )}

        <div className="grid grid-cols-3 gap-2" role="tablist" aria-label="Location selection methods">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "landmark"}
            className={`inline-flex items-center justify-center gap-1.5 text-sm ${tab === "landmark" ? "primary" : ""}`}
            onClick={() => {
              setTab("landmark");
              if (draftMode === "unknown") setDraftMode("landmark");
            }}
          >
            <MapPin size={15} aria-hidden="true" />
            <span>Landmark</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "map"}
            className={`inline-flex items-center justify-center gap-1.5 text-sm ${tab === "map" ? "primary" : ""}`}
            onClick={() => {
              setTab("map");
              setDraftMode("pin");
            }}
          >
            <MapIcon size={15} aria-hidden="true" />
            <span>Select on map</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "gps"}
            className={`inline-flex items-center justify-center gap-1.5 text-sm ${tab === "gps" ? "primary" : ""}`}
            onClick={() => setTab("gps")}
          >
            <Crosshair size={15} aria-hidden="true" />
            <span>Use my location</span>
          </button>
        </div>

        {tab === "landmark" && (
          <div className="space-y-3">
            <label>
              <span>Nearest landmark, road, school, or shelter</span>
              <input
                maxLength={200}
                placeholder="e.g. Near Titwala Temple Road gate"
                value={draftLandmark}
                onChange={(e) => {
                  setDraftLandmark(e.target.value);
                  if (draftMode === "unknown") setDraftMode("landmark");
                }}
              />
            </label>

            <div className="space-y-2">
              <div className="text-xs font-semibold text-slate-700">
                Cached local places (no external lookup required)
              </div>
              {cachedLandmarks.length === 0 ? (
                <p className="text-xs text-slate-600 m-0">No cached landmarks synced yet. Type any clear local landmark above.</p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {cachedLandmarks.map((lm) => (
                    <button
                      key={lm.id}
                      type="button"
                      className="min-h-[44px] text-sm px-3"
                      onClick={() => {
                        setDraftLandmark(lm.label);
                        const geoPt = toGeoJsonPoint(lm.lat, lm.lon);
                        const converted = fromGeoJsonPoint(geoPt);
                        setDraftCoords({
                          lat: converted.lat,
                          lon: converted.lon,
                          accuracy_m: null,
                          observed_at: new Date().toISOString(),
                        });
                        setDraftMode("landmark");
                      }}
                    >
                      {lm.label}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <button
              type="button"
              className={`text-sm ${draftMode === "unknown" ? "primary" : ""}`}
              onClick={() => {
                setDraftMode("unknown");
                setDraftCoords(null);
              }}
            >
              Location unknown (submit without pin or landmark)
            </button>
          </div>
        )}

        {tab === "map" && (
          <div className="space-y-3">
            {online && !lowBandwidth ? (
              <MapView
                viewport={viewport}
                role="citizen"
                mode={walkthroughActive ? "exercise" : "live"}
                compact={true}
                title="Incident location map picker"
                pin={draftCoords ? { lat: draftCoords.lat, lon: draftCoords.lon } : null}
                localLandmarks={cachedLandmarks}
                onPickPin={(lat, lon) => {
                  const pt = toGeoJsonPoint(lat, lon);
                  const back = fromGeoJsonPoint(pt);
                  setDraftCoords({
                    lat: back.lat,
                    lon: back.lon,
                    accuracy_m: null,
                    observed_at: new Date().toISOString(),
                  });
                  setDraftMode("pin");
                }}
                heightClass="h-[300px]"
              />
            ) : (
              <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 space-y-2">
                <p className="m-0 font-semibold">
                  {lowBandwidth ? "Low-bandwidth mode active" : "Offline mode active"}: street tiles paused.
                </p>
                <p className="m-0">Use the keyboard coordinate controls below or switch to Landmark.</p>
              </div>
            )}

            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2">
              <div className="text-xs font-semibold text-[#122F40]">
                Keyboard &amp; non-drag pin controls (tap/focus to place or adjust center pin)
              </div>
              <div className="flex flex-wrap gap-2">
                <button type="button" className="min-h-[44px] text-xs px-3" onClick={() => nudgePin(0, 0)}>
                  Drop pin at center
                </button>
                <button type="button" className="min-h-[44px] text-xs px-3" onClick={() => nudgePin(0.001, 0)}>
                  North +0.001°
                </button>
                <button type="button" className="min-h-[44px] text-xs px-3" onClick={() => nudgePin(-0.001, 0)}>
                  South -0.001°
                </button>
                <button type="button" className="min-h-[44px] text-xs px-3" onClick={() => nudgePin(0, 0.001)}>
                  East +0.001°
                </button>
                <button type="button" className="min-h-[44px] text-xs px-3" onClick={() => nudgePin(0, -0.001)}>
                  West -0.001°
                </button>
              </div>
              <label className="text-xs">
                <span>Optional landmark note alongside pin</span>
                <input
                  maxLength={200}
                  placeholder="Optional landmark near pin"
                  value={draftLandmark}
                  onChange={(e) => setDraftLandmark(e.target.value)}
                />
              </label>
            </div>
          </div>
        )}

        {tab === "gps" && (
          <div className="space-y-3">
            <p className="text-sm text-slate-700 m-0">
              Your device location is never accessed automatically or tracked continuously. Tap below only if you want a single GPS fix for the incident location.
            </p>
            <button
              type="button"
              className="primary inline-flex items-center gap-2"
              disabled={gpsBusy}
              onClick={handleRequestGps}
            >
              <Navigation size={16} aria-hidden="true" />
              <span>{gpsBusy ? "Requesting device GPS…" : "Get current device GPS"}</span>
            </button>
            {gpsStatus && (
              <div role="status" className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm text-[#122F40]">
                {gpsStatus}
              </div>
            )}
            {draftCoords && (
              <div className="flex flex-wrap gap-2">
                <button type="button" className="text-sm" onClick={() => setTab("map")}>
                  Adjust pin on map
                </button>
                <button
                  type="button"
                  className="text-sm warn"
                  onClick={() => {
                    setDraftCoords(null);
                    setDraftMode("landmark");
                  }}
                >
                  Discard caller GPS
                </button>
              </div>
            )}
          </div>
        )}

        <div className="rounded-xl border border-teal-200 bg-[#E6F2F0] p-3 text-sm text-[#122F40]">
          <strong>Draft location preview:</strong>{" "}
          {draftMode === "unknown"
            ? "Location unknown"
            : draftCoords
              ? `${draftMode.toUpperCase()} (${draftCoords.lat}, ${draftCoords.lon}${draftCoords.accuracy_m != null ? ` ±${draftCoords.accuracy_m} m` : ""} · ${formatIST(draftCoords.observed_at)})${draftLandmark ? ` · ${draftLandmark}` : ""}`
              : draftLandmark
                ? `Landmark: ${draftLandmark}`
                : "No location chosen yet (optional — choose Unknown if needed)"}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-200 pt-3">
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="primary inline-flex items-center gap-1.5"
          disabled={!canApply}
          onClick={() =>
            onApply({
              locationMode: draftMode,
              landmark: draftLandmark,
              coords: draftMode === "unknown" ? null : draftCoords,
            })
          }
        >
          <Check size={16} aria-hidden="true" />
          <span>Use this location</span>
        </button>
      </div>
    </section>
  );
}
