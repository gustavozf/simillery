import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, Filters, MediaItem, Query, Status } from "./api";

// ------------------------------------------------------------------ routing (hash based)
export type Route =
  | { page: "library" }
  | { page: "favorites" }
  | { page: "galleries" }
  | { page: "gallery"; id: number }
  | { page: "clusters" }
  | { page: "duplicates" }
  | { page: "removed" }
  | { page: "problems" }
  | { page: "people" }
  | { page: "person"; id: number }
  | { page: "albums" }
  | { page: "album"; id: number }
  | { page: "tags" }
  | { page: "cluster"; id: number }
  | { page: "downloads" }
  | { page: "settings" };

export function parseHash(h: string): Route {
  const [, page, id] = h.replace(/^#/, "").split("/");
  switch (page) {
    case "favorites":
    case "galleries":
    case "clusters":
    case "duplicates":
    case "removed":
    case "problems":
    case "people":
    case "albums":
    case "tags":
    case "downloads":
    case "settings":
      return { page } as Route;
    case "gallery":
    case "cluster":
    case "person":
    case "album":
      return { page, id: Number(id) } as Route;
    default:
      return { page: "library" };
  }
}

export const go = (r: string) => {
  location.hash = r;
};

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(location.hash));
  useEffect(() => {
    const on = () => setRoute(parseHash(location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

// ------------------------------------------------------------------ global state
export type Viewer = { items: (i: number) => MediaItem | undefined; total: number; index: number; ensure: (i: number) => void } | null;

/** Text, image and face scores use different scales, so each kind of search has its own cut-off. */
export type ScoreKind = "text" | "image" | "face";
export const SCORE_KINDS: [ScoreKind, string][] = [
  ["text", "Text search"],
  ["image", "Similar images"],
  ["face", "Same face"],
];

/** The kind of similarity a query ranks by, or null when it has none (browsing, exact search). */
export const scoreKind = (q: Query): ScoreKind | null =>
  q.face || q.probe_face !== undefined ? "face" : q.text?.trim() && q.mode !== "exact" ? "text" : q.similar?.length || q.probe ? "image" : null;

type MinScores = Partial<Record<ScoreKind, number | null>>;

type Ctx = {
  /** Minimum similarity in use: the one chosen while searching, else the default from Settings (null = show all). */
  minScore: (k: ScoreKind) => number | null;
  /** Choose minimum similarities for now, over the defaults from Settings. */
  setMinScores: (s: MinScores) => void;
  minScoresChanged: number;
  query: Query;
  setQuery: (q: Query) => void;
  patchQuery: (q: Partial<Query>) => void;
  setFilters: (f: Filters) => void;
  clearQuery: () => void;
  blur: boolean;
  toggleBlur: () => void;
  status: Status | null;
  refreshStatus: () => void;
  settings: Record<string, any>;
  setSettings: (s: Record<string, any>) => void;
  viewer: Viewer;
  openViewer: (v: Viewer) => void;
  /** Bumped when media data changed (favorite, hide, tags) so grids refetch. */
  dataVersion: number;
  bumpData: () => void;
};

const AppCtx = createContext<Ctx>(null!);
export const useApp = () => useContext(AppCtx);

export function hasQuery(q: Query): boolean {
  const f = q.filters ?? {};
  return !!(q.text?.trim() || q.similar?.length || q.face || q.probe || Object.values(f).some((v) => v !== undefined && v !== false && v !== "" && !(Array.isArray(v) && !v.length)));
}

export function AppProvider({ children, initialSettings }: { children: ReactNode; initialSettings: Record<string, any> }) {
  const [query, setQuery] = useState<Query>({ mode: "semantic" });
  const [blur, setBlur] = useState<boolean>(!!initialSettings.blur_on_start || localStorage.getItem("blur") === "1");
  const [status, setStatus] = useState<Status | null>(null);
  const [settings, setSettings] = useState(initialSettings);
  const [viewer, openViewer] = useState<Viewer>(null);
  const [dataVersion, setDataVersion] = useState(0);
  const [minScores, setMinScores] = useState<MinScores>({});

  // bump data whenever background work has ended since the last look, however short it was
  const lastFinished = useRef<number | null>(null);
  const applyStatus = useCallback((s: Status) => {
    setStatus(s);
    if (s.busy) return;
    const done = Math.max(0, ...s.jobs.map((j) => j.finished ?? 0));
    if (lastFinished.current !== null && done > lastFinished.current) setDataVersion((v) => v + 1);
    lastFinished.current = Math.max(done, lastFinished.current ?? 0);
  }, []);
  const timer = useRef(0);
  // poll status: fast while working, slow when idle
  const refreshStatus = useCallback(() => {
    clearTimeout(timer.current);
    let busy = false;
    api
      .status()
      .then((s) => {
        applyStatus(s);
        busy = s.busy;
      })
      .catch(() => {}) // engine busy or locked
      .finally(() => {
        clearTimeout(timer.current);
        if (timer.current !== -1) timer.current = window.setTimeout(refreshStatus, busy ? 1500 : 5000);
      });
  }, [applyStatus]);
  useEffect(() => {
    timer.current = 0;
    refreshStatus();
    return () => {
      clearTimeout(timer.current);
      timer.current = -1;
    };
  }, [refreshStatus]);

  // lock after a while without use; a playing video or slideshow counts as use, and so does another tab
  const lockAfter = settings.pin_required_cached ? (settings.auto_lock_minutes ?? 0) * 60_000 : 0;
  useEffect(() => {
    if (!lockAfter) return;
    let written = 0;
    const touch = () => localStorage.setItem("lastUse", String((written = Date.now())));
    const expired = () => Date.now() - Number(localStorage.getItem("lastUse")) >= lockAfter;
    const used = () => {
      if (Date.now() - written < 1000) return;
      if (expired()) api.lock().catch(() => {}); // the first move after the computer slept must not count as use
      else touch();
    };
    const check = () => {
      if (expired()) api.lock().catch(() => {});
      else if (document.querySelector("[data-playing]") || [...document.querySelectorAll("video")].some((v) => !v.paused)) used();
    };
    touch();
    const events = ["pointermove", "pointerdown", "keydown", "wheel", "touchstart"];
    events.forEach((e) => window.addEventListener(e, used, { capture: true, passive: true }));
    document.addEventListener("visibilitychange", check);
    const t = setInterval(check, 5000);
    return () => {
      events.forEach((e) => window.removeEventListener(e, used, { capture: true }));
      document.removeEventListener("visibilitychange", check);
      clearInterval(t);
    };
  }, [lockAfter]);

  useEffect(() => localStorage.setItem("blur", blur ? "1" : "0"), [blur]);
  const toggleBlur = useCallback(() => setBlur((b) => !b), []);

  // keyboard: "/" focuses search, "B" toggles blur (not while typing)
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "b" || e.key === "B") toggleBlur();
      if (e.key === "/") {
        e.preventDefault();
        document.getElementById("global-search")?.focus();
      }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [toggleBlur]);

  const value = useMemo<Ctx>(
    () => ({
      minScore: (k) => (minScores[k] !== undefined ? minScores[k]! : (settings[`min_score_${k}`] ?? null)),
      setMinScores: (s) => setMinScores((p) => ({ ...p, ...s })),
      minScoresChanged: SCORE_KINDS.filter(([k]) => minScores[k] !== undefined && minScores[k] !== (settings[`min_score_${k}`] ?? null)).length,
      query,
      setQuery,
      patchQuery: (p) => setQuery((q) => ({ ...q, ...p })),
      setFilters: (f) => setQuery((q) => ({ ...q, filters: f })),
      clearQuery: () => {
        setQuery((q) => ({ mode: q.mode }));
        setMinScores({});
      },
      blur,
      toggleBlur,
      status,
      refreshStatus,
      settings,
      setSettings: (s) => setSettings((p) => ({ ...p, ...s })), // what the engine sends back has no word about the PIN
      viewer,
      openViewer,
      dataVersion,
      bumpData: () => setDataVersion((v) => v + 1),
    }),
    [query, blur, toggleBlur, status, refreshStatus, settings, viewer, dataVersion, minScores],
  );
  return <AppCtx.Provider value={value}>{children}</AppCtx.Provider>;
}

// ------------------------------------------------------------------ formatting
export const baseName = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? path;
export const fmtCount = (n: number) => n.toLocaleString();
export const fmtDuration = (s: number | null) => {
  if (!s) return "";
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
};
export const fmtDate = (t: number | null) => (t ? new Date(t * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "Unknown");
export const fmtBytes = (b: number) => {
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (b >= 1024 && i < u.length - 1) {
    b /= 1024;
    i++;
  }
  return `${b.toFixed(i ? 1 : 0)} ${u[i]}`;
};
