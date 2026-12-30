import { ScanFace } from "lucide-react";
import { useEffect, useState } from "react";
import { api, faceUrl, Person } from "../api";
import { toast } from "../components/Dialogs";
import { fmtCount, useApp } from "../store";

/** Who appears most: groups of faces, without names. */
export function PeoplePage() {
  const app = useApp();
  const [r, setR] = useState<{ items: Person[]; total: number; new: number; built: boolean } | null>(null);
  const running = app.status?.jobs.some((j) => j.kind === "people" && j.status === "running");
  useEffect(() => {
    api.people().then(setR, (e) => toast(e.message));
  }, [app.dataVersion]);
  const more = () => api.people(r!.items.length).then((n) => setR({ ...n, items: [...r!.items, ...n.items] }), (e) => toast(e.message));
  const find = () => api.findPeople().then(app.refreshStatus, (e) => toast(e.message));
  const button = (
    <button className="btn primary" onClick={find} disabled={running || app.status?.busy}>
      <ScanFace size={15} /> {running ? "Looking…" : r?.built ? "Update" : "Find people"}
    </button>
  );
  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>People</h1>
          <p className="muted">
            {r === null ? "Loading…" : !r.built ? "Who appears most in your library" : `${fmtCount(r.total)} ${r.total === 1 ? "person appears" : "people appear"} in more than one item`}
            {!!(r?.built && r.new) && ` · ${fmtCount(r.new)} new ${r.new === 1 ? "face" : "faces"} since the last look`}
          </p>
        </div>
        <div className="head-tools">{r?.built && button}</div>
      </header>
      <div className="grid-scroll">
        {r && !r.built && (
          <div className="empty">
            <strong>{r.new ? "Nobody has been looked for yet." : "No faces found yet."}</strong>
            <p>
              {r.new
                ? "Simillery can group the faces it found by person. It gives no names, and nothing leaves this computer."
                : "Faces are found while a folder is indexed. Come back when that is done."}
            </p>
            {!!r.new && <p>{button}</p>}
          </div>
        )}
        {r?.built && r.total === 0 && (
          <div className="empty">
            <strong>Nobody appears twice.</strong>
            <p>People show up here once they are in two items or more.</p>
          </div>
        )}
        <div className="people">
          {r?.items.map((p) => (
            <a key={p.id} href={`#/person/${p.id}`} aria-label={`Person in ${p.count} items`}>
              <span className="person-face">
                <img src={faceUrl(p.face_id)} alt="" loading="lazy" className={app.blur ? "blurred" : ""} />
              </span>
              <span className="muted small">{fmtCount(p.count)} items</span>
            </a>
          ))}
        </div>
        {!!r && r.items.length < r.total && (
          <div className="more">
            <button className="btn" onClick={more}>
              Show more
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
