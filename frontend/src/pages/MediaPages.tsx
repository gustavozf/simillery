import { ArrowLeft, Pencil, ScanFace, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Album, api, faceUrl, Gallery, Person, Query } from "../api";
import { askName, confirmDialog, toast } from "../components/Dialogs";
import { MediaGrid } from "../components/MediaGrid";
import { baseName, go, hasQuery, useApp } from "../store";

const withFilter = (q: Query, extra: Query["filters"]): Query => ({ ...q, filters: { ...(q.filters ?? {}), ...extra } });

export function LibraryPage() {
  const app = useApp();
  const searching = hasQuery(app.query);
  const q = app.query;
  const title = q.face || q.probe_face !== undefined ? "People with this face" : q.similar?.length || q.probe ? "Similar items" : q.text ? `Results for “${q.text}”` : q.filters?.folder ? baseName(q.filters.folder) : searching ? "Filtered library" : "Library";
  return (
    <MediaGrid
      title={title}
      query={q}
      empty={
        searching ? (
          <>
            <strong>No results.</strong>
            <p>Try fewer filters{q.mode === "semantic" ? ", or switch to Exact search for names and tags" : ", or switch to Semantic search to search by meaning"}.</p>
          </>
        ) : (
          <>
            <strong>Nothing indexed yet.</strong>
            <p>Add a folder in the sidebar, then press Rescan.</p>
          </>
        )
      }
    />
  );
}

export function FavoritesPage() {
  const app = useApp();
  const q = useMemo(() => withFilter(app.query, { favorite: true }), [app.query]);
  return (
    <MediaGrid
      title="Favorites"
      query={q}
      empty={
        <>
          <strong>No favorites yet.</strong>
          <p>Press the heart on any item, or L in the viewer.</p>
        </>
      }
    />
  );
}

export function GalleryPage({ id }: { id: number }) {
  const app = useApp();
  const [g, setG] = useState<Gallery | null>(null);
  useEffect(() => {
    api.gallery(id).then(setG).catch(() => setG(null));
  }, [id]);
  const q = useMemo(() => withFilter(app.query, { gallery_id: id }), [app.query, id]);
  return (
    <MediaGrid
      title={
        <>
          <a href="#/galleries" className="back" aria-label="Back to galleries">
            <ArrowLeft size={18} />
          </a>
          {g?.name ?? "Gallery"}
        </>
      }
      subtitle={<span className="path-inline" title={g?.path}>{g?.path}</span>}
      query={q}
      empty={<strong>No items match in this gallery.</strong>}
    />
  );
}

export function ClusterPage({ id }: { id: number }) {
  const app = useApp();
  const q = useMemo(() => withFilter(app.query, { cluster_id: id }), [app.query, id]);
  return (
    <MediaGrid
      title={
        <>
          <a href="#/clusters" className="back" aria-label="Back to clusters">
            <ArrowLeft size={18} />
          </a>
          Cluster
        </>
      }
      subtitle="visually similar items"
      query={q}
      empty={<strong>No items in this cluster match the current search.</strong>}
    />
  );
}

export function AlbumPage({ id }: { id: number }) {
  const app = useApp();
  const [album, setAlbum] = useState<Album | null>(null);
  useEffect(() => {
    api.albums().then((r) => setAlbum(r.find((a) => a.id === id) ?? null), () => {});
  }, [id, app.dataVersion]);
  const q = useMemo(() => withFilter(app.query, { album_id: id }), [app.query, id]);
  const rename = async () => {
    const name = await askName({ title: "Rename album", label: "Name", confirm: "Rename", value: album!.name });
    if (name) api.renameAlbum(id, name).then(app.bumpData, (e) => toast(e.message));
  };
  const remove = async () => {
    const ok = await confirmDialog({ title: `Delete the album “${album!.name}”?`, body: <p>Only the album goes. Its items stay in the library, and the files on your drive.</p>, confirm: "Delete album" });
    if (ok) api.deleteAlbum(id).then(() => (app.bumpData(), go("#/albums")), (e) => toast(e.message));
  };
  return (
    <MediaGrid
      title={
        <>
          <a href="#/albums" className="back" aria-label="Back to albums">
            <ArrowLeft size={18} />
          </a>
          {album?.name ?? "Album"}
        </>
      }
      query={q}
      actions={
        album && (
          <>
            <button className="icon-btn" onClick={rename} title="Rename album" aria-label="Rename album">
              <Pencil size={15} />
            </button>
            <button className="icon-btn" onClick={remove} title="Delete album (its items stay)" aria-label="Delete album">
              <Trash2 size={15} />
            </button>
          </>
        )
      }
      empty={hasQuery(app.query) ? <strong>No items in this album match the current search.</strong> : (
        <>
          <strong>This album is empty.</strong>
          <p>Select items anywhere and choose Album… to add them.</p>
        </>
      )}
    />
  );
}

export function PersonPage({ id }: { id: number }) {
  const app = useApp();
  const [p, setP] = useState<Person | null>(null);
  useEffect(() => {
    api.person(id).then(setP, () => setP(null));
  }, [id, app.dataVersion]);
  const q = useMemo(() => withFilter(app.query, { person_id: id }), [app.query, id]);
  return (
    <MediaGrid
      title={
        <>
          <a href="#/people" className="back" aria-label="Back to people">
            <ArrowLeft size={18} />
          </a>
          {p && <img src={faceUrl(p.face_id)} alt="" className={`title-face${app.blur ? " blurred" : ""}`} />}
          This person
        </>
      }
      query={q}
      actions={
        p && (
          <button className="btn" title="Search the whole library for this face. Finds weaker matches too." onClick={() => (app.setQuery({ mode: app.query.mode, face: p.face_id }), go("#/library"))}>
            <ScanFace size={15} /> Search this face
          </button>
        )
      }
      empty={<strong>No items of this person match the current search.</strong>}
    />
  );
}
