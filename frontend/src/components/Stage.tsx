import { useCallback, useEffect, useRef, useState } from "react";
import { api, fileUrl, MediaItem, Playable, playableUrl, thumbUrl } from "../api";

// ------------------------------------------------------------------ zoom
const MAX = 16;
type View = { k: number; x: number; y: number }; // scale, and shift from the centre in screen pixels
const FIT: View = { k: 1, x: 0, y: 0 };

/** Zoom and pan of the element `ref` is put on. `key` changes with the picture, which starts fitted again. */
export function useZoom(key: number | undefined, enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<View>(FIT);
  useEffect(() => setView(FIT), [key]);

  const clamp = (v: View): View => {
    const el = ref.current;
    if (!el || v.k <= 1.001) return FIT;
    const stage = el.parentElement!;
    const room = (size: number, space: number) => Math.max(0, (size * v.k - space) / 2 + 40);
    const [rx, ry] = [room(el.offsetWidth, stage.clientWidth), room(el.offsetHeight, stage.clientHeight)];
    return { k: v.k, x: Math.max(-rx, Math.min(rx, v.x)), y: Math.max(-ry, Math.min(ry, v.y)) };
  };
  /** Scale by `f`, keeping the point (px, py) of the screen in its place (default: the middle). */
  const zoom = useCallback((f: number, px?: number, py?: number) => {
    setView((v) => {
      const el = ref.current;
      if (!el) return v;
      const r = el.getBoundingClientRect();
      const [dx, dy] = px === undefined ? [-v.x, -v.y] : [px - (r.left + r.width / 2), py! - (r.top + r.height / 2)];
      const k = Math.max(1, Math.min(MAX, v.k * f));
      return clamp({ k, x: v.x + dx * (1 - k / v.k), y: v.y + dy * (1 - k / v.k) });
    });
  }, []);
  const reset = useCallback(() => setView(FIT), []);
  /** Between fitted and actual size (or 2x for a picture that is shown in actual size already). */
  const toggle = (px: number, py: number) => {
    if (view.k > 1) return reset();
    const img = ref.current?.querySelector("img");
    const actual = img ? img.naturalWidth / img.offsetWidth : 1;
    zoom(actual > 1.1 ? actual : 2, px, py);
  };

  useEffect(() => {
    const stage = ref.current?.parentElement;
    if (!stage || !enabled) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault(); // needs a listener that is not passive
      const step = e.deltaMode ? e.deltaY * 16 : e.deltaY;
      zoom(Math.exp(-Math.max(-120, Math.min(120, step)) * (e.ctrlKey ? 0.01 : 0.002)), e.clientX, e.clientY); // ctrlKey: a trackpad pinch
    };
    stage.addEventListener("wheel", wheel, { passive: false });
    return () => stage.removeEventListener("wheel", wheel);
  }, [key, enabled, zoom]);

  // drag with one finger or the mouse, pinch with two fingers
  const points = useRef(new Map<number, { x: number; y: number }>());
  const moved = useRef(false);
  const handlers = enabled && {
    onPointerDown: (e: React.PointerEvent) => {
      if (e.button) return;
      if (!points.current.size) moved.current = false;
      points.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    },
    onPointerMove: (e: React.PointerEvent) => {
      const before = points.current.get(e.pointerId);
      if (!before) return;
      if (!moved.current && Math.hypot(e.clientX - before.x, e.clientY - before.y) < 4) return;
      if (!moved.current) e.currentTarget.setPointerCapture(e.pointerId); // only now, else face boxes get no click
      moved.current = true;
      const other = [...points.current].find(([id]) => id !== e.pointerId)?.[1];
      points.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (other) {
        const d = (p: { x: number; y: number }) => Math.hypot(p.x - other.x, p.y - other.y);
        zoom(d({ x: e.clientX, y: e.clientY }) / Math.max(1, d(before)), (e.clientX + other.x) / 2, (e.clientY + other.y) / 2);
      } else setView((v) => clamp({ ...v, x: v.x + e.clientX - before.x, y: v.y + e.clientY - before.y }));
    },
    onPointerUp: (e: React.PointerEvent) => points.current.delete(e.pointerId),
    onPointerCancel: (e: React.PointerEvent) => points.current.delete(e.pointerId),
    onClickCapture: (e: React.MouseEvent) => {
      if (moved.current) e.stopPropagation(); // the end of a drag is not a click
      moved.current = false;
    },
    onDoubleClick: (e: React.MouseEvent) => !(e.target as HTMLElement).closest("button") && toggle(e.clientX, e.clientY),
  };
  useEffect(() => points.current.clear(), [key]);

  return {
    k: view.k,
    zoom,
    reset,
    bind: {
      ref,
      style: { transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})`, "--k": view.k } as React.CSSProperties,
      ...(handlers || {}),
    },
  };
}

// ------------------------------------------------------------------ video
/** Plays a video, or a converted copy when the browser can't show the original. */
export function VideoPlayer(p: { item: MediaItem; hasCopy: boolean; convert: boolean; patient: boolean; onEnded: () => void; onFail: (why: string) => void }) {
  const { id } = p.item;
  const [work, setWork] = useState<Playable | null>(null); // null: playing the original
  const start = () => !work && api.makePlayable(id).then(setWork, (e) => p.onFail(e.message));
  const giveUp = () => (p.patient ? start() : p.onFail("Your browser can't show this video without converting it."));

  useEffect(() => {
    if (p.convert) start();
  }, [p.convert]); // eslint-disable-line react-hooks/exhaustive-deps

  const working = work?.state === "working";
  useEffect(() => {
    if (!working) return;
    const t = setInterval(() => api.playable(id).then(setWork, () => {}), 500);
    return () => {
      clearInterval(t);
      api.stopPlayable(id).catch(() => {}); // stepped to another item; does nothing when it has finished
    };
  }, [working, id]);
  useEffect(() => {
    if (work?.state === "failed") p.onFail(`This video can't be converted: ${work.error}`);
  }, [work?.state]); // eslint-disable-line react-hooks/exhaustive-deps

  if (work && work.state !== "ready")
    return (
      <figure className="no-file">
        <img src={thumbUrl(id)} alt={p.item.name} className="viewer-el" draggable={false} />
        <figcaption role="status">
          Your browser can't play this video as it is. Making a playable copy… {Math.round(work.progress * 100)}%
          <div className="bar">
            <span style={{ width: `${work.progress * 100}%` }} />
          </div>
        </figcaption>
      </figure>
    );
  const copy = p.hasCopy || work?.state === "ready";
  return (
    <video
      key={copy ? "copy" : "original"}
      src={copy ? playableUrl(id) : fileUrl(id)}
      controls
      autoPlay
      className="viewer-el"
      onEnded={p.onEnded}
      onLoadedMetadata={(e) => !copy && !!p.item.width && !e.currentTarget.videoWidth && giveUp()} // sound only: the picture's format is unknown to the browser
      onError={() => (copy ? p.onFail("The converted copy can't be played.") : giveUp())}
    />
  );
}
