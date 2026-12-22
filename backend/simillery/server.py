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
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .app import App
from .vectors import FACES

OPEN_PATHS = {"/api/health", "/api/auth/state", "/api/auth/unlock"}
TOKEN_COOKIE = "sg_token"


def static_dir() -> str | None:
    """The built UI (frontend/dist), served at / so the app runs in a browser."""
    d = os.environ.get("SG_STATIC") or str(Path(__file__).resolve().parents[2] / "frontend" / "dist")
    return d if os.path.isdir(d) else None


def create_app(app: App | None = None, token: str | None = None) -> FastAPI:
    sg = app or App()
    token = token if token is not None else os.environ.get("SG_TOKEN", "")
    @asynccontextmanager
    async def lifespan(_):
        yield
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

    # ------------------------------------------------------------ auth & status
    @api.get("/api/health")
    def health():
        return {"ok": True, "version": "0.1.0"}

    @api.get("/api/auth/login")
    def login(token_: str = Query("", alias="token")):
        """Browser mode: trade the start-up link's token for a SameSite=Strict cookie, then open the app."""
        if token and not hmac.compare_digest(token_, token):
            return HTMLResponse("<p>This link is out of date. Start Simillery again with <code>uv run simillery</code>.</p>", status_code=401)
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
                      sum(thumb_ok = -1) AS failed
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
        return sg.hardware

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
        return [dict(r) | {"count": sg.db.one("SELECT count(*) FROM media WHERE root_id=?", (r["id"],))[0],
                           "exists": os.path.isdir(r["path"])}
                for r in sg.db.q("SELECT * FROM roots ORDER BY path")]

    @api.post("/api/roots")
    def add_root(body: dict = Body(...)):
        path = os.path.abspath(os.path.expanduser(str(body.get("path", "")).strip()))
        if not os.path.isdir(path):
            raise HTTPException(400, "That folder does not exist")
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
                c.execute(f"DELETE FROM roots WHERE id IN ({marks})", children)
        if body.get("scan", True):
            sg.indexer.rescan([rid])
        return {"id": rid}

    @api.delete("/api/roots/{rid}")
    def remove_root(rid: int):
        """Removes the folder from the library index. Never touches the files."""
        ids = [r[0] for r in sg.db.q("SELECT id FROM media WHERE root_id=?", (rid,))]
        sg.indexer.remove_media(ids)
        with sg.db.tx() as c:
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
    def galleries(q: str = "", sort: str = "name", offset: int = 0, limit: int = 200, root_id: int | None = None):
        order = {"name": "name COLLATE NOCASE ASC", "count": "count DESC", "recent": "mtime DESC"}.get(sort, "name COLLATE NOCASE ASC")
        where, args = ["count > 0"], []
        if q.strip():
            where.append("path LIKE ?")
            args.append(f"%{q.strip()}%")
        if root_id:
            where.append("root_id = ?")
            args.append(root_id)
        w = " AND ".join(where)
        total = sg.db.one(f"SELECT count(*) FROM galleries WHERE {w}", args)[0]
        rows = sg.db.q(f"SELECT * FROM galleries WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?", args + [min(limit, 1000), offset])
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
            if sg.vectors.healthy():
                raise
            raise HTTPException(503, sg.vectors.error) from e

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
        d = dict(r)
        d["tags"] = [t[0] for t in sg.db.q("SELECT t.name FROM media_tags mt JOIN tags t ON t.id=mt.tag_id WHERE mt.media_id=? ORDER BY t.name", (mid,))]
        d["faces"] = [dict(f) for f in sg.db.q("SELECT id, x, y, w, h, score, age, gender, frame FROM faces WHERE media_id=? ORDER BY x", (mid,))]
        g = sg.db.one("SELECT id, name, path FROM galleries WHERE id=?", (r["gallery_id"],)) if r["gallery_id"] else None
        d["gallery"] = dict(g) if g else None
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
        ids = [int(i) for i in body.get("ids", [])][:100000]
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
        if r["path"].lower().endswith((".heic", ".heif", ".tif", ".tiff")):
            return preview(mid)  # browsers cannot show these: serve a converted preview
        return FileResponse(r["path"], media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/api/media/{mid}/preview")
    def preview(mid: int):
        """Large JPEG preview for formats the browser cannot display."""
        from io import BytesIO

        from fastapi.responses import Response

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
            if sg.vectors.healthy():
                raise
            raise HTTPException(503, sg.vectors.error) from e

    # ------------------------------------------------------------ downloads
    @api.get("/api/downloads")
    def downloads():
        return {"items": sg.downloads.list(), "dir": sg.settings.get("downloads_dir")}

    @api.post("/api/downloads")
    def downloads_add(body: dict = Body(...)):
        return {"added": sg.downloads.add([str(u) for u in body.get("urls", [])])}

    @api.post("/api/downloads/retry")
    def downloads_retry(body: dict = Body(default={})):
        sg.downloads.retry(body.get("ids") or None)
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
