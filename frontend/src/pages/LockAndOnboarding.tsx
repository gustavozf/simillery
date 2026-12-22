import { Cpu, FolderPlus, ShieldCheck, Zap } from "lucide-react";
import { useEffect, useState } from "react";
import { api, Hardware, pickFolder, setSession } from "../api";
import { useApp } from "../store";

export function LockScreen({ onUnlock }: { onUnlock: () => void }) {
  const [pin, setPin] = useState("");
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <div className="lock">
      <form
        className={`lock-box${error ? " shake" : ""}`}
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            const r = await api.unlock(pin);
            setSession(r.session);
            onUnlock();
          } catch {
            setError(true);
            setPin("");
            setTimeout(() => setError(false), 500);
          } finally {
            setBusy(false);
          }
        }}
      >
        <span className="brand-mark big" aria-hidden />
        <h1>Simillery</h1>
        <input
          className="input pin"
          type="password"
          inputMode="numeric"
          autoFocus
          value={pin}
          onChange={(e) => setPin(e.target.value)}
          placeholder="PIN"
          aria-label="PIN"
          aria-invalid={error}
        />
        <p className="error small" aria-live="polite">
          {error ? "Wrong PIN" : " "}
        </p>
        <button className="btn primary full" disabled={!pin || busy}>
          Unlock
        </button>
      </form>
    </div>
  );
}

export function Onboarding() {
  const app = useApp();
  const [hw, setHw] = useState<Hardware | null>(null);
  const [folder, setFolder] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.hardware().then(setHw);
  }, []);

  const choose = async () => {
    const p = await pickFolder();
    if (!p) return;
    const r = await api.checkPath(p);
    if (!r.is_dir) return setError("That folder doesn't exist.");
    setError(null);
    setFolder(r.path);
  };
  const start = async () => {
    if (!folder) return;
    try {
      await api.addRoot(folder);
      app.refreshStatus();
      location.hash = "#/library";
    } catch (e: any) {
      setError(e.message);
    }
  };

  return (
    <section className="onboarding">
      <div className="onb-inner">
        <h1>Welcome to Simillery</h1>
        <p className="muted">Search your photos and videos by what's in them. Everything stays on this computer.</p>
        <ol className="steps">
          <li className={folder ? "done" : "current"}>
            <span className="step-n">1</span>
            <div>
              <strong>Add a folder</strong>
              <p className="muted small">
                <ShieldCheck size={13} /> Read-only: your files are never moved, renamed, changed or deleted. Every subfolder with media becomes a gallery.
              </p>
              {folder ? (
                <p className="path-inline">{folder}</p>
              ) : null}
              <button className="btn" onClick={choose}>
                <FolderPlus size={14} /> {folder ? "Choose another" : "Choose folder…"}
              </button>
              {error && <p className="error small">{error}</p>}
            </div>
          </li>
          <li className={hw ? "done" : ""}>
            <span className="step-n">2</span>
            <div>
              <strong>Hardware check</strong>
              {!hw ? (
                <p className="muted small">Checking…</p>
              ) : hw.gpu ? (
                <p className="small ok-text">
                  <Zap size={13} /> {hw.name} found. Indexing will be fast.
                </p>
              ) : (
                <p className="small warn-text">
                  <Cpu size={13} /> No GPU found. Everything works on the CPU, but indexing will be slower.
                </p>
              )}
            </div>
          </li>
          <li className={folder ? "current" : ""}>
            <span className="step-n">3</span>
            <div>
              <strong>Start indexing</strong>
              <p className="muted small">Thumbnails appear first; search by meaning and faces improve as indexing continues. The first run downloads the AI models (about 1 GB).</p>
              <button className="btn primary" disabled={!folder} onClick={start}>
                Start indexing
              </button>
            </div>
          </li>
        </ol>
      </div>
    </section>
  );
}
