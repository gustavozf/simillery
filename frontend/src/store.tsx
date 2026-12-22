import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, Filters, MediaItem, Query, Status } from "./api";

// ------------------------------------------------------------------ routing (hash based)
export type Route =
  | { page: "library" }
  | { page: "favorites" }
  | { page: "galleries" }
  | { page: "gallery"; id: number }
  | { page: "clusters" }
  | { page: "cluster"; id: number }
  | { page: "downloads" }
  | { page: "settings" };

export function parseHash(h: string): Route {
  const [, page, id] = h.replace(/^#/, "").split("/");
  switch (page) {
    case "favorites":
    case "galleries":
    case "clusters":
    case "downloads":
    case "settings":
      return { page } as Route;
    case "gallery":
    case "cluster":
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

type Ctx = {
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
  return !!(q.text?.trim() || q.similar?.length || q.face || Object.values(f).some((v) => v !== undefined && v !== false && v !== "" && !(Array.isArray(v) && !v.length)));
}

export function AppProvider({ children, initialSettings }: { children: ReactNode; initialSettings: Record<string, any> }) {
  const [query, setQuery] = useState<Query>({ mode: "semantic" });
  const [blur, setBlur] = useState<boolean>(!!initialSettings.blur_on_start);
  const [status, setStatus] = useState<Status | null>(null);
  const [settings, setSettings] = useState(initialSettings);
  const [viewer, openViewer] = useState<Viewer>(null);
  const [dataVersion, setDataVersion] = useState(0);

  const refreshStatus = useCallback(() => {
    api.status().then(setStatus).catch(() => {});
  }, []);

  // poll status: fast while working, slow when idle
  useEffect(() => {
    let alive = true;
    let timer: number;
    let wasBusy = false;
    const tick = async () => {
      try {
        const s = await api.status();
        if (!alive) return;
        setStatus(s);
        if (wasBusy && !s.busy) setDataVersion((v) => v + 1);
        wasBusy = s.busy;
      } catch {
        /* backend busy or locked */
      }
      timer = window.setTimeout(tick, wasBusy ? 1500 : 5000);
    };
    tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, []);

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
      query,
      setQuery,
      patchQuery: (p) => setQuery((q) => ({ ...q, ...p })),
      setFilters: (f) => setQuery((q) => ({ ...q, filters: f })),
      clearQuery: () => setQuery((q) => ({ mode: q.mode })),
      blur,
      toggleBlur,
      status,
      refreshStatus,
      settings,
      setSettings,
      viewer,
      openViewer,
      dataVersion,
      bumpData: () => setDataVersion((v) => v + 1),
    }),
    [query, blur, toggleBlur, status, refreshStatus, settings, viewer, dataVersion],
  );
  return <AppCtx.Provider value={value}>{children}</AppCtx.Provider>;
}

// ------------------------------------------------------------------ formatting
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
