import { useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Building2,
  ExternalLink,
  MapPin,
  Phone,
  RefreshCcw,
  Search,
  ShieldCheck,
} from "lucide-react";
import { formatIST, type CitizenGeoCache, type PublicAlertFeed, type PublicAlertRecord } from "../client";
import { MapView } from "../map/MapView";
import { EmptyState, ErrorState } from "../shared";
import {
  evaluateAlertFeed,
  filterDirectoryEntries,
  NDMA_SACHET_URL,
  normalizeDirectoryEntries,
  type AlertFilter,
  type GroupedAlertThread,
  type NormalizedDirectoryEntry,
} from "./publicFeedsLogic";

// --- 12 · Official alerts list (/citizen#/alerts) ---

export function CitizenAlertsList({
  feed,
  online,
  filter,
  onFilterChange,
  onOpenDetail,
  onRefresh,
}: {
  feed: PublicAlertFeed | null | undefined;
  online: boolean;
  filter: AlertFilter;
  onFilterChange: (next: AlertFilter) => void;
  onOpenDetail: (officialId: string, alertId?: string) => void;
  onRefresh: () => Promise<void>;
}) {
  const [refreshing, setRefreshing] = useState(false);
  const evaluated = useMemo(() => evaluateAlertFeed(feed, online), [feed, online]);
  const filtered = useMemo(
    () => evaluated.threads.filter((th) => th.effectiveStatus === filter),
    [evaluated.threads, filter],
  );

  return (
    <section className="panel space-y-4" aria-label="Official alerts inbox">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <p className="eyebrow m-0">Official CAP / NDMA alert inbox · {evaluated.coverageArea}</p>
          <h1 className="text-xl m-0">Official public alerts</h1>
          <small className="text-slate-700 block">
            Weather telemetry is kept strictly separate from official disaster advisories.
            {evaluated.fetchedAt ? ` Last fetched: ${formatIST(evaluated.fetchedAt)}` : ""}
          </small>
        </div>
        <button
          type="button"
          className="text-sm inline-flex items-center gap-1.5"
          disabled={refreshing || !online}
          onClick={() => {
            setRefreshing(true);
            void onRefresh().finally(() => setRefreshing(false));
          }}
        >
          <RefreshCcw size={15} aria-hidden="true" />
          <span>{refreshing ? "Refreshing…" : "Refresh alerts"}</span>
        </button>
      </div>

      {evaluated.state === "unavailable" ? (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 space-y-3">
          <div className="font-semibold text-[#122F40] flex items-center gap-2">
            <AlertTriangle size={18} className="text-amber-800 shrink-0" aria-hidden="true" />
            <span>In-app alerts unavailable</span>
          </div>
          <p className="text-sm text-slate-800 m-0">
            {evaluated.reason} Missing alert data does not mean all clear. Check official bulletins directly on NDMA SACHET:
          </p>
          <a
            href={NDMA_SACHET_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="nav-pill primary inline-flex items-center gap-2 no-underline"
          >
            <span>Open NDMA SACHET portal</span>
            <ExternalLink size={16} aria-hidden="true" />
          </a>
        </div>
      ) : (
        <>
          {evaluated.state === "disconnected" && (
            <ErrorState message={evaluated.reason} />
          )}

          <div className="flex flex-wrap gap-2" role="tablist" aria-label="Alert lifecycle filter">
            {(
              [
                ["current", `Current (${evaluated.counts.current})`],
                ["updated", `Updated (${evaluated.counts.updated})`],
                ["expired", `Expired (${evaluated.counts.expired})`],
                ["cancelled", `Cancelled (${evaluated.counts.cancelled})`],
              ] as const
            ).map(([code, label]) => (
              <button
                key={code}
                type="button"
                role="tab"
                aria-selected={filter === code}
                onClick={() => onFilterChange(code)}
                className={`min-h-[44px] text-sm px-3 ${filter === code ? "primary" : ""}`}
              >
                {label}
              </button>
            ))}
          </div>

          {filtered.length === 0 ? (
            <EmptyState
              title={`No ${filter} official alerts for ${evaluated.coverageArea}`}
              detail={`Verified successful feed response as of ${formatIST(evaluated.fetchedAt)}. Follow local authority guidance if new advisories issue.`}
            />
          ) : (
            <div className="space-y-3">
              {filtered.map((th) => (
                <article
                  key={th.officialId}
                  className="rounded-xl border border-slate-200 bg-white p-4 space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <strong className="text-base text-[#122F40]">{th.latest.headline}</strong>
                      <span className="chip text-xs">{th.latest.severity_words || th.latest.severity}</span>
                    </div>
                    <span className="text-xs font-semibold uppercase px-2.5 py-0.5 rounded-full border border-slate-300 bg-slate-100">
                      {th.effectiveStatus}
                    </span>
                  </div>
                  <div className="text-xs text-slate-700 grid sm:grid-cols-2 gap-1">
                    <div>Issuer: <strong>{th.latest.issuer}</strong> ({th.latest.source})</div>
                    <div>Hazard &amp; area: <strong>{th.latest.hazard_type}</strong> · {th.latest.affected_area}</div>
                    <div>Issued: {formatIST(th.latest.issued_at)}</div>
                    <div>Expires: {th.latest.expires_at ? formatIST(th.latest.expires_at) : "Not specified"}</div>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                    <small className="text-slate-600">
                      Official ID: <code>{th.officialId}</code>
                      {th.previousVersions.length > 0 ? ` · ${th.previousVersions.length} prior version(s)` : ""}
                    </small>
                    <button
                      type="button"
                      className="text-sm"
                      onClick={() => onOpenDetail(th.officialId, th.latest.id)}
                    >
                      Open notice detail
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}

// --- 13 · Alert detail (/citizen#/alerts/detail) ---

export function CitizenAlertDetail({
  feed,
  online,
  officialId,
  selectedAlertId,
  viewport,
  onSelectVersion,
  onBack,
}: {
  feed: PublicAlertFeed | null | undefined;
  online: boolean;
  officialId: string;
  selectedAlertId?: string;
  viewport: { lat: number; lon: number; zoom: number };
  onSelectVersion: (alertId: string) => void;
  onBack: () => void;
}) {
  const evaluated = useMemo(() => evaluateAlertFeed(feed, online), [feed, online]);
  const thread: GroupedAlertThread | null =
    evaluated.threads.find((t) => t.officialId === officialId) || null;

  if (!thread) {
    return (
      <section className="panel space-y-4">
        <EmptyState
          title="Official alert not found"
          detail="Return to the Official alerts inbox to open a valid bulletin or check NDMA SACHET."
          actionLabel="Back to alerts"
          onAction={onBack}
        />
      </section>
    );
  }

  const allVersions: PublicAlertRecord[] = [thread.latest, ...thread.previousVersions];
  const shown = allVersions.find((v) => v.id === selectedAlertId) || thread.latest;
  const isReplaced = shown.id !== thread.latest.id;
  const isCancelled = thread.effectiveStatus === "cancelled";

  const alertBoundaryLayer = shown.boundary_geojson
    ? {
        public_advisories: {
          type: "FeatureCollection" as const,
          features: [
            {
              type: "Feature" as const,
              id: shown.id,
              geometry: shown.boundary_geojson,
              properties: {
                id: shown.id,
                name: shown.affected_area,
                status: thread.effectiveStatus,
                source: shown.issuer,
              },
            },
          ],
        },
      }
    : undefined;

  return (
    <section className="panel space-y-4" aria-label="Official alert detail">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <p className="eyebrow m-0">{shown.authority || shown.issuer} · {shown.official_id}</p>
          <h1 className="text-xl m-0">{shown.headline}</h1>
        </div>
        <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-sm">
          <ArrowLeft size={16} aria-hidden="true" />
          <span>Back to alerts</span>
        </button>
      </div>

      {isReplaced && (
        <div role="status" className="rounded-xl border border-amber-400 bg-amber-50 p-3 text-sm text-amber-950 flex flex-wrap items-center justify-between gap-2">
          <span>This earlier notice has been replaced by a newer update.</span>
          <button type="button" className="text-xs primary" onClick={() => onSelectVersion(thread.latest.id)}>
            Jump to latest version
          </button>
        </div>
      )}

      {isCancelled && (
        <div role="status" className="rounded-xl border border-slate-400 bg-slate-100 p-3 text-sm text-[#122F40]">
          <strong>Notice cancelled / withdrawn</strong> by {shown.issuer}.
        </div>
      )}

      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs rounded-xl border border-slate-200 bg-slate-50 p-3.5">
        <div>
          <span className="text-slate-600 block">Status</span>
          <strong className="uppercase">{isReplaced ? "Replaced by newer notice" : thread.effectiveStatus}</strong>
        </div>
        <div>
          <span className="text-slate-600 block">Affected area</span>
          <strong>{shown.affected_area}{shown.boundary_scope === "district" ? " (District-scale warning)" : ""}</strong>
        </div>
        <div>
          <span className="text-slate-600 block">Issued / Valid until</span>
          <strong>{formatIST(shown.issued_at)} → {shown.expires_at ? formatIST(shown.expires_at) : "Unspecified"}</strong>
        </div>
        <div>
          <span className="text-slate-600 block">Last fetched (offline cache)</span>
          <strong>{evaluated.fetchedAt ? formatIST(evaluated.fetchedAt) : "Not cached"}</strong>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
        <div className="text-xs font-semibold text-slate-600">
          Verbatim official notice ({shown.source_language || "source language"})
        </div>
        <p className="whitespace-pre-line text-base text-[#122F40] m-0">{shown.message}</p>
        {shown.instructions && (
          <div className="rounded-lg bg-amber-50 border border-amber-200 p-3 text-sm text-[#122F40]">
            <strong>Official instructions:</strong> {shown.instructions}
          </div>
        )}
        {shown.translated_text && (
          <div className="border-t border-slate-200 pt-3 text-sm space-y-1">
            <div className="text-xs font-semibold text-slate-600">
              Reviewed translation ({shown.translation_source || "Official translation"})
            </div>
            <p className="m-0 text-slate-800">{shown.translated_text}</p>
          </div>
        )}
        {shown.original_url && (
          <a
            href={shown.original_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-sm text-[#006B60] font-semibold underline"
          >
            <span>Open original authority notice</span>
            <ExternalLink size={14} aria-hidden="true" />
          </a>
        )}
      </div>

      {shown.boundary_geojson ? (
        <div className="space-y-2">
          <div className="text-xs font-semibold text-slate-700">
            Supplied warning boundary ({shown.boundary_scope === "district" ? "District scale — not neighbourhood-level" : "Authority footprint"})
          </div>
          {online && (
            <MapView
              viewport={viewport}
              role="citizen"
              mode="live"
              extraLayers={alertBoundaryLayer}
              compact={true}
              heightClass="h-[260px]"
              title="Official warning boundary map"
            />
          )}
        </div>
      ) : (
        <div className="text-xs text-slate-700 bg-slate-50 border border-slate-200 rounded-xl p-3">
          No map polygon was supplied with this bulletin. Neighbourhood-level boundaries are never fabricated from text warnings.
        </div>
      )}

      {thread.previousVersions.length > 0 && (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-2 text-xs">
          <strong className="text-sm text-[#122F40] block">Version history ({allVersions.length})</strong>
          <div className="flex flex-wrap gap-2">
            {allVersions.map((v) => (
              <button
                key={v.id}
                type="button"
                className={`text-xs ${v.id === shown.id ? "primary" : ""}`}
                onClick={() => onSelectVersion(v.id)}
              >
                {v.id === thread.latest.id ? "Latest" : "Prior"} · {formatIST(v.issued_at)}
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

// --- 14 · Shelter & facility directory (/citizen#/shelters) ---

export function CitizenSheltersDirectory({
  geoCache,
  viewport,
  online,
  lowBandwidth,
  onOpenDetail,
  onOpenReport,
}: {
  geoCache: CitizenGeoCache | null;
  viewport: { lat: number; lon: number; zoom: number };
  online: boolean;
  lowBandwidth: boolean;
  onOpenDetail: (siteId: string) => void;
  onOpenReport: (landmark?: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [facilityType, setFacilityType] = useState("all");
  const [verifiedOnly, setVerifiedOnly] = useState(false);
  const [serviceFilter, setServiceFilter] = useState("");
  const [accessFilter, setAccessFilter] = useState("");
  const [showMap, setShowMap] = useState(false);
  const [refCoords, setRefCoords] = useState<{ lat: number; lon: number } | null>(null);
  const [locMsg, setLocMsg] = useState("");

  const normalized = useMemo(
    () => normalizeDirectoryEntries(geoCache, refCoords),
    [geoCache, refCoords],
  );
  const filtered = useMemo(
    () =>
      filterDirectoryEntries(normalized, {
        query,
        facilityType,
        service: serviceFilter,
        accessibility: accessFilter,
        verifiedOnly,
      }),
    [accessFilter, filteredFacilityDependencyFix(facilityType), normalized, query, serviceFilter, verifiedOnly],
  );

  function filteredFacilityDependencyFix(ft: string) {
    return ft;
  }

  const facilityMapLayers = useMemo(
    () => ({
      public_facilities: {
        type: "FeatureCollection" as const,
        features: filtered
          .filter((e) => e.latitude != null && e.longitude != null)
          .map((e) => ({
            type: "Feature" as const,
            id: e.id,
            geometry: { type: "Point" as const, coordinates: [e.longitude!, e.latitude!] },
            properties: {
              id: e.id,
              name: e.name,
              kind: e.facilityType,
              receiving_authorized: e.verifiedShelter,
              status: e.statusLabel,
              source: "Public geo-cache directory",
              observed_at: e.verifiedAt,
              next_action: "Inspect facility detail",
            },
          })),
      },
    }),
    [filtered],
  );

  return (
    <section className="panel space-y-4" aria-label="Shelter and facility directory">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <p className="eyebrow m-0">Verified shelters &amp; reference facilities</p>
          <h1 className="text-xl m-0">Shelter &amp; facility directory</h1>
          <small className="text-slate-700 block">
            Only operator-authorized shelters appear as active shelters. Unverified landmarks, schools, or depots never carry an active shelter badge.
          </small>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="text-sm"
            onClick={() => setShowMap((v) => !v)}
          >
            {showMap ? "Hide map" : "Show map"}
          </button>
          <button
            type="button"
            className="text-sm"
            onClick={() => {
              if (!navigator.geolocation) {
                setLocMsg("Geolocation unavailable.");
                return;
              }
              navigator.geolocation.getCurrentPosition(
                (pos) => {
                  setRefCoords({ lat: pos.coords.latitude, lon: pos.coords.longitude });
                  setLocMsg("Showing straight-line distances only (not travel routes or verified road access).");
                },
                (err) => setLocMsg(`Location declined/unavailable (${err.message}).`),
                { enableHighAccuracy: true, timeout: 8000 },
              );
            }}
          >
            Measure straight-line distance
          </button>
        </div>
      </div>

      {locMsg && (
        <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-950">
          {locMsg}
        </div>
      )}

      <div className="grid sm:grid-cols-2 lg:grid-cols-5 gap-2 items-end">
        <label className="text-xs sm:col-span-2">
          <span className="inline-flex items-center gap-1">
            <Search size={13} aria-hidden="true" />
            <span>Search area, facility, or landmark</span>
          </span>
          <input placeholder="Filter by name or area…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <label className="text-xs">
          <span>Type</span>
          <select value={facilityType} onChange={(e) => setFacilityType(e.target.value)}>
            <option value="all">All entries</option>
            <option value="shelter">Shelters</option>
            <option value="depot">Depots</option>
            <option value="unverified_landmark">Reference landmarks</option>
          </select>
        </label>
        <label className="text-xs">
          <span>Service / Accessibility</span>
          <input
            placeholder="e.g. water, ramp"
            value={serviceFilter || accessFilter}
            onChange={(e) => {
              setServiceFilter(e.target.value);
              setAccessFilter("");
            }}
          />
        </label>
        <label className="inline-flex items-center gap-2 text-xs min-h-[48px] px-2">
          <input type="checkbox" checked={verifiedOnly} onChange={(e) => setVerifiedOnly(e.target.checked)} />
          <span>Verified shelters only</span>
        </label>
      </div>

      {showMap && online && !lowBandwidth && (
        <MapView
          viewport={geoCache?.viewport || viewport}
          role="citizen"
          mode="live"
          extraLayers={facilityMapLayers}
          compact={true}
          heightClass="h-[300px]"
          title="Public shelter & facility map"
        />
      )}

      {filtered.length === 0 ? (
        <EmptyState
          title="No verified shelter directory entries match right now"
          detail="Missing directory coverage does not disable help requests. Staff add verified sites once field authorization completes."
          actionLabel="Report a need or stranded group"
          onAction={() => onOpenReport(query || undefined)}
        />
      ) : (
        <div className="space-y-3">
          {filtered.map((entry) => (
            <article key={entry.id} className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Building2 size={16} className={entry.verifiedShelter ? "text-[#006B60]" : "text-slate-500"} aria-hidden="true" />
                  <strong className="text-base text-[#122F40]">{entry.name}</strong>
                </div>
                <span
                  className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold border ${
                    entry.verifiedShelter
                      ? "bg-[#E6F2F0] text-[#006B60] border-teal-300"
                      : "bg-slate-100 text-slate-700 border-slate-300"
                  }`}
                >
                  {entry.verifiedShelter && <ShieldCheck size={12} aria-hidden="true" />}
                  {entry.statusLabel}
                </span>
              </div>

              <div className="text-xs text-slate-700 grid sm:grid-cols-2 lg:grid-cols-4 gap-1.5">
                <div>Landmark: {entry.landmark}</div>
                <div>
                  Capacity:{" "}
                  <strong>
                    {entry.availablePlaces != null
                      ? `${entry.availablePlaces} places open`
                      : entry.capacity != null
                        ? `${entry.capacity} confirmed total`
                        : "Capacity unknown"}
                  </strong>
                </div>
                <div>
                  Services: {entry.services.length > 0 ? entry.services.join(", ") : "Not specified"}
                </div>
                <div>
                  Access: <strong>{entry.accessLabel}</strong>
                  {entry.straightLineKm != null && !entry.travelRouteEligible
                    ? ` · Straight-line ~${entry.straightLineKm} km (not route distance)`
                    : ""}
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <small className="text-slate-600">
                  {entry.verifiedAt ? `Last confirmed: ${formatIST(entry.verifiedAt)}` : "Unverified reference entry"}
                </small>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="text-sm" onClick={() => onOpenDetail(entry.id)}>
                    View details
                  </button>
                  {!entry.verifiedShelter && (
                    <span className="text-xs text-slate-500 self-center">
                      No navigation link (unverified site)
                    </span>
                  )}
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}

// --- 15 · Shelter & facility detail (/citizen#/shelters/detail) ---

export function CitizenShelterDetail({
  geoCache,
  facilityId,
  online,
  lowBandwidth,
  onBack,
  onViewOnAreaMap,
  onReportProblem,
}: {
  geoCache: CitizenGeoCache | null;
  facilityId: string;
  online: boolean;
  lowBandwidth: boolean;
  onBack: () => void;
  onViewOnAreaMap: (id: string) => void;
  onReportProblem: (landmark: string, lat: number | null, lon: number | null) => void;
}) {
  const entry: NormalizedDirectoryEntry | null = useMemo(() => {
    const all = normalizeDirectoryEntries(geoCache);
    return all.find((e) => e.id === facilityId) || null;
  }, [facilityId, geoCache]);

  const [revealPhone, setRevealPhone] = useState(false);

  if (!entry) {
    return (
      <section className="panel space-y-4">
        <EmptyState
          title="Facility not found"
          detail="Return to the directory to choose a verified facility or landmark."
          actionLabel="Back to shelters"
          onAction={onBack}
        />
      </section>
    );
  }

  return (
    <section className="panel space-y-4" aria-label="Facility detail">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <p className="eyebrow m-0">{entry.verifiedShelter ? "Verified shelter" : "Unverified reference point"}</p>
          <h1 className="text-xl m-0">{entry.name}</h1>
        </div>
        <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-sm">
          <ArrowLeft size={16} aria-hidden="true" />
          <span>Back to directory</span>
        </button>
      </div>

      <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
        <strong>Road access status:</strong> {entry.accessLabel}. An active shelter listing never implies approach roads are clear or safe.
      </div>

      <dl className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm rounded-xl border border-slate-200 bg-slate-50 p-4 m-0">
        <div>
          <dt className="text-xs text-slate-600">Status</dt>
          <dd className="font-semibold text-[#122F40] m-0">{entry.statusLabel}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Address &amp; landmark</dt>
          <dd className="m-0">{entry.address} ({entry.landmark})</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Confirmed places / capacity</dt>
          <dd className="font-semibold m-0">
            {entry.availablePlaces != null
              ? `${entry.availablePlaces} available`
              : entry.capacity != null
                ? `${entry.capacity} total capacity`
                : "Capacity unknown"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Confirmed services</dt>
          <dd className="m-0">{entry.services.length > 0 ? entry.services.join(", ") : "None listed"}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Accessibility features</dt>
          <dd className="m-0">{entry.accessibility.length > 0 ? entry.accessibility.join(", ") : "Not verified"}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-600">Last confirmation</dt>
          <dd className="m-0">{entry.verifiedAt ? formatIST(entry.verifiedAt) : "Not verified"}</dd>
        </div>
      </dl>

      <div className="rounded-xl border border-slate-200 bg-white p-3.5 flex flex-wrap items-center justify-between gap-2 text-sm">
        <div>
          <strong>Official public contact:</strong>{" "}
          {entry.publicContact && entry.contactSource
            ? revealPhone
              ? `${entry.publicContact} (${entry.contactSource})`
              : `Available from ${entry.contactSource}`
            : "No verified public contact supplied"}
        </div>
        {entry.publicContact && entry.contactSource && (
          revealPhone ? (
            <a
              href={`tel:${entry.publicContact.replace(/[^+\d]/g, "")}`}
              className="nav-pill primary no-underline inline-flex items-center gap-1.5 text-sm"
            >
              <Phone size={14} aria-hidden="true" />
              <span>Call {entry.publicContact}</span>
            </a>
          ) : (
            <button type="button" className="text-sm" onClick={() => setRevealPhone(true)}>
              Show public number
            </button>
          )
        )}
      </div>

      {entry.latitude != null && entry.longitude != null && online && !lowBandwidth && (
        <MapView
          viewport={{ lat: entry.latitude, lon: entry.longitude, zoom: 14 }}
          role="citizen"
          mode="live"
          pin={{ lat: entry.latitude, lon: entry.longitude }}
          extraLayers={
            entry.travelRouteEligible && entry.eligibleRouteGeoJson
              ? {
                  routes: {
                    type: "FeatureCollection",
                    features: [
                      {
                        type: "Feature",
                        id: `${entry.id}_route`,
                        geometry: entry.eligibleRouteGeoJson,
                        properties: { id: entry.id, name: "Verified access route" },
                      },
                    ],
                  },
                }
              : undefined
          }
          compact={true}
          heightClass="h-[260px]"
          title={`${entry.name} location map`}
        />
      )}

      <div className="flex flex-wrap gap-2">
        {entry.latitude != null && entry.longitude != null && (
          <button
            type="button"
            className="text-sm inline-flex items-center gap-1.5"
            onClick={() => onViewOnAreaMap(entry.id)}
          >
            <MapPin size={15} aria-hidden="true" />
            <span>View on area map</span>
          </button>
        )}
        <button
          type="button"
          className="warn text-sm"
          onClick={() => onReportProblem(entry.name, entry.latitude, entry.longitude)}
        >
          Report a problem here
        </button>
      </div>
    </section>
  );
}
