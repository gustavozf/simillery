"""Keeps what the user made for files that are not in the library now: removed by the user, or missing from the disk.

Only the database changes here. Originals are never touched.
"""
from __future__ import annotations

import json
import os
import time

from .config import discard
from . import media as M

CHUNK = 900


def online(path: str) -> bool:
    """Is a library folder there? An unplugged drive can leave its folder behind, empty."""
    try:
        with os.scandir(path) as it:
            return next(it, None) is not None
    except OSError:
        return False


class Shelf:
    def __init__(self, app):
        self.app = app

    # ------------------------------------------------------------ what the user made
    def user_data(self, ids: list[int]) -> dict[int, dict]:
        """media id -> {favorite, hidden, note, tags, albums}, only for items that have any of it."""
        db, out = self.app.db, {}
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i : i + CHUNK]
            marks = ",".join("?" * len(chunk))
            for r in db.q(f"SELECT id, favorite, hidden, note FROM media WHERE id IN ({marks}) AND (favorite=1 OR hidden=1 OR note != '')", chunk):
                out.setdefault(r["id"], {}).update({k: r[k] for k in ("favorite", "hidden", "note") if r[k]})
            for r in db.q(f"SELECT mt.media_id, t.name FROM media_tags mt JOIN tags t ON t.id=mt.tag_id WHERE mt.media_id IN ({marks})", chunk):
                out.setdefault(r["media_id"], {}).setdefault("tags", []).append(r["name"])
            for r in db.q(f"SELECT i.media_id, a.name FROM album_items i JOIN albums a ON a.id=i.album_id WHERE i.media_id IN ({marks})", chunk):
                out.setdefault(r["media_id"], {}).setdefault("albums", []).append(r["name"])
        return out

    def give(self, c, mid: int, data: dict) -> None:
        """Add shelved data to an item, keeping what the item already has."""
        if not data:
            return
        row = c.execute("SELECT note FROM media WHERE id=?", (mid,)).fetchone()
        if row is None:
            return
        note, extra = row["note"], data.get("note", "")
        if extra and extra not in note:
            note = f"{note}\n{extra}" if note else extra
        c.execute("UPDATE media SET favorite=max(favorite, ?), hidden=max(hidden, ?), note=? WHERE id=?",
                  (data.get("favorite", 0), data.get("hidden", 0), note, mid))
        for name in data.get("tags", []):
            c.execute("INSERT INTO tags(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,))
            c.execute("INSERT OR IGNORE INTO media_tags(media_id, tag_id) SELECT ?, id FROM tags WHERE name=?", (mid, name))
        for name in data.get("albums", []):
            c.execute("INSERT INTO albums(name, created_at) VALUES (?,?) ON CONFLICT(name) DO NOTHING", (name, time.time()))
            c.execute("INSERT OR IGNORE INTO album_items(album_id, media_id, at) SELECT id, ?, ? FROM albums WHERE name=?", (mid, time.time(), name))
        self.app.db.refresh_fts(c, [mid])

    @staticmethod
    def rename(c, field: str, old: str, new: str | None) -> None:
        """A tag or album was renamed or deleted (new=None): do the same for items that are not in the library now."""
        for r in c.execute("SELECT id, data FROM shelf WHERE data LIKE ?", (f'%"{field}"%',)).fetchall():
            data = json.loads(r["data"])
            names = data.get(field, [])
            if any(n.lower() == old.lower() for n in names):
                data[field] = sorted({n for n in (new if n.lower() == old.lower() else n for n in names) if n})
                c.execute("UPDATE shelf SET data=? WHERE id=?", (json.dumps(data), r["id"]))

    # ------------------------------------------------------------ putting away
    def put(self, ids: list[int], reason: str) -> list[int]:
        """Take items out of the library. 'removed' keeps an entry for each, 'missing' only where the user made something."""
        app, db, shelved = self.app, self.app.db, []
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i : i + CHUNK]
            data = self.user_data(chunk)
            rows = db.q(f"SELECT id, root_id, path, kind, size, mtime, fp FROM media WHERE id IN ({','.join('?' * len(chunk))})", chunk)
            thumbs = []
            with db.tx() as c:
                for r in rows:
                    if reason == "missing" and r["id"] not in data:
                        continue
                    sid = c.execute(
                        "INSERT INTO shelf(reason, root_id, path, kind, size, mtime, fp, data, at) VALUES (?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(path) DO UPDATE SET reason=excluded.reason, size=excluded.size, mtime=excluded.mtime, "
                        "fp=excluded.fp, data=excluded.data, at=excluded.at RETURNING id",
                        (reason, r["root_id"], r["path"], r["kind"], r["size"], r["mtime"], r["fp"], json.dumps(data.get(r["id"], {})), time.time()),
                    ).fetchone()[0]
                    shelved.append(sid)
                    thumbs.append((r["id"], sid))
            if reason == "removed":  # the list of removed items shows them
                for mid, sid in thumbs:
                    try:
                        os.replace(app.paths.thumb(mid), app.paths.shelf_thumb(sid))
                    except OSError:
                        pass
            app.indexer.remove_media([r["id"] for r in rows])
        return shelved

    def remove(self, ids: list[int]) -> list[int]:
        gids = set()
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i : i + CHUNK]
            gids |= {r[0] for r in self.app.db.q(f"SELECT DISTINCT gallery_id FROM media WHERE id IN ({','.join('?' * len(chunk))})", chunk)}
        out = self.put(ids, "removed")
        self.app.indexer.refresh_galleries(ids=[g for g in gids if g])
        return out

    # ------------------------------------------------------------ giving back
    def removed_paths(self, root_id: int) -> set[str]:
        return {r[0] for r in self.app.db.q("SELECT path FROM shelf WHERE reason='removed' AND root_id=?", (root_id,))}

    def claim(self, mid: int, path: str, size: int, mtime: float, fp: str | None) -> str | None:
        """A file is new in the library: does the shelf know it? Gives its data back, and returns why it was shelved."""
        db = self.app.db
        rows = db.q("SELECT s.*, r.path AS root FROM shelf s LEFT JOIN roots r ON r.id=s.root_id WHERE s.size=? OR s.path=? ORDER BY s.reason, s.id", (size, path))
        same = lambda r: r["fp"] == fp if r["fp"] and fp else abs(r["mtime"] - mtime) < 1e-3 and os.path.basename(r["path"]) == os.path.basename(path)
        for r in rows:  # 'missing' sorts before 'removed'
            if r["path"] == path and r["reason"] == "missing" or r["path"] != path and r["size"] == size and same(r):
                if r["reason"] == "removed" and (os.path.exists(r["path"]) or not (r["root"] and online(r["root"]))):
                    continue  # that one is still where it was: this file is another copy
                with db.tx() as c:
                    if c.execute("DELETE FROM shelf WHERE id=?", (r["id"],)).rowcount == 0:
                        continue
                    self.give(c, mid, json.loads(r["data"]))
                discard(self.app.paths.shelf_thumb(r["id"]))
                return r["reason"]
        return None

    def restore(self, ids: list[int] | None = None) -> dict:
        """Put removed items back in the library (all of them when ids is None) and index them again."""
        db, restored, missing = self.app.db, 0, 0
        if ids is None:
            ids = [r[0] for r in db.q("SELECT id FROM shelf WHERE reason='removed'")]
        galleries: set[int] = set()
        for sid in ids:
            r = db.one("SELECT * FROM shelf WHERE id=? AND reason='removed'", (sid,))
            if r is None:
                continue
            try:
                st = os.stat(r["path"])
            except OSError:
                missing += 1
                continue
            with db.tx() as c:
                mid, gid = self.app.indexer.insert_media(c, r["root_id"], r["path"], r["kind"], st.st_size, st.st_mtime)
                self.give(c, mid, json.loads(r["data"]))
                c.execute("DELETE FROM shelf WHERE id=?", (sid,))
            discard(self.app.paths.shelf_thumb(sid))
            galleries.add(gid)
            restored += 1
        if restored:
            self.app.indexer.refresh_galleries(ids=list(galleries))
            self.app.indexer.process()
        return {"restored": restored, "missing": missing}

    # ------------------------------------------------------------ backup
    def export(self) -> dict:
        db, items = self.app.db, []
        ids = [r[0] for r in db.q("SELECT id FROM media WHERE favorite=1 OR hidden=1 OR note != '' UNION SELECT media_id FROM media_tags UNION SELECT media_id FROM album_items")]
        data = self.user_data(ids)
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i : i + CHUNK]
            for r in db.q(f"SELECT id, path, kind, size, mtime, fp FROM media WHERE id IN ({','.join('?' * len(chunk))})", chunk):
                items.append({k: r[k] for k in ("path", "kind", "size", "mtime", "fp")} | data.get(r["id"], {}))
        for r in db.q("SELECT * FROM shelf WHERE data != '{}'"):
            items.append({k: r[k] for k in ("path", "kind", "size", "mtime", "fp")} | json.loads(r["data"]))
        searches = [{"name": r["name"], "query": json.loads(r["query"])} for r in db.q("SELECT name, query FROM searches ORDER BY name")]
        return {"app": "simillery", "version": 1, "made_at": time.time(), "items": items, "searches": searches}

    def import_(self, backup: dict) -> dict:
        """Add the marks of a backup to the library. Never takes anything away."""
        if not isinstance(backup, dict) or backup.get("app") != "simillery" or not isinstance(backup.get("items"), list):
            raise ValueError("This is not a Simillery backup")
        db, restored, waiting, given = self.app.db, 0, 0, []
        roots = [(r["id"], os.path.join(r["path"], "")) for r in db.q("SELECT id, path FROM roots")]
        for it in backup["items"]:
            path, size, mtime, fp = str(it["path"]), int(it["size"]), float(it["mtime"]), it.get("fp")
            data = _clean(it)
            row = db.one("SELECT id FROM media WHERE path=?", (path,)) or self._same_file(path, size, mtime, fp)
            if row:
                given.append((row["id"], data))
                restored += 1
            else:
                waiting += 1
                old = db.one("SELECT data FROM shelf WHERE path=?", (path,))
                with db.tx() as c:
                    if old:
                        have = json.loads(old["data"])
                        both = {k: v for k in ("tags", "albums") if (v := sorted({*have.get(k, []), *data.get(k, [])}))}
                        c.execute("UPDATE shelf SET data=? WHERE path=?", (json.dumps(data | have | both), path))
                    else:
                        root = next((i for i, p in roots if path.startswith(p)), None)
                        c.execute("INSERT INTO shelf(reason, root_id, path, kind, size, mtime, fp, data, at) VALUES ('missing',?,?,?,?,?,?,?,?)",
                                  (root, path, it.get("kind", "image"), size, mtime, fp, json.dumps(data), time.time()))
        for i in range(0, len(given), CHUNK):
            with db.tx() as c:
                for mid, data in given[i : i + CHUNK]:
                    self.give(c, mid, data)
        with db.tx() as c:
            for s in backup.get("searches") or []:
                c.execute("INSERT INTO searches(name, query) VALUES (?,?) ON CONFLICT(name) DO NOTHING", (str(s["name"])[:80], json.dumps(dict(s["query"]))))
        self.app.indexer.refresh_galleries()
        return {"restored": restored, "waiting": waiting}

    def _same_file(self, path: str, size: int, mtime: float, fp: str | None):
        rows = self.app.db.q("SELECT id, name, mtime, fp FROM media WHERE size=?", (size,))
        return next((r for r in rows if (r["fp"] == fp if r["fp"] and fp else abs(r["mtime"] - mtime) < 1e-3 and r["name"] == os.path.basename(path))), None)


def _clean(it: dict) -> dict:
    """Only known fields, in the expected types: the file may have been edited."""
    out: dict = {k: 1 for k in ("favorite", "hidden") if it.get(k)}
    if it.get("note"):
        out["note"] = str(it["note"])[:20000]
    for k in ("tags", "albums"):
        if isinstance(it.get(k), list) and (names := [t for t in (str(t).strip()[:80] for t in it[k]) if t]):
            out[k] = names
    return out
