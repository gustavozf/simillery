import { ArrowLeft, CheckCircle2, Circle, Undo2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api, removedThumbUrl, RemovedItem } from "../api";
import { toast } from "../components/Dialogs";
import { fmtCount, useApp } from "../store";

/** Items the user took out of the library, with a way back. */
export function RemovedPage() {
  const app = useApp();
  const [items, setItems] = useState<RemovedItem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);

  const load = (offset = 0) =>
    api.removed(offset).then((r) => {
      setItems((p) => (offset ? [...p, ...r.items] : r.items));
      setTotal(r.total);
    });
  useEffect(() => {
    load();
  }, [app.dataVersion]);

  const restore = async (ids?: number[]) => {
    setBusy(true);
    try {
      const r = await api.restore(ids);
      toast(`${fmtCount(r.restored)} restored.${r.missing ? ` ${fmtCount(r.missing)} can't be found on the drive and stay in this list.` : ""}`);
      setPicked(new Set());
      app.bumpData();
      app.refreshStatus();
    } catch (e: any) {
      toast(e.message);
    }
    setBusy(false);
  };
  const toggle = (id: number) =>
    setPicked((p) => {
      const n = new Set(p);
      n.delete(id) || n.add(id);
      return n;
    });

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>
            <a href="#/settings" className="back" aria-label="Back to settings">
              <ArrowLeft size={18} />
            </a>
            Removed items
          </h1>
          <p className="muted">
            {total === null ? "Loading…" : `${fmtCount(total)} ${total === 1 ? "item" : "items"}`} · the files are still on your drive; rescans skip them
          </p>
        </div>
        <div className="head-tools">
          <button className="btn primary" disabled={busy || !picked.size} onClick={() => restore([...picked])}>
            <Undo2 size={14} /> Restore{picked.size ? ` ${fmtCount(picked.size)}` : ""}
          </button>
          <button className="btn" disabled={busy || !total} onClick={() => restore()}>
            Restore all
          </button>
        </div>
      </header>
      <div className="grid-scroll">
        {total === 0 && (
          <div className="empty">
            <strong>Nothing here.</strong>
            <p>Items you remove from the library are listed here, so you can bring them back.</p>
          </div>
        )}
        <div className="card-grid small-cards">
          {items.map((i) => (
            <button key={i.id} className={`card pick${picked.has(i.id) ? " on" : ""}`} aria-pressed={picked.has(i.id)} onClick={() => toggle(i.id)} title={i.path}>
              <span className="pick-img">
                <img src={removedThumbUrl(i.id)} alt="" loading="lazy" className={app.blur ? "blurred" : ""} />
                <span className="pick-check">{picked.has(i.id) ? <CheckCircle2 size={20} /> : <Circle size={20} />}</span>
              </span>
              <span className="card-text">
                <span className="ellipsis">{i.name}</span>
                <span className="muted small ellipsis">{i.path.slice(0, -i.name.length - 1)}</span>
              </span>
            </button>
          ))}
        </div>
        {total !== null && items.length < total && (
          <button className="btn more" onClick={() => load(items.length)}>
            Show more
          </button>
        )}
      </div>
    </section>
  );
}
