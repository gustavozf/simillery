"""Vector store: a Qdrant server (Docker, auto-started) by default, or embedded in a local folder."""
from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

MEDIA = "media"
FACES = "faces"
CONTAINER = "simillery-qdrant"
IMAGE = "qdrant/qdrant:latest"
log = logging.getLogger("simillery.vectors")


def _docker() -> str | None:
    # apps started from Finder/Explorer do not get the shell PATH, so also check the usual install spots
    found = shutil.which("docker")
    if found:
        return found
    for p in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker", "/Applications/Docker.app/Contents/Resources/bin/docker",
              r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"):
        if os.path.exists(p):
            return p
    return None


class Vectors:
    def __init__(self, path: Path, url: str = "", server_storage: Path | None = None):
        from qdrant_client import QdrantClient, models

        self.server_storage = server_storage
        self.m = models
        self.url = url
        self.mode = "server" if url else "embedded"
        self.error: str | None = None
        self.starting = False
        # shortcut: embedded mode is brute-force search; the default Qdrant server (Docker) uses HNSW and scales to millions.
        self.client = QdrantClient(url=url, timeout=60, check_compatibility=False) if url else QdrantClient(path=str(path))
        # only the embedded client needs a lock; with a server, searches must not wait behind indexing writes
        self.lock = contextlib.nullcontext() if url else threading.Lock()
        self.storage: str | None = None  # where the running container really keeps its data (None = unknown)

    # ------------------------------------------------------------ server health / docker
    def healthy(self) -> bool:
        try:
            if self.mode == "server":
                import urllib.request

                urllib.request.urlopen(self.url.rstrip("/") + "/healthz", timeout=2).close()
            self.error = None
            return True
        except Exception as e:
            self.error = ("The vector database is still loading your library. On a hard disk this can take a few minutes." if self.starting
                          else f"Can't reach the vector database at {self.url}: {type(e).__name__}")
            return False

    def wait_started(self, cancel: threading.Event) -> None:
        """Indexing started right after the app must not fail because Qdrant is still loading."""
        while self.starting and not cancel.wait(0.5):
            pass

    def start_docker(self, wait: float = 900) -> bool:
        """Start (or create) the local Qdrant container, then wait until it answers.

        A hard disk needs minutes to load a big library, so the wait is long; it ends early if the container stops."""
        self.starting = True
        try:
            return self._start_docker(wait)
        finally:
            self.starting = False

    def _start_docker(self, wait: float) -> bool:
        if self.mode != "server":
            return True
        up = self.healthy()
        host = urlparse(self.url).hostname
        if host not in ("localhost", "127.0.0.1", "::1"):
            return up  # a remote server is the user's to run
        docker = _docker()
        if up:
            # never replace a container that is answering: its vectors may be the only copy. Settings shows where they are.
            if docker:
                self._find_storage(docker)
            return True
        if not docker:
            self.error = "Docker was not found. Install Docker Desktop, or clear the vector database URL in Settings to use the embedded store."
            return False
        port = urlparse(self.url).port or 6333
        storage = self.server_storage or Path.home() / ".simillery-qdrant"
        storage.mkdir(parents=True, exist_ok=True)
        try:
            # a container made by an older version (or for another data folder) stores elsewhere: replace it.
            # Only the container goes; its old storage stays where it was.
            r = subprocess.run([docker, "inspect", "-f", "{{range .Mounts}}{{.Source}}|{{end}}", CONTAINER],
                               capture_output=True, text=True, timeout=30)
            if r.returncode == 0 and str(storage.resolve()) not in r.stdout:
                log.info("recreating %s to store vectors in %s", CONTAINER, storage)
                subprocess.run([docker, "rm", "-f", CONTAINER], capture_output=True, text=True, timeout=60)
            r = subprocess.run([docker, "start", CONTAINER], capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                r = subprocess.run(
                    [docker, "run", "-d", "--name", CONTAINER, "--restart", "unless-stopped",
                     "-e", "QDRANT__TELEMETRY_DISABLED=true",  # Qdrant reports usage statistics by default
                     "-p", f"127.0.0.1:{port}:6333", "-v", f"{storage.resolve()}:/qdrant/storage", IMAGE],
                    capture_output=True, text=True, timeout=600,
                )
            if r.returncode != 0:
                self.error = "Docker could not start Qdrant: " + (r.stderr.strip().splitlines() or ["is Docker Desktop running?"])[-1]
                return False
        except (OSError, subprocess.TimeoutExpired) as e:
            self.error = f"Docker could not start Qdrant: {e}"
            return False
        t = time.time()
        while time.time() - t < wait:
            if self.healthy():
                log.info("Qdrant container is up at %s", self.url)
                self._find_storage(docker)
                return True
            if self._inspect(docker, "{{.State.Running}} {{.State.Restarting}}") in ("false false", "true true", "false true"):
                self.error = f"The Qdrant container stopped while starting. See why with: docker logs {CONTAINER}"
                return False
            time.sleep(1)
        return False

    @staticmethod
    def _inspect(docker: str, fmt: str) -> str | None:
        try:
            r = subprocess.run([docker, "inspect", "-f", fmt, CONTAINER], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout.strip() if r.returncode == 0 else None

    def _find_storage(self, docker: str) -> None:
        out = self._inspect(docker, '[{{range $i, $m := .Mounts}}{{if $i}},{{end}}{{json $m}}{{end}}]')
        try:
            mounts = json.loads(out or "[]")
        except ValueError:
            return
        m = next((m for m in mounts if m.get("Destination") == "/qdrant/storage"), None)
        if m:
            self.storage = f"Docker volume {m['Name']}" if m.get("Type") == "volume" else m.get("Source")
            if self.server_storage and str(self.server_storage.resolve()) not in (m.get("Source") or ""):
                log.warning("Qdrant was already running and stores its vectors in %s, not in %s", self.storage, self.server_storage)

    def status(self) -> dict:
        if self.error and not self.starting:
            self.healthy()  # it may have come up since: do not keep showing an old error
        return {"mode": self.mode, "url": self.url, "ok": self.error is None, "error": self.error, "starting": self.starting,
                "storage": self.storage}

    def ensure(self, name: str, dim: int, recreate: bool = False) -> None:
        with self.lock:
            exists = self.client.collection_exists(name)
            if exists and not recreate:
                size = self.client.get_collection(name).config.params.vectors.size
                if size == dim:
                    return
            if exists:
                self.client.delete_collection(name)
            self.client.create_collection(
                name, vectors_config=self.m.VectorParams(size=dim, distance=self.m.Distance.COSINE)
            )

    def exists(self, name: str) -> bool:
        with self.lock:
            return self.client.collection_exists(name)

    def upsert(self, name: str, ids: list[int], vecs: np.ndarray, payloads: list[dict] | None = None) -> None:
        if not ids:
            return
        pts = [
            self.m.PointStruct(id=int(i), vector=v.astype(np.float32).tolist(), payload=(payloads[k] if payloads else {}))
            for k, (i, v) in enumerate(zip(ids, vecs))
        ]
        with self.lock:
            self.client.upsert(name, points=pts, wait=True)

    def delete(self, name: str, ids: list[int]) -> None:
        if not ids:
            return
        with self.lock:
            if self.client.collection_exists(name):
                self.client.delete(name, points_selector=self.m.PointIdsList(points=[int(i) for i in ids]), wait=True)

    def delete_by_media(self, name: str, media_ids: list[int]) -> None:
        if not media_ids:
            return
        with self.lock:
            if self.client.collection_exists(name):
                flt = self.m.Filter(must=[self.m.FieldCondition(key="media_id", match=self.m.MatchAny(any=[int(i) for i in media_ids]))])
                self.client.delete(name, points_selector=self.m.FilterSelector(filter=flt), wait=True)

    def get(self, name: str, ids: list[int]) -> dict[int, np.ndarray]:
        with self.lock:
            if not self.client.collection_exists(name):
                return {}
            pts = self.client.retrieve(name, ids=[int(i) for i in ids], with_vectors=True)
        return {int(p.id): np.asarray(p.vector, dtype=np.float32) for p in pts}

    def search(self, name: str, vec: np.ndarray, limit: int, only_ids: list[int] | None = None) -> list[tuple[int, float, dict]]:
        flt = self.m.Filter(must=[self.m.HasIdCondition(has_id=[int(i) for i in only_ids])]) if only_ids is not None else None
        with self.lock:
            if not self.client.collection_exists(name):
                return []
            res = self.client.query_points(
                name, query=vec.astype(np.float32).tolist(), limit=limit, query_filter=flt, with_payload=True
            )
        return [(int(p.id), float(p.score), p.payload or {}) for p in res.points]

    def scroll(self, name: str, batch: int = 2048):
        """Yield (ids, vectors) for the whole collection."""
        offset = None
        while True:
            with self.lock:
                if not self.client.collection_exists(name):
                    return
                pts, offset = self.client.scroll(name, limit=batch, offset=offset, with_vectors=True, with_payload=False)
            if pts:
                yield [int(p.id) for p in pts], np.asarray([p.vector for p in pts], dtype=np.float32)
            if offset is None:
                return

    def count(self, name: str) -> int:
        with self.lock:
            if not self.client.collection_exists(name):
                return 0
            return self.client.count(name, exact=True).count

    def close(self):
        with self.lock:
            self.client.close()
