import { ArrowUp, Folder, HardDrive, X } from "lucide-react";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, FolderListing } from "../api";

/** Opens the folder browser and resolves with the chosen path, or null if cancelled. */
export function pickFolder(): Promise<string | null> {
  return new Promise((resolve) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    const done = (p: string | null) => {
      root.unmount();
      host.remove();
      resolve(p);
    };
    root.render(<FolderPicker onDone={done} />);
  });
}

function FolderPicker({ onDone }: { onDone: (p: string | null) => void }) {
  const [data, setData] = useState<FolderListing | null>(null);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);

  const go = (path?: string) =>
    api
      .listFolders(path)
      .then((d) => {
        setData(d);
        setTyped(d.path);
        setError(null);
      })
      .catch((e) => setError(e.message));

  useEffect(() => {
    go();
    const on = (e: KeyboardEvent) => e.key === "Escape" && onDone(null);
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="drawer-backdrop center" onClick={(e) => e.target === e.currentTarget && onDone(null)}>
      <div className="picker" role="dialog" aria-label="Choose a folder">
        <header>
          <h2>Choose a folder</h2>
          <button className="icon-btn" aria-label="Cancel" onClick={() => onDone(null)}>
            <X size={18} />
          </button>
        </header>
        <form
          className="inline-form picker-path"
          onSubmit={(e) => {
            e.preventDefault();
            go(typed);
          }}
        >
          <button type="button" className="icon-btn" aria-label="Up one folder" disabled={!data?.parent} onClick={() => data?.parent && go(data.parent)}>
            <ArrowUp size={16} />
          </button>
          <input className="input" value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Folder path" spellCheck={false} />
        </form>
        <div className="picker-body">
          <ul className="picker-places">
            {data?.places.map((p) => (
              <li key={p.path}>
                <button className={data.path === p.path ? "on" : ""} onClick={() => go(p.path)} title={p.path}>
                  <HardDrive size={14} /> <span className="ellipsis">{p.name}</span>
                </button>
              </li>
            ))}
          </ul>
          <ul className="picker-dirs">
            {error && <li className="error small pad">{error}</li>}
            {data && data.dirs.length === 0 && <li className="muted small pad">No subfolders</li>}
            {data?.dirs.map((d) => (
              <li key={d.path}>
                <button onDoubleClick={() => go(d.path)} onClick={() => go(d.path)}>
                  <Folder size={14} /> <span className="ellipsis">{d.name}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
        <footer>
          <span className="muted small">Read-only: files are never changed.</span>
          <div className="row-actions">
            <button className="btn" onClick={() => onDone(null)}>
              Cancel
            </button>
            <button className="btn primary" disabled={!data} onClick={() => data && onDone(data.path)}>
              Add this folder
            </button>
          </div>
        </footer>
      </div>
    </div>
  );
}
