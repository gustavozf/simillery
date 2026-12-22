// Thin client for the local Python backend.

export type MediaItem = {
  id: number;
  name: string;
  kind: "image" | "video";
  width: number | null;
  height: number | null;
  duration: number | null;
  favorite: number;
  hidden: number;
  taken_at: number | null;
  face_count: number;
  thumb_ok: number;
  gallery_id: number | null;
};

export type Face = {
  id: number;
  x: number;
  y: number;
  w: number;
  h: number;
  score: number;
  age: number | null;
  gender: "female" | "male" | null;
  frame: number | null;
};

export type SimilarFace = { id: number; media_id: number; age: number | null; gender: Face["gender"]; score: number; media: MediaItem };

export type MediaDetail = MediaItem & {
  path: string;
  size: number;
  mtime: number;
  camera: string | null;
  note: string;
  tags: string[];
  faces: Face[];
  gallery: { id: number; name: string; path: string } | null;
  cluster_id: number | null;
  faces_ok: number;
  embed_ok: number;
  error: string | null;
};

export type Filters = {
  kind?: "image" | "video";
  favorite?: boolean;
  hidden?: boolean;
  date_from?: number;
  date_to?: number;
  camera?: string[];
  tags?: string[];
  has_faces?: boolean;
  gender?: "female" | "male";
  age_min?: number;
  age_max?: number;
  root_id?: number;
  gallery_id?: number;
  cluster_id?: number;
  name?: string;
};

export type Query = {
  text?: string;
  mode?: "semantic" | "exact";
  similar?: number[];
  face?: number;
  min_score?: number;
  filters?: Filters;
  sort?: string;
  order?: "asc" | "desc";
};

export type Job = {
  id: number;
  kind: string;
  label: string;
  status: string;
  done: number;
  total: number | null;
  error: string | null;
};

export type Status = {
  vectors: { mode: "server" | "embedded"; url: string; ok: boolean; error: string | null; starting: boolean };
  jobs: Job[];
  busy: boolean;
  counts: Record<string, number>;
};

export type Gallery = {
  id: number;
  name: string;
  path: string;
  parent: string;
  count: number;
  cover_ids: number[];
};

export type Root = { id: number; path: string; count: number; exists: boolean; last_scan: number | null };

export type Cluster = { id: number; count: number; size: number; cover_ids: number[]; x: number; y: number };

export type Download = {
  id: number;
  url: string;
  status: string;
  done: number;
  total: number | null;
  dest: string | null;
  log: string;
  error: string | null;
  created_at: number;
};

export type Hardware = { device: string; name: string; gpu: boolean; face_providers: string[] };

// The UI is served by the engine itself (or proxied by Vite in dev), so the API is same-origin
// and the access token travels as a cookie set by the start-up link.
let session = "";

export async function initApi(): Promise<void> {
  // wait for the engine to come up (first start loads Python libraries)
  for (let i = 0; i < 240; i++) {
    try {
      const r = await fetch("/api/health");
      if (r.ok) break;
    } catch {
      /* not up yet */
    }
    await new Promise((res) => setTimeout(res, 500));
  }
  const r = await fetch("/api/auth/state");
  if (r.status === 401) throw new Error("Open Simillery with the link printed in the terminal (or run `uv run simillery` again).");
  if (!r.ok) throw new Error("The Simillery engine is not running. Start it with `uv run simillery` in the backend folder.");
}

export function setSession(s: string) {
  session = s;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export const onLocked = new EventTarget();

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "x-sg-session": session };
  if (body !== undefined) headers["content-type"] = "application/json";
  const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (r.status === 423) onLocked.dispatchEvent(new Event("locked"));
  if (!r.ok) {
    let msg = r.statusText;
    try {
      msg = (await r.json()).detail ?? msg;
    } catch {
      /* keep statusText */
    }
    throw new ApiError(r.status, msg);
  }
  return r.json();
}

const q = () => `session=${encodeURIComponent(session)}`;
export const thumbUrl = (id: number) => `/api/media/${id}/thumb?${q()}`;
export const previewUrl = (id: number) => `/api/media/${id}/preview?${q()}`;
export const fileUrl = (id: number) => `/api/media/${id}/file?${q()}`;
export const faceUrl = (id: number) => `/api/faces/${id}/crop?${q()}`;

export const api = {
  authState: () => call<{ pin_required: boolean; unlocked: boolean }>("GET", "/api/auth/state"),
  unlock: (pin: string) => call<{ session: string }>("POST", "/api/auth/unlock", { pin }),
  setPin: (current: string, next: string) => call<{ pin_required: boolean; session: string }>("POST", "/api/auth/pin", { current, new: next }),
  status: () => call<Status>("GET", "/api/status"),
  hardware: () => call<Hardware>("GET", "/api/hardware"),
  startVectors: () => call<Status["vectors"]>("POST", "/api/vectors/start"),
  cancelJob: (id: number) => call("POST", `/api/jobs/${id}/cancel`),
  settings: () => call<Record<string, any>>("GET", "/api/settings"),
  saveSettings: (s: Record<string, unknown>) => call<Record<string, any>>("PUT", "/api/settings", s),
  roots: () => call<Root[]>("GET", "/api/roots"),
  addRoot: (path: string) => call<{ id: number }>("POST", "/api/roots", { path }),
  removeRoot: (id: number) => call("DELETE", `/api/roots/${id}`),
  rescan: (root_ids?: number[]) => call("POST", "/api/rescan", { root_ids }),
  galleries: (p: { q?: string; sort?: string; offset?: number; limit?: number }) =>
    call<{ items: Gallery[]; total: number }>(
      "GET",
      `/api/galleries?q=${encodeURIComponent(p.q ?? "")}&sort=${p.sort ?? "name"}&offset=${p.offset ?? 0}&limit=${p.limit ?? 200}`,
    ),
  gallery: (id: number) => call<Gallery>("GET", `/api/galleries/${id}`),
  search: (query: Query & { offset: number; limit: number }) =>
    call<{ items: MediaItem[]; total: number; ranked: boolean; capped: boolean; score_range?: [number, number] | null }>("POST", "/api/search", query),
  media: (id: number) => call<MediaDetail>("GET", `/api/media/${id}`),
  similarFaces: (faceId: number, limit: number, minScore?: number | null) =>
    call<SimilarFace[]>("GET", `/api/faces/${faceId}/similar?limit=${limit}${minScore != null ? `&min_score=${minScore}` : ""}`),
  patchMedia: (id: number, p: { favorite?: boolean; hidden?: boolean; note?: string }) => call<MediaDetail>("PATCH", `/api/media/${id}`, p),
  setTags: (id: number, tags: string[]) => call<{ tags: string[] }>("PUT", `/api/media/${id}/tags`, { tags }),
  bulk: (p: { ids: number[]; favorite?: boolean; hidden?: boolean; add_tags?: string[] }) => call("POST", "/api/media/bulk", p),
  reveal: (id: number) => call("POST", `/api/media/${id}/reveal`),
  tags: () => call<{ name: string; count: number }[]>("GET", "/api/tags"),
  cameras: () => call<{ name: string; count: number }[]>("GET", "/api/cameras"),
  clusters: (query: Query) =>
    call<{ clusters: Cluster[]; edges: { a: number; b: number; sim: number }[]; built: boolean; filtered: boolean }>("POST", "/api/clusters/query", query),
  rebuildClusters: (granularity?: string) => call("POST", "/api/clusters/rebuild", { granularity }),
  downloads: () => call<{ items: Download[]; dir: string }>("GET", "/api/downloads"),
  addDownloads: (urls: string[]) => call<{ added: number }>("POST", "/api/downloads", { urls }),
  retryDownloads: (ids?: number[]) => call("POST", "/api/downloads/retry", { ids }),
  removeDownload: (id: number) => call("DELETE", `/api/downloads/${id}`),
  clearDownloads: () => call("POST", "/api/downloads/clear"),
  listFolders: (path?: string) => call<FolderListing>("GET", `/api/fs/list?path=${encodeURIComponent(path ?? "")}`),
  checkPath: (path: string) => call<{ path: string; is_dir: boolean }>("POST", "/api/fs/check", { path }),
};

export type FolderListing = { path: string; parent: string | null; dirs: { name: string; path: string }[]; places: { name: string; path: string }[] };
/** Ask the user for a folder with the in-app folder browser. */
export { pickFolder } from "./components/FolderPicker";
