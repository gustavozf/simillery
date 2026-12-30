import { BookImage, ChevronLeft, ChevronRight, EyeOff, FolderOpen, Heart, Info, LibraryBig, Maximize, Minimize, Pause, Play, RefreshCw, ScanFace, Sparkles, X, ZoomIn, ZoomOut } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, Face, faceUrl, fileUrl, MediaDetail, MediaItem, SimilarFace, thumbUrl } from "../api";
import { fmtBytes, fmtDate, fmtDuration, go, useApp } from "../store";
import { addToAlbum, removeFromLibrary } from "./Dialogs";
import { useZoom, VideoPlayer } from "./Stage";
import { TagInput } from "./TagInput";

type Tab = "info" | "similar" | "faces";
let lastTab: Tab = "info"; // the next image opens on the tab used last

export function Viewer() {
  const app = useApp();
  const v = app.viewer!;
  const [index, setIndex] = useState(v.index);
  const [detail, setDetail] = useState<MediaDetail | null>(null);
  const [showFaces, setShowFaces] = useState(true);
  const [showInfo, setShowInfo] = useState(true);
  const [note, setNote] = useState("");
  const item = v.items(index);
  const [noFile, setNoFile] = useState<{ id: number; why?: string } | null>(null); // the item that could not be shown
  const [convert, setConvert] = useState<number | null>(null); // video whose conversion was asked for
  const zoom = useZoom(item?.id, item?.kind === "image" && noFile?.id !== item.id);
  const changed = useRef(false);
  useEffect(() => setIndex(v.index), [v]); // a recommendation opens its own list in this same viewer

  useEffect(() => {
    v.ensure(index);
    v.ensure(Math.min(v.total - 1, index + 1));
  }, [index, v]);

  useEffect(() => {
    if (!item) return;
    let alive = true;
    api.media(item.id).then((d) => {
      if (!alive) return;
      setDetail(d);
      setNote(d.note);
    });
    return () => {
      alive = false;
    };
  }, [item?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------------------------------------------------------------- full screen and slideshow
  const [full, setFull] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [resting, setResting] = useState(false); // the mouse has not moved for a while
  const infoBefore = useRef(true);
  const bare = full || playing;
  useEffect(() => {
    const on = () => setFull(!!document.fullscreenElement);
    document.addEventListener("fullscreenchange", on);
    return () => {
      document.removeEventListener("fullscreenchange", on);
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    };
  }, []);
  const toggleFull = () => (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen())?.catch(() => {});
  useEffect(() => {
    if (!bare) return;
    setShowInfo((s) => ((infoBefore.current = s), false));
    let t = window.setTimeout(() => setResting(true), 2500);
    const on = () => {
      setResting(false);
      clearTimeout(t);
      t = window.setTimeout(() => setResting(true), 2500);
    };
    window.addEventListener("pointermove", on);
    return () => {
      window.removeEventListener("pointermove", on);
      clearTimeout(t);
      setResting(false);
      setShowInfo(infoBefore.current);
    };
  }, [bare]);
  const [loaded, setLoaded] = useState<number | null>(null); // image on screen; its time starts now
  const next = () => {
    let k = (index + 1) % v.total;
    while (gone.current.has(k) && k !== index) k = (k + 1) % v.total;
    k === index ? setPlaying(false) : setIndex(k);
  };
  const timed = !!item && (loaded === item.id || noFile?.id === item.id); // videos go on when they end
  const seconds = Math.max(1, app.settings.slideshow_seconds ?? 5);
  useEffect(() => {
    if (!playing || !timed) return;
    let t = 0;
    const wait = (s: number) => {
      t = window.setTimeout(() => {
        const typing = document.activeElement?.matches(".viewer-info input, .viewer-info textarea");
        typing || document.querySelector(".dialog") ? wait(1) : next();
      }, s * 1000);
    };
    wait(seconds);
    const after = v.items((index + 1) % v.total);
    if (after?.kind === "image") new Image().src = fileUrl(after.id); // ready when its turn comes
    return () => clearTimeout(t);
  }, [playing, timed, index, seconds]); // eslint-disable-line react-hooks/exhaustive-deps

  // recommendations: top-N similar media and top-M similar faces per detected face (N, M in Settings)
  const N = app.settings.similar_count ?? 12;
  const M = app.settings.similar_faces_count ?? 6;
  const tabs = [
    ["info", "Info"],
    ...(N > 0 ? [["similar", "Similar"]] : []),
    ...(M > 0 ? [["faces", detail?.faces.length ? `Faces (${detail.faces.length})` : "Faces"]] : []),
  ] as [Tab, string][];
  const [tab, setTab] = useState<Tab>(lastTab);
  const shown = tabs.some(([t]) => t === tab) ? tab : "info";
  const [recs, setRecs] = useState<MediaItem[] | null>(null); // null = loading
  const [faceRecs, setFaceRecs] = useState<Record<number, SimilarFace[]>>({});
  const [recError, setRecError] = useState<string | null>(null);
  const minImage = app.minScore("image"); // same cut-offs as search results
  const minFace = app.minScore("face");
  useEffect(() => {
    setRecs(null);
    setFaceRecs({});
    setRecError(null);
    if (!detail || detail.id !== item?.id || !showInfo || shown === "info") return;
    const ctrl = new AbortController();
    const fail = (e: any) => !ctrl.signal.aborted && setRecError(String(e.message ?? e));
    // a short wait, so stepping quickly through images does not ask for each one
    const t = setTimeout(() => {
      if (shown === "similar") {
        if (detail.embed_ok !== 1) return setRecs([]);
        api
          .search({ similar: [detail.id], limit: N, top_k: 2 * N + 1, ...(minImage !== null ? { min_score: minImage } : {}) }, ctrl.signal)
          .then((r) => setRecs(r.items))
          .catch(fail);
      } else
        for (const f of detail.faces)
          api
            .similarFaces(f.id, M, minFace, ctrl.signal)
            .then((r) => setFaceRecs((p) => ({ ...p, [f.id]: r })))
            .catch(fail);
    }, 150);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [detail?.id, item?.id, shown, showInfo, N, M, minImage, minFace]); // eslint-disable-line react-hooks/exhaustive-deps

  // open a recommendation in a viewer of its own list; Escape returns to the grid
  const openList = (items: MediaItem[], i: number) =>
    app.openViewer({ items: (k) => items[k], total: items.length, index: i, ensure: () => {} });

  const close = useCallback(() => {
    app.openViewer(null);
    if (changed.current) app.bumpData();
  }, [app]);
  const gone = useRef(new Set<number>()); // places in the list whose item was removed from the library
  const move = useCallback(
    (d: number) =>
      setIndex((i) => {
        let k = i + d;
        while (gone.current.has(k)) k += d;
        return k < 0 || k >= v.total ? i : k;
      }),
    [v.total],
  );
  useEffect(() => gone.current.clear(), [v]);

  const patch = async (p: { favorite?: boolean; hidden?: boolean; note?: string }) => {
    if (!detail) return;
    changed.current = true;
    const d = await api.patchMedia(detail.id, p);
    setDetail(d);
    // hiding takes the item out of the library: go on to the next one (or close on the last)
    if (p.hidden) index < v.total - 1 ? move(1) : close();
  };

  const remove = async () => {
    if (!detail || !(await removeFromLibrary([detail.id], app.bumpData))) return;
    gone.current.add(index);
    const free = (from: number, d: number) => {
      while (gone.current.has(from)) from += d;
      return from;
    };
    const [next, prev] = [free(index, 1), free(index, -1)];
    if (next < v.total) setIndex(next);
    else if (prev >= 0) setIndex(prev);
    else close();
  };

  const similar = () => {
    if (!detail) return;
    app.setQuery({ mode: app.query.mode, similar: [detail.id] });
    close();
    go("#/library");
  };
  const faceSearch = (f: Face) => {
    app.setQuery({ mode: app.query.mode, face: f.id });
    close();
    go("#/library");
  };

  // keyboard
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (document.querySelector(".dialog")) return; // a question is open on top
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA") {
        if (e.key === "Escape") t.blur();
        return;
      }
      if (e.metaKey || e.ctrlKey) return;
      if (e.key === " " && t.matches("button:focus-visible, video, a")) return; // Space belongs to what has the focus
      const k = e.key.toLowerCase();
      if (k === "escape") playing ? setPlaying(false) : close();
      else if (k === " ") setPlaying((p) => !p);
      else if (k === "f" && e.shiftKey) toggleFull();
      else if (k === "+" || k === "=") zoom.zoom(1.4);
      else if (k === "-") zoom.zoom(1 / 1.4);
      else if (k === "0") zoom.reset();
      else if (k === "arrowright") move(1);
      else if (k === "arrowleft") move(-1);
      else if (k === "f") setShowFaces((s) => !s);
      else if (k === "i") setShowInfo((s) => !s);
      else if (k === "s") similar();
      else if (k === "l" && detail) patch({ favorite: !detail.favorite });
      else return;
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("keydown", on, true);
    return () => window.removeEventListener("keydown", on, true);
  });

  const imageFaces = detail?.kind === "image" ? detail.faces : [];

  return (
    <div className={`viewer${bare ? " bare" : ""}${bare && resting ? " resting" : ""}`} role="dialog" aria-modal="true" aria-label={item?.name ?? "Viewer"}>
      <div className="viewer-stage" onClick={(e) => e.target === e.currentTarget && close()}>
        <button className="viewer-nav left" aria-label="Previous" onClick={() => move(-1)} disabled={index === 0}>
          <ChevronLeft size={28} />
        </button>
        {item && (
          <div className={`viewer-media${app.blur ? " blurred" : ""}${zoom.k > 1 ? " zoomed" : ""}`} key={item.id} {...zoom.bind}>
            {noFile?.id === item.id ? (
              <figure className="no-file">
                <img src={thumbUrl(item.id)} alt={item.name} className="viewer-el" draggable={false} />
                <figcaption>{detail?.id === item.id && !detail.available ? "The original isn't reachable. Is its drive connected?" : (noFile.why ?? "Your browser can't show this file.")}</figcaption>
              </figure>
            ) : item.kind === "video" ? (
              <VideoPlayer
                item={item}
                hasCopy={detail?.id === item.id && detail.playable}
                convert={convert === item.id}
                patient={!playing}
                onEnded={() => playing && next()}
                onFail={(why) => setNoFile({ id: item.id, why })}
              />
            ) : (
              <>
                <img src={fileUrl(item.id)} alt={item.name} className="viewer-el" draggable={false} onLoad={() => setLoaded(item.id)} onError={() => setNoFile({ id: item.id })} />
                {showFaces &&
                  detail?.id === item.id &&
                  imageFaces.map((f) => (
                    <button
                      key={f.id}
                      className="face-box"
                      style={{ left: `${f.x * 100}%`, top: `${f.y * 100}%`, width: `${f.w * 100}%`, height: `${f.h * 100}%` }}
                      onClick={() => faceSearch(f)}
                      aria-label={`Find this face: ${faceLabel(f)}`}
                    >
                      <span className="face-tip">{faceLabel(f)} · Find this face</span>
                    </button>
                  ))}
              </>
            )}
          </div>
        )}
        <button className="viewer-nav right" aria-label="Next" onClick={() => move(1)} disabled={index >= v.total - 1}>
          <ChevronRight size={28} />
        </button>
        <div className="viewer-top">
          <span className="muted">
            {index + 1} / {v.total.toLocaleString()}
          </span>
          <div className="viewer-top-actions">
            {item?.kind === "image" && (
              <>
                {zoom.k > 1 && (
                  <button className="zoom-level" onClick={zoom.reset} title="Fit to the window (0)">
                    {Math.round(zoom.k * 100)}%
                  </button>
                )}
                <button className="icon-btn" onClick={() => zoom.zoom(1 / 1.4)} disabled={zoom.k <= 1} title="Zoom out (-)" aria-label="Zoom out">
                  <ZoomOut size={18} />
                </button>
                <button className="icon-btn" onClick={() => zoom.zoom(1.4)} title="Zoom in (+)" aria-label="Zoom in">
                  <ZoomIn size={18} />
                </button>
              </>
            )}
            <button data-playing={playing || undefined} className={`icon-btn${playing ? " on" : ""}`} onClick={() => setPlaying(!playing)} disabled={v.total < 2} title="Slideshow (Space)" aria-label={playing ? "Stop slideshow" : "Start slideshow"}>
              {playing ? <Pause size={18} /> : <Play size={18} />}
            </button>
            {document.fullscreenEnabled && (
              <button className="icon-btn" onClick={toggleFull} title="Full screen (Shift+F)" aria-label={full ? "Leave full screen" : "Full screen"}>
                {full ? <Minimize size={18} /> : <Maximize size={18} />}
              </button>
            )}
            <button className={`icon-btn${showFaces ? " on" : ""}`} onClick={() => setShowFaces((s) => !s)} title="Face boxes (F)" aria-label="Toggle face boxes">
              <ScanFace size={18} />
            </button>
            <button className={`icon-btn${showInfo ? " on" : ""}`} onClick={() => setShowInfo((s) => !s)} title="Info (I)" aria-label="Toggle info panel">
              <Info size={18} />
            </button>
            <button className="icon-btn" onClick={close} title="Close (Esc)" aria-label="Close viewer">
              <X size={18} />
            </button>
          </div>
        </div>
      </div>

      {showInfo && (
        <aside className="viewer-info">
          {!detail ? (
            <p className="muted">Loading…</p>
          ) : (
            <>
              <h2 className="viewer-title" title={detail.name}>
                {detail.name}
              </h2>
              <div className="viewer-actions">
                <button className={`btn${detail.favorite ? " fav-on" : ""}`} onClick={() => patch({ favorite: !detail.favorite })} title="Favorite (L)">
                  <Heart size={15} fill={detail.favorite ? "currentColor" : "none"} /> {detail.favorite ? "Favorited" : "Favorite"}
                </button>
                <button className="btn" onClick={similar} title="Find similar (S)">
                  <Sparkles size={15} /> Similar
                </button>
                <button className="btn" onClick={() => patch({ hidden: !detail.hidden })} title="Hide from library">
                  <EyeOff size={15} /> {detail.hidden ? "Unhide" : "Hide"}
                </button>
                <button
                  className="btn"
                  onClick={async () => {
                    if (!(await addToAlbum([detail.id]))) return;
                    changed.current = true;
                    const d = await api.media(detail.id);
                    setDetail((p) => (p?.id === d.id ? d : p));
                  }}
                >
                  <BookImage size={15} /> Album…
                </button>
                <button className="btn" onClick={remove} title="Take out of the library. The file stays on the drive.">
                  <LibraryBig size={15} /> Remove…
                </button>
              </div>

              <div className="seg wide viewer-tabs" role="tablist" aria-label="Details">
                {tabs.map(([t, label]) => (
                  <button
                    key={t}
                    role="tab"
                    aria-selected={shown === t}
                    className={shown === t ? "on" : ""}
                    onClick={() => {
                      lastTab = t;
                      setTab(t);
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {recError && shown !== "info" && <p className="error small">Couldn't load: {recError}</p>}

              {shown === "info" && (
                <>
                  <dl className="meta">
                    <dt>Date</dt>
                    <dd>{fmtDate(detail.taken_at)}</dd>
                    {detail.camera && (
                      <>
                        <dt>Camera</dt>
                        <dd>{detail.camera}</dd>
                      </>
                    )}
                    <dt>Size</dt>
                    <dd>
                      {detail.width && detail.height ? `${detail.width} × ${detail.height} · ` : ""}
                      {fmtBytes(detail.size)}
                      {detail.duration ? ` · ${fmtDuration(detail.duration)}` : ""}
                    </dd>
                    {detail.gallery && (
                      <>
                        <dt>Gallery</dt>
                        <dd>
                          <a
                            href={`#/gallery/${detail.gallery.id}`}
                            onClick={() => {
                              close();
                            }}
                          >
                            {detail.gallery.name}
                          </a>
                        </dd>
                      </>
                    )}
                    {detail.albums.length > 0 && (
                      <>
                        <dt>Albums</dt>
                        <dd>
                          {detail.albums.map((a, i) => (
                            <span key={a.id}>
                              {i > 0 && ", "}
                              <a href={`#/album/${a.id}`} onClick={close}>
                                {a.name}
                              </a>
                            </span>
                          ))}
                        </dd>
                      </>
                    )}
                    <dt>Path</dt>
                    <dd className="path" title={detail.path}>
                      {detail.path}
                    </dd>
                  </dl>
                  <button className="btn subtle" onClick={() => api.reveal(detail.id)}>
                    <FolderOpen size={15} /> Show in folder
                  </button>
                  {detail.kind === "video" && detail.available && !detail.playable && convert !== detail.id && (
                    <button className="btn subtle" onClick={() => setConvert(detail.id)} title="Makes a playable copy in the app's data folder. The original is not changed.">
                      <RefreshCw size={15} /> No picture or sound? Convert
                    </button>
                  )}

                  <h3>Tags</h3>
                  <TagInput
                    value={detail.tags}
                    onChange={async (tags) => {
                      changed.current = true;
                      const r = await api.setTags(detail.id, tags);
                      setDetail({ ...detail, tags: r.tags });
                    }}
                  />

                  <h3>Note</h3>
                  <textarea
                    className="input note"
                    value={note}
                    placeholder="Add a note…"
                    onChange={(e) => setNote(e.target.value)}
                    onBlur={() => note !== detail.note && patch({ note })}
                    rows={4}
                  />
                  {detail.error && <p className="muted small">Problem reading this file: {detail.error}</p>}
                </>
              )}

              {shown === "similar" && !recError && (
                <>
                  {detail.embed_ok === 0 ? (
                    <p className="muted small">Not analysed yet.</p>
                  ) : recs === null ? (
                    <p className="muted small">Loading…</p>
                  ) : recs.length === 0 ? (
                    <p className="muted small">Nothing similar{minImage !== null ? ` at ${minImage.toFixed(2)} or above. The minimum is in Filters and Settings` : ""}.</p>
                  ) : (
                    <div className="rec-grid">
                      {recs.map((r, i) => (
                        <button key={r.id} className="rec" title={r.name} aria-label={r.name} onClick={() => openList(recs, i)}>
                          <img src={thumbUrl(r.id)} alt="" className={app.blur ? "blurred" : ""} />
                          {r.kind === "video" && <span className="rec-badge">▶</span>}
                        </button>
                      ))}
                    </div>
                  )}
                  <button className="btn subtle" onClick={similar}>
                    <Sparkles size={15} /> See all similar
                  </button>
                </>
              )}

              {shown === "faces" && (
                <>
                  {detail.faces_ok === 0 ? (
                    <p className="muted small">Not analysed yet.</p>
                  ) : detail.faces.length === 0 ? (
                    <p className="muted small">No faces found.</p>
                  ) : (
                    <div className="face-list">
                      {detail.faces.map((f) => (
                        <div key={f.id} className="face-row">
                          <button className="face-chip" onClick={() => faceSearch(f)} title="Find all images with this face">
                            <img src={faceUrl(f.id)} alt="" className={app.blur ? "blurred" : ""} />
                            <span>{faceLabel(f)}</span>
                          </button>
                          {!!faceRecs[f.id]?.length && (
                            <div className="face-recs" aria-label="Similar faces">
                              {faceRecs[f.id].map((s, i) => (
                                <button
                                  key={s.id}
                                  className="face-rec"
                                  title={`${Math.round(s.score * 100)}% similar · open ${s.media.name}`}
                                  onClick={() => openList(faceRecs[f.id].map((x) => x.media), i)}
                                >
                                  <img src={faceUrl(s.id)} alt="" className={app.blur ? "blurred" : ""} />
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                  {detail.kind === "video" && detail.faces.length > 0 && <p className="muted small">Faces were found in sampled frames of this video.</p>}
                </>
              )}
            </>
          )}
        </aside>
      )}
    </div>
  );
}

export const faceLabel = (f: Face) =>
  [f.gender ? f.gender[0].toUpperCase() + f.gender.slice(1) : null, f.age != null ? `~${Math.round(f.age)}` : null].filter(Boolean).join(" · ") || "Face";

