import { useCallback, useEffect, useState } from "react";
import { ClipboardCheck, ShieldAlert, Building2, RefreshCw } from "lucide-react";
import { api, formatIST, type AssessmentRecord } from "../client";

type AssetRow = {
  id: string;
  external_asset_id: string;
  asset_type: string;
  name: string;
  occupancy_status: string;
  criticality: string;
  inspections: Array<{
    id: string;
    observed_condition: string;
    damage_type: string;
    verification_status: string;
    service_interruption: string;
    observed_at: string;
    evidence_notes: string;
    version: number;
  }>;
};

export function RiskDamagePanel({
  incidentId,
  latestAssessment,
  hazardsCandidate,
  onChanged,
  onErr,
}: {
  incidentId: string;
  latestAssessment?: AssessmentRecord | null;
  hazardsCandidate?: GeoJSON.FeatureCollection;
  onChanged: () => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [asmt, setAsmt] = useState<AssessmentRecord | null>(latestAssessment || null);
  const [assets, setAssets] = useState<AssetRow[]>([]);
  const [bboxText, setBboxText] = useState("73.08,19.19,73.18,19.29");
  const [timeStart, setTimeStart] = useState(() => new Date(Date.now() - 48 * 3600 * 1000).toISOString().slice(0, 19) + "Z");
  const [timeEnd, setTimeEnd] = useState(() => new Date().toISOString().slice(0, 19) + "Z");

  // Asset registration state
  const [extId, setExtId] = useState("");
  const [aType, setAType] = useState<"building" | "hospital" | "school" | "shelter" | "depot" | "bridge" | "road_segment" | "settlement">("building");
  const [aName, setAName] = useState("");
  const [aOcc, setAOcc] = useState<"occupied" | "evacuated" | "closed" | "unknown">("occupied");
  const [aCrit, setACrit] = useState<"critical" | "high" | "standard">("standard");
  const [aLat, setALat] = useState("19.239");
  const [aLon, setALon] = useState("73.130");

  // Field inspection state
  const [selAsset, setSelAsset] = useState("");
  const [cond, setCond] = useState<"reported_damage" | "inspected_no_damage" | "verified_partial_damage" | "verified_destruction" | "disputed">("reported_damage");
  const [dmgType, setDmgType] = useState("water_ingress");
  const [svcInt, setSvcInt] = useState<"none" | "partial" | "full_outage" | "unknown">("unknown");
  const [notes, setNotes] = useState("");

  useEffect(() => {
    if (latestAssessment) setAsmt(latestAssessment);
  }, [latestAssessment]);

  const loadAssets = useCallback(async () => {
    const res = await api<{ assets: AssetRow[] }>(`incidents/${encodeURIComponent(incidentId)}/assets`);
    setAssets(res.assets);
    if (!selAsset && res.assets[0]) setSelAsset(res.assets[0].id);
  }, [incidentId, selAsset]);

  useEffect(() => {
    void loadAssets().catch(() => {});
  }, [loadAssets]);

  async function runAction(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await loadAssets();
      await onChanged();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Operation failed");
    }
  }

  const candList = hazardsCandidate?.features || [];
  const q1 = asmt?.questions?.q1_hazards;
  const q2 = asmt?.questions?.q2_inundation;
  const q3 = asmt?.questions?.q3_exposure;
  const q4 = asmt?.questions?.q4_damage;
  const pol = asmt?.questions?.risk_policy;

  return (
    <section className="panel space-y-4">
      <div className="row">
        <div>
          <h2>Risk &amp; damage assessment (Evidence-based)</h2>
          <small className="text-slate-600">
            Answers hazard, inundation, exposure, and field damage separately with full provenance and human sign-off.
          </small>
        </div>
        <span className="chip">{pol?.rating_status || "Risk rating pending review"}</span>
      </div>

      <form
        className="grid sm:grid-cols-4 gap-2 items-end"
        onSubmit={(e) => {
          e.preventDefault();
          const parts = bboxText.split(",").map((x) => Number(x.trim()));
          if (parts.length !== 4 || parts.some(Number.isNaN)) {
            onErr("Area bbox must be 4 numbers: min_lon,min_lat,max_lon,max_lat");
            return;
          }
          void runAction(async () => {
            const res = await api<AssessmentRecord>(`incidents/${encodeURIComponent(incidentId)}/assessments`, {
              body: { area_bbox: parts, time_start: timeStart, time_end: timeEnd },
            });
            setAsmt(res);
          });
        }}
      >
        <label>
          AOI bbox (lon/lat)
          <input value={bboxText} onChange={(e) => setBboxText(e.target.value)} />
        </label>
        <label>
          Window start (UTC)
          <input value={timeStart} onChange={(e) => setTimeStart(e.target.value)} />
        </label>
        <label>
          Window end (UTC)
          <input value={timeEnd} onChange={(e) => setTimeEnd(e.target.value)} />
        </label>
        <button className="primary inline-flex items-center justify-center gap-1.5">
          <RefreshCw size={14} />
          Run assessment
        </button>
      </form>

      {!asmt ? (
        <div className="notice">No assessment computed yet for this incident. Run an assessment to compute evidence-only totals.</div>
      ) : (
        <div className="space-y-3">
          <div className="text-xs text-slate-600 flex flex-wrap gap-2">
            <span className="chip">ID: {asmt.id} · rev {asmt.revision}</span>
            <span className="chip">Classification: {asmt.classification}</span>
            <span className="chip">Method: {asmt.method} ({asmt.method_version})</span>
            <span className="chip">Computed: {formatIST(asmt.computed_at)}</span>
          </div>

          <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 text-sm">
            <div className="rounded-xl border border-slate-200 p-3 space-y-1">
              <strong className="text-xs uppercase text-slate-600">1. Observed / reported hazards</strong>
              <div className="text-lg font-semibold">{q1?.observed_and_reported_count ?? 0}</div>
              <small className="block">Active warnings: {q1?.active_warning_count ?? 0} · Expired: {q1?.expired_warning_count ?? 0}</small>
              {(q1?.later_warnings_outside_window ?? 0) > 0 && (
                <small className="block text-amber-800">{q1?.later_warnings_outside_window} later warning(s) kept separate from this window.</small>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 p-3 space-y-1">
              <strong className="text-xs uppercase text-slate-600">2. New inundation evidence</strong>
              <div className="text-lg font-semibold">
                {q2?.new_water_km2 != null ? `${q2.new_water_km2} km²` : "Unknown"}
              </div>
              <small className="block">
                Covered: {q2?.covered_km2 ?? 0} km² ({q2?.coverage_pct ?? 0}%) · Unknown: {q2?.unknown_km2 ?? 0} km²
              </small>
              <small className="block">
                New % of valid: {q2?.new_water_pct_of_valid != null ? `${q2.new_water_pct_of_valid}%` : "Unknown"} ({q2?.classification})
              </small>
            </div>

            <div className="rounded-xl border border-slate-200 p-3 space-y-1">
              <strong className="text-xs uppercase text-slate-600">3. Potential exposure</strong>
              <div className="text-lg font-semibold">{q3?.exposed_assets_count ?? 0} assets</div>
              <small className="block">
                Buildings: {q3?.exposed_buildings_count ?? 0} · Critical: {q3?.exposed_critical_facilities_count ?? 0}
              </small>
              <small className="block">
                Centerline roads: {q3?.exposed_road_centerline_km ?? 0} km · Routes: {q3?.exposed_routes_count ?? 0}
              </small>
            </div>

            <div className="rounded-xl border border-slate-200 p-3 space-y-1">
              <strong className="text-xs uppercase text-slate-600">4. Confirmed field damage</strong>
              <div className="text-lg font-semibold">{q4?.confirmed_damaged_assets_count ?? 0} confirmed</div>
              <small className="block">
                Inspected: {q4?.inspected_assets_count ?? 0}/{q4?.exposed_assets_count ?? 0} · No damage: {q4?.inspected_no_damage_count ?? 0}
              </small>
              <small className="block">
                Unverified reported: {q4?.reported_unverified_damage_count ?? 0} · Uninspected: {q4?.uninspected_exposed_count ?? 0}
              </small>
            </div>
          </div>

          {asmt.missing_inputs.length > 0 && (
            <div className="notice text-xs">Missing inputs: {asmt.missing_inputs.join(" · ")}</div>
          )}

          {q3?.low_report_verification_checks && q3.low_report_verification_checks.length > 0 && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs space-y-1">
              <strong className="inline-flex items-center gap-1 text-amber-900">
                <ShieldAlert size={14} /> Low-report hazard verification checks
              </strong>
              {q3.low_report_verification_checks.map((c, idx) => (
                <div key={idx}>{c.reason} ({c.recommended_action})</div>
              ))}
            </div>
          )}
        </div>
      )}

      {candList.length > 0 && (
        <div className="space-y-2 border-t border-slate-100 pt-3">
          <h3>Candidate hazard polygons pending review</h3>
          {candList.map((f) => {
            const p = (f.properties || {}) as Record<string, unknown>;
            const hid = String(p.hazard_id || f.id || "");
            const ver = Number(p.version || 1);
            return (
              <div key={hid} className="subrow text-xs">
                <div>
                  <strong>{String(p.hazard_type || "flood")}</strong> ({String(p.source_type)} · {String(p.classification)}) · {formatIST(String(p.observed_at || ""))}
                </div>
                <div className="flex gap-1">
                  <button
                    className="primary text-xs"
                    onClick={() =>
                      void runAction(() =>
                        api(`hazards/${hid}/review`, {
                          body: { decision: "confirmed", expected_version: ver, rationale: "Confirmed against independent field/radar review" },
                        }),
                      )
                    }
                  >
                    Confirm
                  </button>
                  <button
                    className="warn text-xs"
                    onClick={() =>
                      void runAction(() =>
                        api(`hazards/${hid}/review`, {
                          body: { decision: "rejected", expected_version: ver, rationale: "Rejected artifact / false positive" },
                        }),
                      )
                    }
                  >
                    Reject
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="grid lg:grid-cols-2 gap-4 border-t border-slate-100 pt-3">
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            void runAction(async () => {
              await api(`incidents/${encodeURIComponent(incidentId)}/assets`, {
                body: {
                  external_asset_id: extId,
                  asset_type: aType,
                  name: aName,
                  occupancy_status: aOcc,
                  criticality: aCrit,
                  geometry: { type: "Point", coordinates: [Number(aLon), Number(aLat)] },
                },
              });
              setExtId("");
              setAName("");
            });
          }}
        >
          <h3 className="inline-flex items-center gap-1.5"><Building2 size={15} /> Register asset</h3>
          <div className="grid sm:grid-cols-3 gap-2">
            <input required placeholder="Asset ID (e.g. bld-01)" value={extId} onChange={(e) => setExtId(e.target.value)} />
            <input required placeholder="Asset name" value={aName} onChange={(e) => setAName(e.target.value)} />
            <select value={aType} onChange={(e) => setAType(e.target.value as typeof aType)}>
              <option value="building">Building</option>
              <option value="hospital">Hospital</option>
              <option value="school">School</option>
              <option value="shelter">Shelter</option>
              <option value="depot">Depot</option>
              <option value="bridge">Bridge</option>
              <option value="road_segment">Road segment</option>
              <option value="settlement">Settlement</option>
            </select>
          </div>
          <div className="grid sm:grid-cols-4 gap-2">
            <select value={aOcc} onChange={(e) => setAOcc(e.target.value as typeof aOcc)}>
              <option value="occupied">Occupied</option>
              <option value="evacuated">Evacuated</option>
              <option value="closed">Closed</option>
              <option value="unknown">Occupancy unknown</option>
            </select>
            <select value={aCrit} onChange={(e) => setACrit(e.target.value as typeof aCrit)}>
              <option value="standard">Standard</option>
              <option value="high">High</option>
              <option value="critical">Critical</option>
            </select>
            <input required type="number" step="any" placeholder="Lat" value={aLat} onChange={(e) => setALat(e.target.value)} />
            <input required type="number" step="any" placeholder="Lon" value={aLon} onChange={(e) => setALon(e.target.value)} />
          </div>
          <button>Register unique asset</button>
        </form>

        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!selAsset) return;
            void runAction(async () => {
              await api(`assets/${encodeURIComponent(selAsset)}/inspections`, {
                body: {
                  observed_condition: cond,
                  damage_type: dmgType,
                  unit: "structure",
                  service_interruption: svcInt,
                  observed_at: new Date().toISOString(),
                  evidence_notes: notes,
                },
              });
              setNotes("");
            });
          }}
        >
          <h3 className="inline-flex items-center gap-1.5"><ClipboardCheck size={15} /> Field damage inspection</h3>
          <div className="grid sm:grid-cols-2 gap-2">
            <select value={selAsset} onChange={(e) => setSelAsset(e.target.value)}>
              {!assets.length && <option value="">Register an asset first</option>}
              {assets.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} ({a.asset_type})
                </option>
              ))}
            </select>
            <select value={cond} onChange={(e) => setCond(e.target.value as typeof cond)}>
              <option value="reported_damage">Reported damage (unverified)</option>
              <option value="inspected_no_damage">Inspected: no damage</option>
              <option value="verified_partial_damage">Verified partial damage</option>
              <option value="verified_destruction">Verified destruction</option>
              <option value="disputed">Disputed observation</option>
            </select>
          </div>
          <div className="grid sm:grid-cols-3 gap-2">
            <input required placeholder="Damage type" value={dmgType} onChange={(e) => setDmgType(e.target.value)} />
            <select value={svcInt} onChange={(e) => setSvcInt(e.target.value as typeof svcInt)}>
              <option value="unknown">Service unknown</option>
              <option value="none">Service normal</option>
              <option value="partial">Partial outage</option>
              <option value="full_outage">Full outage</option>
            </select>
            <input required placeholder="Evidence notes" value={notes} onChange={(e) => setNotes(e.target.value)} />
          </div>
          <button disabled={!selAsset} className="primary">Record inspection</button>
        </form>
      </div>

      {assets.some((a) => a.inspections.some((i) => i.verification_status === "pending")) && (
        <div className="space-y-2 border-t border-slate-100 pt-3">
          <h3>Inspections pending command sign-off</h3>
          {assets.flatMap((a) =>
            a.inspections
              .filter((i) => i.verification_status === "pending")
              .map((i) => (
                <div key={i.id} className="subrow text-xs">
                  <div>
                    <strong>{a.name}</strong>: {i.observed_condition} ({i.damage_type}) · {i.evidence_notes}
                  </div>
                  <div className="flex gap-1">
                    <button
                      className="primary text-xs"
                      onClick={() =>
                        void runAction(() =>
                          api(`inspections/${i.id}/review`, {
                            body: {
                              decision: "verified",
                              observed_condition: i.observed_condition === "reported_damage" ? "verified_partial_damage" : i.observed_condition,
                              expected_version: i.version,
                              rationale: "Signed off by authorized Command reviewer",
                            },
                          }),
                        )
                      }
                    >
                      Verify
                    </button>
                    <button
                      className="warn text-xs"
                      onClick={() =>
                        void runAction(() =>
                          api(`inspections/${i.id}/review`, {
                            body: {
                              decision: "disputed",
                              observed_condition: "disputed",
                              expected_version: i.version,
                              rationale: "Marked disputed pending re-inspection",
                            },
                          }),
                        )
                      }
                    >
                      Dispute
                    </button>
                  </div>
                </div>
              )),
          )}
        </div>
      )}
    </section>
  );
}
