import { Undo2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, Selection } from "../api";
import { fmtCount } from "../store";
import { openDialog, useEscape } from "./Dialogs";
import { TagInput } from "./TagInput";

type Change = { add_tags: string[]; remove_tags: string[] };

/** Add tags to, or remove them from, all selected items. Resolves with null when cancelled. */
export const editTags = (ids: number[]) => openDialog<Change | null>((done) => <TagDialog ids={ids} done={done} />);

function TagDialog({ ids, done }: { ids: number[]; done: (c: Change | null) => void }) {
  const [has, setHas] = useState<Selection["tags"] | null>(null);
  const [add, setAdd] = useState<string[]>([]);
  const [remove, setRemove] = useState<string[]>([]);
  useEffect(() => {
    api.selection(ids).then((s) => setHas(s.tags));
  }, [ids]);
  useEscape(() => done(null));
  return (
    <div className="drawer-backdrop center" onClick={(e) => e.target === e.currentTarget && done(null)}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label="Edit tags">
        <h2>
          Tags of {fmtCount(ids.length)} {ids.length === 1 ? "item" : "items"}
        </h2>
        <div className="dialog-body">
          <h3>Add to all</h3>
          <TagInput value={add} onChange={setAdd} autoFocus />
          {!!has?.length && (
            <>
              <h3>Already there</h3>
              <div className="pick-list tag-list">
                {has.map((t) => {
                  const out = remove.includes(t.name);
                  return (
                    <span key={t.name} className={`chip${out ? " struck" : ""}`}>
                      <span>{t.name}</span> <span className="muted">{t.count < ids.length ? fmtCount(t.count) : "all"}</span>
                      <button
                        aria-label={out ? `Keep tag ${t.name}` : `Remove tag ${t.name} from all`}
                        title={out ? "Keep" : "Remove from all"}
                        onClick={() => setRemove(out ? remove.filter((x) => x !== t.name) : [...remove, t.name])}
                      >
                        {out ? <Undo2 size={12} /> : <X size={12} />}
                      </button>
                    </span>
                  );
                })}
              </div>
            </>
          )}
        </div>
        <div className="row-actions end">
          <button className="btn" onClick={() => done(null)}>
            Cancel
          </button>
          <button className="btn primary" onClick={() => done({ add_tags: add, remove_tags: remove })}>
            Apply
          </button>
        </div>
      </div>
    </div>
  );
}
