import { Loader2, X } from "lucide-react";
import { useState } from "react";
import { api } from "../api";
import { fmtCount, useApp } from "../store";

/** Hidden when idle; shows overall indexing progress and opens a jobs popover. */
export function StatusPill() {
  const { status, refreshStatus } = useApp();
  const [open, setOpen] = useState(false);
  if (!status) return null;
  const running = status.jobs.filter((j) => j.status === "running");
  const failed = status.jobs.filter((j) => j.status === "failed");
  if (!status.busy && !failed.length && !open) return null;

  const main = running.find((j) => j.kind === "embed") ?? running.find((j) => j.kind === "thumbs") ?? running[0];
  const pct = main?.total ? Math.min(100, (main.done / main.total) * 100) : null;
  const label = !status.busy
    ? `${failed.length} problem${failed.length > 1 ? "s" : ""}`
    : main?.total
      ? `Indexing ${fmtCount(main.done)} / ${fmtCount(main.total)}`
      : main?.label ?? "Working…";

  return (
    <div className="status-wrap">
      <button className={`status-pill${failed.length && !status.busy ? " warn" : ""}`} onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {status.busy ? <Loader2 size={14} className="spin" /> : null}
        <span>{label}</span>
        {pct !== null && (
          <span className="pill-bar">
            <span style={{ width: `${pct}%` }} />
          </span>
        )}
      </button>
      {open && (
        <div className="popover" role="dialog" aria-label="Background jobs">
          <header>
            <strong>Background work</strong>
            <button className="icon-btn small" aria-label="Close" onClick={() => setOpen(false)}>
              <X size={14} />
            </button>
          </header>
          {status.jobs.length === 0 && <p className="muted small">Nothing running.</p>}
          {status.jobs.slice(0, 12).map((j) => (
            <div key={j.id} className="job">
              <div className="job-line">
                <span>{j.label}</span>
                <span className={`job-status s-${j.status}`}>{j.status === "running" ? (j.total ? `${fmtCount(j.done)} / ${fmtCount(j.total)}` : fmtCount(j.done)) : j.status}</span>
              </div>
              {j.status === "running" && (
                <div className="bar">
                  <span className={j.total ? "" : "indeterminate"} style={{ width: j.total ? `${(j.done / j.total) * 100}%` : undefined }} />
                </div>
              )}
              {j.error && <p className="error small">{j.error}</p>}
              {j.status === "running" && (
                <button className="link small" onClick={() => api.cancelJob(j.id).then(refreshStatus)}>
                  Cancel
                </button>
              )}
            </div>
          ))}
          <p className="muted small">
            {fmtCount(status.counts.media ?? 0)} items · {fmtCount(status.counts.faces ?? 0)} faces
          </p>
          {!!status.counts.failed && (
            <a className="small" href="#/problems" onClick={() => setOpen(false)}>
              {fmtCount(status.counts.failed)} {status.counts.failed === 1 ? "file" : "files"} with problems
            </a>
          )}
        </div>
      )}
    </div>
  );
}
