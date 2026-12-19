import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { AlertCircle, ArrowRight, Eye, EyeOff, HelpCircle, KeyRound, Lock, ShieldCheck } from "lucide-react";
import {
  ApiError,
  api,
  fetchManifest,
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
import { CommandDesk, IncidentOnboarding, RescueDesk, ResourcesDesk, type CommandTab } from "./Desks";
import { AppShell, ErrorState, StatusStrip } from "./shared";
import { getConfiguredDefaultViewport } from "./map/layerRegistry";
import {
  ALL_GIS_LAYER_NAMES,
  applyOptimisticRouteWithdrawal,
  CoalescedRevisionTracker,
  computeBackoffDelayMs,
  detectInvalidatedRoutes,
  diffManifestChangedLayers,
  makeScopeKey,
  type ConnectionHealth,
  type GisLayerName,
  type OutboxStreamEvent,
} from "./syncStore";
import {
  clearWalkthroughState,
  isWalkthroughMode,
  loadWalkthroughState,
  saveWalkthroughState,
  WALKTHROUGH_BUILD,
} from "./walkthrough";
import "./style.css";

type StaffDesk = Exclude<Area, "citizen">;
type AuthFailureKind = "wrong_desk" | "rejected_key" | "unreachable" | "session_expired" | null;

const DESK_META: Record<StaffDesk, { roleName: string; title: string; purpose: string }> = {
  command: {
    roleName: "Command",
    title: "Command Desk",
    purpose: "Review citizen requests, verify silent communities, manage road closures, and supervise rescue approvals.",
  },
  rescue: {
    roleName: "Rescue",
    title: "Rescue Team Desk",
    purpose: "Inspect approved assignments, report field team coordinates, and log verified road inspections.",
  },
  resources: {
    roleName: "Resources",
    title: "Resource Management Desk",
    purpose: "Verify warehouse stock balances, track supply requests, and confirm supervised dispatches.",
  },
};

function roleAllowedForDesk(role: AuthUser["role"], desk: StaffDesk): boolean {
  return role === "admin" || role === desk;
}

function defaultDeskForRole(role: AuthUser["role"]): StaffDesk {
  return role === "admin" ? "command" : role;
}

function authFailureText(
  kind: AuthFailureKind,
  desk: StaffDesk,
  userRole: AuthUser["role"] | null,
): string {
  if (kind === "rejected_key") {
    return "Username or desk access key was rejected. Verify your credentials and try again.";
  }
  if (kind === "wrong_desk") {
    const allowedDesk = userRole ? defaultDeskForRole(userRole) : desk;
    const roleLabel = userRole === "admin" ? "Admin" : DESK_META[allowedDesk].roleName;
    return `Signed-in role (${roleLabel}) cannot open ${DESK_META[desk].title}. Switch to ${DESK_META[allowedDesk].title} or lock and sign in with another account.`;
  }
  if (kind === "session_expired") {
    return "Your staff session expired or was locked. Sign in again to reopen this desk.";
  }
  if (kind === "unreachable") {
    return "DRISHTI backend service is unreachable right now. Wait a moment and retry, or verify the local server is running.";
  }
  return "";
}

function StaffWorkspace({
  desk,
  cmdTab,
  onCmdTabChange,
  onNavigateArea,
  walkthroughActive,
  viewport,
}: {
  desk: StaffDesk;
  cmdTab: CommandTab;
  onCmdTabChange: (tab: CommandTab) => void;
  onNavigateArea: (area: Area, nextTab?: CommandTab) => void;
  walkthroughActive: boolean;
  viewport: { lat: number; lon: number; zoom: number };
}) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authBooting, setAuthBooting] = useState(true);
  const [authFailure, setAuthFailure] = useState<AuthFailureKind>(null);
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [activeIncId, setActiveIncId] = useState("");
  const [state, setState] = useState<IncidentState | null>(null);
  const [unassigned, setUnassigned] = useState<CitizenReportItem[]>([]);
  const [manifest, setManifest] = useState<MapManifest | null>(null);
  const [layers, setLayers] = useState<Record<string, GeoJSON.FeatureCollection>>({});
  const [sources, setSources] = useState<SourcesStatus | null>(null);
  const [hydratedDesk, setHydratedDesk] = useState<StaffDesk | null>(null);
  const [practiceDesk, setPracticeDesk] = useState<StaffDesk>(() => {
    if (!walkthroughActive) return desk;
    const saved = loadWalkthroughState().practiceRole;
    return saved || desk;
  });

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const [err, setErr] = useState("");
  const [invalidationNotice, setInvalidationNotice] = useState("");
  const [invalidationSeq, setInvalidationSeq] = useState(0);
  const [syncSeq, setSyncSeq] = useState(0);
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState(false);
  const [navigatorOnline, setNavigatorOnline] = useState<boolean>(
    typeof navigator !== "undefined" ? navigator.onLine : true,
  );
  const [serviceTime, setServiceTime] = useState<string | null>(null);
  const [lastSynced, setLastSynced] = useState<string | null>(null);
  const [syncFailed, setSyncFailed] = useState(false);

  const authEpochRef = useRef(0);
  const trackerRef = useRef(new CoalescedRevisionTracker());
  const etagRef = useRef("");
  const prevManifestRef = useRef<MapManifest | null>(null);
  const prevRoutesRef = useRef(state?.routes || []);
  const pollAttemptRef = useRef(0);
  const backoffUntilRef = useRef(0);
  const inFlightRefreshRef = useRef<Promise<void> | null>(null);
  const queuedRefreshRef = useRef<{ incId?: string; layers?: GisLayerName[] } | null>(null);
  const wasDisconnectedRef = useRef(false);

  const dataAbortRef = useRef<AbortController | null>(null);
  const manifestAbortRef = useRef<AbortController | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const prevDeskRef = useRef<StaffDesk>(desk);

  const activeIncIdRef = useRef(activeIncId);
  activeIncIdRef.current = activeIncId;
  const userRef = useRef(user);
  userRef.current = user;
  const deskRef = useRef(desk);
  deskRef.current = desk;
  const walkthroughRef = useRef(walkthroughActive);
  walkthroughRef.current = walkthroughActive;
  const liveRef = useRef(live);
  liveRef.current = live;
  const manifestPollMsRef = useRef(5000);
  manifestPollMsRef.current = Math.max(5000, manifest?.manifest_poll_ms || 5000);

  const clearStaffData = useCallback((opts: { lockUser: boolean; failure?: AuthFailureKind }) => {
    authEpochRef.current += 1;
    dataAbortRef.current?.abort();
    dataAbortRef.current = null;
    manifestAbortRef.current?.abort();
    manifestAbortRef.current = null;
    if (wsRef.current) {
      wsRef.current.onclose = null;
      wsRef.current.onmessage = null;
      wsRef.current.onopen = null;
      wsRef.current.close();
      wsRef.current = null;
    }
    trackerRef.current.resetAll();
    etagRef.current = "";
    prevManifestRef.current = null;
    prevRoutesRef.current = [];
    pollAttemptRef.current = 0;
    backoffUntilRef.current = 0;
    inFlightRefreshRef.current = null;
    queuedRefreshRef.current = null;
    wasDisconnectedRef.current = false;
    setIncidents([]);
    setActiveIncId("");
    setState(null);
    setUnassigned([]);
    setManifest(null);
    setLayers({});
    setSources(null);
    setHydratedDesk(null);
    setLive(false);
    setServiceTime(null);
    setLastSynced(null);
    setSyncFailed(false);
    setInvalidationNotice("");
    setInvalidationSeq((v) => v + 1);
    setErr("");
    setPassword("");
    setShowPassword(false);
    if (opts.lockUser) {
      setAuthCredentials("", "");
      setUser(null);
    }
    if (opts.failure !== undefined) {
      setAuthFailure(opts.failure);
    }
  }, []);

  const handleSessionExpired = useCallback(() => {
    clearStaffData({ lockUser: true, failure: "session_expired" });
  }, [clearStaffData]);

  const loadGeoLayers = useCallback(
    async (incId: string, signal: AbortSignal, epoch: number, onlyLayers?: readonly GisLayerName[]) => {
      const names = (onlyLayers && onlyLayers.length > 0 ? onlyLayers : ALL_GIS_LAYER_NAMES) as readonly GisLayerName[];
      const results = await Promise.all(
        names.map((n) =>
          api<GeoJSON.FeatureCollection>(`map/layers/${n}?incident_id=${encodeURIComponent(incId)}`, { signal }),
        ),
      );
      if (signal.aborted || authEpochRef.current !== epoch) return;
      setLayers((prev) => {
        const next: Record<string, GeoJSON.FeatureCollection> = { ...prev };
        names.forEach((n, idx) => {
          next[n] = results[idx];
        });
        return next;
      });
    },
    [],
  );

  const checkManifestOnce = useCallback(
    async (incId: string, epoch = authEpochRef.current) => {
      if (!incId || authEpochRef.current !== epoch) return;
      if (Date.now() < backoffUntilRef.current) return;
      manifestAbortRef.current?.abort();
      const ctrl = new AbortController();
      manifestAbortRef.current = ctrl;
      try {
        const res = await fetchManifest(incId, etagRef.current, ctrl.signal);
        if (ctrl.signal.aborted || authEpochRef.current !== epoch) return;
        pollAttemptRef.current = 0;
        backoffUntilRef.current = 0;
        setSyncFailed(false);
        const stamped = res.serverTime || new Date().toISOString();
        setServiceTime(stamped);
        setLastSynced(stamped);
        if (res.unchanged || !res.manifest) return;
        const changedLayers = diffManifestChangedLayers(prevManifestRef.current, res.manifest);
        etagRef.current = res.manifest.etag;
        prevManifestRef.current = res.manifest;
        setManifest(res.manifest);
        trackerRef.current.bumpCursor(res.manifest.cursor);
        await loadGeoLayers(incId, ctrl.signal, epoch, changedLayers);
        if (!ctrl.signal.aborted && authEpochRef.current === epoch) {
          setSyncSeq((v) => v + 1);
        }
      } catch (ex) {
        if (ex instanceof DOMException && ex.name === "AbortError") return;
        if (authEpochRef.current !== epoch) return;
        if (ex instanceof ApiError && ex.status === 401) {
          handleSessionExpired();
          return;
        }
        pollAttemptRef.current += 1;
        const retryMs = ex instanceof ApiError ? ex.retryAfterMs : undefined;
        backoffUntilRef.current =
          Date.now() + computeBackoffDelayMs(pollAttemptRef.current, manifestPollMsRef.current, retryMs);
        setSyncFailed(true);
      }
    },
    [handleSessionExpired, loadGeoLayers],
  );

  const executeLoadData = useCallback(
    async (targetIncId?: string, onlyLayers?: GisLayerName[]) => {
      const currentUser = userRef.current;
      const targetDesk = deskRef.current;
      if (!currentUser || !roleAllowedForDesk(currentUser.role, targetDesk)) return;

      dataAbortRef.current?.abort();
      const ctrl = new AbortController();
      dataAbortRef.current = ctrl;
      const epoch = authEpochRef.current;

      try {
        const incList = await api<{ incidents: Incident[] }>("incidents", { signal: ctrl.signal });
        if (ctrl.signal.aborted || authEpochRef.current !== epoch) return;
        setIncidents(incList.incidents);
        const chosenId = targetIncId || activeIncIdRef.current || incList.incidents[0]?.id || "";
        if (chosenId !== activeIncIdRef.current) setActiveIncId(chosenId);

        const src = await api<SourcesStatus>("sources/health", { signal: ctrl.signal });
        if (ctrl.signal.aborted || authEpochRef.current !== epoch) return;
        setSources(src);

        if (chosenId) {
          const st = await api<IncidentState>(`incidents/${chosenId}/state`, { signal: ctrl.signal });
          if (ctrl.signal.aborted || authEpochRef.current !== epoch) return;

          const modeScope: "live" | "exercise" | "replay" =
            walkthroughRef.current || st.incident.title.includes("[DEMO ONLY]") ? "exercise" : "live";
          const scopeKey = makeScopeKey({
            userId: currentUser.id,
            role: currentUser.role,
            desk: targetDesk,
            incidentId: chosenId,
            mode: modeScope,
          });
          if (!trackerRef.current.shouldAcceptSnapshot(scopeKey, st.cursor)) {
            return; // reject out-of-order older state snapshot
          }
          trackerRef.current.bumpCursor(st.cursor);

          const newlyInvalidated = detectInvalidatedRoutes(prevRoutesRef.current, st.routes);
          prevRoutesRef.current = st.routes;
          if (newlyInvalidated.length > 0) {
            setInvalidationSeq((v) => v + 1);
            setInvalidationNotice(
              `Route invalidated (${newlyInvalidated.map((r) => `v${r.version_num}`).join(", ")}): ${
                newlyInvalidated[0].invalidated_reason || "Road or field observation updated"
              }. Pending confirmation dialogs closed.`,
            );
          }

          setState(st);
          await checkManifestOnce(chosenId, epoch);
          if (onlyLayers && onlyLayers.length > 0 && !ctrl.signal.aborted && authEpochRef.current === epoch) {
            await loadGeoLayers(chosenId, ctrl.signal, epoch, onlyLayers);
          }
          if (ctrl.signal.aborted || authEpochRef.current !== epoch) return;
        } else {
          setState(null);
          prevRoutesRef.current = [];
        }

        if (currentUser.role === "admin" || currentUser.role === "command") {
          const un = await api<{ reports: CitizenReportItem[] }>("reports/unassigned", { signal: ctrl.signal });
          if (ctrl.signal.aborted || authEpochRef.current !== epoch) return;
          setUnassigned(un.reports);
        } else {
          setUnassigned([]);
        }

        setHydratedDesk(targetDesk);
        setSyncFailed(false);
        setSyncSeq((v) => v + 1);
        setLastSynced((prev) => prev || new Date().toISOString());
      } catch (ex) {
        if (ex instanceof DOMException && ex.name === "AbortError") return;
        if (authEpochRef.current !== epoch) return;
        if (ex instanceof ApiError && ex.status === 401) {
          handleSessionExpired();
          return;
        }
        if (ex instanceof ApiError && ex.status === 403) {
          setAuthFailure("wrong_desk");
          return;
        }
        setSyncFailed(true);
        setErr(
          ex instanceof ApiError && ex.status < 500
            ? "Could not refresh incident data for this desk."
            : "DRISHTI backend service is temporarily unreachable.",
        );
      }
    },
    [checkManifestOnce, handleSessionExpired, loadGeoLayers],
  );

  const loadData = useCallback(
    async (targetIncId?: string, onlyLayers?: GisLayerName[]) => {
      if (inFlightRefreshRef.current) {
        const mergedLayers = new Set<GisLayerName>(queuedRefreshRef.current?.layers || []);
        (onlyLayers || []).forEach((l) => mergedLayers.add(l));
        queuedRefreshRef.current = {
          incId: targetIncId ?? queuedRefreshRef.current?.incId,
          layers: mergedLayers.size > 0 ? Array.from(mergedLayers) : undefined,
        };
        await inFlightRefreshRef.current;
        return;
      }

      const runPromise = (async () => {
        let nextIncId = targetIncId;
        let nextLayers = onlyLayers;
        while (true) {
          await executeLoadData(nextIncId, nextLayers);
          const queued = queuedRefreshRef.current;
          queuedRefreshRef.current = null;
          if (!queued) break;
          nextIncId = queued.incId;
          nextLayers = queued.layers;
        }
      })();

      inFlightRefreshRef.current = runPromise;
      try {
        await runPromise;
      } finally {
        if (inFlightRefreshRef.current === runPromise) {
          inFlightRefreshRef.current = null;
        }
      }
    },
    [executeLoadData],
  );

  const loadDataRef = useRef(loadData);
  loadDataRef.current = loadData;
  const checkManifestRef = useRef(checkManifestOnce);
  checkManifestRef.current = checkManifestOnce;
  const handleSessionExpiredRef = useRef(handleSessionExpired);
  handleSessionExpiredRef.current = handleSessionExpired;

  useEffect(() => {
    const onOnline = () => {
      setNavigatorOnline(true);
      if (wasDisconnectedRef.current && userRef.current && roleAllowedForDesk(userRef.current.role, deskRef.current)) {
        wasDisconnectedRef.current = false;
        void loadDataRef.current(activeIncIdRef.current || undefined);
      }
    };
    const onOffline = () => {
      setNavigatorOnline(false);
      wasDisconnectedRef.current = true;
    };
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    const bootEpoch = authEpochRef.current;
    void api<{ user: AuthUser }>("auth/me", { signal: ctrl.signal })
      .then((res) => {
        if (ctrl.signal.aborted || authEpochRef.current !== bootEpoch) return;
        setAuthCredentials("", res.user.csrf_token || "");
        setUser(res.user);
        setAuthFailure(roleAllowedForDesk(res.user.role, desk) ? null : "wrong_desk");
      })
      .catch((ex) => {
        if (ctrl.signal.aborted || authEpochRef.current !== bootEpoch) return;
        if (ex instanceof TypeError || (ex instanceof ApiError && ex.status >= 500)) {
          setAuthFailure("unreachable");
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted && authEpochRef.current === bootEpoch) {
          setAuthBooting(false);
        }
      });
    return () => ctrl.abort();
  }, []);

  useEffect(() => {
    if (prevDeskRef.current !== desk) {
      prevDeskRef.current = desk;
      clearStaffData({
        lockUser: false,
        failure: user && !roleAllowedForDesk(user.role, desk) ? "wrong_desk" : null,
      });
    }
    if (!walkthroughActive && practiceDesk !== desk) {
      setPracticeDesk(desk);
    }
  }, [clearStaffData, desk, practiceDesk, user, walkthroughActive]);

  useEffect(() => {
    if (!user || !roleAllowedForDesk(user.role, desk)) return;
    etagRef.current = "";
    prevManifestRef.current = null;
    void loadDataRef.current();
  }, [user?.id, user?.role, desk, activeIncId]);

  // Clock 1: Single authenticated WebSocket per staff session + single 5s fallback manifest check
  useEffect(() => {
    if (!user || !roleAllowedForDesk(user.role, desk)) return;
    let stopped = false;
    const epoch = authEpochRef.current;
    let attempt = 0;
    let retryTimer: number | null = null;

    const connectWs = () => {
      if (stopped || authEpochRef.current !== epoch) return;
      if (wsRef.current && (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)) {
        return;
      }
      const proto = location.protocol === "https:" ? "wss://" : "ws://";
      const ws = new WebSocket(`${proto}${location.host}/api/ws`);
      wsRef.current = ws;

      ws.onopen = () => {
        if (stopped || authEpochRef.current !== epoch) {
          ws.close();
          return;
        }
        attempt = 0;
        setLive(true);
        setSyncFailed(false);
        ws.send(JSON.stringify({ token: getAuthToken(), since_id: trackerRef.current.getCursor() }));
        if (wasDisconnectedRef.current) {
          wasDisconnectedRef.current = false;
          void loadDataRef.current(activeIncIdRef.current || undefined);
        } else if (activeIncIdRef.current) {
          void checkManifestRef.current(activeIncIdRef.current, epoch);
        }
      };

      ws.onmessage = (msg) => {
        if (stopped || authEpochRef.current !== epoch) return;
        setLive(true);
        try {
          const data = JSON.parse(msg.data) as {
            type: string;
            events?: OutboxStreamEvent[];
            event?: OutboxStreamEvent;
          };
          const incoming: OutboxStreamEvent[] =
            data.type === "ready" && data.events?.length
              ? data.events
              : data.type === "event" && data.event
                ? [data.event]
                : [];
          if (!incoming.length) return;

          const result = trackerRef.current.acceptStreamEvents(incoming, activeIncIdRef.current);
          if (!result.hasNewRevision) return;

          if (result.routeInvalidation) {
            const invalidEvt = result.routeInvalidation;
            setState((prevSt) => {
              const applied = applyOptimisticRouteWithdrawal(prevSt, undefined, invalidEvt);
              if (applied.withdrawnIds.length > 0 && applied.reason) {
                setInvalidationSeq((v) => v + 1);
                setInvalidationNotice(applied.reason);
              }
              return applied.nextState;
            });
            setLayers((prevLayers) => {
              const applied = applyOptimisticRouteWithdrawal(null, prevLayers.routes, invalidEvt);
              return applied.nextRouteLayer ? { ...prevLayers, routes: applied.nextRouteLayer } : prevLayers;
            });
          }

          void loadDataRef.current(activeIncIdRef.current || undefined, result.affectedLayers);
        } catch {
          // ignore malformed event
        }
      };

      ws.onclose = (ev) => {
        if (wsRef.current === ws) wsRef.current = null;
        if (stopped || authEpochRef.current !== epoch) return;
        setLive(false);
        wasDisconnectedRef.current = true;
        if (ev.code === 1008 || ev.code === 4401) {
          handleSessionExpiredRef.current();
          return;
        }
        const delay = Math.min(30000, 1000 * 2 ** Math.min(attempt++, 4) + Math.random() * 500);
        retryTimer = window.setTimeout(connectWs, delay);
      };
    };

    connectWs();

    const fallbackInterval = window.setInterval(() => {
      if (
        stopped ||
        authEpochRef.current !== epoch ||
        document.visibilityState !== "visible" ||
        !navigator.onLine ||
        !activeIncIdRef.current
      ) {
        return;
      }
      // Run 5-second manifest/revision fallback check cleanly without re-creating intervals on rerenders
      if (!liveRef.current || Date.now() >= backoffUntilRef.current) {
        void checkManifestRef.current(activeIncIdRef.current, epoch);
      }
    }, 5000);

    const onVisible = () => {
      if (
        !stopped &&
        authEpochRef.current === epoch &&
        document.visibilityState === "visible" &&
        navigator.onLine &&
        activeIncIdRef.current
      ) {
        void checkManifestRef.current(activeIncIdRef.current, epoch);
      }
    };
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      stopped = true;
      window.clearInterval(fallbackInterval);
      document.removeEventListener("visibilitychange", onVisible);
      manifestAbortRef.current?.abort();
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.onmessage = null;
        wsRef.current.onopen = null;
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [user?.id, user?.role]);

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    clearStaffData({ lockUser: false, failure: null });
    setBusy(true);
    const ctrl = new AbortController();
    dataAbortRef.current = ctrl;
    const loginEpoch = authEpochRef.current;

    try {
      const res = await api<{ user: AuthUser; csrf_token: string; token: string }>("auth/login", {
        body: { username: username.trim(), password },
        signal: ctrl.signal,
      });
      if (ctrl.signal.aborted || authEpochRef.current !== loginEpoch) return;
      setAuthCredentials(res.token, res.csrf_token);
      setUser(res.user);
      setPassword("");
      setShowPassword(false);
      if (!roleAllowedForDesk(res.user.role, desk)) {
        setAuthFailure("wrong_desk");
      } else {
        setAuthFailure(null);
      }
    } catch (ex) {
      if (ex instanceof DOMException && ex.name === "AbortError") return;
      if (authEpochRef.current !== loginEpoch) return;
      if (ex instanceof ApiError && (ex.status === 401 || ex.status === 403)) {
        setAuthFailure("rejected_key");
      } else {
        setAuthFailure("unreachable");
      }
    } finally {
      if (authEpochRef.current === loginEpoch) {
        setBusy(false);
      }
    }
  }

  async function handleLock(nextFailure: AuthFailureKind = null) {
    clearStaffData({ lockUser: true, failure: nextFailure });
    try {
      await api("auth/logout", { method: "POST" });
    } catch {
      // client lock already stopped streams, aborted requests, and wiped in-memory session
    }
  }

  function handlePracticeRoleSwitch(nextRole: StaffDesk) {
    if (!walkthroughActive) return;
    clearStaffData({ lockUser: false, failure: null });
    setPracticeDesk(nextRole);
    const current = loadWalkthroughState();
    saveWalkthroughState({ ...current, active: true, practiceRole: nextRole });
    if (nextRole !== desk) {
      onNavigateArea(nextRole, nextRole === "command" ? "overview" : undefined);
    }
  }

  const deskInfo = DESK_META[desk];
  const authorizedForDesk = Boolean(user && roleAllowedForDesk(user.role, desk));
  const activeViewDesk: StaffDesk = walkthroughActive ? practiceDesk : desk;

  if (authBooting) {
    return (
      <section className="panel max-w-md mx-auto mt-8" aria-busy="true" aria-live="polite">
        <div className="flex items-center gap-3">
          <KeyRound className="text-[#006B60] shrink-0" size={24} aria-hidden="true" />
          <div>
            <p className="eyebrow m-0">Protected workspace · {deskInfo.roleName}</p>
            <h1 className="text-xl mt-0.5">{deskInfo.title}</h1>
          </div>
        </div>
        <p className="text-slate-700 m-0">Checking active workspace session…</p>
      </section>
    );
  }

  if (user && !authorizedForDesk) {
    const allowedDesk = defaultDeskForRole(user.role);
    const allowedMeta = DESK_META[allowedDesk];
    return (
      <section className="panel max-w-lg mx-auto mt-8 space-y-4" role="region" aria-label="Workspace access restricted">
        <div className="flex items-start gap-3">
          <AlertCircle className="text-[#B42318] shrink-0 mt-0.5" size={24} aria-hidden="true" />
          <div className="space-y-1">
            <p className="eyebrow m-0 text-[#B42318]">Wrong desk for signed-in role</p>
            <h1 className="text-xl m-0">{deskInfo.title}</h1>
            <p className="text-slate-700 m-0">{deskInfo.purpose}</p>
          </div>
        </div>

        <ErrorState message={authFailureText("wrong_desk", desk, user.role)} />

        <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm text-[#122F40]">
          Signed in as <strong>{user.display_name}</strong> ({user.role}). No data from {deskInfo.title} is loaded.
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            className="primary inline-flex items-center gap-2"
            onClick={() => {
              clearStaffData({ lockUser: false, failure: null });
              onNavigateArea(allowedDesk);
            }}
          >
            <span>Open {allowedMeta.title}</span>
            <ArrowRight size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-1.5"
            onClick={() => void handleLock(null)}
          >
            <Lock size={16} aria-hidden="true" />
            <span>Lock and switch account</span>
          </button>
          <a
            href="/citizen"
            onClick={(e) => {
              e.preventDefault();
              onNavigateArea("citizen");
            }}
            className="nav-pill text-[#006B60] underline underline-offset-4"
          >
            Citizen
          </a>
        </div>
      </section>
    );
  }

  if (!user) {
    const failureMessage = authFailureText(authFailure, desk, null);
    return (
      <form className="panel max-w-md mx-auto mt-6 md:mt-10" onSubmit={handleLogin} noValidate={false}>
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <KeyRound className="text-[#006B60] shrink-0 mt-1" size={24} aria-hidden="true" />
            <div className="space-y-1">
              <p className="eyebrow m-0">Staff role · {deskInfo.roleName}</p>
              <h1 className="text-xl m-0">{deskInfo.title}</h1>
            </div>
          </div>
          <a
            href="/citizen"
            onClick={(e) => {
              e.preventDefault();
              onNavigateArea("citizen");
            }}
            className="nav-pill shrink-0 border border-slate-300 text-[#122F40] hover:bg-slate-100"
          >
            Citizen
          </a>
        </div>

        <p className="text-slate-700 m-0">{deskInfo.purpose}</p>

        {failureMessage && (
          <ErrorState
            message={failureMessage}
            onDismiss={() => setAuthFailure(null)}
          />
        )}

        <label>
          <span>Operator username</span>
          <input
            required
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
            placeholder="e.g. coordinator.kalyan"
          />
        </label>

        <label htmlFor={`desk-key-${desk}`}>
          <span>Password or desk key</span>
          <div className="flex items-center gap-2">
            <input
              id={`desk-key-${desk}`}
              required
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              className="flex-1 min-w-0"
            />
            <button
              type="button"
              className="shrink-0 inline-flex items-center gap-1.5 px-3"
              aria-pressed={showPassword}
              aria-label={showPassword ? "Hide password or desk key" : "Show password or desk key"}
              onClick={() => setShowPassword((prev) => !prev)}
            >
              {showPassword ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
              <span>{showPassword ? "Hide" : "Show"}</span>
            </button>
          </div>
        </label>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <button type="submit" className="primary flex-1 sm:flex-initial" disabled={busy}>
            {busy ? "Checking…" : "Open desk"}
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-1.5 text-sm font-medium border-slate-200"
            aria-expanded={showHelp}
            onClick={() => setShowHelp((prev) => !prev)}
          >
            <HelpCircle size={16} aria-hidden="true" />
            <span>Help</span>
          </button>
        </div>

        {showHelp && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm text-slate-700 space-y-1.5">
            <p className="m-0 font-semibold text-[#122F40]">Provisioned operator sign-in</p>
            <p className="m-0">
              Accounts are created on the server with <code>python -m api.cli bootstrap-admin</code> or{" "}
              <code>python -m api.cli create-user</code>. No keys are saved in browser storage or URLs.
            </p>
            <p className="m-0">
              Need emergency reporting without staff login? Use the{" "}
              <a
                href="/citizen"
                onClick={(e) => {
                  e.preventDefault();
                  onNavigateArea("citizen");
                }}
                className="text-[#006B60] font-semibold underline underline-offset-4"
              >
                Citizen workspace
              </a>
              .
            </p>
          </div>
        )}
      </form>
    );
  }

  const currentIncident = incidents.find((i) => i.id === activeIncId) || state?.incident || null;
  const lastConfirmedAt = serviceTime || lastSynced;
  const lastObservationAt =
    manifest?.analysis?.completed_at ||
    manifest?.analysis?.captured_at ||
    manifest?.weather_observed_at ||
    null;
  const connectionHealth: ConnectionHealth = !navigatorOnline
    ? "offline"
    : live
      ? "connected"
      : syncFailed && !lastConfirmedAt
        ? "unavailable"
        : "reconnecting";
  const isExerciseIncident = Boolean(currentIncident?.title.includes("[DEMO ONLY]"));
  const deskReady = hydratedDesk === desk;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip">
            <ShieldCheck size={15} className="text-[#006B60]" aria-hidden="true" />
            {user.display_name} · {DESK_META[activeViewDesk].roleName}
          </span>
          {currentIncident && (
            <span className="chip">
              {currentIncident.area_name} · {currentIncident.severity}
            </span>
          )}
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

        <div className="flex flex-wrap items-center gap-2">
          {walkthroughActive && (
            <div
              className="inline-flex flex-wrap items-center gap-1 rounded-xl border border-amber-300 bg-amber-50 px-2.5 py-1.5"
              role="group"
              aria-label="Local practice role switcher"
            >
              <span className="text-xs font-semibold text-amber-950 px-1">
                Local practice view:
              </span>
              {(["command", "rescue", "resources"] as const).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => handlePracticeRoleSwitch(r)}
                  className={`min-h-[36px] px-2.5 py-1 text-xs rounded-lg border ${
                    activeViewDesk === r
                      ? "bg-[#122F40] text-white border-[#122F40]"
                      : "bg-white text-[#122F40] border-amber-300"
                  }`}
                  aria-pressed={activeViewDesk === r}
                >
                  {DESK_META[r].roleName}
                </button>
              ))}
            </div>
          )}

          <button
            type="button"
            className="inline-flex items-center gap-1.5"
            onClick={() => void handleLock(null)}
          >
            <Lock size={16} aria-hidden="true" />
            <span>Lock desk</span>
          </button>
        </div>
      </div>

      <StatusStrip
        exerciseActive={isExerciseIncident || walkthroughActive}
        exerciseLabel={
          walkthroughActive
            ? `Local practice · ${DESK_META[activeViewDesk].roleName} view`
            : "Exercise Incident · Chiplun Simulation"
        }
        lastConfirmedAt={lastConfirmedAt}
        lastObservedAt={lastObservationAt}
        connectionState={connectionHealth}
        staleWarning={connectionHealth !== "connected" && Boolean(lastConfirmedAt)}
        toast={invalidationNotice || undefined}
        onDismissToast={() => setInvalidationNotice("")}
      />

      <ErrorState
        message={err}
        onDismiss={() => setErr("")}
        retryLabel="Retry sync"
        onRetry={() => void loadData(activeIncId || undefined)}
      />

      {!deskReady ? (
        <section className="panel" aria-busy="true">
          <p className="m-0 text-slate-700">Loading authorized {DESK_META[activeViewDesk].title} workspace…</p>
        </section>
      ) : !state ? (
        <IncidentOnboarding
          user={user}
          onCreated={async (id) => {
            setActiveIncId(id);
            await loadData(id);
          }}
        />
      ) : activeViewDesk === "command" ? (
        <CommandDesk
          state={state}
          incidents={incidents}
          unassigned={unassigned}
          manifest={manifest}
          layers={layers}
          live={live}
          connectionState={connectionHealth}
          invalidationSeq={invalidationSeq}
          syncSeq={syncSeq}
          lastSynced={lastConfirmedAt}
          sources={sources}
          viewport={viewport}
          userRole={user.role}
          cmdTab={cmdTab}
          onCmdTabChange={onCmdTabChange}
          onOpenResources={() => onNavigateArea("resources")}
          refresh={() => loadData(state.incident.id)}
          onSelectIncident={async (id) => {
            setActiveIncId(id);
            await loadData(id);
          }}
          onErr={setErr}
        />
      ) : activeViewDesk === "rescue" ? (
        <RescueDesk
          state={state}
          manifest={manifest}
          layers={layers}
          viewport={viewport}
          userRole={user.role}
          connectionState={connectionHealth}
          invalidationSeq={invalidationSeq}
          refresh={() => loadData(state.incident.id)}
          onErr={setErr}
        />
      ) : (
        <ResourcesDesk
          state={state}
          manifest={manifest}
          layers={layers}
          viewport={viewport}
          userRole={user.role}
          connectionState={connectionHealth}
          invalidationSeq={invalidationSeq}
          refresh={() => loadData(state.incident.id)}
          onErr={setErr}
        />
      )}
    </div>
  );
}

const TAB_FROM_HASH: Record<string, CommandTab> = {
  overview: "overview",
  incidents: "incidents",
  map: "map",
  risk: "risk",
  evidence: "evidence",
  triage: "triage",
  case: "case",
  coverage: "coverage",
  approvals: "approvals",
  routes: "routes",
  allocations: "allocations",
  sources: "sources",
  activity: "activity",
  performance: "performance",
  evaluation: "performance",
  "community-checks": "community_checks",
  community_checks: "community_checks",
  "plan-changes": "plan_changes",
  plan_changes: "plan_changes",
  "sos-verification": "sos_verification",
  sos_verification: "sos_verification",
  "guided-exercise": "ps24_exercise",
  ps24_exercise: "ps24_exercise",
};

const TAB_TO_HASH: Record<CommandTab, string> = {
  overview: "",
  incidents: "incidents",
  map: "map",
  risk: "risk",
  evidence: "evidence",
  triage: "triage",
  case: "case",
  coverage: "coverage",
  approvals: "approvals",
  routes: "routes",
  allocations: "allocations",
  sources: "sources",
  activity: "activity",
  performance: "performance",
  community_checks: "community-checks",
  plan_changes: "plan-changes",
  sos_verification: "sos-verification",
  ps24_exercise: "guided-exercise",
};

function parseLocation(): { area: Area; subView: string; tab: CommandTab } {
  const pathSeg = location.pathname.replace(/^\/+/, "").split("/")[0] as Area;
  const hashClean = location.hash.replace(/^#\/?/, "").split("?")[0];
  const hashParts = hashClean.split("/").filter(Boolean);

  let area: Area = WALKTHROUGH_BUILD ? "command" : "citizen";
  let subView = "";

  if (hashParts.length > 0 && Object.hasOwn(urls, hashParts[0])) {
    // Supports static hash builds such as #/command/triage or #/citizen/reports/detail
    area = hashParts[0] as Area;
    subView = area === "citizen" ? hashParts.slice(1).join("/") : hashParts[1] || "";
  } else {
    if (pathSeg && Object.hasOwn(urls, pathSeg)) area = pathSeg;
    subView = area === "citizen" ? hashParts.join("/") : hashParts[0] || "";
  }

  const rawQueryTab = new URLSearchParams(location.search).get("tab") || subView;
  const tab: CommandTab = (rawQueryTab && TAB_FROM_HASH[rawQueryTab]) || "overview";
  return { area, subView, tab };
}

function App() {
  const [route, setRoute] = useState<{ area: Area; subView: string; tab: CommandTab }>(() => parseLocation());
  const [walkthroughActive, setWalkthroughActive] = useState<boolean>(() => isWalkthroughMode());
  const [health, setHealth] = useState<Health | null>(null);

  useEffect(() => {
    void api<Health>("health").then(setHealth).catch(() => {});
    const onRouteChange = () => {
      setRoute(parseLocation());
      setWalkthroughActive(isWalkthroughMode());
      document.getElementById("workspace-main")?.focus();
    };
    window.addEventListener("popstate", onRouteChange);
    window.addEventListener("hashchange", onRouteChange);
    return () => {
      window.removeEventListener("popstate", onRouteChange);
      window.removeEventListener("hashchange", onRouteChange);
    };
  }, []);

  const navigate = useCallback(
    (nextArea: Area, nextTab: CommandTab = "overview", nextSub = "", wt?: boolean) => {
      const useWt = wt ?? walkthroughActive;
      const hashSlug = nextArea === "command" ? TAB_TO_HASH[nextTab] : nextSub;
      const hashPart = hashSlug ? `#/${hashSlug}` : "";
      const wtQuery = useWt && !WALKTHROUGH_BUILD ? "?walkthrough=1" : "";
      const targetUrl = `/${nextArea}${wtQuery}${hashPart}`;
      window.history.pushState({}, "", targetUrl);
      setRoute({ area: nextArea, subView: hashSlug, tab: nextTab });
      if (wt !== undefined) setWalkthroughActive(wt);
      document.getElementById("workspace-main")?.focus();
    },
    [walkthroughActive],
  );

  const viewport = getConfiguredDefaultViewport(health?.map_viewport);

  return (
    <AppShell
      current={route.area}
      onNavigate={(area) => navigate(area)}
      walkthroughActive={walkthroughActive}
      onOpenBridgeDrill={() => {
        saveWalkthroughState({ active: true, step: 1, lastTab: "plan_changes" });
        navigate("command", "plan_changes", "plan-changes", true);
      }}
      onExitWalkthrough={() => {
        clearWalkthroughState();
        navigate("citizen", "overview", "", false);
      }}
    >
      {health?.database === "unavailable" && (
        <ErrorState
          message={`Database unavailable: ${health.database_error || "Check PostgreSQL/PostGIS configuration."}`}
        />
      )}

      {route.area === "citizen" ? (
        <Citizen
          viewport={viewport}
          walkthroughActive={walkthroughActive}
          subView={
            route.subView === "map"
              ? "map"
              : route.subView === "alerts"
                ? "alerts"
                : route.subView === "alerts/detail"
                  ? "alert_detail"
                  : route.subView === "shelters"
                    ? "shelters"
                    : route.subView === "shelters/detail"
                      ? "shelter_detail"
                      : route.subView === "hazards"
                        ? "hazards"
                        : route.subView === "report"
                          ? "report"
                          : route.subView === "report/location"
                            ? "location"
                            : route.subView === "reports"
                              ? "reports"
                              : route.subView === "reports/detail"
                                ? "detail"
                                : route.subView === "queue"
                                  ? "queue"
                                  : route.subView === "more"
                                    ? "more"
                                    : "home"
          }
          onSubViewChange={(sv) => {
            const hashMap = {
              home: "",
              map: "map",
              alerts: "alerts",
              alert_detail: "alerts/detail",
              shelters: "shelters",
              shelter_detail: "shelters/detail",
              hazards: "hazards",
              report: "report",
              location: "report/location",
              reports: "reports",
              detail: "reports/detail",
              queue: "queue",
              more: "more",
            } as const;
            navigate("citizen", "overview", hashMap[sv]);
          }}
        />
      ) : (
        <StaffWorkspace
          desk={route.area}
          cmdTab={route.tab}
          onCmdTabChange={(tab) => navigate("command", tab)}
          onNavigateArea={(area, nextTab = "overview") => navigate(area, nextTab)}
          walkthroughActive={walkthroughActive}
          viewport={viewport}
        />
      )}
    </AppShell>
  );
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

createRoot(document.getElementById("root")!).render(<App />);
