import { BookImage, Bookmark, ChevronDown, ChevronRight, Copy, Download, Folder as FolderIcon, FolderMinus, FolderPlus, Heart, Images, LayoutGrid, Network, RefreshCw, Settings, Unplug, Users, X } from "lucide-react";
import { ReactNode, useEffect, useState } from "react";
import { api, Folder, pickFolder, Root, SavedSearch } from "../api";
import { baseName, fmtCount, go, useApp, useRoute } from "../store";
import { excludeFolder, toast } from "./Dialogs";

const NAV = [
  { href: "#/library", page: "library", label: "Library", icon: Images },
  { href: "#/galleries", page: "galleries", label: "Galleries", icon: LayoutGrid },
  { href: "#/albums", page: "albums", label: "Albums", icon: BookImage },
  { href: "#/people", page: "people", label: "People", icon: Users },
  { href: "#/clusters", page: "clusters", label: "Clusters", icon: Network },
  { href: "#/duplicates", page: "duplicates", label: "Duplicates", icon: Copy },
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
    route.page === page || (page === "galleries" && route.page === "gallery") || (page === "clusters" && route.page === "cluster") || (page === "albums" && route.page === "album") || (page === "people" && route.page === "person");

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

      <div className="nav-scroll">
        <SavedSearches />
        <div className="nav-section">
          <span>Folders</span>
          <button className="icon-btn small" onClick={add} aria-label="Add folder" title="Add folder">
            <FolderPlus size={15} />
          </button>
        </div>
        <ul className="nav roots">
          {roots.map((r) => (
            <FolderNode key={r.id} path={r.path} name={baseName(r.path)} more={r.more} depth={0}>
              {!r.exists ? (
                <span className="root-away" role="img" aria-label="Not connected" title="Not connected. You can still browse and search; connect the drive to open originals or rescan.">
                  <Unplug size={13} />
                </span>
              ) : (
                <button className="icon-btn small rescan" aria-label={`Rescan ${r.path}`} title="Rescan this folder" disabled={busy} onClick={() => api.rescan([r.id]).then(app.refreshStatus)}>
                  <RefreshCw size={13} />
                </button>
              )}
            </FolderNode>
          ))}
          {roots.length === 0 && <li className="muted small pad">No folders yet</li>}
        </ul>
      </div>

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

const OPEN_KEY = "open-folders";
const opened = new Set<string>(JSON.parse(localStorage.getItem(OPEN_KEY) ?? "[]"));

/** A folder that opens into its subfolders. Choosing it shows everything inside, at any depth. */
function FolderNode({ path, name, more, depth, count, children }: { path: string; name: string; more: boolean; depth: number; count?: number; children?: ReactNode }) {
  const app = useApp();
  const [open, setOpen] = useState(opened.has(path));
  const [subs, setSubs] = useState<Folder[] | null>(null);
  useEffect(() => {
    if (open) api.folders(path).then(setSubs, () => {});
  }, [open, path, app.dataVersion]);
  const toggle = () => {
    open ? opened.delete(path) : opened.add(path);
    localStorage.setItem(OPEN_KEY, JSON.stringify([...opened]));
    setOpen(!open);
  };
  const on = app.query.filters?.folder === path;
  return (
    <li>
      <div className="root-item" style={{ paddingLeft: depth * 12 }}>
        <button className="twist" onClick={toggle} disabled={!more} aria-expanded={open} aria-label={`${open ? "Close" : "Open"} ${name}`}>
          {more && (open ? <ChevronDown size={13} /> : <ChevronRight size={13} />)}
        </button>
        <button
          className={`folder${on ? " on" : ""}`}
          title={path}
          aria-pressed={on}
          onClick={() => {
            app.setFilters({ ...(app.query.filters ?? {}), folder: on ? undefined : path });
            go("#/library");
          }}
        >
          <FolderIcon size={15} />
          <span className="ellipsis">{name}</span>
          {count !== undefined && <span className="muted small tabular">{fmtCount(count)}</span>}
        </button>
        {children}
        {depth > 0 && (
          <button
            className="icon-btn small rescan"
            aria-label={`Leave ${name} out of the library`}
            title="Leave this folder out of the library"
            disabled={!!app.status?.busy}
            onClick={async () => {
              if (!(await excludeFolder(path))) return;
              if (on) app.setFilters({ ...app.query.filters, folder: undefined });
              app.refreshStatus();
            }}
          >
            <FolderMinus size={13} />
          </button>
        )}
      </div>
      {open && more && !!subs?.length && (
        <ul className="nav">
          {subs.map((f) => (
            <FolderNode key={f.path} path={f.path} name={f.name} more={f.more} count={f.count} depth={depth + 1} />
          ))}
        </ul>
      )}
    </li>
  );
}

function SavedSearches() {
  const app = useApp();
  const [items, setItems] = useState<SavedSearch[]>([]);
  useEffect(() => {
    const load = () => api.searches().then(setItems, () => {});
    load();
    window.addEventListener("searches", load);
    return () => window.removeEventListener("searches", load);
  }, [app.dataVersion]);
  if (!items.length) return null;
  const now = JSON.stringify(app.query);
  const remove = async (s: SavedSearch) => {
    await api.deleteSearch(s.id);
    setItems((p) => p.filter((x) => x.id !== s.id));
    toast(`“${s.name}” is no longer saved.`, { label: "Undo", run: () => api.saveSearch(s.name, s.query).then(() => window.dispatchEvent(new Event("searches"))) });
  };
  return (
    <>
      <div className="nav-section">
        <span>Saved searches</span>
      </div>
      <ul className="nav">
        {items.map((s) => (
          <li key={s.id} className="root-item">
            <button className={JSON.stringify(s.query) === now ? "on" : ""} onClick={() => (app.setQuery(s.query), go("#/library"))}>
              <Bookmark size={15} />
              <span className="ellipsis">{s.name}</span>
            </button>
            <button className="icon-btn small rescan" aria-label={`Delete saved search ${s.name}`} title="Delete saved search" onClick={() => remove(s)}>
              <X size={13} />
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}
