import { X } from "lucide-react";
import { ReactNode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "../api";
import { baseName, fmtCount } from "../store";

/** Shows a dialog over the page and resolves with what it passes to `done`. */
export function openDialog<T>(render: (done: (v: T) => void) => ReactNode): Promise<T> {
  return new Promise((resolve) => {
    const before = document.activeElement as HTMLElement | null;
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    root.render(
      render((v) => {
        root.unmount();
        host.remove();
        before?.focus?.();
        resolve(v);
      }),
    );
  });
}

/** Catches Escape before the page behind the dialog sees it. */
export function useEscape(fn: () => void) {
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      fn();
    };
    window.addEventListener("keydown", on, true);
    return () => window.removeEventListener("keydown", on, true);
  });
}

export function confirmDialog(p: { title: string; body: ReactNode; confirm: string }): Promise<boolean> {
  return openDialog<boolean>((done) => <Confirm {...p} done={done} />);
}

function Confirm({ title, body, confirm, done }: { title: string; body: ReactNode; confirm: string; done: (v: boolean) => void }) {
  useEscape(() => done(false));
  return (
    <div className="drawer-backdrop center" onClick={(e) => e.target === e.currentTarget && done(false)}>
      <div className="dialog" role="alertdialog" aria-modal="true" aria-label={title}>
        <h2>{title}</h2>
        <div className="dialog-body">{body}</div>
        <div className="row-actions end">
          <button className="btn" onClick={() => done(false)}>
            Cancel
          </button>
          <button className="btn primary" autoFocus onClick={() => done(true)}>
            {confirm}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Asks for a name. `known` are suggestions; `warn` can say what an entered name would do. Resolves with null when cancelled. */
export function askName(p: { title: string; label: string; confirm: string; value?: string; known?: string[]; warn?: (name: string) => ReactNode }): Promise<string | null> {
  return openDialog<string | null>((done) => <AskName {...p} done={done} />);
}

function AskName({ title, label, confirm, value = "", known = [], warn, done }: Parameters<typeof askName>[0] & { done: (v: string | null) => void }) {
  const [text, setText] = useState(value);
  useEscape(() => done(null));
  const name = text.trim();
  const found = known.filter((k) => k.toLowerCase().includes(name.toLowerCase()) && k !== name);
  return (
    <div className="drawer-backdrop center" onClick={(e) => e.target === e.currentTarget && done(null)}>
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onSubmit={(e) => {
          e.preventDefault();
          if (name) done(name);
        }}
      >
        <h2>{title}</h2>
        <div className="dialog-body">
          <input className="input" autoFocus maxLength={80} aria-label={label} placeholder={label} value={text} onChange={(e) => setText(e.target.value)} onFocus={(e) => e.target.select()} />
          {found.length > 0 && (
            <div className="pick-list tag-list">
              {found.slice(0, 40).map((k) => (
                <button key={k} type="button" className="chip toggle" onClick={() => done(k)}>
                  {k}
                </button>
              ))}
            </div>
          )}
          {name && warn && <p className="small">{warn(name)}</p>}
        </div>
        <div className="row-actions end">
          <button type="button" className="btn" onClick={() => done(null)}>
            Cancel
          </button>
          <button className="btn primary" disabled={!name}>
            {confirm}
          </button>
        </div>
      </form>
    </div>
  );
}

/** Asks for an album (an existing one or a new name) and puts the items in it. Resolves with true when done. */
export async function addToAlbum(ids: number[]): Promise<boolean> {
  try {
    const known = (await api.albums()).map((a) => a.name);
    const name = await askName({ title: `Add ${items(ids.length)} to an album`, label: "New album, or find one", confirm: "Add", known });
    if (!name) return false;
    const r = await api.addToAlbum(name, ids);
    toast(r.added ? `${items(r.added)} added to “${name}”.` : `Already in “${name}”.`);
    return true;
  } catch (e: any) {
    toast(e.message);
    return false;
  }
}

/** Asks, then leaves a folder out of the library. Resolves with true when that has started. */
export async function excludeFolder(path: string): Promise<boolean> {
  const ok = await confirmDialog({
    title: `Leave out “${baseName(path)}”?`,
    body: (
      <>
        <p>Everything in this folder leaves the library, and rescans skip it. The files stay on your drive.</p>
        <p className="muted small">You can include it again in Settings. Its favorites, tags, notes and albums come back then, but its files are analysed again.</p>
      </>
    ),
    confirm: "Leave out",
  });
  if (!ok) return false;
  try {
    await api.exclude(path);
    return true;
  } catch (e: any) {
    toast(e.message);
    return false;
  }
}

// ------------------------------------------------------------------ toasts
type Toast = { id: number; text: string; action?: { label: string; run: () => void } };
let show: ((t: Omit<Toast, "id">) => void) | null = null;
export const toast = (text: string, action?: Toast["action"]) => show?.({ text, action });

export function Toasts() {
  const [t, setT] = useState<Toast | null>(null);
  useEffect(() => {
    show = (n) => setT({ ...n, id: Date.now() });
    return () => {
      show = null;
    };
  }, []);
  useEffect(() => {
    if (!t) return;
    const timer = setTimeout(() => setT(null), t.action ? 10000 : 4000);
    return () => clearTimeout(timer);
  }, [t]);
  return (
    <div className="toast-wrap" role="status">
      {t && (
        <div className="toast">
          <span>{t.text}</span>
          {t.action && (
            <button
              className="link"
              onClick={() => {
                t.action!.run();
                setT(null);
              }}
            >
              {t.action.label}
            </button>
          )}
          <button className="icon-btn small" aria-label="Dismiss" onClick={() => setT(null)}>
            <X size={14} />
          </button>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ remove from library
const items = (n: number) => `${fmtCount(n)} ${n === 1 ? "item" : "items"}`;

export function removedToast(ids: number[], onChange: () => void) {
  toast(`${items(ids.length)} removed from the library. The files are still on the drive.`, {
    label: "Undo",
    run: () => api.restore(ids).then(onChange, (e) => toast(e.message)),
  });
}

/** Asks, then takes the items out of the library (never off the drive). Resolves with true when done. */
export async function removeFromLibrary(ids: number[], onChange: () => void): Promise<boolean> {
  const ok = await confirmDialog({
    title: `Remove ${items(ids.length)} from the library?`,
    body: (
      <>
        <p>The files stay on your drive. Only the library entry goes, and rescans will skip {ids.length === 1 ? "it" : "them"}.</p>
        <p className="muted small">You can bring removed items back, with their favorites, tags and notes, in Settings → Removed items.</p>
      </>
    ),
    confirm: "Remove from library",
  });
  if (!ok) return false;
  try {
    const r = await api.remove(ids);
    onChange();
    removedToast(r.removed, onChange);
    return true;
  } catch (e: any) {
    toast(e.message);
    return false;
  }
}
