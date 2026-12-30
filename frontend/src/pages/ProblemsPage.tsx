import { ArrowLeft, FolderOpen, LibraryBig, RotateCw } from "lucide-react";
import { useEffect, useState } from "react";
import { api, Problem } from "../api";
import { removeFromLibrary, toast } from "../components/Dialogs";
import { fmtCount, useApp } from "../store";

function reason(p: Problem): string {
  const e = p.error ?? "";
  if (e.includes("UnidentifiedImageError")) return "This is not a readable image. The file may be damaged.";
  if (e.includes("cannot open video") || e.includes("no decodable frames")) return "This video can't be read. The file may be damaged or use an unknown format.";
  if (e.includes("DecompressionBomb")) return "This image is too large to open safely.";
  if (e.includes("PermissionError")) return "Simillery is not allowed to read this file.";
  if (/truncated|broken data/.test(e)) return "The file is cut off. It may not have been copied completely.";
  if (p.thumb_ok === 1) return "It is in the library, but it could not be analysed.";
  return "The file could not be read.";
}

/** Files that could not be indexed, with why and what to do. */
export function ProblemsPage() {
  const app = useApp();
  const [items, setItems] = useState<Problem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const load = (offset = 0) =>
    api.problems(offset).then((r) => {
      setItems((p) => (offset ? [...p, ...r.items] : r.items));
      setTotal(r.total);
    });
  useEffect(() => {
    load();
  }, [app.dataVersion]);
  const retry = (ids?: number[]) =>
    api.retryProblems(ids).then(
      () => {
        toast("Trying again…");
        app.refreshStatus();
      },
      (e) => toast(e.message),
    );
  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>
            <a href="#/settings" className="back" aria-label="Back to settings">
              <ArrowLeft size={18} />
            </a>
            Files with problems
          </h1>
          <p className="muted">{total === null ? "Loading…" : `${fmtCount(total)} ${total === 1 ? "file" : "files"} could not be read or analysed`}</p>
        </div>
        <div className="head-tools">
          <button className="btn primary" disabled={!total || app.status?.busy} onClick={() => retry()}>
            <RotateCw size={14} /> Try all again
          </button>
        </div>
      </header>
      <div className="grid-scroll">
        {total === 0 && (
          <div className="empty">
            <strong>No problems.</strong>
            <p>Every file in the library could be read.</p>
          </div>
        )}
        <ul className="rows">
          {items.map((p) => (
            <li key={p.id}>
              <div>
                <strong className="ellipsis">{p.name}</strong>
                <span className="muted small ellipsis" title={p.path}>
                  {p.path}
                </span>
                <span className="small" title={p.error ?? ""}>
                  {reason(p)}
                </span>
              </div>
              <button className="btn" disabled={app.status?.busy} onClick={() => retry([p.id])}>
                <RotateCw size={14} /> Try again
              </button>
              <button className="icon-btn" aria-label={`Show ${p.name} in its folder`} title="Show in folder" onClick={() => api.reveal(p.id)}>
                <FolderOpen size={15} />
              </button>
              <button className="icon-btn" aria-label={`Remove ${p.name} from the library`} title="Remove from library (the file stays on the drive)" onClick={() => removeFromLibrary([p.id], app.bumpData)}>
                <LibraryBig size={15} />
              </button>
            </li>
          ))}
        </ul>
        {total !== null && items.length < total && (
          <button className="btn more" onClick={() => load(items.length)}>
            Show more
          </button>
        )}
      </div>
    </section>
  );
}
