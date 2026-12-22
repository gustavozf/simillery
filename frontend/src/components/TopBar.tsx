import { Eye, EyeOff, Search, SlidersHorizontal, X } from "lucide-react";
import { useEffect, useState } from "react";
import { faceUrl, Filters, thumbUrl } from "../api";
import { go, hasQuery, useApp, useRoute } from "../store";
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
    if (["galleries", "downloads", "settings"].includes(route.page)) go("#/library");
  };

  const f = app.query.filters ?? {};
  const activeFilters = Object.entries(f).filter(([, v]) => v !== undefined && v !== false && v !== "" && !(Array.isArray(v) && !v.length));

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
        <button className={`btn${activeFilters.length ? " active" : ""}`} onClick={() => setDrawer(true)} aria-label="Filters">
          <SlidersHorizontal size={15} /> Filters
          {activeFilters.length > 0 && <span className="count-badge">{activeFilters.length}</span>}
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
  hidden: () => "Including hidden",
  date_from: (v) => `From ${new Date(v * 1000).toLocaleDateString()}`,
  date_to: (v) => `Until ${new Date(v * 1000).toLocaleDateString()}`,
  camera: (v) => `Camera: ${v.join(", ")}`,
  tags: (v) => `Tags: ${v.join(", ")}`,
  has_faces: () => "Has faces",
  gender: (v) => (v === "female" ? "Female" : "Male"),
  age_min: (v) => `Age ≥ ${v}`,
  age_max: (v) => `Age ≤ ${v}`,
  root_id: () => "In one folder",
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
    </div>
  );
}
