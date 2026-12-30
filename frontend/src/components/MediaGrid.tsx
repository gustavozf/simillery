import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDownNarrowWide, ArrowUpNarrowWide, BookImage, BookX, CheckCircle2, Circle, Eye, EyeOff, Heart, HeartOff, LibraryBig, Play, Sparkles, Tag, X } from "lucide-react";
import { ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, MediaItem, previewUrl, Query, Selection, thumbUrl } from "../api";
import { fmtCount, fmtDuration, go, scoreKind, useApp } from "../store";
import { addToAlbum, removeFromLibrary, toast } from "./Dialogs";
import { editTags } from "./TagDialog";
import { Timeline } from "./Timeline";
import { useMediaList } from "../useMediaList";

const GAP = 6;
const MORE = [10_000, 50_000, 100_000];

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
  const [reverse, setReverse] = useState(false);
  const [seed, setSeed] = useState(0);
  const kind = scoreKind(query);
  const vectorQuery = kind !== null;
  const effectiveSort = vectorQuery ? sort : sort === "relevance" ? "taken" : sort;
  const directed = !["relevance", "random"].includes(effectiveSort);
  const ascending = (effectiveSort === "name") !== (directed && reverse);
  const minScore = kind && app.minScore(kind);
  const setMinScore = (v: number | null) => kind && app.setMinScores({ [kind]: v });
  // a similarity search ranks the best 2,000 until more are asked for; another search starts there again
  const baseKey = JSON.stringify(query);
  const [more, setMore] = useState({ key: "", top: 0 });
  const topK = more.key === baseKey ? more.top : 0;
  const nextTop = MORE.find((n) => n > topK);
  const [draft, setDraft] = useState<number | null>(null);
  useEffect(() => {
    if (draft === null) return;
    const t = setTimeout(() => {
      setMinScore(draft);
      setDraft(null);
    }, 250);
    return () => clearTimeout(t);
  }, [draft]); // eslint-disable-line react-hooks/exhaustive-deps
  const fullQuery = useMemo(
    () => ({
      ...query,
      sort: effectiveSort,
      order: ascending ? ("asc" as const) : ("desc" as const),
      ...(effectiveSort === "random" ? { seed } : {}),
      ...(minScore !== null ? { min_score: minScore } : {}),
      ...(topK ? { top_k: topK } : {}),
    }),
    [query, effectiveSort, ascending, seed, minScore, topK],
  );
  const list = useMediaList(fullQuery, app.dataVersion, !!app.status?.busy);
  const range = list.scoreRange;

  const scrollRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    setWidth(el.clientWidth - 32);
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
  // a new list starts at the top; one seen before continues where it was left
  const placed = useRef("");
  const carry = useRef<number | null>(null); // place to keep when "Show more" makes the list longer
  useEffect(() => {
    if (placed.current === list.queryKey || !rows || width !== scrollRef.current!.clientWidth - 32) return; // width not measured yet
    virt.scrollToIndex(Math.floor((carry.current ?? list.entry.first) / cols), { align: "start" });
    carry.current = null;
    placed.current = list.queryKey;
  }, [list.queryKey, rows, width]); // eslint-disable-line react-hooks/exhaustive-deps
  const onScroll = () => {
    if (placed.current === list.queryKey) list.entry.first = Math.round(scrollRef.current!.scrollTop / (cell + GAP)) * cols;
  };

  // ---------------------------------------------------------------- selection
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const lastIndex = useRef<number | null>(null);
  const shownKey = JSON.stringify({ ...fullQuery, top_k: undefined });
  useEffect(() => setSelected(new Set()), [shownKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const add = (ids: number[]) => setSelected((prev) => new Set([...prev, ...ids]));
  const current = useRef(list.queryKey);
  current.current = list.queryKey;
  /** Ids from the whole result, loaded or not; dropped when another list is shown by then. */
  const addFromAll = (from = 0, to = Infinity) => {
    const key = list.queryKey;
    list.allIds().then(
      (ids) => key === current.current && add(ids.slice(from, to)),
      (e) => toast(`Couldn't select: ${e.message}`),
    );
  };
  const toggleSelect = (i: number, id: number, shift: boolean) => {
    if (shift && lastIndex.current !== null) {
      const [a, b] = [Math.min(lastIndex.current, i), Math.max(lastIndex.current, i)];
      const range = Array.from({ length: b - a + 1 }, (_, k) => list.get(a + k)?.id);
      if (range.every((x) => x !== undefined)) add(range as number[]);
      else addFromAll(a, b + 1);
    } else
      setSelected((prev) => {
        const next = new Set(prev);
        if (!next.delete(id)) next.add(id);
        return next;
      });
    lastIndex.current = i;
  };
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if ((t.tagName === "INPUT" && (t as HTMLInputElement).type !== "range") || t.tagName === "TEXTAREA" || app.viewer || document.querySelector(".dialog")) return;
      if (e.key === "Escape") setSelected(new Set());
      if ((e.metaKey || e.ctrlKey) && e.key === "a") {
        e.preventDefault();
        addFromAll();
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
            <select value={vectorQuery ? sort : effectiveSort} onChange={(e) => {
                setSort(e.target.value);
                setReverse(false);
                if (e.target.value === "random") setSeed(Math.floor(Math.random() * 2 ** 31));
              }} aria-label="Sort by">
              {vectorQuery && <option value="relevance">Relevance</option>}
              <option value="taken">Date taken</option>
              <option value="added">Date added</option>
              <option value="name">Name</option>
              <option value="size">File size</option>
              <option value="random">Shuffle</option>
            </select>
          </label>
          {directed && <SortDirection ascending={ascending} onClick={() => setReverse(!reverse)} />}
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

      <div className="grid-wrap">
      <div className="grid-scroll" ref={scrollRef} onScroll={onScroll}>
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
        {list.capped && !!total && nextTop && (
          <div className="more">
            <span className="muted">These are the closest matches, not all of them.</span>
            <button
              className="btn"
              onClick={() => {
                carry.current = list.entry.first;
                setMore({ key: baseKey, top: nextTop });
              }}
            >
              Show more
            </button>
          </div>
        )}
      </div>
      {effectiveSort === "taken" && virt.getTotalSize() > (scrollRef.current?.clientHeight ?? 0) && (
        <Timeline query={fullQuery} version={app.dataVersion} at={Math.round((virt.scrollOffset ?? 0) / (cell + GAP)) * cols} onJump={(i) => (scrollRef.current!.scrollTop = Math.floor(i / cols) * (cell + GAP))} />
      )}
      </div>

      {selected.size > 0 && <SelectionBar ids={selected} total={total} albumId={query.filters?.album_id} onAll={() => addFromAll()} onDone={() => setSelected(new Set())} onChange={app.bumpData} />}
    </section>
  );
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

export function SortDirection({ ascending, onClick }: { ascending: boolean; onClick: () => void }) {
  const label = ascending ? "Ascending. Click for descending" : "Descending. Click for ascending";
  return (
    <button className="icon-btn" onClick={onClick} aria-label={`Sort order: ${label}`} title={label}>
      {ascending ? <ArrowUpNarrowWide size={16} /> : <ArrowDownNarrowWide size={16} />}
    </button>
  );
}

function SelectionBar({ ids, total, albumId, onAll, onDone, onChange }: { ids: Set<number>; total: number; albumId?: number; onAll: () => void; onDone: () => void; onChange: () => void }) {
  const app = useApp();
  const [has, setHas] = useState<Selection | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    const t = setTimeout(() => api.selection([...ids]).then((s) => alive && setHas(s)).catch(() => {}), 80);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [ids]);
  const run = async (p: Omit<Parameters<typeof api.bulk>[0], "ids">) => {
    setBusy(true);
    try {
      await api.bulk({ ids: [...ids], ...p });
      onDone();
      onChange();
    } catch (e: any) {
      toast(e.message);
    }
    setBusy(false);
  };
  const tags = async () => {
    const p = await editTags([...ids]);
    if (p) run(p);
  };
  return (
    <div className="selection-bar" role="toolbar" aria-label="Selection actions">
      <strong>{fmtCount(ids.size)} selected</strong>
      {ids.size < total && (
        <button className="link" onClick={onAll}>
          Select all {fmtCount(total)}
        </button>
      )}
      {(!has || has.favorite < ids.size) && (
        <button className="btn" disabled={busy} onClick={() => run({ favorite: true })}>
          <Heart size={15} /> Favorite
        </button>
      )}
      {!!has?.favorite && (
        <button className="btn" disabled={busy} onClick={() => run({ favorite: false })}>
          <HeartOff size={15} /> Unfavorite
        </button>
      )}
      <button className="btn" disabled={busy} onClick={tags}>
        <Tag size={15} /> Tags…
      </button>
      <button className="btn" disabled={busy} onClick={() => addToAlbum([...ids]).then((ok) => ok && (onDone(), onChange()))}>
        <BookImage size={15} /> Album…
      </button>
      {albumId !== undefined && (
        <button
          className="btn"
          disabled={busy}
          title="The items stay in the library"
          onClick={() => api.takeOutOfAlbum(albumId, [...ids]).then(() => (onDone(), onChange()), (e) => toast(e.message))}
        >
          <BookX size={15} /> Take out
        </button>
      )}
      {(!has || has.hidden < ids.size) && (
        <button className="btn" disabled={busy} onClick={() => run({ hidden: true })}>
          <EyeOff size={15} /> Hide
        </button>
      )}
      {!!has?.hidden && (
        <button className="btn" disabled={busy} onClick={() => run({ hidden: false })}>
          <Eye size={15} /> Unhide
        </button>
      )}
      <button className="btn" disabled={busy} onClick={() => removeFromLibrary([...ids], app.bumpData).then((ok) => ok && onDone())} title="Take out of the library. The files stay on the drive.">
        <LibraryBig size={15} /> Remove…
      </button>
      <button className="icon-btn" aria-label="Clear selection" title="Clear selection (Esc)" onClick={onDone}>
        <X size={16} />
      </button>
    </div>
  );
}
