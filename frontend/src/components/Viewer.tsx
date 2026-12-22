import { ChevronLeft, ChevronRight, EyeOff, FolderOpen, Heart, Info, ScanFace, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, Face, faceUrl, fileUrl, MediaDetail, MediaItem, SimilarFace, thumbUrl } from "../api";
import { fmtBytes, fmtDate, fmtDuration, go, useApp } from "../store";
import { TagInput } from "./TagInput";

export function Viewer() {
  const app = useApp();
  const v = app.viewer!;
  const [index, setIndex] = useState(v.index);
  const [detail, setDetail] = useState<MediaDetail | null>(null);
  const [showFaces, setShowFaces] = useState(true);
  const [showInfo, setShowInfo] = useState(true);
  const [note, setNote] = useState("");
  const item = v.items(index);
  const changed = useRef(false);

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

  // recommendations: top-N similar media and top-M similar faces per detected face (N, M in Settings)
  const N = app.settings.similar_count ?? 12;
  const M = app.settings.similar_faces_count ?? 6;
  const [recs, setRecs] = useState<MediaItem[]>([]);
  const [faceRecs, setFaceRecs] = useState<Record<number, SimilarFace[]>>({});
  useEffect(() => {
    setRecs([]);
    setFaceRecs({});
    if (!detail || !detail.embed_ok || N <= 0) return;
    let alive = true;
    const min = app.settings.min_score_image; // same defaults as search results
    const minFace = app.settings.min_score_face;
    api
      .search({ similar: [detail.id], limit: N, ...(min != null ? { min_score: min } : {}) } as any)
      .then((r) => alive && setRecs(r.items))
      .catch(() => {});
    if (M > 0)
      for (const f of detail.faces)
        api
          .similarFaces(f.id, M, minFace)
          .then((r) => alive && setFaceRecs((p) => ({ ...p, [f.id]: r })))
          .catch(() => {});
    return () => {
      alive = false;
    };
  }, [detail?.id, N, M]); // eslint-disable-line react-hooks/exhaustive-deps

  // open a recommendation in a viewer of its own list; Escape returns to the grid
  const openList = (items: MediaItem[], i: number) =>
    app.openViewer({ items: (k) => items[k], total: items.length, index: i, ensure: () => {} });

  const close = useCallback(() => {
    app.openViewer(null);
    if (changed.current) app.bumpData();
  }, [app]);
  const move = useCallback((d: number) => setIndex((i) => Math.max(0, Math.min(v.total - 1, i + d))), [v.total]);

  const patch = async (p: { favorite?: boolean; hidden?: boolean; note?: string }) => {
    if (!detail) return;
    changed.current = true;
    const d = await api.patchMedia(detail.id, p);
    setDetail(d);
    // hiding takes the item out of the library: go on to the next one (or close on the last)
    if (p.hidden) index < v.total - 1 ? move(1) : close();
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
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA") {
        if (e.key === "Escape") t.blur();
        return;
      }
      if (e.metaKey || e.ctrlKey) return;
      const k = e.key.toLowerCase();
      if (k === "escape") close();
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
    <div className="viewer" role="dialog" aria-modal="true" aria-label={item?.name ?? "Viewer"}>
      <div className="viewer-stage" onClick={(e) => e.target === e.currentTarget && close()}>
        <button className="viewer-nav left" aria-label="Previous" onClick={() => move(-1)} disabled={index === 0}>
          <ChevronLeft size={28} />
        </button>
        {item && (
          <div className={`viewer-media${app.blur ? " blurred" : ""}`} key={item.id}>
            {item.kind === "video" ? (
              <video src={fileUrl(item.id)} controls autoPlay className="viewer-el" />
            ) : (
              <>
                <img src={fileUrl(item.id)} alt={item.name} className="viewer-el" draggable={false} />
                {showFaces &&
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
              </div>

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
                <dt>Path</dt>
                <dd className="path" title={detail.path}>
                  {detail.path}
                </dd>
              </dl>
              <button className="btn subtle" onClick={() => api.reveal(detail.id)}>
                <FolderOpen size={15} /> Show in folder
              </button>

              {recs.length > 0 && (
                <>
                  <h3>Similar</h3>
                  <div className="rec-grid">
                    {recs.map((r, i) => (
                      <button key={r.id} className="rec" title={r.name} onClick={() => openList(recs, i)}>
                        <img src={thumbUrl(r.id)} alt="" className={app.blur ? "blurred" : ""} />
                        {r.kind === "video" && <span className="rec-badge">▶</span>}
                      </button>
                    ))}
                  </div>
                  <button className="btn subtle" onClick={similar}>
                    <Sparkles size={15} /> See all similar
                  </button>
                </>
              )}

              <h3>Faces</h3>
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
        </aside>
      )}
    </div>
  );
}

export const faceLabel = (f: Face) =>
  [f.gender ? f.gender[0].toUpperCase() + f.gender.slice(1) : null, f.age != null ? `~${Math.round(f.age)}` : null].filter(Boolean).join(" · ") || "Face";

