"""Download queue powered by gallery-dl. Finished downloads are indexed automatically."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .playable import ffmpeg

log = logging.getLogger("simillery.downloads")
LOG_TAIL = 4000


def _gallery_dl() -> list[str]:
    """gallery-dl, which hands links it does not know to yt-dlp (video sites)."""
    ytdl = json.dumps({"ffmpeg_location": ffmpeg(),  # joins the picture and sound that video sites keep apart
                       "js_runtimes": {k: {} for k in ("deno", "node", "bun", "quickjs")}})  # YouTube needs one of these installed
    return [sys.executable, "-m", "gallery_dl", "-o", "extractor.ytdl.enabled=true", "-o", f"extractor.ytdl.raw-options={ytdl}", "-o", f"downloader.ytdl.raw-options={ytdl}"]


class Halted(Exception):
    """The user paused or removed the running download."""


class Downloads:
    def __init__(self, app):
        self.app = app
        self._wake = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._current: int | None = None
        self._halted = self._closed = False
        self._lock = threading.Lock()
        # anything interrupted by a previous shutdown goes back to the queue
        with app.db.tx() as c:
            c.execute("UPDATE downloads SET status='queued' WHERE status IN ('counting','downloading','indexing')")
        threading.Thread(target=self._loop, daemon=True, name="downloads").start()

    # ------------------------------------------------------------ api
    def add(self, urls: list[str]) -> int:
        now = time.time()
        clean = []
        for u in urls:
            u = u.strip()
            if u and not u.startswith("#") and (u.startswith("http://") or u.startswith("https://")):
                clean.append(u)
        with self.app.db.tx() as c:
            c.executemany("INSERT INTO downloads(url, created_at, updated_at) VALUES (?,?,?)", [(u, now, now) for u in clean])
        self._wake.set()
        return len(clean)

    def list(self) -> list[dict]:
        return [dict(r) for r in self.app.db.q("SELECT * FROM downloads ORDER BY id DESC LIMIT 1000")]

    def retry(self, ids: list[int] | None = None) -> None:
        sql = "UPDATE downloads SET status='queued', error=NULL, done=0, total=NULL, updated_at=? WHERE status IN ('done','failed','cancelled')"
        args: list = [time.time()]
        if ids is not None:
            sql += f" AND id IN ({','.join('?' * len(ids))})"
            args += ids
        with self.app.db.tx() as c:
            c.execute(sql, args)
        self._wake.set()

    def _halt(self, ids: list[int] | None) -> None:
        """Stop the running download if it is one of these (None: any). Call with the lock held."""
        if self._current is not None and (ids is None or self._current in ids):
            self._halted = True
            if self._proc:
                self._proc.kill()

    def pause(self, ids: list[int] | None = None) -> None:
        """Files that are complete stay; going on fetches the rest."""
        self._switch(ids, "status IN ('queued','counting','downloading')", "paused")

    def resume(self, ids: list[int] | None = None) -> None:
        self._switch(ids, "status='paused'", "queued")
        self._wake.set()

    def _switch(self, ids: list[int] | None, which: str, status: str) -> None:
        if ids is not None:
            which += f" AND id IN ({','.join(str(int(i)) for i in ids)})"
        with self._lock:
            if status == "paused" and self._current is not None and self.app.db.one(f"SELECT 1 FROM downloads WHERE id=? AND {which}", (self._current,)):
                self._halt(None)
            with self.app.db.tx() as c:
                c.execute(f"UPDATE downloads SET status=?, updated_at=? WHERE {which}", (status, time.time()))

    def remove(self, did: int) -> None:
        with self._lock:
            self._halt([did])
            with self.app.db.tx() as c:
                c.execute("DELETE FROM downloads WHERE id=?", (did,))

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._halt(None)

    def clear_finished(self) -> None:
        with self.app.db.tx() as c:
            c.execute("DELETE FROM downloads WHERE status='done'")

    # ------------------------------------------------------------ worker
    def _loop(self):
        while not self._closed:
            with self._lock:
                row = self.app.db.one("SELECT * FROM downloads WHERE status='queued' ORDER BY id LIMIT 1")
                self._current, self._halted = row["id"] if row else None, False
            if row is None:
                self._wake.wait(timeout=5)
                self._wake.clear()
                continue
            try:
                self._run(row)
            except Halted:
                pass
            except Exception as e:
                log.exception("download failed")
                try:
                    self._set(status="failed", error=str(e)[:500])
                except Halted:
                    pass
            with self._lock:
                self._current = self._proc = None

    def _set(self, **kw) -> None:
        """Write the state of the running download, unless the user paused or removed it."""
        kw["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in kw)
        with self._lock:
            if self._halted:
                raise Halted
            with self.app.db.tx() as c:
                c.execute(f"UPDATE downloads SET {cols} WHERE id=?", [*kw.values(), self._current])

    def _start(self, args: list[str], **kw) -> subprocess.Popen:
        with self._lock:
            if self._halted:
                raise Halted
            self._proc = subprocess.Popen(_gallery_dl() + args, env=os.environ | {"PYTHONIOENCODING": "utf-8"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **kw)
            return self._proc

    def _run(self, row):
        url = row["url"]
        dest_root = Path(self.app.settings.get("downloads_dir")).expanduser()
        dest_root.mkdir(parents=True, exist_ok=True)
        root_id = self.app.ensure_root(str(dest_root))

        # 1. count files first so the bar can be determinate (gallery-dl -g lists file URLs)
        self._set(status="counting", done=0, total=None, error=None)
        total = None
        proc = self._start(["-g", url], stderr=subprocess.DEVNULL)
        try:
            out, _ = proc.communicate(timeout=600)
            total = sum(1 for line in out.splitlines() if line.startswith(("http", "ytdl:"))) or None
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        self._set(status="downloading", total=total)

        # 2. download; the archive makes "retry" fetch only files not downloaded before
        proc = self._start(["--download-archive", str(self.app.paths.download_archive), "-d", str(dest_root), url], stderr=subprocess.STDOUT, bufsize=1)
        done, tail, dirs = 0, "", set()
        last_write = 0.0
        for line in proc.stdout:
            line = line.rstrip("\n")
            tail = (tail + line + "\n")[-LOG_TAIL:]
            path = line[2:] if line.startswith("# ") else line  # "# path" = skipped (already have it)
            if path and os.path.isabs(path) and os.path.exists(path):
                done += 1
                dirs.add(os.path.dirname(path))
            if time.time() - last_write > 0.5:
                self._set(done=done, log=tail)
                last_write = time.time()
        code = proc.wait()
        if code != 0 and done == 0:
            self._set(status="failed", done=done, log=tail, error=f"gallery-dl exited with code {code}")
            return
        # 3. index what arrived (the one exception to "index only on rescan")
        dest_dir = os.path.commonpath(dirs) if dirs else str(dest_root)  # one URL can fill several folders
        self._set(status="indexing", done=done, total=total or done, log=tail, dest=dest_dir)
        self.app.indexer.rescan([root_id], subpath=dest_dir)
        self._set(status="done", error=(f"finished with warnings (code {code})" if code else None))
