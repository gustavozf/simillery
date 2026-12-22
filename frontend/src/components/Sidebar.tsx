import { Download, Folder, FolderPlus, Heart, Images, LayoutGrid, Network, RefreshCw, Settings } from "lucide-react";
import { useEffect, useState } from "react";
import { api, pickFolder, Root } from "../api";
import { useApp, useRoute } from "../store";

const NAV = [
  { href: "#/library", page: "library", label: "Library", icon: Images },
  { href: "#/galleries", page: "galleries", label: "Galleries", icon: LayoutGrid },
  { href: "#/clusters", page: "clusters", label: "Clusters", icon: Network },
  { href: "#/favorites", page: "favorites", label: "Favorites", icon: Heart },
  { href: "#/downloads", page: "downloads", label: "Downloads", icon: Download },
];

export function Sidebar() {
  const route = useRoute();
  const app = useApp();
  const [roots, setRoots] = useState<Root[]>([]);
  const busy = !!app.status?.busy;
  useEffect(() => {
    api.roots().then(setRoots).catch(() => {});
  }, [app.status?.counts.roots, busy]);

  const active = (page: string) =>
    route.page === page || (page === "galleries" && route.page === "gallery") || (page === "clusters" && route.page === "cluster");

  const add = async () => {
    const p = await pickFolder();
    if (!p) return;
    try {
      await api.addRoot(p);
      app.refreshStatus();
    } catch (e: any) {
      alert(e.message);
    }
  };

  return (
    <nav className="sidebar" aria-label="Main">
      <div className="brand">
        <span className="brand-mark" aria-hidden />
        Simillery
      </div>
      <ul className="nav">
        {NAV.map(({ href, page, label, icon: Icon }) => (
          <li key={page}>
            <a href={href} className={active(page) ? "on" : ""} aria-current={active(page) ? "page" : undefined}>
              <Icon size={16} /> {label}
            </a>
          </li>
        ))}
      </ul>

      <div className="nav-section">
        <span>Folders</span>
        <button className="icon-btn small" onClick={add} aria-label="Add folder" title="Add folder">
          <FolderPlus size={15} />
        </button>
      </div>
      <ul className="nav roots">
        {roots.map((r) => (
          <li key={r.id} className="root-item">
            <button
              className={app.query.filters?.root_id === r.id ? "on" : ""}
              title={r.path}
              onClick={() => {
                app.setFilters({ ...(app.query.filters ?? {}), root_id: app.query.filters?.root_id === r.id ? undefined : r.id });
                location.hash = "#/library";
              }}
            >
              <Folder size={15} />
              <span className="ellipsis">{r.path.split(/[\\/]/).filter(Boolean).pop() ?? r.path}</span>
              {!r.exists && <span className="muted small"> (missing)</span>}
            </button>
            <button
              className="icon-btn small rescan"
              aria-label={`Rescan ${r.path}`}
              title="Rescan this folder"
              disabled={busy}
              onClick={() => api.rescan([r.id]).then(app.refreshStatus)}
            >
              <RefreshCw size={13} />
            </button>
          </li>
        ))}
        {roots.length === 0 && <li className="muted small pad">No folders yet</li>}
      </ul>

      <div className="sidebar-foot">
        <button className="btn subtle full" disabled={busy || !roots.length} onClick={() => api.rescan().then(app.refreshStatus)}>
          <RefreshCw size={14} className={busy ? "spin" : ""} /> {busy ? "Indexing…" : "Rescan all"}
        </button>
        <a href="#/settings" className={`nav-link${route.page === "settings" ? " on" : ""}`}>
          <Settings size={16} /> Settings
        </a>
      </div>
    </nav>
  );
}
