"""Similarity clusters over the whole library (MiniBatchKMeans on CLIP vectors).

Built by a background job; views then filter clusters live by any query.
"""
from __future__ import annotations

import json
import logging
import math

import numpy as np

from .search import build_where, fts_query
from .vectors import MEDIA

log = logging.getLogger("simillery.clusters")
GRANULARITY = {"coarse": 0.5, "normal": 1.0, "fine": 2.0}


def choose_k(n: int, granularity: str) -> int:
    return int(max(2, min(n, 3000, round(math.sqrt(n / 2) * GRANULARITY.get(granularity, 1.0)))))


class Clusters:
    def __init__(self, app):
        self.app = app

    def build(self, job=None) -> None:
        from sklearn.cluster import MiniBatchKMeans

        app, db = self.app, self.app.db
        valid = {r[0] for r in db.q("SELECT id FROM media")}
        ids, chunks = [], []
        # shortcut: holds all vectors in RAM (1M x 512 float32 = 2 GB); sample + assign in batches beyond that.
        for batch_ids, vecs in app.vectors.scroll(MEDIA):
            keep = [k for k, i in enumerate(batch_ids) if i in valid]
            ids.extend(batch_ids[k] for k in keep)
            chunks.append(vecs[keep])
            if job:
                job.done = len(ids)
                if job.cancel.is_set():
                    return
        if len(ids) < 2:
            with db.tx() as c:
                c.execute("DELETE FROM cluster_edges")
                c.execute("DELETE FROM cluster_members")
                c.execute("DELETE FROM clusters")
            return
        X = np.concatenate(chunks)
        X /= np.linalg.norm(X, axis=1, keepdims=True) + 1e-8
        k = choose_k(len(ids), app.settings.get("cluster_granularity"))
        km = MiniBatchKMeans(n_clusters=k, batch_size=4096, n_init=3, random_state=0)
        labels = km.fit_predict(X)
        C = km.cluster_centers_
        C /= np.linalg.norm(C, axis=1, keepdims=True) + 1e-8
        dist = 1.0 - np.einsum("ij,ij->i", X, C[labels])

        used = sorted(set(labels.tolist()))
        C = C[used]
        remap = {old: new for new, old in enumerate(used)}
        labels = np.array([remap[l] for l in labels])

        # 2D starting layout: first two principal components of the centroids
        Cc = C - C.mean(axis=0)
        _, _, vt = np.linalg.svd(Cc, full_matrices=False)
        xy = Cc @ vt[:2].T
        xy /= np.abs(xy).max() + 1e-8

        # edges: each cluster links to its 3 most similar clusters if clearly related
        S = C @ C.T
        np.fill_diagonal(S, -1)
        thr = float(np.quantile(S[S > -1], 0.9)) if len(C) > 2 else 0.0
        edges = set()
        for i in range(len(C)):
            for j in np.argsort(-S[i])[:3]:
                if S[i, j] >= thr:
                    edges.add((min(i, int(j)), max(i, int(j))))

        with db.tx() as c:
            c.execute("DELETE FROM cluster_edges")
            c.execute("DELETE FROM cluster_members")
            c.execute("DELETE FROM clusters")
            cid_of = {}
            for ci in range(len(C)):
                members = np.where(labels == ci)[0]
                order = members[np.argsort(dist[members])]
                covers = [ids[m] for m in order[:4]]
                cur = c.execute(
                    "INSERT INTO clusters(size, cover_ids, centroid, x, y) VALUES (?,?,?,?,?) RETURNING id",
                    (len(members), json.dumps(covers), C[ci].astype(np.float32).tobytes(), float(xy[ci, 0]), float(xy[ci, 1])),
                )
                cid_of[ci] = cur.fetchone()[0]
            c.executemany(
                "INSERT INTO cluster_members(media_id, cluster_id, dist) VALUES (?,?,?)",
                [(ids[i], cid_of[int(labels[i])], float(dist[i])) for i in range(len(ids))],
            )
            c.executemany(
                "INSERT INTO cluster_edges(a, b, sim) VALUES (?,?,?)",
                [(cid_of[a], cid_of[b], float(S[a, b])) for a, b in edges],
            )

    def query(self, q: dict) -> dict:
        """Clusters narrowed to the members matching the query; empty clusters disappear."""
        app, db = self.app, self.app.db
        f = dict(q.get("filters") or {})
        f.pop("cluster_id", None)
        where, args = build_where(f)
        text = (q.get("text") or "").strip()
        if text and q.get("mode") == "exact" and (match := fts_query(text)):
            where += " AND m.id IN (SELECT rowid FROM media_fts WHERE media_fts MATCH ?)"
            args.append(match)
        ranked = app.searcher.ranked_ids(q, where, args) if (text and q.get("mode", "semantic") == "semantic") or q.get("similar") or q.get("face") or q.get("probe") else None
        conn = db.conn()
        cand_sql = ""
        if ranked is not None:
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS _cand(id INTEGER PRIMARY KEY)")
            conn.execute("DELETE FROM _cand")
            conn.executemany("INSERT OR IGNORE INTO _cand(id) VALUES (?)", [(i,) for i in ranked])
            cand_sql = " AND m.id IN (SELECT id FROM _cand)"
        unfiltered = where.strip() == "m.hidden = 0" and not cand_sql
        max_dist = 1.0 - float(app.settings.get("cluster_min_similarity") or 0.0)
        min_size = max(1, int(app.settings.get("cluster_min_size") or 1))
        seen = "1" if f.get("hidden") else "m2.hidden = 0"
        rows = db.q(
            f"""SELECT cluster_id, media_id, cnt FROM (
                    SELECT cm.cluster_id, cm.media_id,
                           row_number() OVER (PARTITION BY cm.cluster_id ORDER BY cm.dist) AS rn,
                           count(*) OVER (PARTITION BY cm.cluster_id) AS cnt
                    FROM cluster_members cm JOIN media m ON m.id = cm.media_id
                    WHERE {where}{cand_sql} AND cm.dist <= ? AND cm.cluster_id IN (
                        -- size counts the whole cluster (after the similarity cut), not just the items matching a search
                        SELECT c2.cluster_id FROM cluster_members c2 JOIN media m2 ON m2.id = c2.media_id
                        WHERE {seen} AND c2.dist <= ? GROUP BY c2.cluster_id HAVING count(*) >= ?))
                WHERE rn <= 12""",
            args + [max_dist, max_dist, min_size],
        )
        info: dict[int, dict] = {}
        for r in rows:
            d = info.setdefault(r["cluster_id"], {"count": r["cnt"], "cover_ids": []})
            d["cover_ids"].append(r["media_id"])
        meta = {r["id"]: r for r in db.q("SELECT id, size, x, y FROM clusters")}
        out = []
        for cid, d in info.items():
            m = meta.get(cid)
            if m is None:
                continue
            out.append({"id": cid, "count": d["count"], "size": m["size"], "cover_ids": d["cover_ids"], "x": m["x"], "y": m["y"]})
        out.sort(key=lambda c: -c["count"])
        visible = {c["id"] for c in out}
        edges = [dict(e) for e in db.q("SELECT a, b, sim FROM cluster_edges") if e["a"] in visible and e["b"] in visible]
        built = db.one("SELECT count(*) FROM clusters")[0] > 0
        return {"clusters": out, "edges": edges, "built": built, "filtered": not unfiltered}
