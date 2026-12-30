import { Cpu, Download, FolderMinus, FolderPlus, RefreshCw, Trash2, Upload, Zap } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, backupUrl, Hardware, pickFolder, Root, setSession } from "../api";
import { excludeFolder, toast } from "../components/Dialogs";
import { fmtCount, useApp } from "../store";

export const MODELS = [
  { model: "ViT-B-16-SigLIP2-256", pretrained: "webli", label: "SigLIP 2 Base (recommended)", note: "Good quality, fast. 768-d vectors." },
  { model: "ViT-SO400M-16-SigLIP2-384", pretrained: "webli", label: "SigLIP 2 SO400M (best quality)", note: "Much slower; use with a strong GPU." },
  { model: "ViT-B-32", pretrained: "laion2b_s34b_b79k", label: "CLIP ViT-B/32 (fastest)", note: "Lower quality; good for CPU-only machines." },
];

export function SettingsPage() {
  const app = useApp();
  const s = app.settings;
  const [roots, setRoots] = useState<Root[]>([]);
  const [hw, setHw] = useState<Hardware | null>(null);
  const [qdrant, setQdrant] = useState<string>(s.qdrant_url ?? "");
  const [dlDir, setDlDir] = useState<string>(s.downloads_dir ?? "");
  const [pin, setPin] = useState({ current: "", next: "", confirm: "" });
  const [pinMsg, setPinMsg] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const [removed, setRemoved] = useState(0);
  const [excluded, setExcluded] = useState<string[]>([]);
  const loadRoots = () => Promise.all([api.roots().then(setRoots), api.excluded().then(setExcluded)]);
  useEffect(() => {
    loadRoots();
    api.removed().then((r) => setRemoved(r.total));
    api.hardware().then(setHw);
  }, [app.status?.busy]);

  const save = async (patch: Record<string, unknown>, note = "Saved.") => {
    const next = await api.saveSettings(patch);
    app.setSettings(next);
    setSaved(note);
    setTimeout(() => setSaved(null), 2500);
  };

  const fileRef = useRef<HTMLInputElement>(null);
  const [restoring, setRestoring] = useState(false);
  const restore = async (f?: File) => {
    if (!f) return;
    setRestoring(true);
    try {
      let data: unknown;
      try {
        data = JSON.parse(await f.text());
      } catch {
        throw new Error("This is not a Simillery backup");
      }
      const r = await api.restoreBackup(data);
      toast(`Backup restored for ${fmtCount(r.restored)} items.${r.waiting ? ` ${fmtCount(r.waiting)} wait for files that are not in the library.` : ""}`);
      app.bumpData();
    } catch (e: any) {
      toast(e.message);
    }
    setRestoring(false);
  };

  const pinRequired = !!s.pin_required_cached;
  const changePin = async (remove = false) => {
    setPinMsg(null);
    if (!remove && pin.next !== pin.confirm) return setPinMsg("The new PINs don't match.");
    try {
      const r = await api.setPin(pin.current, remove ? "" : pin.next);
      setSession(r.session);
      app.setSettings({ ...s, pin_required_cached: r.pin_required });
      setPin({ current: "", next: "", confirm: "" });
      setPinMsg(r.pin_required ? "PIN set. You'll be asked for it when the app opens." : "PIN removed.");
    } catch (e: any) {
      setPinMsg(e.message);
    }
  };

  const currentModel = MODELS.find((m) => m.model === s.clip_model)?.model ?? s.clip_model;

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>Settings</h1>
          <p className="muted">{saved ?? "Changes save immediately."}</p>
        </div>
      </header>
      <div className="grid-scroll settings">
        <section className="panel">
          <h2>Library folders</h2>
          <p className="muted small">Simillery only reads these folders. It never moves, renames, changes or deletes your files.</p>
          <ul className="root-list">
            {roots.map((r) => (
              <li key={r.id}>
                <div>
                  <strong className="ellipsis" title={r.path}>
                    {r.path}
                  </strong>
                  <span className="muted small">
                    {fmtCount(r.count)} items · {r.last_scan ? `scanned ${new Date(r.last_scan * 1000).toLocaleString()}` : "not scanned yet"}
                    {!r.exists && " · not connected"}
                  </span>
                </div>
                {!r.exists ? (
                  <button
                    className="btn"
                    title="The folder is somewhere else now. Its favorites, tags and notes stay."
                    onClick={async () => {
                      const p = await pickFolder();
                      if (p) await api.relocateRoot(r.id, p).then(loadRoots, (e) => toast(e.message));
                      app.refreshStatus();
                    }}
                  >
                    Change location…
                  </button>
                ) : (
                <button className="btn" onClick={() => api.rescan([r.id]).then(app.refreshStatus)} disabled={app.status?.busy }>
                  <RefreshCw size={14} /> Rescan
                </button>
                )}
                <button
                  className="icon-btn"
                  aria-label={`Remove ${r.path} from library`}
                  title="Remove from library (files are not touched)"
                  onClick={async () => {
                    if (!confirm(`Remove "${r.path}" from the library?\n\nYour files stay where they are; only the index, tags and notes for them are removed.`)) return;
                    await api.removeRoot(r.id);
                    loadRoots();
                    app.bumpData();
                  }}
                >
                  <Trash2 size={15} />
                </button>
              </li>
            ))}
          </ul>
          {excluded.length > 0 && (
            <>
              <h3>Left out</h3>
              <ul className="root-list">
                {excluded.map((p) => (
                  <li key={p}>
                    <span className="ellipsis" title={p}>
                      {p}
                    </span>
                    <button className="btn" disabled={app.status?.busy} onClick={() => api.include(p).then(() => (loadRoots(), app.refreshStatus()), (e) => toast(e.message))}>
                      Include again
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
          <div className="row-actions">
            <button
              className="btn primary"
              onClick={async () => {
                const p = await pickFolder();
                if (!p) return;
                try {
                  await api.addRoot(p);
                  loadRoots();
                  app.refreshStatus();
                } catch (e: any) {
                  alert(e.message);
                }
              }}
            >
              <FolderPlus size={14} /> Add folder
            </button>
            <button
              className="btn"
              disabled={!roots.length || app.status?.busy}
              title="A folder inside one of your library folders that should not be in the library"
              onClick={async () => {
                const p = await pickFolder();
                if (p && (await excludeFolder(p))) {
                  loadRoots();
                  app.refreshStatus();
                }
              }}
            >
              <FolderMinus size={14} /> Leave out a folder…
            </button>
            <button className="btn" onClick={() => api.rescan().then(app.refreshStatus)} disabled={!roots.length || app.status?.busy}>
              <RefreshCw size={14} /> Rescan all
            </button>
            <a className="btn" href="#/tags">
              Manage tags
            </a>
            <a className="btn" href="#/removed">
              Removed items{removed ? ` (${fmtCount(removed)})` : ""}
            </a>
            {!!app.status?.counts.failed && (
              <a className="btn" href="#/problems">
                Files with problems ({fmtCount(app.status.counts.failed)})
              </a>
            )}
          </div>
        </section>

        <section className="panel">
          <h2>Hardware</h2>
          {hw ? (
            <div className={`hw ${hw.gpu ? "ok" : "warn"}`}>
              {hw.gpu ? <Zap size={18} /> : <Cpu size={18} />}
              <div>
                <strong>{hw.gpu ? `GPU: ${hw.name}` : "CPU only"}</strong>
                <p className="muted small">
                  {hw.gpu
                    ? "Image understanding runs on your GPU."
                    : "No supported GPU was found. Everything works, but indexing will be noticeably slower. An NVIDIA GPU (CUDA) or Apple Silicon is recommended."}{" "}
                  {hw.faces_on
                    ? `Faces run on ${hw.faces_on.replace("ExecutionProvider", "")}.`
                    : `Faces will use ${(hw.face_providers[0] ?? "CPU").replace("ExecutionProvider", "")}. This is confirmed once the face models load, during indexing.`}
                </p>
              </div>
            </div>
          ) : (
            <p className="muted small">Checking…</p>
          )}
        </section>

        <section className="panel">
          <h2>AI model</h2>
          <p className="muted small">Used for search by meaning, "similar" and clusters. Everything runs on this computer. Changing the model re-embeds your library on the next rescan.</p>
          <div className="radio-list">
            {MODELS.map((m) => (
              <label key={m.model} className={`radio${currentModel === m.model ? " on" : ""}`}>
                <input
                  type="radio"
                  name="model"
                  checked={currentModel === m.model}
                  onChange={() => {
                    if (confirm(`Switch to ${m.label}? Existing image vectors are discarded and rebuilt on the next rescan.`))
                      save({ clip_model: m.model, clip_pretrained: m.pretrained }, "Model changed. Press Rescan all to re-embed.");
                  }}
                />
                <div>
                  <strong>{m.label}</strong>
                  <span className="muted small">{m.note}</span>
                </div>
              </label>
            ))}
          </div>
        </section>

        <section className="panel">
          <h2>Vector database</h2>
          {app.status?.vectors && (
            <p className={`small ${app.status.vectors.ok ? "ok-text" : "warn-text"}`}>
              {app.status.vectors.mode === "embedded" ? "Using the embedded store." : app.status.vectors.ok ? `Connected to ${app.status.vectors.url}.${app.status.vectors.storage ? ` Vectors are stored in ${app.status.vectors.storage}.` : ""}` : app.status.vectors.error}
            </p>
          )}
          <p className="muted small">
            Vectors are stored in Qdrant. By default the app runs it in Docker at http://localhost:6333 and starts the container itself (Docker Desktop must
            be installed and running); this scales to millions of items. Clear the field to use an embedded store inside the app's data folder instead (no
            Docker, fine up to a few hundred thousand items). Restart the app after changing this, then Rescan all.
          </p>
          <div className="inline-form">
            <input className="input" placeholder="http://localhost:6333 (empty = embedded, no Docker)" value={qdrant} onChange={(e) => setQdrant(e.target.value)} />
            <button className="btn" onClick={() => save({ qdrant_url: qdrant.trim() }, "Saved. Restart the app to use it.")}>
              Save
            </button>
          </div>
        </section>

        <section className="panel">
          <h2>Downloads</h2>
          <div className="inline-form">
            <input className="input" value={dlDir} onChange={(e) => setDlDir(e.target.value)} aria-label="Downloads folder" />
            <button
              className="btn"
              onClick={async () => {
                const p = await pickFolder();
                if (p) setDlDir(p);
              }}
            >
              Choose…
            </button>
            <button className="btn" onClick={() => save({ downloads_dir: dlDir.trim() })}>
              Save
            </button>
          </div>
          <p className="muted small">This folder is added to the library automatically; downloads are the only files Simillery writes.</p>
        </section>

        <section className="panel">
          <h2>Backup</h2>
          <p className="muted small">
            One small file with your favorites, tags, notes, hidden marks, albums and saved searches. Your photos and videos are not in it. Restoring only adds: nothing you have now is
            taken away, and marks for files that are not in the library yet wait until those files are indexed.
          </p>
          <div className="row-actions">
            <a className="btn" href={backupUrl()} download>
              <Download size={14} /> Download backup
            </a>
            <button className="btn" disabled={restoring} onClick={() => fileRef.current?.click()}>
              <Upload size={14} /> {restoring ? "Restoring…" : "Restore from a backup…"}
            </button>
            <input ref={fileRef} type="file" accept=".json,application/json" hidden onChange={(e) => (restore(e.target.files?.[0]), (e.target.value = ""))} />
          </div>
        </section>

        <section className="panel">
          <h2>Security</h2>
          <p className="muted small">An optional PIN is asked for when the app opens. It does not encrypt your files.</p>
          <div className="pin-form">
            {pinRequired && <input className="input" type="password" placeholder="Current PIN" value={pin.current} onChange={(e) => setPin({ ...pin, current: e.target.value })} />}
            <input className="input" type="password" placeholder="New PIN (4+ characters)" value={pin.next} onChange={(e) => setPin({ ...pin, next: e.target.value })} />
            <input className="input" type="password" placeholder="Repeat new PIN" value={pin.confirm} onChange={(e) => setPin({ ...pin, confirm: e.target.value })} />
            <div className="row-actions">
              <button className="btn primary" onClick={() => changePin(false)} disabled={pin.next.length < 4}>
                {pinRequired ? "Change PIN" : "Set PIN"}
              </button>
              {pinRequired && (
                <button className="btn" onClick={() => changePin(true)}>
                  Remove PIN
                </button>
              )}
            </div>
            {pinMsg && <p className="small">{pinMsg}</p>}
          </div>
          {pinRequired && (
            <label className="row-label">
              Lock when not used for
              <select className="input" value={s.auto_lock_minutes ?? 0} onChange={(e) => save({ auto_lock_minutes: Number(e.target.value) })}>
                <option value={0}>Never</option>
                {[1, 5, 15, 30, 60].map((m) => (
                  <option key={m} value={m}>
                    {m === 1 ? "1 minute" : `${m} minutes`}
                  </option>
                ))}
              </select>
            </label>
          )}
        </section>

        <section className="panel">
          <h2>Appearance</h2>
          <label className="check">
            <input type="checkbox" checked={!!s.blur_on_start} onChange={(e) => save({ blur_on_start: e.target.checked })} /> Start with all media blurred
          </label>
          <label className="row-label">
            Default thumbnail size
            <input type="range" min={100} max={360} step={10} value={s.thumb_size ?? 180} onChange={(e) => save({ thumb_size: Number(e.target.value) })} />
          </label>
          <label className="row-label">
            Seconds per image in a slideshow
            <input className="input num" type="number" min={1} max={120} defaultValue={s.slideshow_seconds ?? 5}
              onBlur={(e) => save({ slideshow_seconds: Math.max(1, Math.min(120, Number(e.target.value) || 5)) })} />
          </label>
          <label className="row-label">
            Similar items shown in the viewer
            <input className="input num" type="number" min={0} max={60} value={s.similar_count ?? 12}
              onChange={(e) => save({ similar_count: Math.max(0, Math.min(60, Number(e.target.value) || 0)) })} />
          </label>
          <label className="row-label">
            Similar faces shown per face
            <input className="input num" type="number" min={0} max={30} value={s.similar_faces_count ?? 6}
              onChange={(e) => save({ similar_faces_count: Math.max(0, Math.min(30, Number(e.target.value) || 0)) })} />
          </label>
          <p className="muted small">Set to 0 to hide them.</p>
        </section>

        <section className="panel">
          <h2>Minimum similarity</h2>
          <p className="muted small">
            Results below these scores are hidden by default (leave empty to show all). You can still move the "Min. match" slider on any
            result. Scores differ by kind: a text match of 0.10–0.20 is already good, similar images usually score 0.6–0.95, the same person's face
            about 0.5 and up.
          </p>
          {([
            ["min_score_text", "Text search"],
            ["min_score_image", "Similar images"],
            ["min_score_face", "Same face"],
          ] as const).map(([key, label]) => (
            <label className="row-label" key={key}>
              {label}
              <input
                className="input num"
                type="number"
                min={-1}
                max={1}
                step={0.01}
                placeholder="off"
                defaultValue={s[key] ?? ""}
                onBlur={(e) => {
                  const v = e.target.value.trim();
                  save({ [key]: v === "" ? null : Math.max(-1, Math.min(1, Number(v))) });
                }}
              />
            </label>
          ))}
        </section>

        <section className="panel">
          <h2>About</h2>
          <p className="muted small">
            Simillery 0.1.0. App data (index, thumbnails, vectors, models) is stored in <span className="path-inline">{s.data_dir}</span>. Face models are InsightFace
            buffalo_l (non-commercial research license).
          </p>
        </section>
      </div>
    </section>
  );
}
