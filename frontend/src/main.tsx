import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { RadioTower, KeyRound, Radio, LogOut } from "lucide-react";
import {
  api,
  fetchManifest,
  formatIST,
  getAuthToken,
  setAuthCredentials,
  urls,
  type Area,
  type AuthUser,
  type CitizenReportItem,
  type Health,
  type Incident,
  type IncidentState,
  type MapManifest,
  type SourcesStatus,
} from "./client";
import { Citizen } from "./Citizen";
import { CommandDesk, IncidentOnboarding, RescueDesk, ResourcesDesk } from "./Desks";
import "./style.css";

function StaffWorkspace({
  desk,
  viewport,
}: {
  desk: Exclude<Area, "citizen">;
  viewport: { lat: number; lon: number; zoom: number };
}) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [activeIncId, setActiveIncId] = useState("");
  const [state, setState] = useState<IncidentState | null>(null);
  const [unassigned, setUnassigned] = useState<CitizenReportItem[]>([]);
  const [manifest, setManifest] = useState<MapManifest | null>(null);
  const [layers, setLayers] = useState<Record<string, GeoJSON.FeatureCollection>>({});
  const [sources, setSources] = useState<SourcesStatus | null>(null);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState(false);
  const [lastSynced, setLastSynced] = useState<string | null>(null);

  const cursorRef = useRef(0);
  const etagRef = useRef("");
  const manifestAbortRef = useRef<AbortController | null>(null);

  const loadGeoLayers = useCallback(async (incId: string) => {
    const names = [
      "grid",
      "roads",
      "warnings",
      "stations",
      "routes",
      "operations",
      "assets",
      "hazards_candidate",
      "hazards_verified",
      "inspections",
    ] as const;
    const results = await Promise.all(
      names.map((n) =>
        api<GeoJSON.FeatureCollection>(`map/layers/${n}?incident_id=${encodeURIComponent(incId)}`),
      ),
    );
    const next: Record<string, GeoJSON.FeatureCollection> = {};
    names.forEach((n, idx) => {
      next[n] = results[idx];
    });
    setLayers(next);
  }, []);

  const checkManifestOnce = useCallback(
    async (incId: string) => {
      if (!incId) return;
      manifestAbortRef.current?.abort();
      const ctrl = new AbortController();
      manifestAbortRef.current = ctrl;
      try {
        const res = await fetchManifest(incId, etagRef.current, ctrl.signal);
        setLastSynced(new Date().toISOString());
        if (res.unchanged || !res.manifest) return;
        etagRef.current = res.manifest.etag;
        setManifest(res.manifest);
        await loadGeoLayers(incId);
      } catch (ex) {
        if (ex instanceof DOMException && ex.name === "AbortError") return;
      }
    },
    [loadGeoLayers],
  );

  const loadData = useCallback(
    async (targetIncId?: string) => {
      const incList = await api<{ incidents: Incident[] }>("incidents");
      setIncidents(incList.incidents);
      const chosenId = targetIncId || activeIncId || incList.incidents[0]?.id || "";
      if (chosenId !== activeIncId) setActiveIncId(chosenId);

      const src = await api<SourcesStatus>("sources/health");
      setSources(src);

      if (chosenId) {
        const st = await api<IncidentState>(`incidents/${chosenId}/state`);
        setState(st);
        cursorRef.current = Math.max(cursorRef.current, st.cursor);
        await checkManifestOnce(chosenId);
      } else {
        setState(null);
      }

      if (user?.role === "admin" || user?.role === "command") {
        const un = await api<{ reports: CitizenReportItem[] }>("reports/unassigned");
        setUnassigned(un.reports);
      }
      setLastSynced(new Date().toISOString());
    },
    [activeIncId, checkManifestOnce, user?.role],
  );

  useEffect(() => {
    void api<{ user: AuthUser }>("auth/me")
      .then((res) => {
        setAuthCredentials("", res.user.csrf_token || "");
        setUser(res.user);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!user) return;
    etagRef.current = "";
    void loadData().catch((ex) => setErr(ex instanceof Error ? ex.message : "Failed to load"));
  }, [user, activeIncId]);

  // Clock 1: WebSocket push + 5,000 ms visibility-gated manifest recovery check (ETag / 304)
  useEffect(() => {
    if (!user) return;
    let stopped = false;
    let ws: WebSocket | null = null;
    let attempt = 0;
    let retryTimer: number | null = null;

    const connectWs = () => {
      if (stopped) return;
      const proto = location.protocol === "https:" ? "wss://" : "ws://";
      ws = new WebSocket(`${proto}${location.host}/api/ws`);
      ws.onopen = () => {
        attempt = 0;
        ws?.send(JSON.stringify({ token: getAuthToken(), since_id: cursorRef.current }));
        if (activeIncId) void checkManifestOnce(activeIncId);
      };
      ws.onmessage = (msg) => {
        if (stopped) return;
        setLive(true);
        try {
          const data = JSON.parse(msg.data) as {
            type: string;
            events?: Array<{ id: number }>;
            event?: { id: number };
          };
          if (data.type === "ready" && data.events?.length) {
            cursorRef.current = Math.max(cursorRef.current, ...data.events.map((e) => e.id));
            void loadData();
          } else if (data.type === "event" && data.event) {
            cursorRef.current = Math.max(cursorRef.current, data.event.id);
            void loadData();
          }
        } catch {
          // ignore malformed event
        }
      };
      ws.onclose = () => {
        if (stopped) return;
        setLive(false);
        const delay = Math.min(30000, 1000 * 2 ** Math.min(attempt++, 4) + Math.random() * 500);
        retryTimer = window.setTimeout(connectWs, delay);
      };
    };

    connectWs();
    const pollMs = manifest?.manifest_poll_ms || 5000;
    const manifestTimer = window.setInterval(() => {
      if (!stopped && document.visibilityState === "visible" && activeIncId) {
        void checkManifestOnce(activeIncId);
      }
    }, pollMs);

    const onVisible = () => {
      if (document.visibilityState === "visible" && activeIncId) {
        void checkManifestOnce(activeIncId);
      }
    };
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      stopped = true;
      window.clearInterval(manifestTimer);
      document.removeEventListener("visibilitychange", onVisible);
      manifestAbortRef.current?.abort();
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      ws?.close();
    };
  }, [user, activeIncId, manifest?.manifest_poll_ms, checkManifestOnce, loadData]);

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      const res = await api<{ user: AuthUser; csrf_token: string; token: string }>("auth/login", {
        body: { username, password },
      });
      setAuthCredentials(res.token, res.csrf_token);
      setUser(res.user);
      setPassword("");
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleLogout() {
    try {
      await api("auth/logout", { method: "POST" });
    } finally {
      setAuthCredentials("", "");
      setUser(null);
      setState(null);
    }
  }

  if (!user) {
    return (
      <form className="panel max-w-md mx-auto mt-8" onSubmit={handleLogin}>
        <KeyRound className="text-tide" size={24} />
        <h2>Sign in to {urls[desk]}</h2>
        <p>
          Individual operator authentication is required. Provision initial
          accounts on the server via <code>python -m api.cli bootstrap-admin</code>.
        </p>
        <label>
          Username
          <input required value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" />
        </label>
        <label>
          Password
          <input required type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
        </label>
        {err && <p role="alert" className="text-rose-800">{err}</p>}
        <button className="primary" disabled={busy}>
          Sign in
        </button>
      </form>
    );
  }

  return (
    <div className="space-y-4">
      <div className="row">
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip">
            <Radio size={14} /> {live ? "Live" : "Offline / 5s manifest"}
          </span>
          <span className="chip">
            {user.display_name} ({user.role})
          </span>
          {lastSynced && <span className="chip">Synced {formatIST(lastSynced)}</span>}
          {incidents.length > 0 && (
            <select
              className="max-w-xs"
              value={activeIncId}
              onChange={(e) => {
                etagRef.current = "";
                setActiveIncId(e.target.value);
              }}
              aria-label="Select incident"
            >
              {incidents.map((inc) => (
                <option key={inc.id} value={inc.id}>
                  {inc.title} ({inc.area_name})
                </option>
              ))}
            </select>
          )}
        </div>
        <button className="inline-flex items-center gap-1.5" onClick={() => void handleLogout()}>
          <LogOut size={14} />
          Sign out
        </button>
      </div>

      {err && (
        <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-sm">
          {err}
        </div>
      )}

      {!state ? (
        <IncidentOnboarding
          user={user}
          onCreated={async (id) => {
            setActiveIncId(id);
            await loadData(id);
          }}
        />
      ) : desk === "command" ? (
        <CommandDesk
          state={state}
          unassigned={unassigned}
          manifest={manifest}
          layers={layers}
          live={live}
          lastSynced={lastSynced}
          sources={sources}
          viewport={viewport}
          refresh={() => loadData(state.incident.id)}
          onSelectIncident={async (id) => {
            setActiveIncId(id);
            await loadData(id);
          }}
          onErr={setErr}
        />
      ) : desk === "rescue" ? (
        <RescueDesk
          state={state}
          manifest={manifest}
          layers={layers}
          viewport={viewport}
          refresh={() => loadData(state.incident.id)}
          onErr={setErr}
        />
      ) : (
        <ResourcesDesk
          state={state}
          refresh={() => loadData(state.incident.id)}
          onErr={setErr}
        />
      )}
    </div>
  );
}

const rawPath = location.pathname.slice(1) as Area;
const current: Area = Object.hasOwn(urls, rawPath) ? rawPath : "citizen";

function App() {
  const [health, setHealth] = useState<Health | null>(null);

  useEffect(() => {
    void api<Health>("health").then(setHealth).catch(() => {});
  }, []);

  const viewport = health?.map_viewport || { lat: 19.239, lon: 73.13, zoom: 13 };

  return (
    <>
      <header className="bg-ink text-white">
        <div className="max-w-6xl mx-auto px-4 md:px-7 py-4 row">
          <div className="flex items-center gap-2 tracking-[.12em] font-bold">
            <RadioTower size={24} className="text-[#6ee8c4]" /> DRISHTI
          </div>
          <nav className="flex flex-wrap gap-1">
            {(Object.keys(urls) as Area[]).map((k) => (
              <a
                key={k}
                href={"/" + k}
                aria-current={k === current ? "page" : undefined}
                className={
                  "px-3 rounded-lg py-2 text-sm font-medium " +
                  (k === current ? "bg-white text-ink" : "text-slate-200 hover:bg-white/10")
                }
              >
                {urls[k]}
              </a>
            ))}
          </nav>
        </div>
      </header>
      <main className="max-w-6xl mx-auto px-4 md:px-7 py-6 space-y-5">
        <div className="row">
          <div>
            <div className="eyebrow mb-1">DRISHTI · Supervised Flood Coordination</div>
            <h1>
              {urls[current]} {current === "citizen" ? "intake" : "workspace"}
            </h1>
          </div>
          <span className="text-xs font-semibold rounded-lg px-3 py-2 bg-amber-100 text-amber-950">
            Pilot · No connection to emergency services
          </span>
        </div>

        {health?.database === "unavailable" && (
          <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-sm">
            Database unavailable: {health.database_error || "Check PostgreSQL/PostGIS configuration."}
          </div>
        )}

        {current === "citizen" ? (
          <Citizen viewport={viewport} />
        ) : (
          <StaffWorkspace desk={current} viewport={viewport} />
        )}

        <footer className="py-6 text-center text-xs text-slate-500">
          DRISHTI Pilot · Times displayed in Asia/Kolkata · Authorized human approval required for assignments and dispatch
        </footer>
      </main>
    </>
  );
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

createRoot(document.getElementById("root")!).render(<App />);
