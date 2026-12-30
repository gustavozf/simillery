import { Cpu, Database, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, Hardware, initApi, onLocked } from "./api";
import { Toasts } from "./components/Dialogs";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { Viewer } from "./components/Viewer";
import { ClustersPage } from "./pages/ClustersPage";
import { DownloadsPage } from "./pages/DownloadsPage";
import { DuplicatesPage } from "./pages/DuplicatesPage";
import { GalleriesPage } from "./pages/GalleriesPage";
import { LockScreen, Onboarding } from "./pages/LockAndOnboarding";
import { AlbumsPage } from "./pages/AlbumsPage";
import { AlbumPage, ClusterPage, FavoritesPage, GalleryPage, LibraryPage, PersonPage } from "./pages/MediaPages";
import { PeoplePage } from "./pages/PeoplePage";
import { ProblemsPage } from "./pages/ProblemsPage";
import { RemovedPage } from "./pages/RemovedPage";
import { SettingsPage } from "./pages/SettingsPage";
import { TagsPage } from "./pages/TagsPage";
import { AppProvider, useApp, useRoute } from "./store";

type Boot = { state: "starting" } | { state: "error"; message: string } | { state: "locked" } | { state: "ready"; settings: Record<string, any> };

export default function App() {
  const [boot, setBoot] = useState<Boot>({ state: "starting" });

  const load = async () => {
    const auth = await api.authState();
    if (!auth.unlocked) return setBoot({ state: "locked" });
    const settings = await api.settings();
    setBoot({ state: "ready", settings: { ...settings, pin_required_cached: auth.pin_required } });
  };

  useEffect(() => {
    initApi()
      .then(load)
      .catch((e) => setBoot({ state: "error", message: String(e.message ?? e) }));
    const relock = () => setBoot({ state: "locked" });
    onLocked.addEventListener("locked", relock);
    return () => onLocked.removeEventListener("locked", relock);
  }, []);

  if (boot.state === "starting")
    return (
      <div className="splash">
        <span className="brand-mark big pulse" aria-hidden />
        <p className="muted">Starting Simillery…</p>
      </div>
    );
  if (boot.state === "error")
    return (
      <div className="splash">
        <h1>Couldn't start</h1>
        <p className="muted">{boot.message}</p>
      </div>
    );
  if (boot.state === "locked") return <LockScreen onUnlock={load} />;
  return (
    <AppProvider initialSettings={boot.settings}>
      <Shell />
    </AppProvider>
  );
}

function Shell() {
  const app = useApp();
  const route = useRoute();
  const noFolders = app.status && app.status.counts.roots === 0;
  return (
    <div className={`shell${app.blur ? " blur-all" : ""}`}>
      <Sidebar />
      <main className="main">
        <TopBar />
        <VectorNotice />
        <CpuNotice />
        {noFolders && route.page === "library" ? <Onboarding /> : <Page />}
      </main>
      {app.viewer && <Viewer />}
      <Toasts />
    </div>
  );
}

function Page() {
  const r = useRoute();
  switch (r.page) {
    case "favorites":
      return <FavoritesPage />;
    case "galleries":
      return <GalleriesPage />;
    case "gallery":
      return <GalleryPage id={r.id} />;
    case "clusters":
      return <ClustersPage />;
    case "cluster":
      return <ClusterPage id={r.id} />;
    case "people":
      return <PeoplePage />;
    case "person":
      return <PersonPage key={r.id} id={r.id} />;
    case "albums":
      return <AlbumsPage />;
    case "album":
      return <AlbumPage key={r.id} id={r.id} />;
    case "tags":
      return <TagsPage />;
    case "duplicates":
      return <DuplicatesPage />;
    case "removed":
      return <RemovedPage />;
    case "problems":
      return <ProblemsPage />;
    case "downloads":
      return <DownloadsPage />;
    case "settings":
      return <SettingsPage />;
    default:
      return <LibraryPage />;
  }
}

function CpuNotice() {
  const app = useApp();
  const [hw, setHw] = useState<Hardware | null>(null);
  useEffect(() => {
    api.hardware().then(setHw).catch(() => {});
  }, []);
  if (!hw || hw.gpu || app.settings.cpu_notice_dismissed) return null;
  return (
    <div className="notice" role="status">
      <Cpu size={16} />
      <span>
        <strong>Running on CPU.</strong> No supported GPU was found, so indexing will be slower. Search and browsing are unaffected.
      </span>
      <button
        className="icon-btn small"
        aria-label="Dismiss"
        onClick={() => api.saveSettings({ cpu_notice_dismissed: true }).then((s) => app.setSettings({ ...app.settings, ...s }))}
      >
        <X size={14} />
      </button>
    </div>
  );
}

function VectorNotice() {
  const app = useApp();
  const [trying, setTrying] = useState(false);
  const v = app.status?.vectors;
  if (!v || v.ok) return null;
  if (v.starting || trying)
    return (
      <div className="notice" role="status">
        <Database size={16} />
        <span>Starting the vector database in Docker… The first start downloads Qdrant and can take a few minutes.</span>
      </div>
    );
  return (
    <div className="notice error-notice" role="alert">
      <Database size={16} />
      <span>
        <strong>Vector database offline.</strong> {v.error} Browsing works; search by meaning, faces and clusters need it.
      </span>
      <button
        className="btn"
        disabled={trying}
        onClick={async () => {
          setTrying(true);
          await api.startVectors().catch(() => {});
          setTrying(false);
          app.refreshStatus();
        }}
      >
        {trying ? "Starting…" : "Start Qdrant"}
      </button>
    </div>
  );
}
