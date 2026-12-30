import { useEffect, useMemo, useRef, useState } from "react";
import { api, Query } from "../api";

const label = (month: string) => {
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
};

/** A rail next to a grid sorted by date: years at their place in the list, the month under the pointer, and where you are. */
export function Timeline({ query, version, at, onJump }: { query: Query; version: number; at: number; onJump: (index: number) => void }) {
  const [months, setMonths] = useState<{ month: string; count: number }[]>([]);
  const [point, setPoint] = useState<number | null>(null); // 0..1 along the rail
  const rail = useRef<HTMLElement>(null);
  const key = JSON.stringify(query);
  useEffect(() => {
    const ctrl = new AbortController();
    api.timeline(query, ctrl.signal).then(setMonths, () => {});
    return () => ctrl.abort();
  }, [key, version]); // eslint-disable-line react-hooks/exhaustive-deps

  const { marks, total } = useMemo(() => {
    let total = 0;
    const marks = months.map((m) => {
      const start = total;
      total += m.count;
      return { month: m.month, start };
    });
    return { marks, total };
  }, [months]);
  if (marks.length < 2) return null;

  const find = (i: number) => {
    let [lo, hi] = [0, marks.length - 1];
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      marks[mid].start <= i ? (lo = mid) : (hi = mid - 1);
    }
    return marks[lo];
  };
  const years: { year: string; start: number }[] = [];
  for (const m of marks) {
    const last = years[years.length - 1];
    const year = m.month.slice(0, 4);
    // no room for a label closer than 3% to the one before
    if (!last || (last.year !== year && (m.start - last.start) / total > 0.03)) years.push({ year, start: m.start });
  }
  const here = find(Math.min(at, total - 1));
  const under = point === null ? null : find(Math.min(total - 1, Math.floor(point * total)));
  const move = (e: React.PointerEvent) => {
    const r = rail.current!.getBoundingClientRect();
    setPoint(Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)));
  };
  return (
    <nav className="timeline" ref={rail} aria-label="Timeline" onPointerMove={move} onPointerLeave={() => setPoint(null)} onClick={() => under && onJump(under.start)}>
      {years.map((y) => (
        <button key={y.year + y.start} style={{ top: `${(y.start / total) * 100}%` }} onClick={(e) => (e.stopPropagation(), onJump(y.start))}>
          {y.year}
        </button>
      ))}
      <span className="timeline-here" style={{ top: `${(Math.min(at, total) / total) * 100}%` }} title={label(here.month)} />
      {under && (
        <span className="timeline-tip" style={{ top: `${point! * 100}%` }}>
          {label(under.month)}
        </span>
      )}
    </nav>
  );
}
