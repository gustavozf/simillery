import { ArrowLeft } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, Gallery, Query } from "../api";
import { MediaGrid } from "../components/MediaGrid";
import { hasQuery, useApp } from "../store";

const withFilter = (q: Query, extra: Query["filters"]): Query => ({ ...q, filters: { ...(q.filters ?? {}), ...extra } });

export function LibraryPage() {
  const app = useApp();
  const searching = hasQuery(app.query);
  const q = app.query;
  const title = q.face ? "People with this face" : q.similar?.length ? "Similar items" : q.text ? `Results for “${q.text}”` : searching ? "Filtered library" : "Library";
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
