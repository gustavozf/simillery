import { ArrowLeft, Images, Pencil, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";
import { askName, confirmDialog, toast } from "../components/Dialogs";
import { fmtCount, go, useApp } from "../store";

/** Rename, merge and delete tags. */
export function TagsPage() {
  const app = useApp();
  const [tags, setTags] = useState<{ name: string; count: number }[] | null>(null);
  const [find, setFind] = useState("");
  useEffect(() => {
    api.tags().then(setTags, (e) => toast(e.message));
  }, [app.dataVersion]);

  const done = (text: string) => () => {
    toast(text);
    app.bumpData();
  };
  const rename = async (name: string) => {
    const same = (to: string) => tags!.find((t) => t.name.toLowerCase() === to.toLowerCase() && t.name !== name);
    const to = await askName({
      title: `Rename “${name}”`,
      label: "New name",
      confirm: "Rename",
      value: name,
      warn: (n) => same(n) && `“${same(n)!.name}” exists already. The two tags become one, and this can't be undone.`,
    });
    if (to && to !== name) api.renameTag(name, to).then(done(same(to) ? `“${name}” is now part of “${to}”.` : `Renamed to “${to}”.`), (e) => toast(e.message));
  };
  const remove = async (name: string, count: number) => {
    const ok = await confirmDialog({
      title: `Delete the tag “${name}”?`,
      body: <p>It is taken off {fmtCount(count)} {count === 1 ? "item" : "items"}. The items stay in the library. This can't be undone.</p>,
      confirm: "Delete tag",
    });
    if (ok) api.deleteTag(name).then(done(`“${name}” deleted.`), (e) => toast(e.message));
  };
  const shown = tags?.filter((t) => t.name.toLowerCase().includes(find.trim().toLowerCase())) ?? [];
  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>
            <a href="#/settings" className="back" aria-label="Back to settings">
              <ArrowLeft size={18} />
            </a>
            Tags
          </h1>
          <p className="muted">{tags === null ? "Loading…" : `${fmtCount(tags.length)} ${tags.length === 1 ? "tag" : "tags"}. Give a tag the name of another one to merge them.`}</p>
        </div>
        <div className="head-tools">
          <input className="input" placeholder="Find a tag" aria-label="Find a tag" value={find} onChange={(e) => setFind(e.target.value)} />
        </div>
      </header>
      <div className="grid-scroll">
        {tags?.length === 0 && (
          <div className="empty">
            <strong>No tags yet.</strong>
            <p>Add tags in the viewer, or select items in a grid and choose Tags….</p>
          </div>
        )}
        <ul className="rows">
          {shown.map((t) => (
            <li key={t.name}>
              <div>
                <strong className="ellipsis">{t.name}</strong>
                <span className="muted small">
                  {fmtCount(t.count)} {t.count === 1 ? "item" : "items"}
                </span>
              </div>
              <button className="btn" onClick={() => (app.setQuery({ mode: app.query.mode, filters: { tags: [t.name] } }), go("#/library"))}>
                <Images size={14} /> Show
              </button>
              <button className="btn" onClick={() => rename(t.name)}>
                <Pencil size={14} /> Rename…
              </button>
              <button className="icon-btn" aria-label={`Delete tag ${t.name}`} title="Delete tag" onClick={() => remove(t.name, t.count)}>
                <Trash2 size={15} />
              </button>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
