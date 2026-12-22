import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, Filters, Root } from "../api";
import { useApp } from "../store";

const toDate = (t?: number) => (t ? new Date(t * 1000).toISOString().slice(0, 10) : "");
const fromDate = (s: string, endOfDay = false) => (s ? new Date(s + (endOfDay ? "T23:59:59" : "T00:00:00")).getTime() / 1000 : undefined);
const num = (s: string) => (s === "" ? undefined : Number(s));

/** One filter drawer shared by Library, Galleries, Search and Clusters. */
export function FilterDrawer({ onClose }: { onClose: () => void }) {
  const app = useApp();
  const [f, setF] = useState<Filters>(app.query.filters ?? {});
  const [tags, setTags] = useState<{ name: string; count: number }[]>([]);
  const [cameras, setCameras] = useState<{ name: string; count: number }[]>([]);
  const [roots, setRoots] = useState<Root[]>([]);
  const [tagFilter, setTagFilter] = useState("");

  useEffect(() => {
    api.tags().then(setTags);
    api.cameras().then(setCameras);
    api.roots().then(setRoots);
  }, []);
  useEffect(() => {
    const on = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [onClose]);

  const set = <K extends keyof Filters>(k: K, v: Filters[K]) => setF((p) => ({ ...p, [k]: v }));
  const toggleIn = (k: "tags" | "camera", v: string) => {
    const cur = f[k] ?? [];
    set(k, cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v]);
  };
  const apply = () => {
    app.setFilters(f);
    onClose();
  };

  return (
    <div className="drawer-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer" role="dialog" aria-label="Filters">
        <header>
          <h2>Filters</h2>
          <button className="icon-btn" aria-label="Close filters" onClick={onClose}>
            <X size={18} />
          </button>
        </header>
        <div className="drawer-body">
          <fieldset>
            <legend>Type</legend>
            <div className="seg wide">
              {[
                [undefined, "All"],
                ["image", "Images"],
                ["video", "Videos"],
              ].map(([v, l]) => (
                <button key={l} className={f.kind === v ? "on" : ""} onClick={() => set("kind", v as Filters["kind"])}>
                  {l}
                </button>
              ))}
            </div>
            <label className="check">
              <input type="checkbox" checked={!!f.favorite} onChange={(e) => set("favorite", e.target.checked || undefined)} /> Favorites only
            </label>
            <label className="check">
              <input type="checkbox" checked={!!f.hidden} onChange={(e) => set("hidden", e.target.checked || undefined)} /> Show hidden items
            </label>
          </fieldset>

          <fieldset>
            <legend>Date taken</legend>
            <div className="row2">
              <label>
                From
                <input type="date" className="input" value={toDate(f.date_from)} onChange={(e) => set("date_from", fromDate(e.target.value))} />
              </label>
              <label>
                To
                <input type="date" className="input" value={toDate(f.date_to)} onChange={(e) => set("date_to", fromDate(e.target.value, true))} />
              </label>
            </div>
          </fieldset>

          <fieldset>
            <legend>Faces</legend>
            <label className="check">
              <input type="checkbox" checked={!!f.has_faces} onChange={(e) => set("has_faces", e.target.checked || undefined)} /> Has faces
            </label>
            <div className="seg wide">
              {[
                [undefined, "Any gender"],
                ["female", "Female"],
                ["male", "Male"],
              ].map(([v, l]) => (
                <button key={l} className={f.gender === v ? "on" : ""} onClick={() => set("gender", v as Filters["gender"])}>
                  {l}
                </button>
              ))}
            </div>
            <div className="row2">
              <label>
                Est. age from
                <input type="number" min={0} max={100} className="input" value={f.age_min ?? ""} onChange={(e) => set("age_min", num(e.target.value))} />
              </label>
              <label>
                to
                <input type="number" min={0} max={100} className="input" value={f.age_max ?? ""} onChange={(e) => set("age_max", num(e.target.value))} />
              </label>
            </div>
            <p className="muted small">Age and gender are estimates made by a local model.</p>
          </fieldset>

          <fieldset>
            <legend>Tags {f.tags?.length ? <span className="muted">(match all)</span> : null}</legend>
            {tags.length === 0 ? (
              <p className="muted small">No tags yet. Add tags in the viewer or by selecting items.</p>
            ) : (
              <>
                {tags.length > 12 && <input className="input" placeholder="Find a tag" value={tagFilter} onChange={(e) => setTagFilter(e.target.value)} />}
                <div className="pick-list">
                  {tags
                    .filter((t) => t.name.toLowerCase().includes(tagFilter.toLowerCase()))
                    .slice(0, 60)
                    .map((t) => (
                      <button key={t.name} className={`chip toggle${f.tags?.includes(t.name) ? " on" : ""}`} onClick={() => toggleIn("tags", t.name)}>
                        {t.name} <span className="muted">{t.count}</span>
                      </button>
                    ))}
                </div>
              </>
            )}
          </fieldset>

          {cameras.length > 0 && (
            <fieldset>
              <legend>Camera</legend>
              <div className="pick-list">
                {cameras.slice(0, 40).map((c) => (
                  <button key={c.name} className={`chip toggle${f.camera?.includes(c.name) ? " on" : ""}`} onClick={() => toggleIn("camera", c.name)}>
                    {c.name} <span className="muted">{c.count}</span>
                  </button>
                ))}
              </div>
            </fieldset>
          )}

          <fieldset>
            <legend>Location on disk</legend>
            {roots.length > 1 && (
              <select className="input" value={f.root_id ?? ""} onChange={(e) => set("root_id", num(e.target.value))} aria-label="Folder">
                <option value="">All folders</option>
                {roots.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.path}
                  </option>
                ))}
              </select>
            )}
            <input className="input" placeholder="File or folder name contains…" value={f.name ?? ""} onChange={(e) => set("name", e.target.value || undefined)} />
          </fieldset>
        </div>
        <footer>
          <button className="btn" onClick={() => setF({})}>
            Reset
          </button>
          <button className="btn primary" onClick={apply}>
            Apply filters
          </button>
        </footer>
      </aside>
    </div>
  );
}
