/** Isolated walkthrough & nested hash routing helpers (no PII or tracking secrets in URLs). */

export const WALKTHROUGH_BUILD =
  import.meta.env.MODE === "walkthrough" || import.meta.env.VITE_WALKTHROUGH === "true";

export const WALKTHROUGH_STORAGE_KEY = "drishti.walkthrough.isolated.v1";

export type WalkthroughState = {
  active: boolean;
  step: number;
  lastTab: string | null;
  practiceRole?: "command" | "rescue" | "resources" | null;
};

export function isWalkthroughUrl(): boolean {
  if (typeof window === "undefined") return false;
  const params = new URLSearchParams(window.location.search);
  return params.get("walkthrough") === "1" || window.location.hash.includes("walkthrough");
}

export function isWalkthroughMode(): boolean {
  return WALKTHROUGH_BUILD || isWalkthroughUrl();
}

export function loadWalkthroughState(): WalkthroughState {
  try {
    const raw = sessionStorage.getItem(WALKTHROUGH_STORAGE_KEY);
    if (!raw) return { active: isWalkthroughMode(), step: 1, lastTab: null };
    const parsed = JSON.parse(raw) as Partial<WalkthroughState>;
    return {
      active: Boolean(parsed.active ?? isWalkthroughMode()),
      step: typeof parsed.step === "number" ? parsed.step : 1,
      lastTab: typeof parsed.lastTab === "string" ? parsed.lastTab : null,
    };
  } catch {
    return { active: isWalkthroughMode(), step: 1, lastTab: null };
  }
}

export function saveWalkthroughState(next: WalkthroughState): void {
  try {
    sessionStorage.setItem(WALKTHROUGH_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore storage restrictions
  }
}

export function clearWalkthroughState(): void {
  try {
    sessionStorage.removeItem(WALKTHROUGH_STORAGE_KEY);
  } catch {
    // ignore
  }
}
