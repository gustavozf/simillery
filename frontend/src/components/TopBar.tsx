import { Lock, BookmarkPlus, Eye, EyeOff, ImageUp, Search, SlidersHorizontal, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, faceUrl, Filters, probeUrl, thumbUrl } from "../api";
import { baseName, go, hasQuery, useApp, useRoute } from "../store";
import { askName, toast } from "./Dialogs";
import { FilterDrawer } from "./FilterDrawer";
import { StatusPill } from "./StatusPill";

export function TopBar() {
  const app = useApp();
  const route = useRoute();
  const [text, setText] = useState(app.query.text ?? "");
  const [drawer, setDrawer] = useState(false);
  useEffect(() => setText(app.query.text ?? ""), [app.query.text]);

  const submit = () => {
    app.patchQuery({ text: text.trim() || undefined });
    // pages without a grid send the search to the Library
    if (["galleries", "duplicates", "removed", "problems", "people", "albums", "tags", "downloads", "settings"].includes(route.page)) go("#/library");
  };

  const f = app.query.filters ?? {};
  const activeFilters = Object.entries(f).filter(([, v]) => v !== undefined && v !== false && v !== "" && !(Array.isArray(v) && !v.length)).length + app.minScoresChanged;

  return (
    <>
      <div className="topbar">
        <form
          className="search"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <Search size={16} className="search-icon" />
          <input
            id="global-search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={app.query.mode === "exact" ? "Search names, folders, tags and notes…" : "Describe what you're looking for…"}
            aria-label="Search"
            autoComplete="off"
            spellCheck={false}
          />
          {text && (
            <button type="button" className="icon-btn small" aria-label="Clear search" onClick={() => (setText(""), app.patchQuery({ text: undefined }))}>
              <X size={14} />
            </button>
          )}
          <ImageSearch />
          <div className="seg" role="radiogroup" aria-label="Search mode">
            {(["semantic", "exact"] as const).map((m) => (
              <button
                key={m}
                type="button"
                role="radio"
                aria-checked={app.query.mode === m}
                className={app.query.mode === m ? "on" : ""}
                onClick={() => app.patchQuery({ mode: m })}
                title={m === "semantic" ? "Search by meaning (AI)" : "Match file names, folders, tags and notes"}
              >
                {m === "semantic" ? "Semantic" : "Exact"}
              </button>
            ))}
          </div>
        </form>
        <button className={`btn${activeFilters ? " active" : ""}`} onClick={() => setDrawer(true)} aria-label="Filters">
          <SlidersHorizontal size={15} /> Filters
          {activeFilters > 0 && <span className="count-badge">{activeFilters}</span>}
        </button>
        <div className="topbar-right">
          <StatusPill />
          <button
            className={`icon-btn${app.blur ? " on" : ""}`}
            onClick={app.toggleBlur}
            aria-pressed={app.blur}
            aria-label={app.blur ? "Unblur all media" : "Blur all media"}
            title={app.blur ? "Unblur all (B)" : "Blur all (B)"}
          >
            {app.blur ? <EyeOff size={18} /> : <Eye size={18} />}
          </button>
          {app.settings.pin_required_cached && (
            <button className="icon-btn" onClick={() => api.lock().catch(() => {})} aria-label="Lock now" title="Lock now">
              <Lock size={17} />
            </button>
          )}
        </div>
      </div>
      {hasQuery(app.query) && <QueryChips filters={f} />}
      {drawer && <FilterDrawer onClose={() => setDrawer(false)} />}
    </>
  );
}

const FILTER_LABEL: Record<string, (v: any) => string> = {
  kind: (v) => (v === "video" ? "Videos" : "Images"),
  favorite: () => "Favorites",
  hidden: (v) => (v === "only" ? "Only hidden" : "Including hidden"),
  date_from: (v) => `From ${new Date(v * 1000).toLocaleDateString()}`,
  date_to: (v) => `Until ${new Date(v * 1000).toLocaleDateString()}`,
  camera: (v) => `Camera: ${v.join(", ")}`,
  tags: (v) => `Tags: ${v.join(", ")}`,
  has_faces: () => "Has faces",
  gender: (v) => (v === "female" ? "Female" : "Male"),
  age_min: (v) => `Age ≥ ${v}`,
  age_max: (v) => `Age ≤ ${v}`,
  folder: (v) => `In ${baseName(v)}`,
  gallery_id: () => "In one gallery",
  name: (v) => `Name has "${v}"`,
};

function QueryChips({ filters }: { filters: Filters }) {
  const app = useApp();
  const q = app.query;
  const drop = (k: keyof Filters) => {
    const next = { ...filters };
    delete next[k];
    app.setFilters(next);
  };
  const save = async () => {
    const known = await api.searches().catch(() => []);
    const name = await askName({
      title: "Save this search",
      label: "Name",
      confirm: "Save",
      value: q.text ?? "",
      warn: (n) => known.some((s) => s.name.toLowerCase() === n.toLowerCase()) && "A saved search with this name exists. It will be replaced.",
    });
    if (name) api.saveSearch(name, q).then(() => (window.dispatchEvent(new Event("searches")), toast(`Saved. “${name}” is in the sidebar.`)), (e) => toast(e.message));
  };
  return (
    <div className="chipbar" aria-label="Active search">
      {q.text && (
        <span className="chip big">
          {q.mode === "exact" ? "Exact" : "Meaning"}: “{q.text}”
          <button aria-label="Remove text" onClick={() => app.patchQuery({ text: undefined })}>
            <X size={12} />
          </button>
        </span>
      )}
      {q.similar?.length ? (
        <span className="chip big with-thumb">
          <img src={thumbUrl(q.similar[0])} alt="" className={app.blur ? "blurred" : ""} /> Similar to this
          <button aria-label="Remove similar" onClick={() => app.patchQuery({ similar: undefined })}>
            <X size={12} />
          </button>
        </span>
      ) : null}
      {q.face ? (
        <span className="chip big with-thumb">
          <img src={faceUrl(q.face)} alt="" className={app.blur ? "blurred" : ""} /> This face
          <button aria-label="Remove face" onClick={() => app.patchQuery({ face: undefined })}>
            <X size={12} />
          </button>
        </span>
      ) : null}
      {q.probe ? (
        <>
          <span className="chip big with-thumb">
            <img src={probeUrl(q.probe, q.probe_face)} alt="" className={app.blur ? "blurred" : ""} /> {q.probe_face === undefined ? "Similar to your image" : "This face from your image"}
            <button aria-label="Remove image" onClick={() => app.patchQuery({ probe: undefined, probe_face: undefined, probe_faces: undefined })}>
              <X size={12} />
            </button>
          </span>
          {!!q.probe_faces && (
            <span className="probe-faces" role="group" aria-label="Search by a face of this image">
              {[undefined, ...Array.from({ length: q.probe_faces }, (_, i) => i)]
                .filter((i) => i !== q.probe_face)
                .map((i) => (
                  <button key={i ?? "all"} className="face-rec" title={i === undefined ? "Search with the whole image" : "Find this face"} onClick={() => app.patchQuery({ probe_face: i })}>
                    <img src={probeUrl(q.probe!, i)} alt={i === undefined ? "Whole image" : `Face ${i + 1}`} className={app.blur ? "blurred" : ""} />
                  </button>
                ))}
            </span>
          )}
        </>
      ) : null}
      {Object.entries(filters)
        .filter(([k, v]) => FILTER_LABEL[k] && v !== undefined && v !== false && v !== "" && !(Array.isArray(v) && !v.length))
        .map(([k, v]) => (
          <span key={k} className="chip">
            {FILTER_LABEL[k](v)}
            <button aria-label={`Remove filter ${k}`} onClick={() => drop(k as keyof Filters)}>
              <X size={12} />
            </button>
          </span>
        ))}
      <button className="link" onClick={app.clearQuery}>
        Clear all
      </button>
      {!q.probe && (
        <button className="link quiet" onClick={save} title="Keep this search in the sidebar">
          <BookmarkPlus size={13} /> Save search
        </button>
      )}
    </div>
  );
}

/** Search with an image that is not in the library: choose it, drop it anywhere on the window, or paste it. */
function ImageSearch() {
  const app = useApp();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);

  const run = async (file?: File | null) => {
    if (!file) return;
    setBusy(true);
    try {
      const r = await api.probe(file);
      app.openViewer(null);
      app.setQuery({ mode: app.query.mode, probe: r.id, probe_faces: r.faces });
      go("#/library");
    } catch (e: any) {
      toast(e.message);
    }
    setBusy(false);
  };

  useEffect(() => {
    const hasFile = (e: DragEvent) => !!e.dataTransfer?.types.includes("Files");
    const drag = (e: DragEvent) => {
      if (!hasFile(e)) return;
      e.preventDefault(); // else the browser opens the file in place of the app
      setOver(true);
    };
    const leave = (e: DragEvent) => !e.relatedTarget && setOver(false);
    const drop = (e: DragEvent) => {
      if (!hasFile(e)) return;
      e.preventDefault();
      setOver(false);
      run(e.dataTransfer!.files[0]);
    };
    const paste = (e: ClipboardEvent) => {
      const file = [...(e.clipboardData?.files ?? [])].find((f) => f.type.startsWith("image/"));
      if (!file || document.querySelector(".dialog")) return;
      e.preventDefault();
      run(file);
    };
    window.addEventListener("dragover", drag);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    window.addEventListener("paste", paste);
    return () => {
      window.removeEventListener("dragover", drag);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
      window.removeEventListener("paste", paste);
    };
  });

  return (
    <>
      <button type="button" className="icon-btn small" aria-label="Search with an image" title="Search with an image from your computer (or drop or paste one)" disabled={busy} onClick={() => input.current?.click()}>
        <ImageUp size={16} className={busy ? "pulse" : ""} />
      </button>
      <input ref={input} type="file" accept="image/*,.heic,.heif" hidden onChange={(e) => (run(e.target.files?.[0]), (e.target.value = ""))} />
      {over && <div className="drop-hint">Drop an image to find similar ones</div>}
    </>
  );
}
