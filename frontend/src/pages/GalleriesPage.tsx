import { useEffect, useRef, useState } from "react";
import { api, Gallery, thumbUrl } from "../api";
import { SortDirection } from "../components/MediaGrid";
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

/** What the page showed last, so coming back to it is instant. */
let kept = { key: "", q: "", sort: "name", reverse: false, items: [] as Gallery[], total: null as number | null, scroll: 0 };

export function GalleriesPage() {
  const app = useApp();
  const [q, setQ] = useState(kept.q);
  const [sort, setSort] = useState(kept.sort);
  const [reverse, setReverse] = useState(kept.reverse);
  const key = JSON.stringify([q, sort, reverse, app.dataVersion]);
  const known = kept.key === key;
  const [items, setItems] = useState<Gallery[]>(known ? kept.items : []);
  const [total, setTotal] = useState<number | null>(known ? kept.total : null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const sentinel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const back = kept.key === key;
    if (back) scrollRef.current?.scrollTo({ top: kept.scroll });
    if (back && !app.status?.busy) return;
    const ctrl = new AbortController();
    const t = setTimeout(
      () =>
        api
          .galleries({ q, sort, reverse, offset: 0, limit: 200 }, ctrl.signal)
          .then((r) => {
            if (back && r.total === kept.total) return; // nothing new since
            kept = { key, q, sort, reverse, items: r.items, total: r.total, scroll: 0 };
            setItems(r.items);
            setTotal(r.total);
          })
          .catch(() => {}),
      q === kept.q ? 0 : 150, // wait only while typing
    );
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  // load more when the end comes into view
  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const ctrl = new AbortController();
    const io = new IntersectionObserver(([e]) => {
      if (e.isIntersecting && total !== null && items.length < total) {
        api.galleries({ q, sort, reverse, offset: items.length, limit: 200 }, ctrl.signal)
          .then((r) => {
            const next = [...items, ...r.items];
            if (kept.key === key) kept.items = next;
            setItems(next);
          })
          .catch(() => {});
      }
    });
    io.observe(el);
    return () => {
      io.disconnect();
      ctrl.abort();
    };
  }, [items, total, key]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>Galleries</h1>
          <p className="muted">{total === null ? "Loading…" : `${fmtCount(total)} folders with media`}</p>
        </div>
        <div className="head-tools">
          <input className="input" placeholder="Filter by name or path" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter galleries" />
          <select className="input" value={sort} onChange={(e) => (setSort(e.target.value), setReverse(false))} aria-label="Sort galleries">
            <option value="name">Name</option>
            <option value="count">Most items</option>
            <option value="recent">Recently changed</option>
          </select>
          <SortDirection ascending={(sort === "name") !== reverse} onClick={() => setReverse(!reverse)} />
        </div>
      </header>
      <div className="grid-scroll" ref={scrollRef} onScroll={(e) => (kept.scroll = e.currentTarget.scrollTop)}>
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
