"""Indexing pipeline, run only on user-triggered rescans (and after downloads).

scan (walk folders) -> thumbs (metadata + thumbnail) -> embed and faces in parallel.
Originals are only ever opened for reading.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import media as M
from .vectors import FACES, MEDIA

log = logging.getLogger("simillery.indexer")
BATCH = 1000


class Indexer:
    def __init__(self, app):
        self.app = app  # the App container (db, paths, vectors, models, jobs)
        self._run_lock = threading.Lock()
        self._pending: list[tuple[list[int] | None, str | None]] = []
        self._pending_lock = threading.Lock()

    @property
    def busy(self) -> bool:
        return self._run_lock.locked()

    # ------------------------------------------------------------ entry point
    def rescan(self, root_ids: list[int] | None = None, subpath: str | None = None) -> None:
        """Queue a rescan; runs in the background, one at a time."""
        with self._pending_lock:
            self._pending.append((root_ids, subpath))
        threading.Thread(target=self._drain, daemon=True, name="indexer").start()

    def _drain(self):
        if not self._run_lock.acquire(blocking=False):
            return  # the running drain loop will pick the request up
        try:
            while True:
                with self._pending_lock:
                    if not self._pending:
                        return
                    root_ids, subpath = self._pending.pop(0)
                try:
                    self._run(root_ids, subpath)
                except Exception:
                    log.exception("indexing failed")
        finally:
            self._run_lock.release()
            with self._pending_lock:
                again = bool(self._pending)
            if again:
                self._drain()

    def _run(self, root_ids, subpath):
        db = self.app.db
        roots = db.q("SELECT id, path FROM roots" + (f" WHERE id IN ({','.join('?' * len(root_ids))})" if root_ids else ""), root_ids or ())
        for r in roots:
            if subpath and not _is_under(subpath, r["path"]):
                continue
            self.scan_root(r["id"], r["path"], subpath)
        self.process_pending()

    # ------------------------------------------------------------ 1. scan
    def scan_root(self, root_id: int, root_path: str, subpath: str | None = None) -> None:
        app, db = self.app, self.app.db
        base = subpath or root_path
        job = app.jobs.start("scan", f"Scanning {Path(base).name or base}")
        err = None
        try:
            prefix = os.path.join(base, "")
            # shortcut: loads the root's (path -> id,size,mtime) map in memory; fine to a few million rows.
            existing = {
                r["path"]: (r["id"], r["size"], r["mtime"])
                for r in db.q("SELECT id, path, size, mtime FROM media WHERE root_id=? AND (path LIKE ? ESCAPE '\\' OR ?)",
                              (root_id, _like_prefix(prefix), subpath is None))
            }
            galleries = {r["path"]: r["id"] for r in db.q("SELECT id, path FROM galleries WHERE root_id=?", (root_id,))}
            seen: set[int] = set()
            new_rows, changed_ids = [], []
            now = time.time()

            def flush():
                if not new_rows and not changed_ids:
                    return
                with db.tx() as c:
                    ids = []
                    for row in new_rows:
                        gdir = os.path.dirname(row[0])
                        gid = galleries.get(gdir)
                        if gid is None:
                            cur = c.execute(
                                "INSERT INTO galleries(root_id, path, name, parent) VALUES (?,?,?,?) "
                                "ON CONFLICT(path) DO UPDATE SET root_id=excluded.root_id RETURNING id",
                                (root_id, gdir, os.path.basename(gdir) or gdir, os.path.dirname(gdir)),
                            )
                            gid = galleries[gdir] = cur.fetchone()[0]
                        cur = c.execute(
                            "INSERT INTO media(root_id, gallery_id, path, name, kind, size, mtime, taken_at, added_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?) RETURNING id",
                            (root_id, gid, row[0], os.path.basename(row[0]), row[1], row[2], row[3], row[3], now),
                        )
                        mid = cur.fetchone()[0]
                        ids.append(mid)
                        seen.add(mid)
                    if changed_ids:
                        marks = ",".join("?" * len(changed_ids))
                        c.execute(f"UPDATE media SET thumb_ok=0, embed_ok=0, faces_ok=0, face_count=0, error=NULL WHERE id IN ({marks})", changed_ids)
                        c.execute(f"DELETE FROM faces WHERE media_id IN ({marks})", changed_ids)
                    db.refresh_fts(c, ids)
                if changed_ids:
                    app.vectors.delete_by_media(FACES, changed_ids)
                new_rows.clear()
                changed_ids.clear()

            for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
                if job.cancel.is_set():
                    break
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fn in filenames:
                    if fn.startswith("."):
                        continue
                    kind = M.kind_of(fn)
                    if not kind:
                        continue
                    p = os.path.join(dirpath, fn)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    job.done += 1
                    old = existing.get(p)
                    if old is None:
                        new_rows.append((p, kind, st.st_size, st.st_mtime))
                    else:
                        seen.add(old[0])
                        if old[1] != st.st_size or abs(old[2] - st.st_mtime) > 1e-3:
                            changed_ids.append(old[0])
                            with db.tx() as c:
                                c.execute("UPDATE media SET size=?, mtime=? WHERE id=?", (st.st_size, st.st_mtime, old[0]))
                    if len(new_rows) + len(changed_ids) >= BATCH:
                        flush()
            flush()

            if not job.cancel.is_set():
                gone = [mid for (mid, _, _) in existing.values() if mid not in seen]
                self.remove_media(gone)
                with db.tx() as c:
                    c.execute("UPDATE roots SET last_scan=? WHERE id=?", (time.time(), root_id))
            self.refresh_galleries(root_id)
        except Exception as e:
            err = str(e)
            log.exception("scan failed")
        app.jobs.finish(job, err)

    def remove_media(self, ids: list[int]) -> None:
        db = self.app.db
        for i in range(0, len(ids), BATCH):
            chunk = ids[i : i + BATCH]
            marks = ",".join("?" * len(chunk))
            face_ids = [r[0] for r in db.q(f"SELECT id FROM faces WHERE media_id IN ({marks})", chunk)]
            with db.tx() as c:
                c.execute(f"DELETE FROM media_fts WHERE rowid IN ({marks})", chunk)
                c.execute(f"DELETE FROM media WHERE id IN ({marks})", chunk)
            self.app.vectors.delete(MEDIA, chunk)
            self.app.vectors.delete(FACES, face_ids)
            for mid in chunk:
                self.app.paths.thumb(mid).unlink(missing_ok=True)
                self.app.paths.thumb(mid).with_name(f"{mid}_c.webp").unlink(missing_ok=True)
                self.app.paths.thumb(mid).with_name(f"{mid}_p.webp").unlink(missing_ok=True)
            for fid in face_ids:
                self.app.paths.face_crop(fid).unlink(missing_ok=True)

    def refresh_galleries(self, root_id: int | None = None) -> None:
        where = "WHERE root_id=?" if root_id else ""
        args = (root_id,) if root_id else ()
        with self.app.db.tx() as c:
            c.execute(
                f"""UPDATE galleries SET
                    count = (SELECT count(*) FROM media m WHERE m.gallery_id = galleries.id AND m.hidden = 0),
                    mtime = COALESCE((SELECT max(m.mtime) FROM media m WHERE m.gallery_id = galleries.id), 0),
                    cover_ids = COALESCE((SELECT json_group_array(id) FROM
                        (SELECT id FROM media m WHERE m.gallery_id = galleries.id AND m.hidden = 0 ORDER BY m.name LIMIT 12)), '[]')
                {where}""",
                args,
            )
            c.execute(f"DELETE FROM galleries WHERE count = 0 AND NOT EXISTS (SELECT 1 FROM media m WHERE m.gallery_id = galleries.id) {'AND root_id=?' if root_id else ''}", args)

    # ------------------------------------------------------------ 2-4. processing
    def process_pending(self) -> None:
        """Thumbnails feed two parallel consumers: CLIP embeddings and face analysis."""
        thumbs_done = threading.Event()
        t_embed = threading.Thread(target=self._embed_stage, args=(thumbs_done,), name="embed")
        t_faces = threading.Thread(target=self._faces_stage, args=(thumbs_done,), name="faces")
        t_embed.start()
        t_faces.start()
        try:
            self._thumb_stage()
        finally:
            thumbs_done.set()
        t_embed.join()
        t_faces.join()

    def _count(self, where: str) -> int:
        return self.app.db.one(f"SELECT count(*) FROM media WHERE {where}")[0]

    def _thumb_stage(self):
        app, db = self.app, self.app.db
        total = self._count("thumb_ok=0")
        if not total:
            return
        job = app.jobs.start("thumbs", "Reading files and making thumbnails", total)
        workers = max(2, min(8, (os.cpu_count() or 4)))
        err = None
        try:
            with ThreadPoolExecutor(workers) as pool:
                last = 0
                while not job.cancel.is_set():
                    rows = db.q("SELECT id, path, kind FROM media WHERE thumb_ok=0 AND id > ? ORDER BY id LIMIT 256", (last,))
                    if not rows:
                        break
                    last = rows[-1]["id"]
                    results = list(pool.map(self._make_thumb, rows))
                    with db.tx() as c:
                        for mid, meta, error in results:
                            if error:
                                c.execute("UPDATE media SET thumb_ok=-1, error=? WHERE id=?", (error[:500], mid))
                            else:
                                c.execute(
                                    "UPDATE media SET thumb_ok=1, width=?, height=?, duration=?, camera=?, "
                                    "taken_at=COALESCE(?, taken_at), error=NULL WHERE id=?",
                                    (meta.get("width"), meta.get("height"), meta.get("duration"), meta.get("camera"), meta.get("taken_at"), mid),
                                )
                    job.done += len(rows)
        except Exception as e:
            err = str(e)
            log.exception("thumb stage failed")
        app.jobs.finish(job, err)

    def _make_thumb(self, row) -> tuple[int, dict, str | None]:
        mid, path = row["id"], row["path"]
        out = self.app.paths.thumb(mid)
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            if row["kind"] == "image":
                meta = M.image_meta(path)
                im = M.open_image(path, M.THUMB_SIDE)
                im.save(out, "WEBP", quality=82, method=4)
            else:
                meta, frames = M.video_read(path, fractions=M.PREVIEW_FRAMES, max_side=M.THUMB_SIDE * 2)
                poster = frames[len(frames) // 2 - 1 if len(frames) > 1 else 0].copy()
                poster.thumbnail((M.THUMB_SIDE, M.THUMB_SIDE))
                poster.save(out, "WEBP", quality=82, method=4)
                # every other frame of the 8 (~19/44/69/94%) feeds the single embedding composite
                M.composite(frames[1::2] if len(frames) >= 4 else frames).save(out.with_name(f"{mid}_c.webp"), "WEBP", quality=88)
                M.save_preview(frames, out.with_name(f"{mid}_p.webp"))
            return mid, meta, None
        except Exception as e:
            return mid, {}, f"{type(e).__name__}: {e}"

    def _wait_rows(self, sql: str, args, upstream_done: threading.Event, job) -> list:
        """Fetch the next batch; while thumbnails are still being made, wait for more."""
        while True:
            rows = self.app.db.q(sql, args)
            if rows or upstream_done.is_set() or job.cancel.is_set():
                return rows if rows else self.app.db.q(sql, args)
            time.sleep(0.5)

    def _embed_stage(self, thumbs_done: threading.Event):
        app, db = self.app, self.app.db
        if not self._count("embed_ok=0 AND thumb_ok>=0"):
            return
        job = app.jobs.start("embed", "Understanding images (CLIP)", self._count("embed_ok=0 AND thumb_ok>=0"))
        err = None
        try:
            app.ensure_media_collection()
            last = 0
            while not job.cancel.is_set():
                job.total = job.done + self._count(f"embed_ok=0 AND thumb_ok>=0 AND id > {last}")
                rows = self._wait_rows(
                    "SELECT id, kind FROM media WHERE embed_ok=0 AND thumb_ok=1 AND id > ? ORDER BY id LIMIT 32", (last,), thumbs_done, job
                )
                if not rows:
                    break
                last = rows[-1]["id"]
                ids, ims, bad = [], [], []
                for r in rows:
                    p = app.paths.thumb(r["id"])
                    if r["kind"] == "video":
                        p = p.with_name(f"{r['id']}_c.webp")
                    try:
                        with Image.open(p) as im:
                            ims.append(im.convert("RGB"))
                        ids.append(r["id"])
                    except Exception:
                        bad.append(r["id"])
                if ims:
                    vecs = app.clip.encode_images(ims)
                    app.vectors.upsert(MEDIA, ids, vecs)
                with db.tx() as c:
                    c.executemany("UPDATE media SET embed_ok=1 WHERE id=?", [(i,) for i in ids])
                    c.executemany("UPDATE media SET embed_ok=-1 WHERE id=?", [(i,) for i in bad])
                job.done += len(rows)
            # media whose thumbnail failed can never be embedded: mark them so they do not stay pending
            with db.tx() as c:
                c.execute("UPDATE media SET embed_ok=-1 WHERE embed_ok=0 AND thumb_ok=-1")
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            log.error("embed stage failed: %s", traceback.format_exc())
        app.jobs.finish(job, err)

    def _faces_stage(self, thumbs_done: threading.Event):
        app, db = self.app, self.app.db
        if not self._count("faces_ok=0 AND thumb_ok>=0"):
            return
        job = app.jobs.start("faces", "Finding faces", self._count("faces_ok=0 AND thumb_ok>=0"))
        err = None
        try:
            app.vectors.ensure(FACES, 512)
            last = 0
            while not job.cancel.is_set():
                job.total = job.done + self._count(f"faces_ok=0 AND thumb_ok>=0 AND id > {last}")
                rows = self._wait_rows(
                    "SELECT id, path, kind FROM media WHERE faces_ok=0 AND thumb_ok=1 AND id > ? ORDER BY id LIMIT 16", (last,), thumbs_done, job
                )
                if not rows:
                    break
                last = rows[-1]["id"]
                for r in rows:
                    if job.cancel.is_set():
                        break
                    self._faces_one(r)
                    job.done += 1
            with db.tx() as c:
                c.execute("UPDATE media SET faces_ok=-1 WHERE faces_ok=0 AND thumb_ok=-1")
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            log.error("faces stage failed: %s", traceback.format_exc())
        app.jobs.finish(job, err)

    def _faces_one(self, row) -> None:
        app, db = self.app, self.app.db
        mid = row["id"]
        try:
            if row["kind"] == "image":
                frames = [(None, M.open_image(row["path"], M.FACE_SIDE))]
            else:
                picks = M.VIDEO_FRAMES[1:3]  # two middle frames are enough to find who is in it
                _, ims = M.video_read(row["path"], fractions=picks)
                frames = list(zip(picks, ims))
        except Exception as e:
            with db.tx() as c:
                c.execute("UPDATE media SET faces_ok=-1, error=COALESCE(error, ?) WHERE id=?", (str(e)[:500], mid))
            return
        found = []  # (frame_pos, image, Face)
        for pos, im in frames:
            for f in app.faces.analyze(im):
                # the same person across video frames: keep the best-scoring detection
                dup = next((g for g in found if float(g[2].embedding @ f.embedding) > 0.6), None)
                if dup is None:
                    found.append((pos, im, f))
                elif f.score > dup[2].score:
                    found[found.index(dup)] = (pos, im, f)
        with db.tx() as c:
            c.execute("DELETE FROM faces WHERE media_id=?", (mid,))
            ids = []
            for pos, im, f in found:
                W, H = im.size
                x1, y1, x2, y2 = f.box
                x1, y1, x2, y2 = max(0, x1), max(0, y1), min(W, x2), min(H, y2)
                cur = c.execute(
                    "INSERT INTO faces(media_id, x, y, w, h, score, age, gender, frame) VALUES (?,?,?,?,?,?,?,?,?) RETURNING id",
                    (mid, x1 / W, y1 / H, (x2 - x1) / W, (y2 - y1) / H, f.score, f.age, f.gender, pos),
                )
                ids.append(cur.fetchone()[0])
            c.execute("UPDATE media SET faces_ok=1, face_count=? WHERE id=?", (len(found), mid))
        if found:
            app.vectors.upsert(FACES, ids, np.stack([f.embedding for _, _, f in found]), [{"media_id": mid}] * len(ids))
            for fid, (_, im, f) in zip(ids, found):
                self._save_crop(fid, im, f.box)

    def _save_crop(self, fid: int, im: Image.Image, box) -> None:
        x1, y1, x2, y2 = box
        pad = 0.35 * max(x2 - x1, y2 - y1)
        crop = im.crop((int(max(0, x1 - pad)), int(max(0, y1 - pad)), int(min(im.width, x2 + pad)), int(min(im.height, y2 + pad))))
        crop = ImageOps.fit(crop, (160, 160), Image.Resampling.LANCZOS)
        out = self.app.paths.face_crop(fid)
        out.parent.mkdir(parents=True, exist_ok=True)
        crop.save(out, "WEBP", quality=85)


def _is_under(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def _like_prefix(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
