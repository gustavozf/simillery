import { ChevronDown, ChevronRight, FileUp, FolderOpen, Pause, Play, RotateCw, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, Download } from "../api";
import { go, useApp } from "../store";

const STATUS: Record<string, string> = {
  queued: "Queued",
  counting: "Counting files",
  downloading: "Downloading",
  indexing: "Indexing",
  paused: "Paused",
  done: "Done",
  failed: "Failed",
};

const PAUSABLE = ["queued", "counting", "downloading"];

export function DownloadsPage() {
  const app = useApp();
  const [items, setItems] = useState<Download[]>([]);
  const [dir, setDir] = useState("");
  const [text, setText] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<number>>(new Set());
  const fileRef = useRef<HTMLInputElement>(null);

  const refresh = () =>
    api.downloads().then((r) => {
      setItems(r.items);
      setDir(r.dir);
    });
  useEffect(() => {
    refresh();
    const active = () => items.some((i) => !["done", "failed", "paused"].includes(i.status));
    const t = setInterval(refresh, active() ? 1000 : 4000);
    return () => clearInterval(t);
  }, [items.map((i) => i.status).join()]); // eslint-disable-line react-hooks/exhaustive-deps

  const add = async (raw: string) => {
    const urls = raw.split(/\s+/).filter(Boolean);
    if (!urls.length) return;
    const r = await api.addDownloads(urls);
    setMsg(r.added ? `${r.added} added to the queue.` : "No valid http(s) links found.");
    setText("");
    refresh();
    app.refreshStatus();
  };

  const waiting = items.filter((i) => PAUSABLE.includes(i.status)).length;
  const paused = items.filter((i) => i.status === "paused").length;
  const finished = items.filter((i) => i.status === "done").length;

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>Downloads</h1>
          <p className="muted">
            Saved to <span className="path-inline">{dir}</span> · <a href="#/settings">change</a> · downloaded files are indexed automatically
          </p>
        </div>
        <div className="head-tools">
          {waiting > 0 && (
            <button className="btn" onClick={() => api.pauseDownloads().then(refresh)}>
              <Pause size={14} /> Pause all
            </button>
          )}
          {paused > 0 && (
            <button className="btn" onClick={() => api.resumeDownloads().then(refresh)}>
              <Play size={14} /> Resume all
            </button>
          )}
          <button className="btn" onClick={() => api.retryDownloads().then(refresh)} disabled={!items.length} title="Run every item again; only new files are fetched">
            <RotateCw size={14} /> Retry all
          </button>
          <button className="btn" onClick={() => api.clearDownloads().then(refresh)} disabled={!finished}>
            Clear finished
          </button>
        </div>
      </header>

      <div className="grid-scroll">
        <form
          className="dl-form"
          onSubmit={(e) => {
            e.preventDefault();
            add(text);
          }}
        >
          <textarea
            className="input"
            rows={3}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Paste links to galleries or videos, one per line"
            aria-label="Links"
            onKeyDown={(e) => (e.metaKey || e.ctrlKey) && e.key === "Enter" && add(text)}
          />
          <div className="dl-actions">
            <button className="btn primary" type="submit" disabled={!text.trim()}>
              Add to queue
            </button>
            <button className="btn" type="button" onClick={() => fileRef.current?.click()}>
              <FileUp size={14} /> Import file…
            </button>
            <input
              ref={fileRef}
              type="file"
              accept=".txt,.csv,text/plain"
              hidden
              onChange={async (e) => {
                const f = e.target.files?.[0];
                if (f) add(await f.text());
                e.target.value = "";
              }}
            />
            {msg && <span className="muted small">{msg}</span>}
          </div>
        </form>

        {items.length === 0 ? (
          <div className="empty">
            <strong>The queue is empty.</strong>
            <p>Downloads use gallery-dl for galleries and yt-dlp for video sites, which support thousands of sites. Public galleries only: logins and cookies are not managed.</p>
          </div>
        ) : (
          <ul className="dl-list">
            {items.map((d) => {
              const pct = d.total ? Math.min(100, (d.done / d.total) * 100) : null;
              const expanded = open.has(d.id);
              return (
                <li key={d.id} className={`dl-item s-${d.status}`}>
                  <div className="dl-row">
                    <button
                      className="icon-btn small"
                      aria-label={expanded ? "Hide log" : "Show log"}
                      onClick={() => setOpen((s) => (s.has(d.id) ? (s.delete(d.id), new Set(s)) : new Set(s.add(d.id))))}
                    >
                      {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </button>
                    <span className="dl-url ellipsis" title={d.url}>
                      {d.url}
                    </span>
                    <span className={`pill s-${d.status}`}>{STATUS[d.status] ?? d.status}</span>
                    <div className="dl-progress">
                      <div className="bar">
                        <span
                          className={d.status === "counting" || (d.status === "downloading" && !d.total) ? "indeterminate" : ""}
                          style={{ width: d.status === "done" ? "100%" : pct !== null ? `${pct}%` : undefined }}
                        />
                      </div>
                      <span className="muted small tabular">
                        {d.total ? `${d.done} / ${d.total}` : d.done ? `${d.done}` : ""} {d.total || d.done ? "files" : ""}
                      </span>
                    </div>
                    {d.gallery_id !== null && (
                      <a className="btn small" href={`#/gallery/${d.gallery_id}`}>
                        <FolderOpen size={14} /> Open
                      </a>
                    )}
                    {d.folder && (
                      <button className="btn small" onClick={() => (app.setQuery({ mode: app.query.mode, filters: { folder: d.folder! } }), go("#/library"))}>
                        <FolderOpen size={14} /> Open
                      </button>
                    )}
                    {PAUSABLE.includes(d.status) && (
                      <button className="icon-btn small" aria-label="Pause" title="Pause" onClick={() => api.pauseDownloads([d.id]).then(refresh)}>
                        <Pause size={14} />
                      </button>
                    )}
                    {d.status === "paused" && (
                      <button className="icon-btn small" aria-label="Resume" title="Resume" onClick={() => api.resumeDownloads([d.id]).then(refresh)}>
                        <Play size={14} />
                      </button>
                    )}
                    <button className="icon-btn small" aria-label="Retry" title="Retry" disabled={!["done", "failed"].includes(d.status)} onClick={() => api.retryDownloads([d.id]).then(refresh)}>
                      <RotateCw size={14} />
                    </button>
                    <button className="icon-btn small" aria-label="Remove" title="Remove from queue (files stay on disk)" onClick={() => api.removeDownload(d.id).then(refresh)}>
                      <Trash2 size={14} />
                    </button>
                  </div>
                  {d.error && <p className="error small dl-error">{d.error}</p>}
                  {expanded && <pre className="dl-log">{d.log || "No output yet."}</pre>}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
