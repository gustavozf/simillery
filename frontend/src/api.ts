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
  albums: { id: number; name: string }[];
  faces_ok: number;
  embed_ok: number;
  error: string | null;
  available: boolean; // the original file can be read now
  playable: boolean; // a converted copy of this video exists
};

export type Filters = {
  kind?: "image" | "video";
  favorite?: boolean;
  hidden?: true | "only"; // true = show hidden items too
  date_from?: number;
  date_to?: number;
  camera?: string[];
  tags?: string[];
  has_faces?: boolean;
  gender?: "female" | "male";
  age_min?: number;
  age_max?: number;
  folder?: string; // everything inside this folder, at any depth
  album_id?: number;
  person_id?: number;
  gallery_id?: number;
  cluster_id?: number;
  name?: string;
};

export type Query = {
  text?: string;
  mode?: "semantic" | "exact";
  similar?: number[];
  face?: number;
  probe?: string; // an image from outside the library, kept in the server's memory
  probe_face?: number; // search for this face of it instead of the whole image
  probe_faces?: number; // how many faces it has
  min_score?: number;
  top_k?: number; // rank only this many (default: the server's limit)
  seed?: number; // for sort "random": the same seed gives the same order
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
  finished: number | null;
};

export type Status = {
  vectors: { mode: "server" | "embedded"; url: string; ok: boolean; error: string | null; starting: boolean; storage: string | null };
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

export type Album = { id: number; name: string; count: number; cover_ids: number[] };
export type Person = { id: number; face_id: number; count: number };
export type SavedSearch = { id: number; name: string; query: Query };
export type Folder = { name: string; path: string; count: number; more: boolean };

export type Root = { id: number; path: string; count: number; exists: boolean; more: boolean; last_scan: number | null };

export type Selection = { favorite: number; hidden: number; tags: { name: string; count: number }[] };
export type Problem = { id: number; name: string; path: string; kind: "image" | "video"; thumb_ok: number; error: string | null };
export type RemovedItem = { id: number; name: string; path: string; kind: "image" | "video"; at: number };

export type DupItem = MediaItem & { size: number; path: string; mtime: number };
export type DupKind = "exact" | "near";
export type DupGroup = { id: number; items: DupItem[] }; // best copy first
export type DupList = { groups: DupGroup[]; total: number; copies: number; counts: Record<DupKind, number> };

export type Cluster = { id: number; count: number; size: number; cover_ids: number[]; x: number; y: number };

export type Download = {
  id: number;
  url: string;
  status: string;
  done: number;
  total: number | null;
  dest: string | null;
  gallery_id: number | null;
  folder: string | null; // when it filled several folders: the one around them
  log: string;
  error: string | null;
  created_at: number;
};

export type Hardware = { device: string; name: string; gpu: boolean; face_providers: string[]; faces_on: string | null };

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
  if (r.status === 401) throw new Error("Start Simillery again: that opens it with the right link.");
  if (!r.ok) throw new Error("Simillery is not running. Start it again, then reload this page.");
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

async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { "x-sg-session": session };
  const file = body instanceof Blob;
  if (body !== undefined && !file) headers["content-type"] = "application/json";
  const r = await fetch(path, { method, headers, body: body === undefined || file ? body : JSON.stringify(body), signal });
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
export const removedThumbUrl = (id: number) => `/api/removed/${id}/thumb?${q()}`;
export const backupUrl = () => `/api/backup?${q()}`;
export const faceUrl = (id: number) => `/api/faces/${id}/crop?${q()}`;

export const playableUrl = (id: number) => `/api/media/${id}/playable.mp4?${q()}`;
export const probeUrl = (key: string, face?: number) => `/api/probe/${key}?${q()}${face === undefined ? "" : `&face=${face}`}`;

export type Playable = { state: "none" | "working" | "ready" | "failed"; progress: number; error?: string };

export const api = {
  authState: () => call<{ pin_required: boolean; unlocked: boolean }>("GET", "/api/auth/state"),
  unlock: (pin: string) => call<{ session: string }>("POST", "/api/auth/unlock", { pin }),
  lock: () => call("POST", "/api/auth/lock").finally(() => onLocked.dispatchEvent(new Event("locked"))),
  setPin: (current: string, next: string) => call<{ pin_required: boolean; session: string }>("POST", "/api/auth/pin", { current, new: next }),
  status: () => call<Status>("GET", "/api/status"),
  hardware: () => call<Hardware>("GET", "/api/hardware"),
  startVectors: () => call<Status["vectors"]>("POST", "/api/vectors/start"),
  cancelJob: (id: number) => call("POST", `/api/jobs/${id}/cancel`),
  settings: () => call<Record<string, any>>("GET", "/api/settings"),
  saveSettings: (s: Record<string, unknown>) => call<Record<string, any>>("PUT", "/api/settings", s),
  roots: () => call<Root[]>("GET", "/api/roots"),
  addRoot: (path: string) => call<{ id: number }>("POST", "/api/roots", { path }),
  relocateRoot: (id: number, path: string) => call("PUT", `/api/roots/${id}`, { path }),
  excluded: () => call<string[]>("GET", "/api/excluded"),
  exclude: (path: string) => call("POST", "/api/excluded", { path }),
  include: (path: string) => call("POST", "/api/excluded/include", { path }),
  removeRoot: (id: number) => call("DELETE", `/api/roots/${id}`),
  rescan: (root_ids?: number[]) => call("POST", "/api/rescan", { root_ids }),
  galleries: (p: { q?: string; sort?: string; offset?: number; limit?: number; reverse?: boolean }, signal?: AbortSignal) =>
    call<{ items: Gallery[]; total: number }>(
      "GET",
      `/api/galleries?q=${encodeURIComponent(p.q ?? "")}&sort=${p.sort ?? "name"}&offset=${p.offset ?? 0}&limit=${p.limit ?? 200}&reverse=${!!p.reverse}`,
      undefined,
      signal,
    ),
  gallery: (id: number) => call<Gallery>("GET", `/api/galleries/${id}`),
  search: (query: Query & { offset?: number; limit: number }, signal?: AbortSignal) =>
    call<{ items: MediaItem[]; total: number; ranked: boolean; capped: boolean; score_range?: [number, number] | null }>("POST", "/api/search", query, signal),
  probe: (image: Blob) => call<{ id: string; faces: number }>("POST", "/api/probe", image),
  playable: (id: number) => call<Playable>("GET", `/api/media/${id}/playable`),
  makePlayable: (id: number) => call<Playable>("POST", `/api/media/${id}/playable`),
  stopPlayable: (id: number) => call("DELETE", `/api/media/${id}/playable`),
  searchIds: (query: Query) => call<{ ids: number[] }>("POST", "/api/search/ids", query),
  selection: (ids: number[]) => call<Selection>("POST", "/api/media/summary", { ids }),
  problems: (offset = 0) => call<{ items: Problem[]; total: number }>("GET", `/api/problems?offset=${offset}`),
  retryProblems: (ids?: number[]) => call("POST", "/api/problems/retry", { ids }),
  restoreBackup: (backup: unknown) => call<{ restored: number; waiting: number }>("POST", "/api/backup/restore", backup),
  media: (id: number) => call<MediaDetail>("GET", `/api/media/${id}`),
  similarFaces: (faceId: number, limit: number, minScore?: number | null, signal?: AbortSignal) =>
    call<SimilarFace[]>("GET", `/api/faces/${faceId}/similar?limit=${limit}${minScore != null ? `&min_score=${minScore}` : ""}`, undefined, signal),
  patchMedia: (id: number, p: { favorite?: boolean; hidden?: boolean; note?: string }) => call<MediaDetail>("PATCH", `/api/media/${id}`, p),
  setTags: (id: number, tags: string[]) => call<{ tags: string[] }>("PUT", `/api/media/${id}/tags`, { tags }),
  bulk: (p: { ids: number[]; favorite?: boolean; hidden?: boolean; add_tags?: string[]; remove_tags?: string[] }) => call("POST", "/api/media/bulk", p),
  /** Take items out of the library. The files stay on the drive. Returns ids that `restore` accepts. */
  remove: (ids: number[]) => call<{ removed: number[] }>("POST", "/api/media/remove", { ids }),
  removed: (offset = 0) => call<{ items: RemovedItem[]; total: number }>("GET", `/api/removed?offset=${offset}`),
  restore: (ids?: number[]) => call<{ restored: number; missing: number }>("POST", "/api/removed/restore", { ids }),
  findDuplicates: () => call("POST", "/api/duplicates/find"),
  duplicates: (kind: DupKind, offset: number, signal?: AbortSignal) => call<DupList>("GET", `/api/duplicates?kind=${kind}&offset=${offset}`, undefined, signal),
  resolveDuplicates: (p: { groups: { id: number; keep: number[] }[] } | { all_exact: true }) => call<{ removed: number[] }>("POST", "/api/duplicates/resolve", p),
  dismissDuplicates: (id: number) => call("POST", `/api/duplicates/${id}/dismiss`),
  reveal: (id: number) => call("POST", `/api/media/${id}/reveal`),
  tags: () => call<{ name: string; count: number }[]>("GET", "/api/tags"),
  renameTag: (name: string, to: string) => call("POST", "/api/tags/rename", { name, new: to }),
  deleteTag: (name: string) => call("POST", "/api/tags/delete", { name }),
  timeline: (query: Query, signal?: AbortSignal) => call<{ month: string; count: number }[]>("POST", "/api/timeline", query, signal),
  folders: (path: string) => call<Folder[]>("GET", `/api/folders?path=${encodeURIComponent(path)}`),
  people: (offset = 0) => call<{ items: Person[]; total: number; new: number; built: boolean }>("GET", `/api/people?offset=${offset}`),
  person: (id: number) => call<Person>("GET", `/api/people/${id}`),
  findPeople: () => call("POST", "/api/people/find"),
  albums: () => call<Album[]>("GET", "/api/albums"),
  addToAlbum: (name: string, ids: number[] = []) => call<{ id: number; added: number }>("POST", "/api/albums", { name, ids }),
  renameAlbum: (id: number, name: string) => call("PUT", `/api/albums/${id}`, { name }),
  deleteAlbum: (id: number) => call("DELETE", `/api/albums/${id}`),
  takeOutOfAlbum: (id: number, ids: number[]) => call("POST", `/api/albums/${id}/remove`, { ids }),
  searches: () => call<SavedSearch[]>("GET", "/api/searches"),
  saveSearch: (name: string, query: Query) => call("POST", "/api/searches", { name, query }),
  deleteSearch: (id: number) => call("DELETE", `/api/searches/${id}`),
  cameras: () => call<{ name: string; count: number }[]>("GET", "/api/cameras"),
  clusters: (query: Query, signal?: AbortSignal) =>
    call<{ clusters: Cluster[]; edges: { a: number; b: number; sim: number }[]; built: boolean; filtered: boolean }>("POST", "/api/clusters/query", query, signal),
  rebuildClusters: (granularity?: string) => call("POST", "/api/clusters/rebuild", { granularity }),
  downloads: () => call<{ items: Download[]; dir: string }>("GET", "/api/downloads"),
  addDownloads: (urls: string[]) => call<{ added: number }>("POST", "/api/downloads", { urls }),
  retryDownloads: (ids?: number[]) => call("POST", "/api/downloads/retry", { ids }),
  pauseDownloads: (ids?: number[]) => call("POST", "/api/downloads/pause", { ids }),
  resumeDownloads: (ids?: number[]) => call("POST", "/api/downloads/resume", { ids }),
  removeDownload: (id: number) => call("DELETE", `/api/downloads/${id}`),
  clearDownloads: () => call("POST", "/api/downloads/clear"),
  listFolders: (path?: string) => call<FolderListing>("GET", `/api/fs/list?path=${encodeURIComponent(path ?? "")}`),
  checkPath: (path: string) => call<{ path: string; is_dir: boolean }>("POST", "/api/fs/check", { path }),
};

export type FolderListing = { path: string; parent: string | null; dirs: { name: string; path: string }[]; places: { name: string; path: string }[] };
/** Ask the user for a folder with the in-app folder browser. */
export { pickFolder } from "./components/FolderPicker";
