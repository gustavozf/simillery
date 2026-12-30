"""One query model for Library, Search, Galleries, Favorites and Clusters.

A query = optional vector part (text, similar-to images, a face) + SQL filters + sort.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3

import numpy as np

from .vectors import FACES, MEDIA

TOP_K = 2000  # results a vector query ranks, unless it asks for more (top_k)
MAX_TOP_K = 100_000
EXACT_FILTER_LIMIT = 20000  # below this many filtered items, rank exactly inside the filter
REFILL_BELOW = 200  # above it, filter the TOP_K afterwards, unless fewer than this (one page) are left

SORTS = {
    "taken": "COALESCE(m.taken_at, m.mtime)",
    "added": "m.added_at",
    "name": "m.name COLLATE NOCASE",
    "size": "m.size",
    "random": "shuffle(m.id, {seed})",
}

SUMMARY_COLS = "m.id, m.name, m.kind, m.width, m.height, m.duration, m.favorite, m.hidden, m.taken_at, m.face_count, m.thumb_ok, m.gallery_id"


def under(folder: str) -> list[str]:
    """[from, to) of the paths inside a folder, in SQLite's text order."""
    prefix = os.path.join(folder, "")
    return [prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)]


def build_where(f: dict) -> tuple[str, list]:
    """Translate filter JSON into a SQL WHERE clause over media alias m."""
    w, a = [], []
    if f.get("hidden") == "only":
        w.append("m.hidden = 1")
    elif not f.get("hidden"):
        w.append("m.hidden = 0")
    if f.get("kind") in ("image", "video"):
        w.append("m.kind = ?")
        a.append(f["kind"])
    if f.get("favorite"):
        w.append("m.favorite = 1")
    if f.get("date_from") is not None:
        w.append("COALESCE(m.taken_at, m.mtime) >= ?")
        a.append(float(f["date_from"]))
    if f.get("date_to") is not None:
        w.append("COALESCE(m.taken_at, m.mtime) <= ?")
        a.append(float(f["date_to"]))
    if cams := f.get("camera"):
        w.append(f"m.camera IN ({','.join('?' * len(cams))})")
        a.extend(cams)
    for tag in f.get("tags") or []:
        w.append("EXISTS (SELECT 1 FROM media_tags mt JOIN tags t ON t.id = mt.tag_id WHERE mt.media_id = m.id AND t.name = ?)")
        a.append(tag)
    if f.get("root_id"):
        w.append("m.root_id = ?")
        a.append(int(f["root_id"]))
    if f.get("gallery_id"):
        w.append("m.gallery_id = ?")
        a.append(int(f["gallery_id"]))
    if f.get("album_id"):
        w.append("m.id IN (SELECT media_id FROM album_items WHERE album_id = ?)")
        a.append(int(f["album_id"]))
    if f.get("person_id"):
        w.append("m.id IN (SELECT media_id FROM faces WHERE person_id = ?)")
        a.append(int(f["person_id"]))
    if folder := f.get("folder"):  # everything in it, at any depth
        w.append("m.path >= ? AND m.path < ?")
        a += under(folder)
    if f.get("cluster_id"):
        w.append("m.id IN (SELECT media_id FROM cluster_members WHERE cluster_id = ? AND dist <= ?)")
        a += [int(f["cluster_id"]), float(f.get("cluster_max_dist", 2.0))]
    if name := (f.get("name") or "").strip():
        w.append("m.path LIKE ? ESCAPE '\\'")
        a.append("%" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    face_conds, face_args = [], []
    if f.get("gender") in ("female", "male"):
        face_conds.append("fc.gender = ?")
        face_args.append(f["gender"])
    if f.get("age_min") is not None:
        face_conds.append("fc.age >= ?")
        face_args.append(float(f["age_min"]))
    if f.get("age_max") is not None:
        face_conds.append("fc.age <= ?")
        face_args.append(float(f["age_max"]))
    if face_conds:
        w.append(f"EXISTS (SELECT 1 FROM faces fc WHERE fc.media_id = m.id AND {' AND '.join(face_conds)})")
        a.extend(face_args)
    elif f.get("has_faces"):
        w.append("m.face_count > 0")
    return (" AND ".join(w) or "1"), a


def fts_query(text: str) -> str:
    """Every word must match, as a prefix: 'beach 2019' -> "beach"* AND "2019"*."""
    words = re.findall(r"\w+", text, flags=re.UNICODE)
    return " AND ".join(f'"{w}"*' for w in words)


class Searcher:
    def __init__(self, app):
        self.app = app
        self._text_cache: dict[tuple, np.ndarray] = {}

    # ---------------------------------------------------------------- candidates
    def _query_vector(self, q: dict) -> np.ndarray | None:
        vecs = []
        text = (q.get("text") or "").strip()
        if text and q.get("mode", "semantic") == "semantic":
            vecs.append(self._text_vector(text))
        if sim := q.get("similar"):
            got = self.app.vectors.get(MEDIA, sim)
            vecs.extend(got.values())
        if q.get("probe") and q.get("probe_face") is None:  # an image from outside the library
            vecs.append(self.app.probes.get(q["probe"]).vector)
        if not vecs:
            return None
        v = np.mean(vecs, axis=0)
        return v / (np.linalg.norm(v) + 1e-8)

    def _text_vector(self, text: str) -> np.ndarray:
        """Every page of results and every move of the threshold slider asks for the same text again."""
        key = (id(self.app.clip), text)
        if key not in self._text_cache:
            if len(self._text_cache) >= 64:
                self._text_cache.clear()
            self._text_cache[key] = self.app.clip.encode_text([text])[0]
        return self._text_cache[key]

    def _face_vector(self, q: dict) -> np.ndarray | None:
        if q.get("probe") and q.get("probe_face") is not None:
            faces = self.app.probes.get(q["probe"]).faces
            i = int(q["probe_face"])
            return faces[i][0] if 0 <= i < len(faces) else None
        return self.app.vectors.get(FACES, [int(q["face"])]).get(int(q["face"]))

    def ranked_ids(self, q: dict, where: str, args: list, info: dict | None = None) -> list[int] | None:
        """Ids in relevance order, already filtered; None when the query has no vector part.

        q["min_score"] drops matches below that similarity (face score for face queries, else image/text score);
        info["range"] receives the (min, max) similarity of all candidates, so the UI can size its slider."""
        db, vec_store = self.app.db, self.app.vectors
        vec = self._query_vector(q)
        face_id = q.get("face") or (q.get("probe") and q.get("probe_face") is not None)
        if vec is None and q.get("similar"):
            return []  # that item is gone, or was not analysed yet
        if vec is None and not face_id:
            return None

        filtered = where.strip() not in ("1", "m.hidden = 0")
        top = max(1, min(int(q.get("top_k") or TOP_K), MAX_TOP_K))
        info = {} if info is None else info
        only = None
        if filtered:
            n = db.one(f"SELECT count(*) FROM media m WHERE {where}", args)[0]
            if n <= EXACT_FILTER_LIMIT:
                only = [r[0] for r in db.q(f"SELECT m.id FROM media m WHERE {where}", args)]
                if not only:
                    return []

        scores: dict[int, float] = {}
        if face_id:
            fv = self._face_vector(q)
            if fv is None:
                return []
            hits = vec_store.search(FACES, fv, top)
            info["capped"] = len(hits) >= top
            for _, score, payload in hits:
                mid = payload.get("media_id")
                if mid is not None and score > scores.get(mid, -1):
                    scores[mid] = score
            if only is not None:
                keep = set(only)
                scores = {k: v for k, v in scores.items() if k in keep}
            scores = self._threshold(q, scores, info)
            if vec is not None and scores:
                # face first, then let text / similar re-rank among the face matches
                for mid, s, _ in vec_store.search(MEDIA, vec, len(scores), only_ids=list(scores)):
                    scores[mid] += 0.5 * s
        else:
            scores = {mid: s for mid, s, _ in vec_store.search(MEDIA, vec, top, only_ids=only)}
            info["capped"] = len(scores) >= top
            if filtered and only is None and len(scores) >= top and len(self._intersect(list(scores), where, args)) < REFILL_BELOW:
                # few of the closest items pass this broad filter: rank inside the filter instead, slower but complete
                only = [r[0] for r in db.q(f"SELECT m.id FROM media m WHERE {where}", args)]
                scores = {mid: s for mid, s, _ in vec_store.search(MEDIA, vec, top, only_ids=only)}
                info["capped"] = len(scores) >= top
            scores = self._threshold(q, scores, info)

        ids = sorted(scores, key=lambda k: -scores[k])
        for sim in q.get("similar") or []:  # an image is not "similar to itself"
            if sim in scores and len(q.get("similar")) == 1:
                ids.remove(sim)
        if where.strip() != "1" and only is None and ids:  # also takes hidden items out
            ids = self._intersect(ids, where, args)
        return ids

    @staticmethod
    def _threshold(q: dict, scores: dict[int, float], info: dict) -> dict[int, float]:
        sims = q.get("similar") or []
        rest = [v for k, v in scores.items() if not (len(sims) == 1 and k == sims[0])]  # ignore the query image itself
        if rest:
            info["range"] = [min(rest), max(rest)]
        lo = q.get("min_score")
        if lo is None:
            return scores
        kept = {k: v for k, v in scores.items() if v >= float(lo)}
        if len(kept) < len(scores):
            info["capped"] = False  # everything past the limit is below the minimum too
        return kept

    def _intersect(self, ids: list[int], where: str, args: list) -> list[int]:
        keep = set()
        for i in range(0, len(ids), 900):
            chunk = ids[i : i + 900]
            keep.update(r[0] for r in self.app.db.q(
                f"SELECT m.id FROM media m WHERE m.id IN ({','.join('?' * len(chunk))}) AND {where}", chunk + list(args)))
        return [i for i in ids if i in keep]

    # ---------------------------------------------------------------- public
    def ids(self, q: dict) -> list[int]:
        """Every id of a result, in its order (for "select all")."""
        return [r["id"] for r in self.search({**q, "offset": 0}, everything=True)["items"]]

    def timeline(self, q: dict) -> list[dict]:
        """How many items each month has, in the order of the list (which must be sorted by date)."""
        return self.search(q, months=True)["items"]

    def search(self, q: dict, everything: bool = False, months: bool = False) -> dict:
        db = self.app.db
        f = dict(q.get("filters") or {})
        if f.get("cluster_id"):  # opening a cluster shows the same members as its card
            f["cluster_max_dist"] = 1.0 - float(self.app.settings.get("cluster_min_similarity") or 0.0)
        where, args = build_where(f)
        text = (q.get("text") or "").strip()
        if text and q.get("mode") == "exact":
            match = fts_query(text)
            if match:
                where += " AND m.id IN (SELECT rowid FROM media_fts WHERE media_fts MATCH ?)"
                args.append(match)
        offset, limit = int(q.get("offset", 0)), min(int(q.get("limit", 200)), 1000)
        cols = "m.id" if everything else SUMMARY_COLS
        if everything:
            limit = -1

        try:
            info: dict = {}
            ranked = self.ranked_ids(q, where, args, info)
        except sqlite3.OperationalError:
            ranked = []
        if ranked is not None and q.get("sort", "relevance") == "relevance" and not months:
            rows = [{"id": i} for i in ranked] if everything else self._rows(ranked[offset : offset + limit])
            return {"items": rows, "total": len(ranked), "ranked": True, "capped": info.get("capped", False),
                    "score_range": info.get("range")}
        if ranked is not None:  # vector query with an explicit sort: sort the candidates
            if not ranked:
                return {"items": [], "total": 0, "ranked": False, "capped": False, "score_range": info.get("range")}
            where += " AND m.id IN (SELECT value FROM json_each(?))"
            args.append(json.dumps(ranked))

        order = SORTS.get(q.get("sort") or "taken", SORTS["taken"]).replace("{seed}", str(int(q.get("seed") or 0)))
        direction = "ASC" if q.get("order") == "asc" else "DESC"
        # The browse indexes help only when nothing else filters or sorts. SQLite cannot tell, and would fetch every row
        # through them in random order; the "+" keeps it from using them.
        off = where.replace("m.hidden = 0", "+m.hidden = 0")
        plain = where in ("m.hidden = 0", "m.hidden = 0 AND m.gallery_id = ?")
        if months:
            month = f"strftime('%Y-%m', {SORTS['taken']}, 'unixepoch', 'localtime')"
            return {"items": [dict(r) for r in db.q(f"SELECT {month} AS month, count(*) AS count FROM media m WHERE {where if plain else off} GROUP BY 1 ORDER BY 1 {direction}", args)]}
        try:
            total = db.one(f"SELECT count(*) FROM media m WHERE {where if plain else off}", args)[0]
            # shortcut: OFFSET paging walks the index up to the page (5 ms at 100k rows); keyset paging for many millions.
            rows = db.q(
                f"SELECT {cols} FROM media m WHERE {where if plain and order == SORTS['taken'] else off} ORDER BY {order} {direction}, m.id {direction} LIMIT ? OFFSET ?",
                args + [limit, offset],
            )
        except sqlite3.OperationalError:  # e.g. an FTS query it cannot parse
            return {"items": [], "total": 0, "ranked": False, "capped": False}
        return {"items": [dict(r) for r in rows], "total": total, "ranked": False, "capped": info.get("capped", False), "score_range": info.get("range")}

    def _rows(self, ids: list[int]) -> list[dict]:
        if not ids:
            return []
        rows = self.app.db.q(f"SELECT {SUMMARY_COLS} FROM media m WHERE m.id IN ({','.join('?' * len(ids))})", ids)
        by_id = {r["id"]: dict(r) for r in rows}
        return [by_id[i] for i in ids if i in by_id]
