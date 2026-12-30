import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { Album, api } from "../api";
import { askName, toast } from "../components/Dialogs";
import { fmtCount, go, useApp } from "../store";
import { Mosaic } from "./GalleriesPage";

export function AlbumsPage() {
  const app = useApp();
  const [items, setItems] = useState<Album[] | null>(null);
  useEffect(() => {
    api.albums().then(setItems, (e) => toast(e.message));
  }, [app.dataVersion]);
  const add = async () => {
    const name = await askName({ title: "New album", label: "Name", confirm: "Create" });
    if (name) api.addToAlbum(name).then((r) => go(`#/album/${r.id}`), (e) => toast(e.message));
  };
  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>Albums</h1>
          <p className="muted">{items === null ? "Loading…" : `${fmtCount(items.length)} ${items.length === 1 ? "album" : "albums"}`}</p>
        </div>
        <div className="head-tools">
          <button className="btn primary" onClick={add}>
            <Plus size={14} /> New album
          </button>
        </div>
      </header>
      <div className="grid-scroll">
        {items?.length === 0 && (
          <div className="empty">
            <strong>No albums yet.</strong>
            <p>Albums collect items from any folder. Select items in a grid and choose Album…, or use the Album button in the viewer. Your files stay where they are.</p>
          </div>
        )}
        <div className="card-grid">
          {items?.map((a) => (
            <a key={a.id} href={`#/album/${a.id}`} className="card">
              <Mosaic ids={a.cover_ids} blur={app.blur} />
              <div className="card-text">
                <strong className="ellipsis" title={a.name}>
                  {a.name}
                </strong>
                <span className="muted small">
                  {fmtCount(a.count)} {a.count === 1 ? "item" : "items"}
                </span>
              </div>
            </a>
          ))}
        </div>
      </div>
    </section>
  );
}
