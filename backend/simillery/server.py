"""HTTP API (FastAPI) plus the built UI. Binds to 127.0.0.1 only."""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import discard
from .app import App
from .media import NOT_FOR_BROWSERS
from .search import under
from .shelf import online
from .vectors import FACES

OPEN_PATHS = {"/api/health", "/api/auth/login", "/api/auth/state", "/api/auth/unlock"}
TOKEN_COOKIE = "sg_token"


def static_dir() -> str | None:
    """The built UI (frontend/dist), served at / so the app runs in a browser."""
    d = os.environ.get("SG_STATIC") or str(Path(__file__).resolve().parents[2] / "frontend" / "dist")
    return d if os.path.isdir(d) else None


def inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(os.path.join(folder, ""))


def create_app(app: App | None = None, token: str | None = None) -> FastAPI:
    sg = app or App()
    token = token if token is not None else os.environ.get("SG_TOKEN", "")
    @asynccontextmanager
    async def lifespan(_):
        yield
        sg.playable.close()
        if sg.downloads:
            sg.downloads.close()
        sg.vectors.close()

    api = FastAPI(title="Simillery", docs_url=None, redoc_url=None, lifespan=lifespan)
    api.state.sg = sg

    @api.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and request.method != "OPTIONS":
            # token (from the start-up link, kept as a SameSite cookie): stops other web pages and local programs using the API
            given = request.headers.get("x-sg-token") or request.query_params.get("token") or request.cookies.get(TOKEN_COOKIE) or ""
            if token and path not in ("/api/auth/login", "/api/health") and not hmac.compare_digest(given, token):
                return JSONResponse({"detail": "bad token"}, status_code=401)
            if sg.pin_required and path not in OPEN_PATHS:
                sess = request.headers.get("x-sg-session") or request.query_params.get("session")
                if sess not in sg.sessions:
                    return JSONResponse({"detail": "locked"}, status_code=423)
        return await call_next(request)

    def media_row(mid: int):
        row = sg.db.one("SELECT * FROM media WHERE id=?", (mid,))
        if row is None:
            raise HTTPException(404, "media not found")
        return row

    def vector_error(e: Exception) -> Exception:
        if isinstance(e, LookupError) and not isinstance(e, KeyError):
            return HTTPException(410, str(e))
        if not sg.vectors.healthy():
            return HTTPException(503, sg.vectors.error)
        if "timed out" in str(e):
            return HTTPException(504, "The vector database took too long to answer. It is probably busy (indexing, or reading from a slow disk). Try again in a moment.")
        return e

    # ------------------------------------------------------------ auth & status
    @api.get("/api/health")
    def health():
        return {"ok": True, "app": "simillery", "version": "0.2.0"}

    @api.get("/api/auth/login")
    def login(token_: str = Query("", alias="token")):
        """Browser mode: trade the start-up link's token for a SameSite=Strict cookie, then open the app."""
        if token and not hmac.compare_digest(token_, token):
            return HTMLResponse("<p>This link is out of date. Start Simillery again: that opens a new one.</p>", status_code=401)
        r = RedirectResponse("/", status_code=303)
        r.set_cookie(TOKEN_COOKIE, token, httponly=True, samesite="strict", max_age=400 * 86400)
        return r

    @api.get("/api/auth/state")
    def auth_state(request: Request):
        sess = request.headers.get("x-sg-session") or request.query_params.get("session")
        return {"pin_required": sg.pin_required, "unlocked": (not sg.pin_required) or sess in sg.sessions}

    @api.post("/api/auth/unlock")
    def unlock(body: dict = Body(...)):
        if not sg.pin_required:
            return {"session": sg.new_session()}
        time.sleep(0.4)  # slows guessing
        if not sg.check_pin(str(body.get("pin", ""))):
            raise HTTPException(403, "Wrong PIN")
        return {"session": sg.new_session()}

    @api.post("/api/auth/lock")
    def lock():
        sg.sessions.clear()  # every open tab
        return {"ok": True}

    @api.post("/api/auth/pin")
    def set_pin(body: dict = Body(...)):
        new = str(body.get("new", ""))
        if sg.pin_required and not sg.check_pin(str(body.get("current", ""))):
            raise HTTPException(403, "Current PIN is wrong")
        if new and (len(new) < 4 or len(new) > 64):
            raise HTTPException(400, "PIN must be 4 to 64 characters")
        sg.set_pin(new)
        sg.sessions.clear()
        return {"pin_required": sg.pin_required, "session": sg.new_session()}

    @api.get("/api/status")
    def status():
        c = sg.db.one(
            """SELECT count(*) AS media,
                      sum(thumb_ok = 0) AS pending_thumbs,
                      sum(embed_ok = 0) AS pending_embed,
                      sum(faces_ok = 0) AS pending_faces,
                      sum(face_count) AS faces,
                      sum(thumb_ok = -1 OR embed_ok = -1 OR faces_ok = -1) AS failed
               FROM media"""
        )
        return {
            "vectors": sg.vectors.status(),
            "jobs": sg.jobs.list(),
            "busy": sg.indexer.busy or bool(sg.jobs.running()),
            "counts": {k: (c[k] or 0) for k in c.keys()} | {"galleries": sg.db.one("SELECT count(*) FROM galleries")[0],
                                                             "roots": sg.db.one("SELECT count(*) FROM roots")[0]},
        }

    @api.post("/api/vectors/start")
    def vectors_start():
        sg.vectors.start_docker()
        return sg.vectors.status()

    @api.get("/api/hardware")
    def hw():
        return {**sg.hardware, "faces_on": sg.faces.running_on}

    @api.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: int):
        return {"ok": sg.jobs.cancel(job_id)}

    # ------------------------------------------------------------ settings
    @api.get("/api/settings")
    def get_settings():
        return sg.settings.public() | {"data_dir": str(sg.paths.data)}

    @api.put("/api/settings")
    def put_settings(body: dict = Body(...)):
        body = {k: v for k, v in body.items() if k not in ("pin_hash", "pin_salt", "data_dir")}
        model, pre = body.pop("clip_model", None), body.pop("clip_pretrained", None)
        if model and (model != sg.settings.get("clip_model") or (pre and pre != sg.settings.get("clip_pretrained"))):
            sg.change_clip_model(model, pre or sg.settings.get("clip_pretrained"))
        sg.settings.update(body)
        return get_settings()

    # ------------------------------------------------------------ library folders
    @api.get("/api/roots")
    def roots():
        return [dict(r) | {"count": (n := sg.db.one("SELECT count(*) FROM media WHERE root_id=?", (r["id"],))[0]),
                           "exists": online(r["path"]) or (os.path.isdir(r["path"]) and not n),
                           "more": sg.db.one("SELECT 1 FROM galleries WHERE count > 0 AND path >= ? AND path < ? LIMIT 1", under(r["path"])) is not None}
                for r in sg.db.q("SELECT * FROM roots ORDER BY path")]

    @api.post("/api/roots")
    def add_root(body: dict = Body(...)):
        path = os.path.abspath(os.path.expanduser(str(body.get("path", "")).strip()))
        if not os.path.isdir(path):
            raise HTTPException(400, "That folder does not exist")
        if any(inside(path, r["path"]) for r in sg.db.q("SELECT path FROM excluded")):
            raise HTTPException(400, "That folder is left out of the library. Include it again in Settings")
        for r in sg.db.q("SELECT path FROM roots"):
            if path == r["path"] or path.startswith(os.path.join(r["path"], "")):
                raise HTTPException(400, "That folder is already in the library")
        rid = sg.ensure_root(path)
        # a new parent folder absorbs roots inside it
        children = [r["id"] for r in sg.db.q("SELECT id, path FROM roots WHERE id != ?", (rid,)) if r["path"].startswith(os.path.join(path, ""))]
        if children:
            marks = ",".join("?" * len(children))
            with sg.db.tx() as c:
                c.execute(f"UPDATE media SET root_id=? WHERE root_id IN ({marks})", [rid, *children])
                c.execute(f"UPDATE galleries SET root_id=? WHERE root_id IN ({marks})", [rid, *children])
                c.execute(f"UPDATE shelf SET root_id=? WHERE root_id IN ({marks})", [rid, *children])
                c.execute(f"DELETE FROM roots WHERE id IN ({marks})", children)
        if body.get("scan", True):
            sg.indexer.rescan([rid])
        return {"id": rid}

    # folders inside the library that are left out
    @api.get("/api/excluded")
    def excluded():
        return [r[0] for r in sg.db.q("SELECT path FROM excluded ORDER BY path")]

    @api.post("/api/excluded")
    def exclude(body: dict = Body(...)):
        path = os.path.abspath(str(body.get("path", "")))
        if not any(inside(path, r["path"]) and path != r["path"] for r in sg.db.q("SELECT path FROM roots")):
            raise HTTPException(400, "Choose a folder inside one of your library folders")
        if sg.indexer.busy:
            raise HTTPException(409, "Wait until indexing has finished")
        with sg.db.tx() as c:
            c.execute("DELETE FROM excluded WHERE path >= ? AND path < ?", under(path))
            c.execute("INSERT OR IGNORE INTO excluded(path) VALUES (?)", (path,))

        def leave_out(job):
            ids = [r[0] for r in sg.db.q("SELECT id FROM media WHERE path >= ? AND path < ?", under(path))]
            sg.shelf.put(ids, "missing")  # what the user made comes back with the folder
            sg.indexer.refresh_galleries()
            job.done = len(ids)

        sg.run_job("exclude", f"Leaving out {os.path.basename(path)}", leave_out)
        return {"ok": True}

    @api.post("/api/excluded/include")
    def include(body: dict = Body(...)):
        path = str(body.get("path", ""))
        if sg.jobs.running("exclude"):
            raise HTTPException(409, "Wait until the folder has been left out")
        with sg.db.tx() as c:
            c.execute("DELETE FROM excluded WHERE path=?", (path,))
        if root := next((r["id"] for r in sg.db.q("SELECT id, path FROM roots") if inside(path, r["path"])), None):
            sg.indexer.rescan([root], subpath=path)
        return {"ok": True}

    @api.put("/api/roots/{rid}")
    def relocate_root(rid: int, body: dict = Body(...)):
        """The folder is somewhere else now (other drive letter, renamed drive): same entries, new place."""
        old = sg.db.one("SELECT path FROM roots WHERE id=?", (rid,))
        if old is None:
            raise HTTPException(404)
        path = os.path.abspath(os.path.expanduser(str(body.get("path", "")).strip()))
        if not online(path):
            raise HTTPException(400, "That folder does not exist or is empty")
        if any(inside(path, r["path"]) or inside(r["path"], path) for r in sg.db.q("SELECT path FROM roots WHERE id != ?", (rid,))):
            raise HTTPException(400, "That folder is already in the library")
        if sg.indexer.busy:
            raise HTTPException(409, "Wait until indexing has finished")
        cut = len(old["path"].rstrip(os.sep)) + 1
        new = path.rstrip(os.sep)
        with sg.db.tx() as c:
            # two steps, so that a new place inside the old one cannot collide with paths still to be changed
            for table, cols in (("media", ["path"]), ("shelf", ["path"]), ("galleries", ["path", "parent"])):
                for col in cols:
                    c.execute(f"UPDATE {table} SET {col} = char(0) || substr({col}, ?) WHERE root_id=? AND length({col}) >= ?", (cut, rid, cut - 1))
                    c.execute(f"UPDATE {table} SET {col} = ? || substr({col}, 2) WHERE root_id=? AND substr({col}, 1, 1) = char(0)", (new, rid))
            c.execute("UPDATE galleries SET name=?, parent=? WHERE root_id=? AND path=?", (os.path.basename(new) or new, os.path.dirname(new), rid, new))
            c.execute("UPDATE roots SET path=? WHERE id=?", (path, rid))
            for (ex,) in c.execute("SELECT path FROM excluded").fetchall():
                if inside(ex, old["path"]):
                    c.execute("UPDATE excluded SET path=? WHERE path=?", (new + ex[cut - 1 :], ex))
            for s in c.execute("SELECT id, query FROM searches").fetchall():
                q = json.loads(s["query"])
                if (folder := (q.get("filters") or {}).get("folder")) and inside(folder, old["path"]):
                    q["filters"]["folder"] = new + folder[cut - 1 :]
                    c.execute("UPDATE searches SET query=? WHERE id=?", (json.dumps(q), s["id"]))
            sg.db.refresh_fts(c, [r[0] for r in c.execute("SELECT id FROM media WHERE root_id=?", (rid,))])
        sg.indexer.rescan([rid])
        return {"ok": True}

    @api.delete("/api/roots/{rid}")
    def remove_root(rid: int):
        """Removes the folder from the library index. Never touches the files."""
        ids = [r[0] for r in sg.db.q("SELECT id FROM media WHERE root_id=?", (rid,))]
        sg.indexer.remove_media(ids)
        for r in sg.db.q("SELECT id FROM shelf WHERE root_id=?", (rid,)):
            discard(sg.paths.shelf_thumb(r["id"]))
        with sg.db.tx() as c:
            if r := c.execute("SELECT path FROM roots WHERE id=?", (rid,)).fetchone():
                c.execute("DELETE FROM excluded WHERE path >= ? AND path < ?", under(r["path"]))
            c.execute("DELETE FROM galleries WHERE root_id=?", (rid,))
            c.execute("DELETE FROM roots WHERE id=?", (rid,))
        return {"ok": True}

    @api.post("/api/rescan")
    def rescan(body: dict = Body(default={})):
        sg.indexer.rescan(body.get("root_ids") or None)
        return {"ok": True}

    @api.get("/api/fs/list")
    def fs_list(path: str = ""):
        """Folder browser for 'Add folder' in browser mode: subfolders only, hidden ones skipped."""
        home = str(Path.home())
        places = [{"name": "Home", "path": home}]
        for name in ("Pictures", "Movies", "Videos", "Downloads", "Desktop"):
            if os.path.isdir(os.path.join(home, name)):
                places.append({"name": name, "path": os.path.join(home, name)})
        if sys.platform == "darwin" and os.path.isdir("/Volumes"):
            places += [{"name": v, "path": f"/Volumes/{v}"} for v in sorted(os.listdir("/Volumes")) if not v.startswith(".")]
        elif os.name == "nt":
            places += [{"name": f"{d}:", "path": f"{d}:\\"} for d in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(f"{d}:\\")]
        else:
            places += [{"name": m, "path": m} for m in ("/media", "/mnt") if os.path.isdir(m)]
        p = os.path.abspath(os.path.expanduser(path or home))
        if not os.path.isdir(p):
            raise HTTPException(400, "That folder does not exist")
        try:
            names = sorted((e.name for e in os.scandir(p) if not e.name.startswith(".") and e.is_dir(follow_symlinks=True)), key=str.lower)
        except PermissionError:
            names = []
        parent = os.path.dirname(p)
        return {"path": p, "parent": parent if parent != p else None, "dirs": [{"name": n, "path": os.path.join(p, n)} for n in names], "places": places}

    @api.post("/api/fs/check")
    def fs_check(body: dict = Body(...)):
        p = os.path.abspath(os.path.expanduser(str(body.get("path", ""))))
        return {"path": p, "is_dir": os.path.isdir(p)}

    # ------------------------------------------------------------ browse & search
    @api.get("/api/galleries")
    def galleries(q: str = "", sort: str = "name", offset: int = 0, limit: int = 200, root_id: int | None = None, reverse: bool = False):
        order = {"name": "name COLLATE NOCASE ASC", "count": "count DESC", "recent": "mtime DESC"}.get(sort, "name COLLATE NOCASE ASC")
        if reverse:
            order = order[:-4] + " DESC" if order.endswith(" ASC") else order[:-5] + " ASC"
        where, args = ["count > 0"], []
        if q.strip():
            where.append("path LIKE ?")
            args.append(f"%{q.strip()}%")
        if root_id:
            where.append("root_id = ?")
            args.append(root_id)
        w = " AND ".join(where)
        total = sg.db.one(f"SELECT count(*) FROM galleries WHERE {w}", args)[0]
        rows = sg.db.q(f"SELECT * FROM galleries WHERE {w} ORDER BY {order}, id LIMIT ? OFFSET ?", args + [min(limit, 1000), offset])
        return {"items": [dict(r) | {"cover_ids": json.loads(r["cover_ids"])} for r in rows], "total": total}

    @api.get("/api/galleries/{gid}")
    def gallery(gid: int):
        r = sg.db.one("SELECT * FROM galleries WHERE id=?", (gid,))
        if r is None:
            raise HTTPException(404)
        return dict(r) | {"cover_ids": json.loads(r["cover_ids"])}

    @api.post("/api/search")
    def search(body: dict = Body(...)):
        try:
            return sg.searcher.search(body)
        except Exception as e:  # vector store down: browsing still works, vector queries explain why not
            raise vector_error(e) from e

    @api.post("/api/probe")
    async def probe(request: Request):
        """An image from outside the library to search with (the file is the request body)."""
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > 100_000_000:
                raise HTTPException(413, "This image is too big")
        try:
            return await run_in_threadpool(sg.probes.add, bytes(data))
        except (OSError, ValueError) as e:
            raise HTTPException(400, "This file is not an image that can be read") from e

    @api.get("/api/probe/{key}")
    def probe_image(key: str, face: int | None = None):
        try:
            p = sg.probes.get(key)
            return Response(p.thumb if face is None else p.faces[face][1], media_type="image/webp")
        except LookupError as e:
            raise HTTPException(404) from e

    @api.post("/api/search/ids")
    def search_ids(body: dict = Body(...)):
        try:
            return {"ids": sg.searcher.ids(body)}
        except Exception as e:
            raise vector_error(e) from e

    @api.post("/api/timeline")
    def timeline(body: dict = Body(...)):
        try:
            return sg.searcher.timeline(body)
        except Exception as e:
            raise vector_error(e) from e

    @api.get("/api/folders")
    def folders(path: str):
        """Subfolders of a library folder that hold media, with the number of items at any depth."""
        out: dict[str, dict] = {}
        cut = len(os.path.join(path, ""))
        for r in sg.db.q("SELECT path, count FROM galleries WHERE count > 0 AND path >= ? AND path < ?", under(path)):
            name, _, rest = r["path"][cut:].partition(os.sep)
            d = out.setdefault(name, {"name": name, "path": os.path.join(path, name), "count": 0, "more": False})
            d["count"] += r["count"]
            d["more"] |= bool(rest)
        return sorted(out.values(), key=lambda d: d["name"].lower())

    # ------------------------------------------------------------ people
    @api.get("/api/people")
    def people(offset: int = 0, limit: int = 200):
        return sg.people.list(offset, min(limit, 1000))

    @api.get("/api/people/{pid}")
    def person(pid: int):
        if not (found := sg.people.list(only=pid)["items"]):
            raise HTTPException(404)
        return found[0]

    @api.post("/api/people/find")
    def people_find():
        sg.run_job("people", "Finding people", sg.people.build)
        return {"ok": True}

    # ------------------------------------------------------------ albums
    def name_of(body: dict, key: str = "name") -> str:
        if not (name := str(body.get(key, "")).strip()[:80]):
            raise HTTPException(400, "Give it a name")
        return name

    @api.get("/api/albums")
    def albums():
        rows = sg.db.q("SELECT a.id, a.name, (SELECT count(*) FROM album_items i JOIN media m ON m.id=i.media_id WHERE i.album_id=a.id AND m.hidden=0) AS count, "
                       "(SELECT json_group_array(id) FROM (SELECT m.id FROM album_items i JOIN media m ON m.id=i.media_id "
                       " WHERE i.album_id=a.id AND m.hidden=0 ORDER BY i.at DESC, m.id LIMIT 12)) AS cover_ids FROM albums a ORDER BY a.name")
        return [dict(r) | {"cover_ids": json.loads(r["cover_ids"])} for r in rows]

    @api.post("/api/albums")
    def album_add(body: dict = Body(...)):
        """Put items in an album; an album of that name is made if there is none."""
        name, ids = name_of(body), [int(i) for i in body.get("ids", [])]
        with sg.db.tx() as c:
            c.execute("INSERT INTO albums(name, created_at) VALUES (?,?) ON CONFLICT(name) DO NOTHING", (name, time.time()))
            aid = c.execute("SELECT id FROM albums WHERE name=?", (name,)).fetchone()[0]
            before = c.execute("SELECT total_changes()").fetchone()[0]
            c.executemany("INSERT OR IGNORE INTO album_items(album_id, media_id, at) SELECT ?, id, ? FROM media WHERE id=?", [(aid, time.time(), i) for i in ids])
            added = c.execute("SELECT total_changes()").fetchone()[0] - before
        return {"id": aid, "added": added}

    @api.put("/api/albums/{aid}")
    def album_rename(aid: int, body: dict = Body(...)):
        name, r = name_of(body), sg.db.one("SELECT name FROM albums WHERE id=?", (aid,))
        if r is None:
            raise HTTPException(404)
        if sg.db.one("SELECT 1 FROM albums WHERE name=? AND id!=?", (name, aid)):
            raise HTTPException(400, "There is an album with that name already")
        with sg.db.tx() as c:
            c.execute("UPDATE albums SET name=? WHERE id=?", (name, aid))
            sg.shelf.rename(c, "albums", r["name"], name)
        return {"ok": True}

    @api.delete("/api/albums/{aid}")
    def album_delete(aid: int):
        """The album goes, its items stay in the library."""
        if r := sg.db.one("SELECT name FROM albums WHERE id=?", (aid,)):
            with sg.db.tx() as c:
                c.execute("DELETE FROM albums WHERE id=?", (aid,))
                sg.shelf.rename(c, "albums", r["name"], None)
        return {"ok": True}

    @api.post("/api/albums/{aid}/remove")
    def album_take_out(aid: int, body: dict = Body(...)):
        with sg.db.tx() as c:
            c.executemany("DELETE FROM album_items WHERE album_id=? AND media_id=?", [(aid, int(i)) for i in body.get("ids", [])])
        return {"ok": True}

    # ------------------------------------------------------------ saved searches
    @api.get("/api/searches")
    def searches():
        return [dict(r) | {"query": json.loads(r["query"])} for r in sg.db.q("SELECT * FROM searches ORDER BY name")]

    @api.post("/api/searches")
    def search_save(body: dict = Body(...)):
        if not isinstance(body.get("query"), dict):
            raise HTTPException(400, "Nothing to save")
        with sg.db.tx() as c:
            c.execute("INSERT INTO searches(name, query) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET query=excluded.query", (name_of(body), json.dumps(body["query"])))
        return {"ok": True}

    @api.delete("/api/searches/{sid}")
    def search_delete(sid: int):
        with sg.db.tx() as c:
            c.execute("DELETE FROM searches WHERE id=?", (sid,))
        return {"ok": True}

    # ------------------------------------------------------------ tags
    def change_tag(old: str, new: str | None) -> None:
        """Rename a tag (merging it into `new` if that exists) or delete it (new=None)."""
        r = sg.db.one("SELECT id FROM tags WHERE name=?", (old,))
        if r is None:
            raise HTTPException(404, "There is no such tag")
        with sg.db.tx() as c:
            ids = [x[0] for x in c.execute("SELECT media_id FROM media_tags WHERE tag_id=?", (r["id"],))]
            other = c.execute("SELECT id FROM tags WHERE name=? AND id!=?", (new, r["id"])).fetchone() if new else None
            if new and not other:
                c.execute("UPDATE tags SET name=? WHERE id=?", (new, r["id"]))
            else:
                if other:
                    c.execute("INSERT OR IGNORE INTO media_tags(media_id, tag_id) SELECT media_id, ? FROM media_tags WHERE tag_id=?", (other["id"], r["id"]))
                c.execute("DELETE FROM tags WHERE id=?", (r["id"],))
            sg.db.refresh_fts(c, ids)
            sg.shelf.rename(c, "tags", old, new)
            for s in c.execute("SELECT id, query FROM searches WHERE query LIKE '%\"tags\"%'").fetchall():
                q = json.loads(s["query"])
                tags = (q.get("filters") or {}).get("tags") or []
                if new and any(t.lower() == old.lower() for t in tags):
                    q["filters"]["tags"] = [new if t.lower() == old.lower() else t for t in tags]
                    c.execute("UPDATE searches SET query=? WHERE id=?", (json.dumps(q), s["id"]))

    @api.post("/api/tags/rename")
    def tag_rename(body: dict = Body(...)):
        change_tag(name_of(body), name_of(body, "new"))
        return {"ok": True}

    @api.post("/api/tags/delete")
    def tag_delete(body: dict = Body(...)):
        change_tag(name_of(body), None)
        return {"ok": True}

    @api.get("/api/tags")
    def tags():
        return [dict(r) for r in sg.db.q(
            "SELECT t.name, count(mt.media_id) AS count FROM tags t LEFT JOIN media_tags mt ON mt.tag_id=t.id "
            "GROUP BY t.id HAVING count > 0 ORDER BY count DESC, t.name LIMIT 2000")]

    @api.get("/api/cameras")
    def cameras():
        return [dict(r) for r in sg.db.q(
            "SELECT camera AS name, count(*) AS count FROM media WHERE camera IS NOT NULL GROUP BY camera ORDER BY count DESC LIMIT 500")]

    # ------------------------------------------------------------ one item
    @api.get("/api/media/{mid}")
    def media_detail(mid: int):
        r = media_row(mid)
        d = dict(r) | {"available": os.path.isfile(r["path"]),
                       "playable": r["kind"] == "video" and sg.playable.file(mid, r["mtime"]).exists()}
        d.pop("phash")  # too big a number for JavaScript
        d["tags"] = [t[0] for t in sg.db.q("SELECT t.name FROM media_tags mt JOIN tags t ON t.id=mt.tag_id WHERE mt.media_id=? ORDER BY t.name", (mid,))]
        d["faces"] = [dict(f) for f in sg.db.q("SELECT id, x, y, w, h, score, age, gender, frame FROM faces WHERE media_id=? ORDER BY x", (mid,))]
        g = sg.db.one("SELECT id, name, path FROM galleries WHERE id=?", (r["gallery_id"],)) if r["gallery_id"] else None
        d["gallery"] = dict(g) if g else None
        d["albums"] = [dict(a) for a in sg.db.q("SELECT a.id, a.name FROM album_items i JOIN albums a ON a.id=i.album_id WHERE i.media_id=? ORDER BY a.name", (mid,))]
        d["cluster_id"] = (sg.db.one("SELECT cluster_id FROM cluster_members WHERE media_id=?", (mid,)) or [None])[0]
        return d

    @api.patch("/api/media/{mid}")
    def media_patch(mid: int, body: dict = Body(...)):
        media_row(mid)
        sets, args = [], []
        for k in ("favorite", "hidden"):
            if k in body:
                sets.append(f"{k}=?")
                args.append(1 if body[k] else 0)
        if "note" in body:
            sets.append("note=?")
            args.append(str(body["note"])[:20000])
        if sets:
            with sg.db.tx() as c:
                c.execute(f"UPDATE media SET {', '.join(sets)} WHERE id=?", args + [mid])
                if "note" in body:
                    sg.db.refresh_fts(c, [mid])
            if "hidden" in body:
                sg.indexer.refresh_galleries()
        return media_detail(mid)

    @api.put("/api/media/{mid}/tags")
    def media_tags(mid: int, body: dict = Body(...)):
        media_row(mid)
        names = sorted({str(t).strip()[:80] for t in body.get("tags", []) if str(t).strip()})
        with sg.db.tx() as c:
            c.execute("DELETE FROM media_tags WHERE media_id=?", (mid,))
            for n in names:
                c.execute("INSERT INTO tags(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (n,))
                c.execute("INSERT OR IGNORE INTO media_tags(media_id, tag_id) SELECT ?, id FROM tags WHERE name=?", (mid, n))
            sg.db.refresh_fts(c, [mid])
        return {"tags": names}

    @api.post("/api/media/bulk")
    def media_bulk(body: dict = Body(...)):
        ids = [int(i) for i in body.get("ids", [])]
        if not ids:
            return {"ok": True}
        with sg.db.tx() as c:
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                marks = ",".join("?" * len(chunk))
                for k in ("favorite", "hidden"):
                    if k in body:
                        c.execute(f"UPDATE media SET {k}=? WHERE id IN ({marks})", [1 if body[k] else 0, *chunk])
                for n in body.get("add_tags", []):
                    n = str(n).strip()[:80]
                    if not n:
                        continue
                    c.execute("INSERT INTO tags(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (n,))
                    tid = c.execute("SELECT id FROM tags WHERE name=?", (n,)).fetchone()[0]
                    c.executemany("INSERT OR IGNORE INTO media_tags(media_id, tag_id) VALUES (?,?)", [(m, tid) for m in chunk])
                for n in body.get("remove_tags", []):
                    c.execute(f"DELETE FROM media_tags WHERE tag_id=(SELECT id FROM tags WHERE name=?) AND media_id IN ({marks})", [n, *chunk])
                if body.get("add_tags") or body.get("remove_tags"):
                    sg.db.refresh_fts(c, chunk)
        if "hidden" in body:
            sg.indexer.refresh_galleries()
        return {"ok": True}

    @api.post("/api/media/summary")
    def media_summary(body: dict = Body(...)):
        """What a selection has in common: how many are favorites or hidden, and which tags they carry."""
        ids, out, tags = [int(i) for i in body.get("ids", [])], {"favorite": 0, "hidden": 0}, {}
        for i in range(0, len(ids), 900):
            chunk = ids[i : i + 900]
            marks = ",".join("?" * len(chunk))
            r = sg.db.one(f"SELECT COALESCE(sum(favorite), 0) AS f, COALESCE(sum(hidden), 0) AS h FROM media WHERE id IN ({marks})", chunk)
            out["favorite"] += r["f"]
            out["hidden"] += r["h"]
            for t in sg.db.q(f"SELECT t.name, count(*) AS n FROM media_tags mt JOIN tags t ON t.id=mt.tag_id WHERE mt.media_id IN ({marks}) GROUP BY t.id", chunk):
                tags[t["name"]] = tags.get(t["name"], 0) + t["n"]
        return out | {"tags": [{"name": k, "count": v} for k, v in sorted(tags.items(), key=lambda x: (-x[1], x[0]))]}

    @api.get("/api/problems")
    def problems(offset: int = 0, limit: int = 200):
        bad = "thumb_ok = -1 OR embed_ok = -1 OR faces_ok = -1"
        return {"items": [dict(r) for r in sg.db.q(f"SELECT id, name, path, kind, thumb_ok, error FROM media WHERE {bad} ORDER BY id LIMIT ? OFFSET ?", (min(limit, 1000), offset))],
                "total": sg.db.one(f"SELECT count(*) FROM media WHERE {bad}")[0]}

    @api.post("/api/problems/retry")
    def problems_retry(body: dict = Body(default={})):
        ids = [int(i) for i in body["ids"]] if "ids" in body else [r[0] for r in sg.db.q("SELECT id FROM media WHERE thumb_ok = -1 OR embed_ok = -1 OR faces_ok = -1")]
        with sg.db.tx() as c:
            c.executemany("UPDATE media SET thumb_ok=max(thumb_ok, 0), embed_ok=max(embed_ok, 0), faces_ok=max(faces_ok, 0), error=NULL WHERE id=?", [(i,) for i in ids])
        sg.indexer.process()
        return {"ok": True}

    @api.get("/api/backup")
    def backup():
        name = time.strftime("simillery-backup-%Y-%m-%d.json")
        return JSONResponse(sg.shelf.export(), headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @api.post("/api/backup/restore")
    def backup_restore(body: dict = Body(...)):
        try:
            return sg.shelf.import_(body)
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(400, str(e) if type(e) is ValueError else "This backup file is damaged") from e

    @api.get("/api/media/{mid}/thumb")
    def thumb(mid: int):
        p = sg.paths.thumb(mid)
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    @api.get("/api/media/{mid}/preview")
    def preview(mid: int):
        p = sg.paths.thumb(mid).with_name(f"{mid}_p.webp")
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    @api.get("/api/media/{mid}/file")
    def original(mid: int):
        r = media_row(mid)
        if not os.path.isfile(r["path"]):
            raise HTTPException(404, "file is missing; rescan the folder")
        mime = mimetypes.guess_type(r["path"])[0] or "application/octet-stream"
        if Path(r["path"]).suffix.lower() in NOT_FOR_BROWSERS:
            return large(mid)  # browsers cannot show these: serve a converted preview
        return FileResponse(r["path"], media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/api/media/{mid}/playable")
    def playable_status(mid: int):
        r = media_row(mid)
        return sg.playable.status(mid, r["mtime"])

    @api.post("/api/media/{mid}/playable")
    def playable_start(mid: int):
        r = media_row(mid)
        if r["kind"] != "video" or not os.path.isfile(r["path"]):
            raise HTTPException(404, "The original isn't reachable. Is its drive connected?")
        sg.playable.start(mid, r["mtime"], r["path"], r["duration"])
        return sg.playable.status(mid, r["mtime"])

    @api.delete("/api/media/{mid}/playable")
    def playable_stop(mid: int):
        sg.playable.stop(mid, media_row(mid)["mtime"])
        return {"ok": True}

    @api.get("/api/media/{mid}/playable.mp4")
    def playable_file(mid: int):
        p = sg.playable.file(mid, media_row(mid)["mtime"])
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/api/media/{mid}/large")
    def large(mid: int):
        """Large JPEG preview for formats the browser cannot display."""
        from io import BytesIO

        from .media import open_image

        r = media_row(mid)
        im = open_image(r["path"], 2560)
        buf = BytesIO()
        im.save(buf, "JPEG", quality=90)
        return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/api/faces/{fid}/crop")
    def face_crop(fid: int):
        p = sg.paths.face_crop(fid)
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    @api.get("/api/faces/{fid}/similar")
    def similar_faces(fid: int, limit: int = 6, min_score: float | None = None):
        """Closest other faces (any media that is not hidden), each with the media it is in."""
        limit = max(1, min(limit, 100))
        fv = sg.vectors.get(FACES, [fid]).get(fid)
        if fv is None:
            return []
        hits = [(i, s) for i, s, _ in sg.vectors.search(FACES, fv, limit * 2 + 1) if i != fid and (min_score is None or s >= min_score)]
        if not hits:
            return []
        marks = ",".join("?" * len(hits))
        rows = {r["id"]: r for r in sg.db.q(
            f"SELECT f.id, f.media_id, f.age, f.gender FROM faces f JOIN media m ON m.id = f.media_id WHERE f.id IN ({marks}) AND m.hidden = 0",
            [i for i, _ in hits])}
        out = [dict(rows[i]) | {"score": s} for i, s in hits if i in rows][:limit]
        media = {m["id"]: m for m in sg.searcher._rows(list({o["media_id"] for o in out}))}
        return [o | {"media": media.get(o["media_id"])} for o in out if o["media_id"] in media]

    @api.post("/api/media/{mid}/reveal")
    def reveal(mid: int):
        path = media_row(mid)["path"]
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        elif os.name == "nt":
            subprocess.Popen(["explorer", "/select,", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
        return {"ok": True}

    # ------------------------------------------------------------ out of the library (files stay on the drive)
    @api.post("/api/media/remove")
    def media_remove(body: dict = Body(...)):
        return {"removed": sg.shelf.remove([int(i) for i in body.get("ids", [])])}

    @api.get("/api/removed")
    def removed(offset: int = 0, limit: int = 200):
        rows = sg.db.q("SELECT id, path, kind, at FROM shelf WHERE reason='removed' ORDER BY id DESC LIMIT ? OFFSET ?", (min(limit, 1000), offset))
        return {"items": [dict(r) | {"name": os.path.basename(r["path"])} for r in rows],
                "total": sg.db.one("SELECT count(*) FROM shelf WHERE reason='removed'")[0]}

    @api.get("/api/removed/{sid}/thumb")
    def removed_thumb(sid: int):
        p = sg.paths.shelf_thumb(sid)
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "no-cache"})

    @api.post("/api/removed/restore")
    def removed_restore(body: dict = Body(default={})):
        return sg.shelf.restore([int(i) for i in body["ids"]] if "ids" in body else None)

    # ------------------------------------------------------------ duplicates
    @api.post("/api/duplicates/find")
    def duplicates_find():
        sg.run_job("duplicates", "Finding duplicates", sg.duplicates.find)
        return {"ok": True}

    @api.get("/api/duplicates")
    def duplicates_list(kind: str = "exact", offset: int = 0, limit: int = 50):
        return sg.duplicates.list(kind, offset, min(limit, 500))

    @api.post("/api/duplicates/resolve")
    def duplicates_resolve(body: dict = Body(...)):
        try:
            return {"removed": sg.duplicates.resolve_all_exact() if body.get("all_exact") else sg.duplicates.resolve(body.get("groups", []))}
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @api.post("/api/duplicates/{gid}/dismiss")
    def duplicates_dismiss(gid: int):
        sg.duplicates.dismiss(gid)
        return {"ok": True}

    # ------------------------------------------------------------ clusters
    @api.post("/api/clusters/rebuild")
    def clusters_rebuild(body: dict = Body(default={})):
        if g := body.get("granularity"):
            sg.settings.update({"cluster_granularity": g})
        sg.rebuild_clusters()
        return {"ok": True}

    @api.post("/api/clusters/query")
    def clusters_query(body: dict = Body(default={})):
        try:
            return sg.clusters.query(body)
        except Exception as e:
            raise vector_error(e) from e

    # ------------------------------------------------------------ downloads
    @api.get("/api/downloads")
    def downloads():
        items = sg.downloads.list()
        for d in items:
            g = sg.db.one("SELECT id FROM galleries WHERE path=?", (d["dest"],)) if d["dest"] else None
            d["gallery_id"] = g["id"] if g else None
            d["folder"] = d["dest"] if d["dest"] and not g and sg.db.one("SELECT 1 FROM galleries WHERE count > 0 AND path >= ? AND path < ?", under(d["dest"])) else None
        return {"items": items, "dir": sg.settings.get("downloads_dir")}

    @api.post("/api/downloads")
    def downloads_add(body: dict = Body(...)):
        return {"added": sg.downloads.add([str(u) for u in body.get("urls", [])])}

    @api.post("/api/downloads/retry")
    def downloads_retry(body: dict = Body(default={})):
        sg.downloads.retry(body.get("ids") or None)
        return {"ok": True}

    @api.post("/api/downloads/pause")
    def downloads_pause(body: dict = Body(default={})):
        sg.downloads.pause(body.get("ids"))
        return {"ok": True}

    @api.post("/api/downloads/resume")
    def downloads_resume(body: dict = Body(default={})):
        sg.downloads.resume(body.get("ids"))
        return {"ok": True}

    @api.delete("/api/downloads/{did}")
    def downloads_remove(did: int):
        sg.downloads.remove(did)
        return {"ok": True}

    @api.post("/api/downloads/clear")
    def downloads_clear():
        sg.downloads.clear_finished()
        return {"ok": True}

    # ------------------------------------------------------------ optional built UI
    if static := static_dir():
        api.mount("/", StaticFiles(directory=static, html=True), name="ui")


    return api
