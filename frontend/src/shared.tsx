import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  RadioTower,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  HelpCircle,
  X,
  Users,
  ShieldAlert,
  Truck,
  Package,
  Radio,
  WifiOff,
  Clock,
  SlidersHorizontal,
} from "lucide-react";
import { formatIST, urls, type Area } from "./client";

export type ProvenanceKind = "verified" | "reported" | "derived" | "unavailable" | "exercise" | "queued";

export function SourceBadge({
  kind,
  label,
}: {
  kind: ProvenanceKind;
  label?: string;
}) {
  const styles: Record<ProvenanceKind, string> = {
    verified: "bg-teal-50 text-[#006B60] border-teal-300",
    reported: "bg-sky-50 text-sky-900 border-sky-300",
    derived: "bg-slate-100 text-[#122F40] border-slate-300",
    unavailable: "bg-amber-50 text-amber-950 border-amber-300",
    exercise: "bg-amber-100 text-amber-950 border-amber-400",
    queued: "bg-amber-50 text-amber-950 border-amber-300",
  };
  const defaults: Record<ProvenanceKind, string> = {
    verified: "Verified",
    reported: "Reported",
    derived: "Derived",
    unavailable: "Unavailable",
    exercise: "Exercise only",
    queued: "Queued locally",
  };
  return (
    <span className={`inline-flex items-center rounded-lg border px-2.5 py-0.5 text-xs font-semibold ${styles[kind]}`}>
      {label || defaults[kind]}
    </span>
  );
}

export function Metric({
  label,
  value,
  unit,
  source,
  tone = "default",
}: {
  label: string;
  value: string | number;
  unit?: string;
  source?: ProvenanceKind;
  tone?: "default" | "urgent" | "warning";
}) {
  const border =
    tone === "urgent"
      ? "border-rose-300 bg-rose-50"
      : tone === "warning"
        ? "border-amber-300 bg-amber-50"
        : "border-slate-200 bg-white";
  return (
    <div className={`rounded-xl border p-3.5 space-y-1 min-w-0 ${border}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium text-slate-700 truncate">{label}</span>
        {source && <SourceBadge kind={source} />}
      </div>
      <div className="text-2xl font-semibold text-[#122F40] leading-tight">
        {value}
        {unit && <span className="ml-1.5 text-sm font-normal text-slate-700">{unit}</span>}
      </div>
    </div>
  );
}

export function LanguagePicker<T extends string>({
  value,
  onChange,
  options,
  label = "Language selection",
}: {
  value: T;
  onChange: (next: T) => void;
  options: ReadonlyArray<readonly [T, string]>;
  label?: string;
}) {
  return (
    <div className="flex flex-wrap gap-1.5" role="group" aria-label={label}>
      {options.map(([code, text]) => (
        <button
          key={code}
          type="button"
          aria-pressed={value === code}
          className={value === code ? "primary text-sm px-3" : "text-sm px-3"}
          onClick={() => onChange(code)}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  detail,
  actionLabel,
  onAction,
}: {
  title: string;
  detail: string;
  actionLabel?: string;
  onAction?: () => void;
}) {
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2">
      <h3 className="text-base font-semibold text-[#122F40]">{title}</h3>
      <p className="text-sm text-slate-700">{detail}</p>
      {actionLabel && onAction && (
        <button type="button" onClick={onAction} className="text-sm">
          {actionLabel}
        </button>
      )}
    </div>
  );
}

export function ErrorState({
  message,
  onDismiss,
  retryLabel,
  onRetry,
}: {
  message: string;
  onDismiss?: () => void;
  retryLabel?: string;
  onRetry?: () => void;
}) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="rounded-xl border-2 border-[#B42318] bg-rose-50 p-4 text-[#B42318] flex flex-wrap items-center justify-between gap-3"
    >
      <div className="flex items-start gap-2.5 min-w-0">
        <AlertTriangle size={20} className="shrink-0 mt-0.5" aria-hidden="true" />
        <span className="text-base font-medium break-words">{message}</span>
      </div>
      <div className="flex flex-wrap gap-2 shrink-0">
        {retryLabel && onRetry && (
          <button type="button" onClick={onRetry} className="warn text-sm px-3">
            {retryLabel}
          </button>
        )}
        {onDismiss && (
          <button type="button" onClick={onDismiss} aria-label="Dismiss error" className="text-sm px-3">
            Close
          </button>
        )}
      </div>
    </div>
  );
}

import type { ConnectionHealth } from "./syncStore";

export function StatusStrip({
  exerciseActive,
  exerciseLabel = "Walkthrough / Exercise Mode",
  lastConfirmedAt,
  lastObservedAt,
  connectionState,
  staleWarning,
  toast,
  onDismissToast,
}: {
  exerciseActive: boolean;
  exerciseLabel?: string;
  lastConfirmedAt: string | null;
  lastObservedAt?: string | null;
  connectionState: ConnectionHealth | "live" | "polling";
  staleWarning?: boolean;
  toast?: string;
  onDismissToast?: () => void;
}) {
  const normalized: ConnectionHealth =
    connectionState === "live"
      ? "connected"
      : connectionState === "polling"
        ? "reconnecting"
        : connectionState;

  const connText =
    normalized === "connected"
      ? "Connected"
      : normalized === "reconnecting"
        ? "Reconnecting"
        : normalized === "offline"
          ? "Offline"
          : "Last update unavailable";

  const connTone =
    normalized === "connected"
      ? "bg-[#E6F2F0] text-[#122F40] border-teal-200"
      : normalized === "reconnecting"
        ? "bg-amber-50 text-amber-950 border-amber-300"
        : "bg-rose-50 text-[#B42318] border-rose-300";

  return (
    <div className="space-y-2" aria-label="System status strip" role="region">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 text-sm">
        <span
          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 font-semibold ${
            exerciseActive
              ? "bg-amber-100 text-amber-950 border-amber-400"
              : "bg-slate-100 text-[#122F40] border-slate-300"
          }`}
        >
          {exerciseActive ? exerciseLabel : "Operational Mode · Pilot"}
        </span>

        <span className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 font-semibold ${connTone}`}>
          {normalized === "offline" || normalized === "unavailable" ? (
            <WifiOff size={14} aria-hidden="true" />
          ) : (
            <Radio size={14} aria-hidden="true" />
          )}
          {connText}
        </span>

        <span className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-[#122F40]">
          <Clock size={14} aria-hidden="true" />
          Service freshness: {lastConfirmedAt ? formatIST(lastConfirmedAt) : "Last update unavailable"}
        </span>

        {lastObservedAt !== undefined && (
          <span className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-[#122F40]">
            Observation: {lastObservedAt ? formatIST(lastObservedAt) : "No prior observation"}
          </span>
        )}

        <span className="text-xs text-slate-600 ml-auto">
          Browser link only · Not connected to emergency services
        </span>
      </div>

      {staleWarning && normalized !== "connected" && lastConfirmedAt && (
        <div
          role="status"
          className="rounded-xl border border-amber-400 bg-amber-50 px-4 py-2 text-sm text-amber-950 flex flex-wrap items-center gap-2"
        >
          <AlertTriangle size={16} className="shrink-0 text-amber-800" aria-hidden="true" />
          <span>
            Showing last verified snapshot from {formatIST(lastConfirmedAt)} while{" "}
            {normalized === "offline" ? "offline" : "reconnecting"}. Revalidate before approving missions, routes, or stock dispatch.
          </span>
        </div>
      )}

      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-teal-300 bg-[#E6F2F0] px-4 py-2 text-sm text-[#122F40]"
        >
          <span>{toast}</span>
          {onDismissToast && (
            <button type="button" onClick={onDismissToast} className="min-h-[36px] px-2.5 py-1 text-xs">
              Dismiss
            </button>
          )}
        </div>
      )}
    </div>
  );
}

const AREA_ICONS: Record<Area, typeof Users> = {
  citizen: Users,
  command: ShieldAlert,
  rescue: Truck,
  resources: Package,
};

export function WorkspaceNav({
  current,
  onNavigate,
  variant,
}: {
  current: Area;
  onNavigate: (area: Area) => void;
  variant: "header" | "bottom";
}) {
  if (variant === "header") {
    return (
      <nav aria-label="Workspaces" className="hidden md:flex flex-wrap items-center gap-1.5">
        {(Object.keys(urls) as Area[]).map((k) => {
          const active = k === current;
          return (
            <a
              key={k}
              href={"/" + k}
              aria-current={active ? "page" : undefined}
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                onNavigate(k);
              }}
              className={
                "nav-pill no-underline border " +
                (active
                  ? "bg-[#006B60] text-white border-[#006B60] font-semibold"
                  : "bg-white text-[#122F40] border-slate-200 hover:bg-slate-100")
              }
            >
              {urls[k]}
            </a>
          );
        })}
      </nav>
    );
  }

  return (
    <nav
      aria-label="Mobile workspace bar"
      className="md:hidden fixed bottom-0 inset-x-0 z-40 bg-white border-t border-slate-200 bottom-safe shadow-xs"
    >
      <div className="grid grid-cols-4 gap-1 px-2 pt-1.5">
        {(Object.keys(urls) as Area[]).map((k) => {
          const active = k === current;
          const Icon = AREA_ICONS[k];
          return (
            <a
              key={k}
              href={"/" + k}
              aria-current={active ? "page" : undefined}
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                onNavigate(k);
              }}
              className={
                "min-h-[48px] flex flex-col items-center justify-center rounded-xl px-1 py-1.5 text-xs font-semibold no-underline " +
                (active ? "bg-[#E6F2F0] text-[#006B60]" : "text-[#122F40] hover:bg-slate-100")
              }
            >
              <Icon size={18} aria-hidden="true" />
              <span className="truncate max-w-full mt-0.5">{urls[k]}</span>
            </a>
          );
        })}
      </div>
    </nav>
  );
}

export function AppShell({
  current,
  onNavigate,
  walkthroughActive,
  headingTitle,
  headingLocation,
  headingActionSlot,
  onOpenBridgeDrill,
  onExitWalkthrough,
  children,
}: {
  current: Area;
  onNavigate: (area: Area) => void;
  walkthroughActive: boolean;
  headingTitle?: string;
  headingLocation?: string;
  headingActionSlot?: ReactNode;
  onOpenBridgeDrill?: () => void;
  onExitWalkthrough?: () => void;
  children: ReactNode;
}) {
  const [helpOpen, setHelpOpen] = useState(false);

  return (
    <>
      <a href="#workspace-main" className="skip-link">
        Skip to main workspace
      </a>

      <header className="bg-white text-[#122F40] border-b border-slate-200">
        <div className="max-w-[1440px] mx-auto px-4 md:px-6 xl:px-8 min-h-[72px] flex flex-wrap items-center justify-between gap-3 py-2">
          <div className="flex items-center gap-3">
            <a
              href="/citizen"
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                onNavigate("citizen");
              }}
              className="min-h-[48px] inline-flex items-center gap-2 tracking-[0.12em] font-bold text-[#122F40] no-underline"
            >
              <RadioTower size={24} className="text-[#006B60]" aria-hidden="true" />
              <span>DRISHTI</span>
            </a>
            <span className="hidden sm:inline-flex items-center rounded-lg bg-amber-100 text-amber-950 border border-amber-300 px-2.5 py-1 text-xs font-semibold">
              Pilot · No connection to emergency services
            </span>
          </div>

          <div className="flex items-center gap-2">
            <WorkspaceNav current={current} onNavigate={onNavigate} variant="header" />
            <button
              type="button"
              aria-expanded={helpOpen}
              onClick={() => setHelpOpen((v) => !v)}
              className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1.5"
            >
              <HelpCircle size={16} aria-hidden="true" />
              <span className="hidden sm:inline">Help</span>
            </button>
          </div>
        </div>
      </header>

      {helpOpen && (
        <section
          aria-label="Contextual help and pilot safety guide"
          className="bg-white border-b border-slate-200"
        >
          <div className="max-w-[1440px] mx-auto px-4 md:px-6 xl:px-8 py-4 space-y-2 text-sm text-[#122F40]">
            <div className="row">
              <strong>DRISHTI Pilot Guide ({urls[current]} workspace)</strong>
              <button type="button" className="min-h-[36px] px-3 text-xs" onClick={() => setHelpOpen(false)}>
                Close help
              </button>
            </div>
            <div className="grid md:grid-cols-3 gap-3 text-xs text-slate-700">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1">
                <strong className="text-[#122F40] block">Human-in-the-loop authority</strong>
                <p className="m-0">
                  Citizen reports, model outputs, and OR-Tools supply plans never auto-dispatch teams, certify road safety, or trigger public alerts. Authenticated operators confirm every decision.
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1">
                <strong className="text-[#122F40] block">Timestamps &amp; separation</strong>
                <p className="m-0">
                  All timestamps are stored in UTC and displayed in Asia/Kolkata (IST). Connection status, data sync time, and satellite/weather observation times are kept separate.
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1">
                <strong className="text-[#122F40] block">Role isolation &amp; privacy</strong>
                <p className="m-0">
                  Only Citizen tracking receipts see their sanitized status. Only Command reads raw SOS messages. Rescue and Resources see mission, route, and logistics scope only.
                </p>
              </div>
            </div>
          </div>
        </section>
      )}

      {walkthroughActive && (
        <div
          role="region"
          aria-label="Isolated exercise banner"
          className="bg-amber-50 text-amber-950 border-b border-amber-300"
        >
          <div className="max-w-[1440px] mx-auto px-4 md:px-6 xl:px-8 py-2.5 flex flex-wrap items-center justify-between gap-2 text-sm">
            <div className="flex items-center gap-2 font-semibold">
              <AlertTriangle size={16} className="shrink-0 text-amber-800" aria-hidden="true" />
              <span>
                Exercise &amp; Walkthrough Mode · Separate storage (`drishti.walkthrough.isolated.v1`) · Never connected to live emergency dispatch
              </span>
            </div>
            <div className="flex flex-wrap gap-2">
              {onOpenBridgeDrill && (
                <button type="button" onClick={onOpenBridgeDrill} className="text-sm px-3 min-h-[40px]">
                  Open Bridge-Closure Drill
                </button>
              )}
              {onExitWalkthrough && (
                <button type="button" onClick={onExitWalkthrough} className="text-sm px-3 min-h-[40px]">
                  Exit Walkthrough
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      <main id="workspace-main" tabIndex={-1} className="max-w-[1440px] mx-auto px-4 md:px-6 xl:px-8 py-5 space-y-5 outline-none">
        <div className="sm:hidden inline-flex items-center rounded-lg bg-amber-100 text-amber-950 border border-amber-300 px-3 py-1.5 text-xs font-semibold">
          Pilot · No connection to emergency services
        </div>

        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
          <div className="space-y-1 min-w-0">
            <div className="eyebrow">
              {headingLocation || "Kalyan–Titwala, Maharashtra"} · {walkthroughActive ? "Exercise mode" : "Supervised pilot"}
            </div>
            <h1>{headingTitle || `${urls[current]} ${current === "citizen" ? "intake" : "workspace"}`}</h1>
          </div>
          {headingActionSlot && <div className="flex flex-wrap items-center gap-2 shrink-0">{headingActionSlot}</div>}
        </div>

        {children}

        <footer className="py-5 text-center text-sm text-slate-700 border-t border-slate-200">
          DRISHTI Pilot · Stored UTC, shown Asia/Kolkata (IST) · Human approval required for assignments, routes, and stock release
        </footer>
      </main>

      <WorkspaceNav current={current} onNavigate={onNavigate} variant="bottom" />
    </>
  );
}

export const PilotShell = AppShell;

export function MapFrame({
  title,
  badge,
  actions,
  children,
}: {
  title: string;
  badge?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="panel xl:col-span-8 space-y-4">
      <div className="row">
        <div className="flex flex-wrap items-center gap-2">
          <h2>{title}</h2>
          {badge && <span className="chip">{badge}</span>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

export function DetailSheet({
  title,
  subtitle,
  openMobile,
  onOpenMobile,
  onCloseMobile,
  children,
}: {
  title: string;
  subtitle?: string;
  openMobile: boolean;
  onOpenMobile: () => void;
  onCloseMobile: () => void;
  children: ReactNode;
}) {
  const [tabletOpen, setTabletOpen] = useState(true);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (openMobile) {
      const t = window.setTimeout(() => closeBtnRef.current?.focus(), 0);
      const onKey = (e: KeyboardEvent) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onCloseMobile();
        }
      };
      window.addEventListener("keydown", onKey);
      return () => {
        window.clearTimeout(t);
        window.removeEventListener("keydown", onKey);
      };
    } else if (triggerRef.current && document.activeElement?.closest("[data-mobile-sheet='true']")) {
      triggerRef.current.focus();
    }
  }, [openMobile, onCloseMobile]);

  return (
    <>
      {/* Phone trigger button */}
      <div className="md:hidden">
        <button
          ref={triggerRef}
          type="button"
          onClick={onOpenMobile}
          className="w-full inline-flex items-center justify-center gap-2"
        >
          <SlidersHorizontal size={16} aria-hidden="true" />
          Open {title}
        </button>
      </div>

      {/* Tablet & Desktop 4-col sticky inspector */}
      <aside
        aria-label={title}
        className="hidden md:block xl:col-span-4 xl:sticky xl:top-4 self-start space-y-4 min-w-0"
      >
        <div className="panel space-y-4">
          <div className="row">
            <div className="min-w-0">
              <h2>{title}</h2>
              {subtitle && <small className="block">{subtitle}</small>}
            </div>
            <button
              type="button"
              aria-expanded={tabletOpen}
              onClick={() => setTabletOpen((v) => !v)}
              className="xl:hidden px-3 text-sm inline-flex items-center gap-1"
            >
              {tabletOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
              {tabletOpen ? "Collapse" : "Expand"}
            </button>
          </div>
          {tabletOpen && <div className="space-y-4">{children}</div>}
        </div>
      </aside>

      {/* Mobile dismissible bottom/full sheet */}
      {openMobile && (
        <div
          data-mobile-sheet="true"
          className="md:hidden fixed inset-0 z-50 flex items-end bg-slate-950/60"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget) onCloseMobile();
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={title}
            className="w-full max-h-[85vh] overflow-y-auto rounded-t-2xl border-t border-slate-300 bg-white p-5 space-y-4 bottom-safe"
          >
            <div className="row border-b border-slate-200 pb-3">
              <div>
                <h2>{title}</h2>
                {subtitle && <small className="block">{subtitle}</small>}
              </div>
              <button ref={closeBtnRef} type="button" onClick={onCloseMobile} className="inline-flex items-center gap-1 px-3">
                <X size={18} aria-hidden="true" />
                Close
              </button>
            </div>
            <div className="space-y-4">{children}</div>
          </div>
        </div>
      )}
    </>
  );
}

export function DominantDecisionCard({
  eyebrow,
  headline,
  detail,
  tone = "neutral",
  primaryLabel,
  onPrimaryAction,
  primaryDisabled = false,
  secondarySlot,
}: {
  eyebrow: string;
  headline: string;
  detail: string;
  tone?: "neutral" | "urgent" | "warning" | "ok";
  primaryLabel?: string;
  onPrimaryAction?: () => void;
  primaryDisabled?: boolean;
  secondarySlot?: ReactNode;
}) {
  const toneClass =
    tone === "urgent"
      ? "border-[#B42318] bg-rose-50"
      : tone === "warning"
        ? "border-amber-400 bg-amber-50"
        : tone === "ok"
          ? "border-[#006B60] bg-[#E6F2F0]"
          : "border-slate-300 bg-white";

  return (
    <section
      aria-label="Current operational decision"
      className={`rounded-2xl border p-4 md:p-5 shadow-xs flex flex-col md:flex-row md:items-center justify-between gap-4 ${toneClass}`}
    >
      <div className="space-y-1 min-w-0">
        <div className="eyebrow">{eyebrow}</div>
        <h2 className="text-xl font-semibold text-[#122F40]">{headline}</h2>
        <p className="text-base text-slate-800">{detail}</p>
      </div>
      <div className="flex flex-wrap items-center gap-3 shrink-0">
        {secondarySlot}
        {primaryLabel && onPrimaryAction && (
          <button
            type="button"
            className="primary w-full sm:w-auto"
            disabled={primaryDisabled}
            onClick={onPrimaryAction}
          >
            {primaryLabel}
          </button>
        )}
      </div>
    </section>
  );
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  destructive = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const openerRef = useRef<HTMLElement | null>(null);
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (open) {
      openerRef.current = document.activeElement as HTMLElement | null;
      const t = window.setTimeout(() => cancelBtnRef.current?.focus(), 0);
      const onKey = (e: KeyboardEvent) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onCancel();
        }
      };
      window.addEventListener("keydown", onKey);
      return () => {
        window.clearTimeout(t);
        window.removeEventListener("keydown", onKey);
      };
    } else if (openerRef.current) {
      openerRef.current.focus();
      openerRef.current = null;
    }
  }, [open, onCancel]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
        aria-describedby="confirm-dialog-desc"
        className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-4"
      >
        <div className="row">
          <h2 id="confirm-dialog-title">{title}</h2>
          <button type="button" aria-label={cancelLabel} onClick={onCancel} className="px-3">
            <X size={18} />
          </button>
        </div>
        <p id="confirm-dialog-desc" className="text-base text-slate-800">
          {message}
        </p>
        <div className="flex flex-wrap justify-end gap-3 pt-2">
          <button ref={cancelBtnRef} type="button" onClick={onCancel}>
            {cancelLabel}
          </button>
          <button type="button" className={destructive ? "warn" : "primary"} onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

export type TimelineEntry = {
  id: string;
  label: string;
  detail?: string | null;
  at?: string | null;
  status?: string;
};

export function StatusTimeline({
  title,
  entries,
  emptyText = "No verified status events recorded yet.",
}: {
  title: string;
  entries: TimelineEntry[];
  emptyText?: string;
}) {
  return (
    <section className="panel" aria-label={title}>
      <h3>{title}</h3>
      {entries.length === 0 ? (
        <div className="notice">{emptyText}</div>
      ) : (
        <ol className="space-y-2.5 m-0 p-0 list-none">
          {entries.map((item) => (
            <li key={item.id} className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1">
              <div className="row">
                <strong className="text-base text-[#122F40]">{item.label}</strong>
                {item.status && <span className="chip">{item.status}</span>}
              </div>
              {item.detail && <div className="text-sm text-slate-700">{item.detail}</div>}
              <div className="text-sm text-slate-600">{item.at ? formatIST(item.at) : "Timestamp unavailable"}</div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function SecondaryDrawer({
  title,
  subtitle,
  defaultOpen = false,
  children,
}: {
  title: string;
  subtitle?: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <section className="panel">
      <div className="row">
        <div>
          <h2>{title}</h2>
          {subtitle && <p className="text-sm text-slate-700">{subtitle}</p>}
        </div>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((prev) => !prev)}
          className="inline-flex items-center gap-2"
        >
          {open ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
          {open ? "Hide section" : "Open section"}
        </button>
      </div>
      {open && <div className="pt-2 space-y-4">{children}</div>}
    </section>
  );
}
