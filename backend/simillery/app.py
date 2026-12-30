"""The App container wires storage, models and services together."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from pathlib import Path

from .clusters import Clusters
from .config import Paths, Settings
from .db import Database
from .downloads import Downloads
from .duplicates import Duplicates
from .indexer import Indexer
from .jobs import Jobs
from .models import Clip, FaceAnalyzer, hardware
from .people import People
from .playable import Playable
from .probe import Probes
from .search import Searcher
from .shelf import Shelf
from .vectors import MEDIA, Vectors

log = logging.getLogger("simillery.app")


class App:
    def __init__(self, data_dir: Path | None = None, start_downloads: bool = True):
        self.paths = Paths(data_dir)
        self.settings = Settings(self.paths.data)
        self.db = Database(self.paths.db)
        url = os.environ["SG_QDRANT_URL"] if "SG_QDRANT_URL" in os.environ else self.settings.get("qdrant_url")
        self.vectors = Vectors(self.paths.qdrant, url, server_storage=self.paths.qdrant_server)
        if self.vectors.mode == "server":
            threading.Thread(target=self.vectors.start_docker, daemon=True, name="qdrant-start").start()
        self.clip = Clip(self.settings.get("clip_model"), self.settings.get("clip_pretrained"), self.paths.models / "clip")
        self.faces = FaceAnalyzer(self.paths.models)
        self.jobs = Jobs()
        self.indexer = Indexer(self)
        self.searcher = Searcher(self)
        self.clusters = Clusters(self)
        self.people = People(self)
        self.shelf = Shelf(self)
        self.playable = Playable(self.paths.playable)
        self.probes = Probes(self)
        self.duplicates = Duplicates(self)
        self.downloads = Downloads(self) if start_downloads else None
        self.sessions: set[str] = set()
        self._hw = None
        self._media_ready = False

    # ------------------------------------------------------------ helpers
    @property
    def hardware(self) -> dict:
        if self._hw is None:
            self._hw = hardware()
        return self._hw

    def ensure_media_collection(self) -> None:
        if not self._media_ready:
            self.vectors.ensure(MEDIA, self.clip.dim)
            self._media_ready = True

    def ensure_root(self, path: str) -> int:
        path = os.path.abspath(os.path.expanduser(path))
        for r in self.db.q("SELECT id, path FROM roots"):
            if path == r["path"] or path.startswith(os.path.join(r["path"], "")):
                return r["id"]
        with self.db.tx() as c:
            return c.execute("INSERT INTO roots(path, added_at) VALUES (?, ?) RETURNING id", (path, time.time())).fetchone()[0]

    def change_clip_model(self, model: str, pretrained: str) -> None:
        """A different model means different vectors: drop them and re-embed on next rescan."""
        self.settings.update({"clip_model": model, "clip_pretrained": pretrained})
        self.clip = Clip(model, pretrained, self.paths.models / "clip")
        self._media_ready = False
        with self.vectors.lock:
            if self.vectors.client.collection_exists(MEDIA):
                self.vectors.client.delete_collection(MEDIA)
        with self.db.tx() as c:
            c.execute("UPDATE media SET embed_ok=0")
            c.execute("DELETE FROM cluster_edges")
            c.execute("DELETE FROM cluster_members")
            c.execute("DELETE FROM clusters")

    def run_job(self, kind: str, label: str, fn) -> None:
        """Run fn(job) in the background, one at a time per kind."""
        if self.jobs.running(kind):
            return
        job = self.jobs.start(kind, label)

        def run():
            err = None
            try:
                fn(job)
            except Exception as e:
                log.exception("%s failed", kind)
                err = f"{type(e).__name__}: {e}"
            self.jobs.finish(job, err)

        threading.Thread(target=run, daemon=True, name=kind).start()

    def rebuild_clusters(self) -> None:
        self.run_job("clusters", "Building similarity clusters", self.clusters.build)

    # ------------------------------------------------------------ PIN
    @property
    def pin_required(self) -> bool:
        return bool(self.settings.get("pin_hash"))

    def check_pin(self, pin: str) -> bool:
        salt = bytes.fromhex(self.settings.get("pin_salt") or "")
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 200_000).hex()
        return hmac.compare_digest(digest, self.settings.get("pin_hash") or "")

    def set_pin(self, pin: str) -> None:
        if not pin:
            self.settings.update({"pin_hash": "", "pin_salt": ""})
            return
        salt = secrets.token_bytes(16)
        self.settings.update({"pin_salt": salt.hex(), "pin_hash": hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 200_000).hex()})

    def new_session(self) -> str:
        s = secrets.token_urlsafe(24)
        self.sessions.add(s)
        return s
