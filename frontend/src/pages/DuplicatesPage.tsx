import { Copy, Maximize2, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { api, DupGroup, DupItem, DupKind, DupList, thumbUrl } from "../api";
import { confirmDialog, removedToast, toast } from "../components/Dialogs";
import { fmtBytes, fmtCount, fmtDuration, useApp } from "../store";

const copies = (n: number) => `${fmtCount(n)} ${n === 1 ? "copy" : "copies"}`;

export function DuplicatesPage() {
  const app = useApp();
  const [kind, setKind] = useState<DupKind>("exact");
  const [data, setData] = useState<DupList | null>(null);
  const [working, setWorking] = useState(false);
  const job = app.status?.jobs.find((j) => j.kind === "duplicates");
  const searching = job?.status === "running";

  useEffect(() => {
    const ctrl = new AbortController();
    api
      .duplicates(kind, 0, ctrl.signal)
      .then(setData)
      .catch((e) => !ctrl.signal.aborted && toast(e.message));
    return () => ctrl.abort();
  }, [kind, app.dataVersion, searching]);

  const more = () => data && api.duplicates(kind, data.groups.length).then((r) => setData({ ...r, groups: [...data.groups, ...r.groups] }));

  /** Taking a handled group away here keeps the place in the list; the next visit loads it fresh. */
  const drop = (g: DupGroup) =>
    setData((d) => d && { ...d, groups: d.groups.filter((x) => x.id !== g.id), total: d.total - 1, copies: d.copies - g.items.length + 1, counts: { ...d.counts, [kind]: d.counts[kind] - 1 } });

  const run = async (what: () => Promise<void>) => {
    setWorking(true);
    try {
      await what();
    } catch (e: any) {
      toast(e.message);
    }
    setWorking(false);
  };
  const removeAll = async () => {
    if (!data) return;
    const ok = await confirmDialog({
      title: `Remove ${copies(data.copies)} from the library?`,
      body: (
        <>
          <p>In each of the {fmtCount(data.total)} groups, the copy marked Keep stays and gets the favorites, tags and notes of the others. The files stay on your drive.</p>
          <p className="muted small">You can bring removed items back in Settings → Removed items.</p>
        </>
      ),
      confirm: "Remove extra copies",
    });
    if (ok)
      run(async () => {
        const r = await api.resolveDuplicates({ all_exact: true });
        app.bumpData();
        removedToast(r.removed, app.bumpData);
      });
  };

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>Duplicates</h1>
          <p className="muted">
            {searching
              ? `${job!.label}${job!.total ? ` · ${fmtCount(job!.done)} / ${fmtCount(job!.total)}` : "…"}`
              : !data
                ? "Loading…"
                : data.total
                  ? `${fmtCount(data.total)} ${data.total === 1 ? "group" : "groups"} · ${copies(data.copies)} more than needed`
                  : "Nothing to clean up"}
          </p>
        </div>
        <div className="head-tools">
          <div className="seg" role="tablist" aria-label="Kind of duplicate">
            {(["exact", "near"] as const).map((k) => (
              <button key={k} role="tab" aria-selected={kind === k} className={kind === k ? "on" : ""} onClick={() => (setData(null), setKind(k))}>
                {k === "exact" ? "Exact copies" : "Look-alikes"}
                {data ? <span className="muted">{fmtCount(data.counts[k])}</span> : null}
              </button>
            ))}
          </div>
          {kind === "exact" && !!data?.total && (
            <button className="btn" disabled={working || searching} onClick={removeAll}>
              Remove all extra copies…
            </button>
          )}
          <button className="btn primary" disabled={searching} onClick={() => api.findDuplicates().then(app.refreshStatus)}>
            <Search size={14} /> {searching ? "Searching…" : "Find duplicates"}
          </button>
        </div>
      </header>
      <div className="grid-scroll">
        {data && !data.groups.length && !searching && (
          <div className="empty">
            <Copy size={28} aria-hidden />
            <strong>{kind === "exact" ? "No exact copies." : "No look-alikes."}</strong>
            <p>
              {kind === "exact"
                ? "Exact copies are files with the same content, whatever their name or folder."
                : "Look-alikes are the same picture or video in another size or format. Check them before removing: two shots taken a moment apart can look the same."}
            </p>
            <p>Press Find duplicates after indexing or big changes. Nothing is ever deleted from your drive.</p>
          </div>
        )}
        {data?.groups.map((g) => (
          <Group
            key={g.id}
            group={g}
            blur={app.blur}
            disabled={working || searching}
            onCompare={(i) => app.openViewer({ items: (k) => g.items[k], total: g.items.length, index: i, ensure: () => {} })}
            onRemove={(keep) =>
              run(async () => {
                const r = await api.resolveDuplicates({ groups: [{ id: g.id, keep }] });
                drop(g);
                removedToast(r.removed, app.bumpData);
              })
            }
            onDismiss={() => run(async () => void (await api.dismissDuplicates(g.id), drop(g)))}
          />
        ))}
        {data && data.groups.length < data.total && (
          <button className="btn more" onClick={more}>
            Show more
          </button>
        )}
      </div>
    </section>
  );
}

function Group(p: { group: DupGroup; blur: boolean; disabled: boolean; onCompare: (i: number) => void; onRemove: (keep: number[]) => void; onDismiss: () => void }) {
  const { items } = p.group;
  const [keep, setKeep] = useState<Set<number>>(new Set([items[0].id]));
  const toggle = (id: number) =>
    setKeep((k) => {
      const n = new Set(k);
      if (!n.delete(id)) n.add(id);
      return n.size ? n : k; // one always stays
    });
  const out = items.length - items.filter((i) => keep.has(i.id)).length;
  return (
    <article className="dup-group" aria-label={`${items.length} copies`}>
      <div className="dup-items">
        {items.map((it, i) => (
          <DupTile key={it.id} it={it} keep={keep.has(it.id)} blur={p.blur} onToggle={() => toggle(it.id)} onCompare={() => p.onCompare(i)} />
        ))}
      </div>
      <div className="dup-actions">
        <button className="btn" disabled={p.disabled || !out} onClick={() => p.onRemove([...keep])}>
          Remove {out} from library
        </button>
        <button className="btn subtle" disabled={p.disabled} onClick={p.onDismiss}>
          Not duplicates
        </button>
      </div>
    </article>
  );
}

function DupTile({ it, keep, blur, onToggle, onCompare }: { it: DupItem; keep: boolean; blur: boolean; onToggle: () => void; onCompare: () => void }) {
  const folder = it.path.slice(0, -it.name.length - 1);
  return (
    <div className={`dup-tile${keep ? " keep" : ""}`}>
      <button className="dup-img" aria-pressed={keep} aria-label={`${it.name}: ${keep ? "keep" : "remove"}`} onClick={onToggle}>
        <img src={thumbUrl(it.id)} alt="" loading="lazy" className={blur ? "blurred" : ""} />
        <span className="dup-flag">{keep ? "Keep" : "Remove"}</span>
      </button>
      <button className="dup-zoom" aria-label={`Compare ${it.name} in the viewer`} title="Compare in the viewer" onClick={onCompare}>
        <Maximize2 size={14} />
      </button>
      <strong className="ellipsis" title={it.name}>
        {it.name}
      </strong>
      <span className="muted small tabular">
        {it.width && it.height ? `${it.width} × ${it.height} · ` : ""}
        {fmtBytes(it.size)}
        {it.duration ? ` · ${fmtDuration(it.duration)}` : ""}
      </span>
      <span className="muted small ellipsis" title={folder} dir="rtl">
        <bdi>{folder}</bdi>
      </span>
    </div>
  );
}
