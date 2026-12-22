import { useEffect, useRef, useState } from "react";
import { api, Gallery, thumbUrl } from "../api";
import { fmtCount, useApp } from "../store";

export function Mosaic({ ids, blur }: { ids: number[]; blur: boolean }) {
  const [step, setStep] = useState<number | null>(null); // null = not hovered
  useEffect(() => {
    if (step === null || ids.length < 2) return;
    const t = setTimeout(() => setStep((s) => (s === null ? null : (s + 1) % ids.length)), 700);
    return () => clearTimeout(t);
  }, [step, ids.length]);
  const cells = step === null || ids.length < 2 ? ids.slice(0, 4) : [ids[step]];
  return (
    <div className={`mosaic n${cells.length}`} onMouseEnter={() => setStep(0)} onMouseLeave={() => setStep(null)}>
      {cells.map((id) => (
        <img key={id} src={thumbUrl(id)} alt="" loading="lazy" className={blur ? "blurred" : ""} draggable={false} />
      ))}
    </div>
  );
}

export function GalleriesPage() {
  const app = useApp();
  const [q, setQ] = useState("");
  const [sort, setSort] = useState("name");
  const [items, setItems] = useState<Gallery[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const sentinel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      api.galleries({ q, sort, offset: 0, limit: 200 }).then((r) => {
        setItems(r.items);
        setTotal(r.total);
      });
    }, 150);
    return () => clearTimeout(t);
  }, [q, sort, app.dataVersion]);

  // load more when the end comes into view
  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => {
      if (e.isIntersecting && total !== null && items.length < total) {
        api.galleries({ q, sort, offset: items.length, limit: 200 }).then((r) => setItems((prev) => [...prev, ...r.items]));
      }
    });
    io.observe(el);
    return () => io.disconnect();
  }, [items.length, total, q, sort]);

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>Galleries</h1>
          <p className="muted">{total === null ? "Loading…" : `${fmtCount(total)} folders with media`}</p>
        </div>
        <div className="head-tools">
          <input className="input" placeholder="Filter by name or path" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter galleries" />
          <select className="input" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort galleries">
            <option value="name">Name</option>
            <option value="count">Most items</option>
            <option value="recent">Recently changed</option>
          </select>
        </div>
      </header>
      <div className="grid-scroll">
        {total === 0 && (
          <div className="empty">
            <strong>No galleries yet.</strong>
            <p>Every folder that holds images or videos becomes a gallery after a rescan.</p>
          </div>
        )}
        <div className="card-grid">
          {items.map((g) => (
            <a key={g.id} href={`#/gallery/${g.id}`} className="card">
              <Mosaic ids={g.cover_ids} blur={app.blur} />
              <div className="card-text">
                <strong className="ellipsis" title={g.name}>
                  {g.name}
                </strong>
                <span className="muted small">{fmtCount(g.count)} items</span>
                <span className="muted small ellipsis" title={g.parent}>
                  {g.parent}
                </span>
              </div>
            </a>
          ))}
        </div>
        <div ref={sentinel} style={{ height: 1 }} />
      </div>
    </section>
  );
}
