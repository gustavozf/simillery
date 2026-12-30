"""Search with an image that is not in the library. Kept in memory only, and only the last few."""
from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from io import BytesIO

import numpy as np

from . import media as M

KEEP = 20


@dataclass
class Probe:
    vector: np.ndarray
    thumb: bytes
    faces: list[tuple[np.ndarray, bytes]] = field(default_factory=list)  # (vector, crop)


def _webp(im) -> bytes:
    buf = BytesIO()
    im.save(buf, "WEBP", quality=82)
    return buf.getvalue()


class Probes:
    def __init__(self, app):
        self.app = app
        self._items: OrderedDict[str, Probe] = OrderedDict()
        self._lock = threading.Lock()

    def add(self, data: bytes) -> dict:
        im = M.open_image(BytesIO(data), M.FACE_SIDE)
        small = im.copy()
        small.thumbnail((M.THUMB_SIDE, M.THUMB_SIDE))
        p = Probe(self.app.clip.encode_images([small])[0], _webp(small))
        for f in sorted(self.app.faces.analyze(im), key=lambda f: -f.score)[:12]:
            p.faces.append((f.embedding, _webp(M.face_crop(im, f.box))))
        key = secrets.token_urlsafe(8)
        with self._lock:
            self._items[key] = p
            while len(self._items) > KEEP:
                self._items.popitem(last=False)
        return {"id": key, "faces": len(p.faces)}

    def get(self, key: str) -> Probe:
        with self._lock:
            if key not in self._items:
                raise LookupError("This image is not in memory any more. Choose it again.")
            self._items.move_to_end(key)
            return self._items[key]
