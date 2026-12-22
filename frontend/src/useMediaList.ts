import { useCallback, useEffect, useRef, useState } from "react";
import { api, MediaItem, Query } from "./api";

const PAGE = 200;

/** Paged, cached access to a search result of any size (for virtualised grids). */
export function useMediaList(query: Query, version: number) {
  const key = JSON.stringify(query) + "#" + version;
  const pages = useRef(new Map<number, MediaItem[]>());
  const loading = useRef(new Set<number>());
  const [total, setTotal] = useState<number | null>(null);
  const [meta, setMeta] = useState<{ ranked: boolean; capped: boolean; scoreRange?: [number, number] | null }>({ ranked: false, capped: false });
  const [tick, setTick] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const current = useRef(key);

  const load = useCallback(
    (page: number) => {
      if (pages.current.has(page) || loading.current.has(page)) return;
      loading.current.add(page);
      const k = current.current;
      api
        .search({ ...query, offset: page * PAGE, limit: PAGE })
        .then((r) => {
          if (current.current !== k) return;
          pages.current.set(page, r.items);
          setTotal(r.total);
          setMeta({ ranked: r.ranked, capped: r.capped, scoreRange: r.score_range });
          setError(null);
          setTick((t) => t + 1);
        })
        .catch((e) => current.current === k && setError(String(e.message ?? e)))
        .finally(() => loading.current.delete(page));
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key],
  );

  useEffect(() => {
    current.current = key;
    pages.current = new Map();
    loading.current = new Set();
    setTotal(null);
    load(0);
  }, [key, load]);

  const get = useCallback((i: number) => pages.current.get(Math.floor(i / PAGE))?.[i % PAGE], [tick]); // eslint-disable-line
  const ensure = useCallback((i: number) => load(Math.floor(i / PAGE)), [load]);
  const ensureRange = useCallback(
    (from: number, to: number) => {
      for (let p = Math.floor(from / PAGE); p <= Math.floor(to / PAGE); p++) load(p);
    },
    [load],
  );
  /** Update one item in place (after favorite/hide) without refetching. */
  const patch = useCallback((id: number, p: Partial<MediaItem>) => {
    for (const items of pages.current.values()) {
      const it = items.find((x) => x.id === id);
      if (it) Object.assign(it, p);
    }
    setTick((t) => t + 1);
  }, []);

  return { total, get, ensure, ensureRange, patch, error, ...meta, tick };
}
