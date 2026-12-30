"""Paths and persistent settings."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]


def default_data_dir() -> Path:
    if env := os.environ.get("SG_DATA_DIR"):
        return Path(env).expanduser()
    if (REPO / "backend").is_dir() and (REPO / "frontend").is_dir():
        return REPO / "data"  # running from the repo: keep everything generated in <repo>/data (git-ignored)
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Simillery"
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "Simillery"
    return Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "simillery"


DEFAULTS: dict = {
    "clip_model": "ViT-B-16-SigLIP2-256",
    "clip_pretrained": "webli",
    "qdrant_url": "http://localhost:6333",  # Qdrant in Docker (auto-started); empty = embedded local mode
    "cluster_granularity": "normal",  # coarse | normal | fine
    "downloads_dir": "",  # empty = <data dir>/downloads
    "blur_on_start": False,
    "thumb_size": 180,
    "slideshow_seconds": 5,
    "similar_count": 12,  # N: similar images/videos shown in the viewer
    "similar_faces_count": 6,  # M: similar faces shown per detected face
    # default minimum similarity per kind of search (None = show all); text, image and face scores use different scales
    "min_score_text": None,
    "min_score_image": None,
    "min_score_face": None,
    # clusters: members less similar than this to their cluster's centre are left out; smaller clusters are hidden
    "cluster_min_similarity": 0.0,
    "cluster_min_size": 1,
    "auto_lock_minutes": 0,  # with a PIN: lock after this long without use; 0 = never
    "pin_hash": "",
    "pin_salt": "",
    "cpu_notice_dismissed": False,
}

# Keys the frontend may never read back.
SECRET_KEYS = {"pin_hash", "pin_salt"}


def discard(path: Path) -> None:
    """Delete a file the app made. Windows refuses while it is being shown: then it stays, which does no harm."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


class Settings:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.path = data_dir / "settings.json"
        self._lock = threading.Lock()
        self._values = dict(DEFAULTS)
        if self.path.exists():
            try:
                self._values.update(json.loads(self.path.read_text("utf-8")))
            except (OSError, ValueError):
                pass  # corrupt settings fall back to defaults
        if not self._values.get("downloads_dir"):
            self._values["downloads_dir"] = str(data_dir / "downloads")

    def get(self, key: str):
        return self._values.get(key, DEFAULTS.get(key))

    def public(self) -> dict:
        return {k: v for k, v in self._values.items() if k not in SECRET_KEYS}

    def update(self, values: dict) -> None:
        with self._lock:
            for k, v in values.items():
                if k in DEFAULTS:
                    self._values[k] = v
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._values, indent=2), "utf-8")
            tmp.replace(self.path)


class Paths:
    def __init__(self, data_dir: Path | None = None):
        self.data = (data_dir or default_data_dir()).resolve()
        self.thumbs = self.data / "thumbs"
        self.faces = self.data / "faces"
        self.shelf = self.data / "removed"  # thumbnails of items taken out of the library
        self.playable = self.data / "playable"  # converted copies of videos that browsers cannot show
        self.models = self.data / "models"
        self.qdrant = self.data / "qdrant"  # embedded mode
        self.qdrant_server = self.data / "qdrant-server"  # Docker container storage (bind mount)
        self.db = self.data / "library.db"
        self.download_archive = self.data / "gallery-dl-archive.sqlite3"
        for p in (self.data, self.thumbs, self.faces, self.shelf, self.playable, self.models):
            p.mkdir(parents=True, exist_ok=True)

    def thumb(self, media_id: int) -> Path:
        shard = f"{media_id % 256:02x}"
        return self.thumbs / shard / f"{media_id}.webp"

    def face_crop(self, face_id: int) -> Path:
        shard = f"{face_id % 256:02x}"
        return self.faces / shard / f"{face_id}.webp"

    def shelf_thumb(self, shelf_id: int) -> Path:
        return self.shelf / f"{shelf_id}.webp"
