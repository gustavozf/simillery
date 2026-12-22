"""Download queue powered by gallery-dl. Finished downloads are indexed automatically."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("simillery.downloads")
LOG_TAIL = 4000


def _gallery_dl() -> list[str]:
    return [sys.executable, "-m", "gallery_dl"]


class Downloads:
    def __init__(self, app):
        self.app = app
        self._wake = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._current: int | None = None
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
        if ids:
            sql += f" AND id IN ({','.join('?' * len(ids))})"
            args += ids
        with self.app.db.tx() as c:
            c.execute(sql, args)
        self._wake.set()

    def remove(self, did: int) -> None:
        with self._lock:
            if self._current == did and self._proc:
                self._proc.kill()
        with self.app.db.tx() as c:
            c.execute("DELETE FROM downloads WHERE id=?", (did,))

    def clear_finished(self) -> None:
        with self.app.db.tx() as c:
            c.execute("DELETE FROM downloads WHERE status='done'")

    # ------------------------------------------------------------ worker
    def _set(self, did: int, **kw) -> None:
        kw["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in kw)
        with self.app.db.tx() as c:
            c.execute(f"UPDATE downloads SET {cols} WHERE id=?", [*kw.values(), did])

    def _loop(self):
        while True:
            row = self.app.db.one("SELECT * FROM downloads WHERE status='queued' ORDER BY id LIMIT 1")
            if row is None:
                self._wake.wait(timeout=5)
                self._wake.clear()
                continue
            try:
                self._run(row)
            except Exception as e:
                log.exception("download failed")
                self._set(row["id"], status="failed", error=str(e)[:500])

    def _exists(self, did: int) -> bool:
        return self.app.db.one("SELECT 1 FROM downloads WHERE id=?", (did,)) is not None

    def _run(self, row):
        did, url = row["id"], row["url"]
        dest_root = Path(self.app.settings.get("downloads_dir")).expanduser()
        dest_root.mkdir(parents=True, exist_ok=True)
        root_id = self.app.ensure_root(str(dest_root))

        # 1. count files first so the bar can be determinate (gallery-dl -g lists file URLs)
        self._set(did, status="counting", done=0, total=None)
        total = None
        try:
            out = subprocess.run(_gallery_dl() + ["-g", url], capture_output=True, text=True, timeout=600)
            n = sum(1 for line in out.stdout.splitlines() if line.startswith(("http", "ytdl:")))
            total = n or None
        except subprocess.TimeoutExpired:
            pass
        if not self._exists(did):
            return
        self._set(did, status="downloading", total=total)

        # 2. download; the archive makes "retry" fetch only files not downloaded before
        cmd = _gallery_dl() + ["--download-archive", str(self.app.paths.download_archive), "-d", str(dest_root), url]
        with self._lock:
            self._current = did
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                          encoding="utf-8", errors="replace")
        proc = self._proc
        done, tail, first_dir = 0, "", None
        last_write = 0.0
        for line in proc.stdout:
            line = line.rstrip("\n")
            tail = (tail + line + "\n")[-LOG_TAIL:]
            path = line[2:] if line.startswith("# ") else line  # "# path" = skipped (already have it)
            if path and os.path.isabs(path) and os.path.exists(path):
                done += 1
                first_dir = first_dir or os.path.dirname(path)
            if time.time() - last_write > 0.5:
                if not self._exists(did):
                    proc.kill()
                    break
                self._set(did, done=done, log=tail)
                last_write = time.time()
        code = proc.wait()
        with self._lock:
            self._current, self._proc = None, None
        if not self._exists(did):
            return
        if code != 0 and done == 0:
            self._set(did, status="failed", done=done, log=tail, error=f"gallery-dl exited with code {code}")
            return
        # 3. index what arrived (the one exception to "index only on rescan")
        dest_dir = first_dir or str(dest_root)
        self._set(did, status="indexing", done=done, total=total or done, log=tail, dest=dest_dir)
        self.app.indexer.rescan([root_id], subpath=dest_dir)
        self._set(did, status="done", error=(f"finished with warnings (code {code})" if code else None))
