import { useVirtualizer } from "@tanstack/react-virtual";
import { CheckCircle2, Circle, EyeOff, Heart, Play, Sparkles, Tag, X } from "lucide-react";
import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { api, MediaItem, previewUrl, Query, thumbUrl } from "../api";
import { fmtCount, fmtDuration, go, useApp } from "../store";
import { useMediaList } from "../useMediaList";

const GAP = 6;

type Props = {
  title: ReactNode;
  subtitle?: ReactNode;
  query: Query;
  empty: ReactNode;
  actions?: ReactNode;
};

export function MediaGrid({ title, subtitle, query, empty, actions }: Props) {
  const app = useApp();
  const [sort, setSort] = useState<string>("relevance");
  const [size, setSize] = useState<number>(app.settings.thumb_size ?? 180);
  const vectorQuery = !!((query.text?.trim() && query.mode !== "exact") || query.similar?.length || query.face);
  const effectiveSort = vectorQuery ? sort : sort === "relevance" ? "taken" : sort;
  // similarity cut-off, remembered per kind of search because text, image and face scores use different scales
  const scoreKind = query.face ? "face" : query.text?.trim() && query.mode !== "exact" ? "text" : "image";
  const [minScore, setMinScore] = useMinScore(scoreKind, app.settings[`min_score_${scoreKind}`] ?? null);
  const [draft, setDraft] = useState<number | null>(null);
  useEffect(() => {
    if (draft === null) return;
    const t = setTimeout(() => setMinScore(draft), 250);
    return () => clearTimeout(t);
  }, [draft, setMinScore]);
  const fullQuery = useMemo(
    () => ({
      ...query,
      sort: effectiveSort,
      order: effectiveSort === "name" ? ("asc" as const) : ("desc" as const),
      ...(vectorQuery && minScore !== null ? { min_score: minScore } : {}),
    }),
    [query, effectiveSort, vectorQuery, minScore],
  );
  const list = useMediaList(fullQuery, app.dataVersion);
  const range = list.scoreRange;

  const scrollRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth - 32));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const cols = Math.max(1, Math.floor((width + GAP) / (size + GAP)));
  const cell = Math.floor((width - GAP * (cols - 1)) / cols);
  const total = list.total ?? 0;
  const rows = Math.ceil(total / cols);

  const virt = useVirtualizer({
    count: rows,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => cell + GAP,
    overscan: 4,
  });
  useEffect(() => virt.measure(), [cell, virt]);
  const vItems = virt.getVirtualItems();
  useEffect(() => {
    if (!vItems.length) return;
    list.ensureRange(vItems[0].index * cols, (vItems[vItems.length - 1].index + 1) * cols - 1);
  }, [vItems, cols, list]);
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 });
  }, [JSON.stringify(fullQuery)]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------------------------------------------------------------- selection
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const lastIndex = useRef<number | null>(null);
  useEffect(() => setSelected(new Set()), [JSON.stringify(fullQuery)]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggleSelect = (i: number, id: number, shift: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (shift && lastIndex.current !== null) {
        const [a, b] = [Math.min(lastIndex.current, i), Math.max(lastIndex.current, i)];
        for (let k = a; k <= b; k++) {
          const it = list.get(k);
          if (it) next.add(it.id);
        }
      } else if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    lastIndex.current = i;
  };
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || app.viewer) return;
      if (e.key === "Escape") setSelected(new Set());
      if ((e.metaKey || e.ctrlKey) && e.key === "a") {
        e.preventDefault();
        const all = new Set<number>();
        for (let k = 0; k < total; k++) {
          const it = list.get(k);
          if (it) all.add(it.id);
        }
        setSelected(all);
      }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [list, total, app.viewer]);

  const open = (i: number) => app.openViewer({ items: list.get, total, index: i, ensure: list.ensure });

  const findSimilar = (id: number) => {
    app.setQuery({ mode: app.query.mode, similar: [id] });
    go("#/library");
  };

  const toggleFav = async (it: MediaItem) => {
    const next = !it.favorite; // read before patching: list.patch updates this same object
    list.patch(it.id, { favorite: next ? 1 : 0 });
    await api.patchMedia(it.id, { favorite: next });
  };

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>{title}</h1>
          <p className="muted">
            {list.total === null ? "Loading…" : `${fmtCount(total)}${list.capped ? "+" : ""} ${total === 1 ? "item" : "items"}`}
            {subtitle ? <> · {subtitle}</> : null}
          </p>
        </div>
        <div className="head-tools">
          {actions}
          {vectorQuery && range && (
            <label className="threshold" title="Hide results below this similarity">
              <span className="small muted">Min. match</span>
              <input
                type="range"
                min={Math.floor(range[0] * 100) / 100}
                max={Math.ceil(range[1] * 100) / 100}
                step={0.01}
                value={draft ?? minScore ?? Math.floor(range[0] * 100) / 100}
                onChange={(e) => setDraft(Number(e.target.value))}
                aria-label="Minimum similarity"
              />
              <span className="small">{minScore === null ? "off" : minScore.toFixed(2)}</span>
              {minScore !== null && (
                <button
                  className="icon-btn"
                  aria-label="Show all results"
                  title="Show all results"
                  onClick={() => {
                    setDraft(null);
                    setMinScore(null);
                  }}
                >
                  <X size={13} />
                </button>
              )}
            </label>
          )}
          <label className="select-wrap" title="Sort">
            <select value={vectorQuery ? sort : effectiveSort} onChange={(e) => setSort(e.target.value)} aria-label="Sort by">
              {vectorQuery && <option value="relevance">Relevance</option>}
              <option value="taken">Date taken</option>
              <option value="added">Date added</option>
              <option value="name">Name</option>
              <option value="size">File size</option>
              <option value="random">Shuffle</option>
            </select>
          </label>
          <input
            type="range"
            min={100}
            max={360}
            step={10}
            value={size}
            onChange={(e) => setSize(Number(e.target.value))}
            aria-label="Thumbnail size"
            title="Thumbnail size"
            className="size-slider"
          />
        </div>
      </header>

      <div className="grid-scroll" ref={scrollRef}>
        {list.error && <div className="empty">Couldn't load: {list.error}</div>}
        {list.total === 0 && !list.error && <div className="empty">{empty}</div>}
        <div style={{ height: virt.getTotalSize(), position: "relative" }}>
          {vItems.map((row) => (
            <div key={row.key} className="grid-row" style={{ transform: `translateY(${row.start}px)`, gap: GAP, height: cell }}>
              {Array.from({ length: cols }, (_, c) => {
                const i = row.index * cols + c;
                if (i >= total) return null;
                const it = list.get(i);
                return (
                  <Tile
                    key={it?.id ?? `p${i}`}
                    item={it}
                    size={cell}
                    blur={app.blur}
                    selected={!!it && selected.has(it.id)}
                    selecting={selected.size > 0}
                    onOpen={() => (selected.size ? it && toggleSelect(i, it.id, false) : open(i))}
                    onSelect={(shift) => it && toggleSelect(i, it.id, shift)}
                    onFav={() => it && toggleFav(it)}
                    onSimilar={() => it && findSimilar(it.id)}
                  />
                );
              })}
            </div>
          ))}
        </div>
      </div>

      {selected.size > 0 && <SelectionBar ids={[...selected]} onDone={() => { setSelected(new Set()); app.bumpData(); }} />}
    </section>
  );
}

/** The cut-off starts at the default from Settings; the slider overrides it until the kind of search changes. */
function useMinScore(kind: string, fallback: number | null): [number | null, (v: number | null) => void] {
  const [value, setValue] = useState<number | null>(fallback);
  useEffect(() => setValue(fallback), [kind, fallback]);
  return [value, setValue];
}

function Tile(p: {
  item?: MediaItem;
  size: number;
  blur: boolean;
  selected: boolean;
  selecting: boolean;
  onOpen: () => void;
  onSelect: (shift: boolean) => void;
  onFav: () => void;
  onSimilar: () => void;
}) {
  const it = p.item;
  const [hover, setHover] = useState(false);
  const [noPreview, setNoPreview] = useState(false);
  if (!it) return <div className="tile skeleton" style={{ width: p.size, height: p.size }} />;
  return (
    <div
      className={`tile${p.selected ? " is-selected" : ""}${p.selecting ? " is-selecting" : ""}`}
      style={{ width: p.size, height: p.size }}
      onClick={(e) => (e.shiftKey ? p.onSelect(true) : p.onOpen())}
      onKeyDown={(e) => e.key === "Enter" && p.onOpen()}
      tabIndex={0}
      role="button"
      aria-label={it.name}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      {it.thumb_ok === 1 ? (
        <img
          src={it.kind === "video" && hover && !noPreview ? previewUrl(it.id) : thumbUrl(it.id)}
          onError={() => hover && setNoPreview(true)}
          alt=""
          loading="lazy"
          draggable={false}
          className={p.blur ? "blurred" : ""}
        />
      ) : (
        <div className="tile-pending">{it.thumb_ok === -1 ? "Can't read" : "…"}</div>
      )}
      {it.kind === "video" && (
        <span className="badge">
          <Play size={10} fill="currentColor" /> {fmtDuration(it.duration)}
        </span>
      )}
      {!!it.favorite && <Heart className="fav-mark" size={14} fill="currentColor" />}
      {!!it.hidden && <EyeOff className="hidden-mark" size={14} />}
      <button
        className="tile-check"
        aria-label={p.selected ? "Deselect" : "Select"}
        onClick={(e) => {
          e.stopPropagation();
          p.onSelect(e.shiftKey);
        }}
      >
        {p.selected ? <CheckCircle2 size={20} /> : <Circle size={20} />}
      </button>
      <div className="tile-actions">
        <button
          aria-label={it.favorite ? "Remove from favorites" : "Add to favorites"}
          title="Favorite"
          onClick={(e) => {
            e.stopPropagation();
            p.onFav();
          }}
        >
          <Heart size={15} fill={it.favorite ? "currentColor" : "none"} />
        </button>
        <button
          aria-label="Find similar"
          title="Find similar"
          onClick={(e) => {
            e.stopPropagation();
            p.onSimilar();
          }}
        >
          <Sparkles size={15} />
        </button>
      </div>
    </div>
  );
}

function SelectionBar({ ids, onDone }: { ids: number[]; onDone: () => void }) {
  const [tagging, setTagging] = useState(false);
  const [tag, setTag] = useState("");
  const run = async (p: Parameters<typeof api.bulk>[0]) => {
    await api.bulk(p);
    onDone();
  };
  return (
    <div className="selection-bar" role="toolbar" aria-label="Selection actions">
      <strong>{fmtCount(ids.length)} selected</strong>
      <button className="btn" onClick={() => run({ ids, favorite: true })}>
        <Heart size={15} /> Favorite
      </button>
      {tagging ? (
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (tag.trim()) run({ ids, add_tags: [tag.trim()] });
          }}
        >
          <input autoFocus className="input" placeholder="Tag name" value={tag} onChange={(e) => setTag(e.target.value)} />
          <button className="btn primary" type="submit">
            Add tag
          </button>
        </form>
      ) : (
        <button className="btn" onClick={() => setTagging(true)}>
          <Tag size={15} /> Tag…
        </button>
      )}
      <button className="btn" onClick={() => run({ ids, hidden: true })}>
        <EyeOff size={15} /> Hide
      </button>
      <button className="icon-btn" aria-label="Clear selection" title="Clear selection (Esc)" onClick={onDone}>
        <X size={16} />
      </button>
    </div>
  );
}
