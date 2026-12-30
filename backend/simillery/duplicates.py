"""Finds copies of the same picture or video: exact copies (same content) and look-alikes (resized, saved again)."""
from __future__ import annotations

import logging
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image

from . import media as M
from .search import SUMMARY_COLS
from .vectors import MEDIA

log = logging.getLogger("simillery.duplicates")
MAX_BITS = 4  # look-alikes: at most this many of the 64 bits of the picture hash differ...
MIN_COSINE = 0.9  # ...and the image model agrees
BANDS = [(0, 13), (13, 13), (26, 13), (39, 13), (52, 12)]  # 5 bands: with 4 differing bits, one band is always equal
CHUNK = 900


class Duplicates:
    def __init__(self, app):
        self.app = app

    # ------------------------------------------------------------ finding
    def find(self, job) -> None:
        exact = self._exact(job)
        if job.cancel.is_set():
            return
        extra = {m for g in exact for m in g[1:]}
        near = self._near(job, extra)
        if job.cancel.is_set():
            return
        db = self.app.db
        dismissed = {r[0] for r in db.q("SELECT key FROM dup_dismissed")}
        with db.tx() as c:
            c.execute("DELETE FROM dup_members")
            c.execute("DELETE FROM dup_groups")
            for kind, groups in (("exact", exact), ("near", near)):
                for g in groups:
                    if _key(g) in dismissed:
                        continue
                    gid = c.execute("INSERT INTO dup_groups(kind) VALUES (?) RETURNING id", (kind,)).fetchone()[0]
                    # items removed while this was running are left out
                    c.executemany("INSERT INTO dup_members(group_id, media_id) SELECT ?, id FROM media WHERE id=?", [(gid, m) for m in g])

    def _best_first(self, ids: list[int]) -> list[int]:
        """The copy to keep comes first: most pixels, then biggest file, then the oldest, then the shortest path."""
        rows = []
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i : i + CHUNK]
            rows += self.app.db.q(f"SELECT id, width, height, size, mtime, path FROM media WHERE id IN ({','.join('?' * len(chunk))})", chunk)
        rows.sort(key=lambda r: (-(r["width"] or 0) * (r["height"] or 0), -r["size"], r["mtime"], len(r["path"]), r["path"]))
        return [r["id"] for r in rows]

    def _exact(self, job) -> list[list[int]]:
        db = self.app.db
        # equal files have equal sizes, so only those need reading
        todo = db.q("SELECT id, path FROM media WHERE fp IS NULL AND hidden=0 AND size IN (SELECT size FROM media WHERE hidden=0 GROUP BY size HAVING count(*) > 1)")
        self._fill(job, "Comparing files", todo, "fp", lambda r: M.fingerprint(r["path"]))
        groups = defaultdict(list)
        for r in db.q("SELECT id, fp FROM media WHERE hidden=0 AND fp IN (SELECT fp FROM media WHERE fp IS NOT NULL AND hidden=0 GROUP BY fp HAVING count(*) > 1)"):
            groups[r["fp"]].append(r["id"])
        return [self._best_first(g) for g in groups.values()]

    def _fill(self, job, label: str, rows, col: str, fn) -> None:
        """Compute a missing column for these items, on several threads. Kept, so the next search is quick."""
        def one(r):
            try:
                return fn(r), r["id"]
            except Exception:
                return None

        job.label, job.done, job.total = label, 0, len(rows)
        with ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 4))) as pool:
            for i in range(0, len(rows), 256):
                if job.cancel.is_set():
                    return
                done = [d for d in pool.map(one, rows[i : i + 256]) if d]
                with self.app.db.tx() as c:
                    c.executemany(f"UPDATE media SET {col}=? WHERE id=?", done)
                job.done += len(rows[i : i + 256])

    def _near(self, job, skip: set[int]) -> list[list[int]]:
        db = self.app.db

        def from_thumb(r):
            with Image.open(self.app.paths.thumb(r["id"])) as im:
                return M.phash(im)

        self._fill(job, "Looking at pictures", db.q("SELECT id FROM media WHERE phash IS NULL AND thumb_ok=1 AND hidden=0"), "phash", from_thumb)
        if job.cancel.is_set():
            return []
        job.label, job.done, job.total = "Grouping look-alikes", 0, None
        rows = [r for r in db.q("SELECT id, kind, width, height, duration, phash FROM media WHERE hidden=0 AND phash IS NOT NULL AND phash != 0") if r["id"] not in skip]
        info = {r["id"]: r for r in rows}
        by_hash = defaultdict(list)
        for r in rows:
            by_hash[r["phash"] & 0xFFFFFFFFFFFFFFFF].append(r["id"])
        near = defaultdict(set)  # item -> items that look like it

        def link(xs, ys):
            for a in xs:
                for b in ys:
                    if a != b and _same_shape(info[a], info[b]):
                        near[a].add(b)
                        near[b].add(a)

        for ids in by_hash.values():
            if len(ids) > 1:
                # shortcut: with hundreds of equal pictures only the first 200 are compared; the next search finds the rest.
                link(ids[:200], ids[:200])
        for a, b in _close_pairs(np.fromiter(by_hash, dtype=np.uint64, count=len(by_hash)), job):
            link(by_hash[a][:200], by_hash[b][:200])
        self._confirm(near)

        groups, used = [], set()
        for a in self._best_first([k for k, v in near.items() if v]):
            g = [a, *sorted(near[a] - used - {a})] if a not in used else []
            if len(g) > 1:  # everything in a group looks like its best copy, so groups do not drift
                used.update(g)
                groups.append(g)
        return groups

    def _confirm(self, near: dict[int, set[int]]) -> None:
        """Two pictures can have close hashes by chance: drop the pairs that the image model finds different."""
        ids = sorted(k for k, v in near.items() if v)
        pairs = [(a, b) for a in ids for b in near[a] if a < b]
        for i in range(0, len(pairs), 1000):
            chunk = pairs[i : i + 1000]
            vecs = self.app.vectors.get(MEDIA, sorted({x for p in chunk for x in p}))
            for a, b in chunk:
                va, vb = vecs.get(a), vecs.get(b)
                if va is not None and vb is not None and float(va @ vb) / (float(np.linalg.norm(va) * np.linalg.norm(vb)) + 1e-8) < MIN_COSINE:
                    near[a].discard(b)
                    near[b].discard(a)

    # ------------------------------------------------------------ showing
    def list(self, kind: str, offset: int = 0, limit: int = 50) -> dict:
        db = self.app.db
        # a group is over once fewer than two of its items are still in the library and visible
        live = ("SELECT d.group_id AS gid, count(*) AS n FROM dup_members d JOIN dup_groups g ON g.id=d.group_id "
                "JOIN media m ON m.id=d.media_id WHERE g.kind=? AND m.hidden=0 GROUP BY d.group_id HAVING n > 1")
        total, copies = db.one(f"SELECT count(*), COALESCE(sum(n - 1), 0) FROM ({live})", (kind,))
        gids = [r["gid"] for r in db.q(f"{live} ORDER BY d.group_id LIMIT ? OFFSET ?", (kind, limit, offset))]
        items = {g: [] for g in gids}
        if gids:
            for r in db.q(f"SELECT d.group_id AS gid, {SUMMARY_COLS}, m.size, m.path, m.mtime FROM dup_members d JOIN media m ON m.id=d.media_id "
                          f"WHERE m.hidden=0 AND d.group_id IN ({','.join('?' * len(gids))})", gids):
                items[r["gid"]].append({k: r[k] for k in r.keys() if k != "gid"})
        rank = {m: k for k, m in enumerate(self._best_first([i["id"] for g in items.values() for i in g]))}
        for g in items.values():
            g.sort(key=lambda i: rank[i["id"]])
        return {"groups": [{"id": g, "items": items[g]} for g in gids], "total": total, "copies": copies,
                "counts": {k: db.one(f"SELECT count(*) FROM ({live})", (k,))[0] for k in ("exact", "near")}}

    # ------------------------------------------------------------ deciding
    def resolve(self, choices: list[dict]) -> list[int]:
        """choices: [{id: group, keep: [media ids]}]. The others leave the library (their files stay on the drive);
        what the user made for them goes to the first kept copy."""
        db, out, into = self.app.db, [], []
        for ch in choices:
            members = {r[0] for r in db.q("SELECT media_id FROM dup_members d JOIN media m ON m.id=d.media_id WHERE group_id=? AND m.hidden=0", (int(ch["id"]),))}
            keep = [int(k) for k in ch.get("keep", []) if int(k) in members]
            if not keep:
                raise ValueError("At least one copy has to stay")
            keep = self._best_first(keep)
            drop = sorted(members - set(keep))
            out += drop
            into += [(d, keep[0]) for d in drop]
        data = self.app.shelf.user_data(out)
        with db.tx() as c:
            for d, k in into:
                self.app.shelf.give(c, k, data.get(d, {}))
        return self.app.shelf.remove(out)

    def resolve_all_exact(self) -> list[int]:
        choices, offset = [], 0
        while groups := self.list("exact", offset, 500)["groups"]:
            choices += [{"id": g["id"], "keep": [g["items"][0]["id"]]} for g in groups]
            offset += 500
        return self.resolve(choices)

    def dismiss(self, group_id: int) -> None:
        with self.app.db.tx() as c:
            ids = [r[0] for r in c.execute("SELECT media_id FROM dup_members WHERE group_id=?", (group_id,))]
            c.execute("INSERT OR IGNORE INTO dup_dismissed(key) VALUES (?)", (_key(ids),))
            c.execute("DELETE FROM dup_groups WHERE id=?", (group_id,))


def _key(ids: list[int]) -> str:
    return ",".join(map(str, sorted(ids)))


def _same_shape(a, b) -> bool:
    """Copies keep their proportions, and videos their length."""
    if a["kind"] != b["kind"]:
        return False
    if a["kind"] == "video" and abs((a["duration"] or 0) - (b["duration"] or 0)) > 0.5:
        return False
    if not (a["width"] and a["height"] and b["width"] and b["height"]):
        return True
    ra, rb = a["width"] / a["height"], b["width"] / b["height"]
    return abs(ra - rb) / max(ra, rb) < 0.03


def _close_pairs(hashes: np.ndarray, job=None):
    """Pairs of different hashes with at most MAX_BITS differing bits, each once."""
    for band, (shift, width) in enumerate(BANDS):
        keys = (hashes >> np.uint64(shift)) & np.uint64((1 << width) - 1)
        order = np.argsort(keys, kind="stable")
        starts = np.flatnonzero(np.r_[True, np.diff(keys[order].astype(np.int64)) != 0])
        for idx in np.split(order, starts[1:]):
            if job is not None and job.cancel.is_set():
                return
            hs = hashes[idx]
            for i in range(len(hs) - 1):
                x = hs[i + 1 :] ^ hs[i]
                for j in np.flatnonzero(np.bitwise_count(x) <= MAX_BITS):
                    d = int(x[j])
                    # found in an earlier band already?
                    if not any((d >> s) & ((1 << w) - 1) == 0 for s, w in BANDS[:band]):
                        yield int(hs[i]), int(hs[i + 1 + j])
