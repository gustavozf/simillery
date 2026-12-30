"""Indexing pipeline, run only on user-triggered rescans (and after downloads).

scan (walk folders) -> thumbs (metadata + thumbnail) -> embed and faces in parallel.
Originals are only ever opened for reading.
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

from .config import discard
from . import media as M
from .shelf import online
from .vectors import FACES, MEDIA

log = logging.getLogger("simillery.indexer")
BATCH = 1000
UNPLUGGED = "unplugged"  # the file vanished while indexing: try again on the next rescan
READERS = max(2, min(8, os.cpu_count() or 4))  # threads that open files for each model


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

    def process(self) -> None:
        """Index what is waiting (restored or retried items) without looking for new files."""
        self.rescan([-1])  # no such folder: goes straight to processing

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
        gone: list[tuple[int, str]] = []
        self._touched: set[int] = set()  # galleries that files moved out of
        for r in roots:
            if subpath and not _is_under(subpath, r["path"]):
                continue
            gone += self.scan_root(r["id"], r["path"], subpath)
        # only now: a file missing from one folder may have been found in the next one
        gone_ids = []
        for i in range(0, len(gone), BATCH):
            chunk = dict(gone[i : i + BATCH])
            gone_ids += [r["id"] for r in db.q(f"SELECT id, path FROM media WHERE id IN ({','.join('?' * len(chunk))})", list(chunk)) if chunk[r["id"]] == r["path"]]
        self.app.shelf.put(gone_ids, "missing")
        for r in roots:
            self.refresh_galleries(r["id"])
        self.refresh_galleries(ids=list(self._touched))
        self.process_pending()

    def offline_roots(self) -> list[int]:
        """Library folders whose drive is not connected. Files there cannot be read, which says nothing about them."""
        return [r["id"] for r in self.app.db.q("SELECT id, path FROM roots") if not online(r["path"])]

    # ------------------------------------------------------------ 1. scan
    def scan_root(self, root_id: int, root_path: str, subpath: str | None = None) -> list[tuple[int, str]]:
        """Find new and changed files. Returns the (id, path) of those that are not there any more."""
        app, db = self.app, self.app.db
        base = subpath or root_path
        name = Path(base).name or base
        job = app.jobs.start("scan", f"Scanning {name}")
        gone: list[tuple[int, str]] = []
        known = lambda: db.one("SELECT 1 FROM media WHERE root_id=? LIMIT 1", (root_id,)) is not None
        away = f"{name} is not connected. Nothing was changed."
        if not online(root_path) and (known() or not os.path.isdir(root_path)):
            app.jobs.finish(job, away)
            return gone
        err = None
        try:
            prefix = os.path.join(base, "")
            # shortcut: loads the root's (path -> id,size,mtime) map in memory; fine to a few million rows.
            existing = {
                r["path"]: (r["id"], r["size"], r["mtime"])
                for r in db.q("SELECT id, path, size, mtime FROM media WHERE root_id=? AND (path LIKE ? ESCAPE '\\' OR ?)",
                              (root_id, _like_prefix(prefix), subpath is None))
            }
            removed = app.shelf.removed_paths(root_id)
            excluded = {r[0] for r in db.q("SELECT path FROM excluded")}
            seen: set[int] = set()
            new_rows, changed_ids = [], []
            unreadable: list[str] = []  # folders that could not be listed: their files are not "gone"

            def flush():
                if not new_rows and not changed_ids:
                    return
                moved = self._find_moved(new_rows)
                with db.tx() as c:
                    ids = []
                    for path, kind, size, mtime in new_rows:
                        if old := moved.get(path):
                            gid = self._gallery(c, root_id, path)
                            c.execute("UPDATE media SET path=?, name=?, root_id=?, gallery_id=?, mtime=? WHERE id=?",
                                      (path, os.path.basename(path), root_id, gid, mtime, old["id"]))
                            if old["gallery_id"]:
                                self._touched.add(old["gallery_id"])
                            mid = old["id"]
                        else:
                            mid, _ = self.insert_media(c, root_id, path, kind, size, mtime)
                        ids.append(mid)
                        seen.add(mid)
                    if changed_ids:
                        marks = ",".join("?" * len(changed_ids))
                        c.execute(f"UPDATE media SET thumb_ok=0, embed_ok=0, faces_ok=0, face_count=0, error=NULL, fp=NULL, phash=NULL, taken_at=mtime WHERE id IN ({marks})", changed_ids)
                        c.execute(f"DELETE FROM faces WHERE media_id IN ({marks})", changed_ids)
                    db.refresh_fts(c, ids)
                if changed_ids:
                    app.vectors.delete_by_media(FACES, changed_ids)
                new_rows.clear()
                changed_ids.clear()

            for dirpath, dirnames, filenames in os.walk(base, followlinks=False, onerror=lambda e: unreadable.append(e.filename)):
                if job.cancel.is_set():
                    break
                if any(_is_under(dirpath, e) for e in excluded):  # only when the walk starts inside one
                    break
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and os.path.join(dirpath, d) not in excluded]
                for fn in filenames:
                    if fn.startswith("."):
                        continue
                    kind = M.kind_of(fn)
                    if not kind:
                        continue
                    p = os.path.join(dirpath, fn)
                    if p in removed:
                        continue
                    old = existing.get(p)
                    try:
                        st = os.stat(p)
                    except OSError:
                        if old:
                            seen.add(old[0])  # listed but not readable now
                        continue
                    job.done += 1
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
                gone = [(mid, p) for p, (mid, _, _) in existing.items() if mid not in seen and not any(_is_under(p, d) for d in unreadable)]
                if gone and not online(root_path):  # unplugged while scanning
                    gone, err = [], away
                else:
                    with db.tx() as c:
                        c.execute("UPDATE roots SET last_scan=? WHERE id=?", (time.time(), root_id))
        except Exception as e:
            err = str(e)
            log.exception("scan failed")
        app.jobs.finish(job, err)
        return gone

    def _gallery(self, c, root_id: int, path: str) -> int:
        gdir = os.path.dirname(path)
        return c.execute(
            "INSERT INTO galleries(root_id, path, name, parent) VALUES (?,?,?,?) "
            "ON CONFLICT(path) DO UPDATE SET root_id=excluded.root_id RETURNING id",
            (root_id, gdir, os.path.basename(gdir) or gdir, os.path.dirname(gdir)),
        ).fetchone()[0]

    def insert_media(self, c, root_id: int, path: str, kind: str, size: int, mtime: float) -> tuple[int, int]:
        """Add a file to the library, to be processed. Returns (media id, gallery id)."""
        gid, mid = self._gallery(c, root_id, path), self.app.db.new_id(c, "media")
        c.execute(
            "INSERT INTO media(id, root_id, gallery_id, path, name, kind, size, mtime, taken_at, added_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (mid, root_id, gid, path, os.path.basename(path), kind, size, mtime, mtime, time.time()),
        )
        return mid, gid

    def _find_moved(self, new_rows: list[tuple]) -> dict[str, dict]:
        """New files that are known ones in a new place: new path -> the old row."""
        out, taken, roots_up = {}, set(), {}
        for path, _, size, mtime in new_rows:
            found = [r for r in self.app.db.q(
                "SELECT m.id, m.path, m.name, m.mtime, m.fp, m.gallery_id, r.path AS root FROM media m JOIN roots r ON r.id=m.root_id WHERE m.size=?", (size,))
                if r["id"] not in taken and not os.path.exists(r["path"])]
            found = [r for r in found if roots_up.setdefault(r["root"], online(r["root"]))]
            if not found:
                continue
            try:
                fp = M.fingerprint(path)
            except OSError:
                continue
            name = os.path.basename(path)
            same_time = [r for r in found if abs(r["mtime"] - mtime) < 1e-3]
            # entries from older versions have no fingerprint: their size and time must match, and the name if several do
            hits = [r for r in found if r["fp"] == fp or r["fp"] is None and r in same_time and (r["name"] == name or len(same_time) == 1)]
            if hits:
                best = min(hits, key=lambda r: (r["name"] != name, r not in same_time))
                taken.add(best["id"])
                out[path] = dict(best)
        return out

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
            self._delete_thumbs(chunk)
            self.app.playable.forget(chunk)
            for fid in face_ids:
                discard(self.app.paths.face_crop(fid))

    def _delete_thumbs(self, ids: list[int]) -> None:
        for mid in ids:
            p = self.app.paths.thumb(mid)
            for f in (p, p.with_name(f"{mid}_c.webp"), p.with_name(f"{mid}_p.webp")):
                discard(f)

    def _present(self, ids: list[int]) -> set[int]:
        """Which of these items are still in the library: the user can remove items while they are being indexed."""
        return {r[0] for r in self.app.db.q(f"SELECT id FROM media WHERE id IN ({','.join('?' * len(ids))})", ids)}

    def refresh_galleries(self, root_id: int | None = None, ids: list[int] | None = None) -> None:
        """Recount galleries: all of them, those of one library folder, or the given ones."""
        if ids is not None:
            for i in range(0, len(ids), 900):
                self._refresh_galleries(f"id IN ({','.join('?' * len(ids[i : i + 900]))})", ids[i : i + 900])
        else:
            self._refresh_galleries("root_id=?" if root_id else "1", [root_id] if root_id else [])

    def _refresh_galleries(self, which: str, args: list) -> None:
        with self.app.db.tx() as c:
            c.execute(
                f"""UPDATE galleries SET
                    count = (SELECT count(*) FROM media m WHERE m.gallery_id = galleries.id AND m.hidden = 0),
                    mtime = COALESCE((SELECT max(m.mtime) FROM media m WHERE m.gallery_id = galleries.id), 0),
                    cover_ids = COALESCE((SELECT json_group_array(id) FROM
                        (SELECT id FROM media m WHERE m.gallery_id = galleries.id AND m.hidden = 0 ORDER BY m.name LIMIT 12)), '[]')
                WHERE {which}""",
                args,
            )
            c.execute(f"DELETE FROM galleries WHERE count = 0 AND NOT EXISTS (SELECT 1 FROM media m WHERE m.gallery_id = galleries.id) AND {which}", args)

    # ------------------------------------------------------------ 2-4. processing
    def process_pending(self) -> None:
        """Thumbnails feed two parallel consumers: CLIP embeddings and face analysis."""
        off = self.offline_roots()
        self._readable = f"root_id NOT IN ({','.join(map(str, off))})"  # leave unplugged drives for a later rescan
        thumbs_done = threading.Event()
        t_embed = threading.Thread(target=self._embed_stage, args=(thumbs_done,), name="embed")
        t_faces = threading.Thread(target=self._faces_stage, args=(thumbs_done,), name="faces")
        t_embed.start()
        t_faces.start()
        try:
            self._thumb_stage()
            self._video_dates()
        finally:
            thumbs_done.set()
        t_embed.join()
        t_faces.join()

    def _count(self, where: str) -> int:
        return self.app.db.one(f"SELECT count(*) FROM media WHERE {where}")[0]

    def _thumb_stage(self):
        app, db = self.app, self.app.db
        todo = f"thumb_ok=0 AND {self._readable}"
        total = self._count(todo)
        if not total:
            return
        job = app.jobs.start("thumbs", "Reading files and making thumbnails", total)
        workers = max(2, min(8, (os.cpu_count() or 4)))
        err = None
        try:
            with ThreadPoolExecutor(workers) as pool:
                last = 0
                while not job.cancel.is_set():
                    rows = db.q(f"SELECT id, path, kind, size, mtime FROM media WHERE {todo} AND id > ? ORDER BY id LIMIT 256", (last,))
                    if not rows:
                        break
                    last = rows[-1]["id"]
                    results = list(pool.map(self._make_thumb, rows))
                    dropped = []
                    with db.tx() as c:
                        for mid, meta, error in results:
                            if error == UNPLUGGED:
                                continue
                            if error:
                                n = c.execute("UPDATE media SET thumb_ok=-1, error=?, fp=? WHERE id=?", (error[:500], meta.get("fp"), mid)).rowcount
                            else:
                                n = c.execute(
                                    "UPDATE media SET thumb_ok=1, width=?, height=?, duration=?, camera=?, "
                                    "taken_at=COALESCE(?, taken_at), error=NULL, meta_ok=1, fp=?, phash=? WHERE id=?",
                                    (meta.get("width"), meta.get("height"), meta.get("duration"), meta.get("camera"), meta.get("taken_at"),
                                     meta.get("fp"), meta.get("phash"), mid),
                                ).rowcount
                            if n == 0:
                                dropped.append(mid)  # taken out of the library meanwhile
                    self._delete_thumbs(dropped)
                    self._claim_shelved(rows, {mid: meta.get("fp") for mid, meta, _ in results})
                    job.done += len(rows)
        except Exception as e:
            err = str(e)
            log.exception("thumb stage failed")
        app.jobs.finish(job, err)

    def _video_dates(self) -> None:
        """Videos indexed by older versions have the date of the file and no camera: read both from the video."""
        app, db = self.app, self.app.db
        todo = f"kind='video' AND thumb_ok=1 AND meta_ok IS NULL AND {self._readable}"
        if not (total := self._count(todo)):
            return
        job = app.jobs.start("dates", "Reading dates of videos", total)

        def read(r):
            return M.video_tags(r["path"]) if os.path.exists(r["path"]) else None

        err, last = None, 0
        try:
            with ThreadPoolExecutor(READERS) as pool:
                while not job.cancel.is_set() and (rows := db.q(f"SELECT id, path FROM media WHERE {todo} AND id > ? ORDER BY id LIMIT 64", (last,))):
                    last = rows[-1]["id"]
                    found = [(m.get("taken_at"), m.get("camera"), r["id"]) for r, m in zip(rows, pool.map(read, rows)) if m is not None]
                    with db.tx() as c:
                        c.executemany("UPDATE media SET taken_at=COALESCE(?, taken_at), camera=COALESCE(?, camera), meta_ok=1 WHERE id=?", found)
                    job.done += len(rows)
        except Exception as e:
            err = str(e)
            log.exception("reading video dates failed")
        app.jobs.finish(job, err)

    def _claim_shelved(self, rows, fps: dict[int, str | None]) -> None:
        """Files that come back get their favorites, tags and notes back; those the user had removed go out again."""
        if self.app.db.one("SELECT 1 FROM shelf LIMIT 1") is None:
            return
        why = {r["id"]: self.app.shelf.claim(r["id"], r["path"], r["size"], r["mtime"], fps.get(r["id"])) for r in rows}
        if out := [mid for mid, reason in why.items() if reason == "removed"]:
            self.app.shelf.remove(out)

    def _make_thumb(self, row) -> tuple[int, dict, str | None]:
        mid, path = row["id"], row["path"]
        out = self.app.paths.thumb(mid)
        out.parent.mkdir(parents=True, exist_ok=True)
        meta: dict = {}
        try:
            fp = M.fingerprint(path)
            meta = {"fp": fp}
            if row["kind"] == "image":
                meta = M.image_meta(path) | meta
                im = M.open_image(path, M.THUMB_SIDE)
                im.save(out, "WEBP", quality=82, method=4)
                meta["phash"] = M.phash(im)
            else:
                meta, frames = M.video_read(path, fractions=M.PREVIEW_FRAMES, max_side=M.THUMB_SIDE * 2)
                meta |= M.video_tags(path) | {"fp": fp}
                poster = frames[len(frames) // 2 - 1 if len(frames) > 1 else 0].copy()
                poster.thumbnail((M.THUMB_SIDE, M.THUMB_SIDE))
                poster.save(out, "WEBP", quality=82, method=4)
                meta["phash"] = M.phash(poster)
                # every other frame of the 8 (~19/44/69/94%) feeds the single embedding composite
                M.composite(frames[1::2] if len(frames) >= 4 else frames).save(out.with_name(f"{mid}_c.webp"), "WEBP", quality=88)
                M.save_preview(frames, out.with_name(f"{mid}_p.webp"))
            return mid, meta, None
        except Exception as e:
            if not os.path.exists(path):
                return mid, {}, UNPLUGGED
            return mid, meta, f"{type(e).__name__}: {e}"

    def _wait_rows(self, sql: str, args, upstream_done: threading.Event, job) -> list:
        """Fetch the next batch; while thumbnails are still being made, wait for more."""
        while True:
            rows = self.app.db.q(sql, args)
            if rows or upstream_done.is_set() or job.cancel.is_set():
                return rows if rows else self.app.db.q(sql, args)
            time.sleep(0.5)

    def _prefetch(self, sql: str, load, upstream_done: threading.Event, job):
        """Yield (rows, [load(row), ...]) batches, reading files on several threads while the caller's models work."""
        q: queue.Queue = queue.Queue(maxsize=2)
        stop = threading.Event()

        def put(item):
            while not stop.is_set():
                try:
                    return q.put(item, timeout=0.5)
                except queue.Full:
                    pass

        def run():
            try:
                last = 0
                with ThreadPoolExecutor(READERS) as pool:
                    while not stop.is_set() and not job.cancel.is_set():
                        rows = self._wait_rows(sql, (last,), upstream_done, job)
                        if not rows:
                            break
                        last = rows[-1]["id"]
                        put((rows, list(pool.map(load, rows))))
                put(None)
            except Exception as e:
                put(e)

        threading.Thread(target=run, daemon=True, name=f"read-{job.kind}").start()
        try:
            while (item := q.get()) is not None:
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            stop.set()

    def _embed_stage(self, thumbs_done: threading.Event):
        app, db = self.app, self.app.db
        todo = "embed_ok=0 AND thumb_ok>=0"
        if not self._count(todo):
            return
        job = app.jobs.start("embed", "Understanding images (CLIP)", self._count(todo))
        err = None

        def load(r):
            p = app.paths.thumb(r["id"])
            if r["kind"] == "video":
                p = p.with_name(f"{r['id']}_c.webp")
            try:
                with Image.open(p) as im:
                    rgb = im.convert("RGB")
            except Exception:
                return None
            return app.clip.prepare(rgb)

        try:
            app.vectors.wait_started(job.cancel)
            app.ensure_media_collection()
            sql = "SELECT id, kind FROM media WHERE embed_ok=0 AND thumb_ok=1 AND id > ? ORDER BY id LIMIT 32"
            for rows, inputs in self._prefetch(sql, load, thumbs_done, job):
                if job.cancel.is_set():
                    break
                good = [(r["id"], x) for r, x in zip(rows, inputs) if x is not None]
                bad = [r["id"] for r, x in zip(rows, inputs) if x is None]
                if good:
                    app.vectors.upsert(MEDIA, [i for i, _ in good], app.clip.encode_images([x for _, x in good]))
                    have = self._present([i for i, _ in good])
                    app.vectors.delete(MEDIA, [i for i, _ in good if i not in have])
                with db.tx() as c:
                    c.executemany("UPDATE media SET embed_ok=1 WHERE id=?", [(i,) for i, _ in good])
                    c.executemany("UPDATE media SET embed_ok=-1 WHERE id=?", [(i,) for i in bad])
                job.done += len(rows)
                job.total = max(job.total, job.done)
            # media whose thumbnail failed can never be embedded: mark them so they do not stay pending
            with db.tx() as c:
                c.execute("UPDATE media SET embed_ok=-1 WHERE embed_ok=0 AND thumb_ok=-1")
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            log.error("embed stage failed: %s", traceback.format_exc())
        app.jobs.finish(job, err)

    def _faces_stage(self, thumbs_done: threading.Event):
        app, db = self.app, self.app.db
        todo = f"faces_ok=0 AND thumb_ok>=0 AND {self._readable}"
        if not self._count(todo):
            return
        job = app.jobs.start("faces", "Finding faces", self._count(todo))
        err = None
        try:
            app.vectors.wait_started(job.cancel)
            app.vectors.ensure(FACES, 512)
            sql = f"SELECT id, path, kind FROM media WHERE faces_ok=0 AND thumb_ok=1 AND {self._readable} AND id > ? ORDER BY id LIMIT 16"
            with ThreadPoolExecutor(READERS) as crops:
                for rows, frames in self._prefetch(sql, self._face_frames, thumbs_done, job):
                    if job.cancel.is_set():
                        break
                    self._faces_batch(rows, frames, crops)
                    job.done += len(rows)
                    job.total = max(job.total, job.done)
            with db.tx() as c:
                c.execute("UPDATE media SET faces_ok=-1 WHERE faces_ok=0 AND thumb_ok=-1")
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            log.error("faces stage failed: %s", traceback.format_exc())
        app.jobs.finish(job, err)

    @staticmethod
    def _face_frames(row) -> list | Exception | None:
        """What to look for faces in: [(position in the video or None, image)]."""
        try:
            if row["kind"] == "image":
                return [(None, M.open_image(row["path"], M.FACE_SIDE))]
            picks = M.VIDEO_FRAMES[1:3]  # two middle frames are enough to find who is in it
            _, ims = M.video_read(row["path"], fractions=picks)
            return list(zip(picks, ims))
        except Exception as e:
            return e if os.path.exists(row["path"]) else None  # None: the drive is gone, leave it for the next rescan

    def _faces_batch(self, rows, frames: list, pool: ThreadPoolExecutor) -> None:
        app, db = self.app, self.app.db
        bad = [(str(f)[:500], r["id"]) for r, f in zip(rows, frames) if isinstance(f, Exception)]
        good = [(r["id"], f) for r, f in zip(rows, frames) if isinstance(f, list)]
        faces = iter(app.faces.analyze_batch([im for _, f in good for _, im in f]))
        found = []  # (media id, frame_pos, image, Face)
        for mid, fr in good:
            mine = []
            for pos, im in fr:
                for f in next(faces):
                    # the same person across video frames: keep the best-scoring detection
                    dup = next((g for g in mine if float(g[3].embedding @ f.embedding) > 0.6), None)
                    if dup is None:
                        mine.append((mid, pos, im, f))
                    elif f.score > dup[3].score:
                        mine[mine.index(dup)] = (mid, pos, im, f)
            found += mine
        ids = []
        with db.tx() as c:
            have = self._present([r["id"] for r in rows])
            good, found = [g for g in good if g[0] in have], [f for f in found if f[0] in have]
            c.executemany("UPDATE media SET faces_ok=-1, error=COALESCE(error, ?) WHERE id=?", bad)
            c.executemany("DELETE FROM faces WHERE media_id=?", [(mid,) for mid, _ in good])
            for mid, pos, im, f in found:
                W, H = im.size
                x1, y1, x2, y2 = f.box
                x1, y1, x2, y2 = max(0, x1), max(0, y1), min(W, x2), min(H, y2)
                fid = db.new_id(c, "faces")
                c.execute(
                    "INSERT INTO faces(id, media_id, x, y, w, h, score, age, gender, frame) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (fid, mid, x1 / W, y1 / H, (x2 - x1) / W, (y2 - y1) / H, f.score, f.age, f.gender, pos),
                )
                ids.append(fid)
        if found:
            app.vectors.upsert(FACES, ids, np.stack([f.embedding for *_, f in found]), [{"media_id": mid} for mid, *_ in found])
            list(pool.map(lambda x: self._save_crop(x[0], x[1][2], x[1][3].box), zip(ids, found)))
        # marked done last: if the vector database fails above, the next rescan does these again
        count = Counter(mid for mid, *_ in found)
        with db.tx() as c:
            c.executemany("UPDATE media SET faces_ok=1, face_count=? WHERE id=?", [(count[mid], mid) for mid, _ in good])

    def _save_crop(self, fid: int, im: Image.Image, box) -> None:
        crop = M.face_crop(im, box)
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
