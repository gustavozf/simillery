import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, MediaItem, Query } from "./api";

const PAGE = 200;
const KEEP = 20; // lists kept for going back to

type Entry = {
  pages: Map<number, MediaItem[]>;
  total: number | null;
  meta: { ranked: boolean; capped: boolean; scoreRange?: [number, number] | null };
  ids?: Promise<number[]>; // every id of the list, asked for when selecting beyond the loaded pages
  first: number; // first visible item, to return to the same place
};
const cache = new Map<string, Entry>();

function entryFor(key: string): Entry {
  const e = cache.get(key) || { pages: new Map(), total: null, meta: { ranked: false, capped: false }, first: 0 };
  cache.delete(key); // re-insert: a Map keeps insertion order, so the first key is the least recently used
  cache.set(key, e);
  if (cache.size > KEEP) cache.delete(cache.keys().next().value!);
  return e;
}

/** Paged access to a search result of any size (for virtualised grids). Lists are kept in memory, so changing pages and
 *  coming back is instant. `version` changes when data changed; while `busy` (indexing) the kept list is shown and checked again. */
export function useMediaList(query: Query, version: number, busy: boolean) {
  const queryKey = JSON.stringify(query);
  const key = queryKey + "#" + version;
  const entry = useMemo(() => entryFor(key), [key]);
  const loading = useRef(new Map<number, { ctrl: AbortController; grid: boolean }>());
  const [tick, setTick] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    (page: number, grid = false, recheck = false) => {
      if ((entry.pages.has(page) && !recheck) || loading.current.has(page)) return;
      const job = { ctrl: new AbortController(), grid };
      loading.current.set(page, job);
      api
        .search({ ...query, offset: page * PAGE, limit: PAGE }, job.ctrl.signal)
        .then((r) => {
          if (recheck && r.total !== entry.total) entry.pages.clear(); // items were added or removed: the other pages shifted
          entry.pages.set(page, r.items);
          entry.total = r.total;
          entry.meta = { ranked: r.ranked, capped: r.capped, scoreRange: r.score_range };
          setError(null);
        })
        .catch((e) => !job.ctrl.signal.aborted && setError(String(e.message ?? e)))
        .finally(() => {
          if (loading.current.get(page) === job) loading.current.delete(page);
          if (!job.ctrl.signal.aborted) setTick((t) => t + 1);
        });
    },
    [entry], // eslint-disable-line react-hooks/exhaustive-deps
  );

  useEffect(() => {
    setError(null);
    load(0, false, busy);
    const running = loading.current;
    return () => {
      // another search or another page of the app: stop waiting for this one
      running.forEach((j) => j.ctrl.abort());
      running.clear();
    };
  }, [load]); // eslint-disable-line react-hooks/exhaustive-deps

  // after an edit the same list is fetched again: keep its length meanwhile, so the grid does not jump to the top
  const last = useRef<{ queryKey: string; total: number | null }>({ queryKey, total: null });
  if (last.current.queryKey !== queryKey) last.current = { queryKey, total: null };
  if (entry.total !== null) last.current.total = entry.total;

  const get = useCallback((i: number) => entry.pages.get(Math.floor(i / PAGE))?.[i % PAGE], [entry, tick]); // eslint-disable-line
  const ensure = useCallback((i: number) => load(Math.floor(i / PAGE)), [load]);
  const ensureRange = useCallback(
    (from: number, to: number) => {
      const [a, b] = [Math.floor(from / PAGE), Math.floor(to / PAGE)];
      loading.current.forEach((j, p) => {
        if (j.grid && (p < a - 1 || p > b + 1)) {
          j.ctrl.abort(); // scrolled past it
          loading.current.delete(p);
        }
      });
      for (let p = a; p <= b; p++) load(p, true);
    },
    [load],
  );
  const allIds = useCallback(() => {
    entry.ids ??= api.searchIds(query).then((r) => r.ids);
    entry.ids.catch(() => (entry.ids = undefined));
    return entry.ids;
  }, [entry]); // eslint-disable-line react-hooks/exhaustive-deps
  /** Update one item in place (after favorite/hide) without refetching. Other kept lists may now be wrong: forget them. */
  const patch = useCallback(
    (id: number, p: Partial<MediaItem>) => {
      for (const items of entry.pages.values()) {
        const it = items.find((x) => x.id === id);
        if (it) Object.assign(it, p);
      }
      cache.clear();
      cache.set(key, entry);
      setTick((t) => t + 1);
    },
    [entry, key],
  );

  return { total: last.current.total, get, ensure, ensureRange, allIds, patch, error, ...entry.meta, tick, entry, queryKey };
}
