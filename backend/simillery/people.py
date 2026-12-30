"""Who appears most: groups the faces of the library by person. No names, only groups."""
from __future__ import annotations

import numpy as np

from .vectors import FACES

JOIN = 0.45  # a face belongs to a person at this similarity to the person's average face
MERGE = 0.55  # two groups are one person at this similarity of their averages
BATCH = 512


def _unit(x: np.ndarray) -> np.ndarray:
    return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-8)


def group_faces(X: np.ndarray, step=lambda n: None) -> np.ndarray:
    """Label per face, -1 for faces that match no other. X: unit vectors, clearest faces first.

    shortcut: compares every face with every group, about 2 minutes for 200k faces; use an approximate index for millions."""
    sums = np.zeros((1024, X.shape[1]), np.float32)
    mean, size, n = sums.copy(), np.zeros(1024, np.int64), 0
    for i in range(0, len(X), BATCH):
        step(i)
        B = X[i : i + BATCH]
        label = np.full(len(B), -1)
        if n:
            sim = B @ mean[:n].T
            best = sim.argmax(1)
            label = np.where(sim[np.arange(len(B)), best] >= JOIN, best, -1)
        rest = np.flatnonzero(label < 0)
        near = B[rest] @ B[rest].T >= JOIN
        for k, r in enumerate(rest):
            if label[r] < 0:
                label[rest[near[k] & (label[rest] < 0)]] = n
                n += 1
        if n > len(sums):
            grow = max(n, 2 * len(sums)) - len(sums)
            sums, mean = (np.concatenate([a, np.zeros((grow, X.shape[1]), np.float32)]) for a in (sums, mean))
            size = np.concatenate([size, np.zeros(grow, np.int64)])
        np.add.at(sums, label, B)
        np.add.at(size, label, 1)
        used = np.unique(label)
        mean[used] = _unit(sums[used])

    # the same person can have started several groups: join them, closest first
    pairs = []
    for i in range(0, n, BATCH):
        sim = np.triu(mean[i : min(n, i + BATCH)] @ mean[:n].T, i + 1)
        a, b = np.nonzero(sim >= MERGE)
        pairs += zip(sim[a, b].tolist(), (a + i).tolist(), b.tolist())
    into = list(range(n))

    def root(k):
        while into[k] != k:
            into[k] = k = into[into[k]]
        return k

    for _, a, b in sorted(pairs, reverse=True):
        a, b = root(a), root(b)
        if a != b and float(mean[a] @ mean[b]) >= MERGE:
            into[b] = a
            sums[a] += sums[b]
            size[a] += size[b]
            mean[a] = _unit(sums[a])

    keep = np.array([k for k in range(n) if into[k] == k and size[k] > 1], dtype=np.int64)
    out = np.full(len(X), -1)
    if len(keep):
        for i in range(0, len(X), BATCH):
            sim = X[i : i + BATCH] @ mean[keep].T
            best = sim.argmax(1)
            out[i : i + BATCH] = np.where(sim[np.arange(len(best)), best] >= JOIN, best, -1)
    return out


class People:
    def __init__(self, app):
        self.app = app

    def build(self, job=None) -> None:
        """Sets faces.person_id: 0 = nobody who appears twice; NULL stays for faces found later."""
        db = self.app.db
        score = {r["id"]: r["score"] for r in db.q("SELECT id, score FROM faces")}
        ids, parts = [], []
        for batch, vecs in self.app.vectors.scroll(FACES):
            have = [k for k, i in enumerate(batch) if i in score]
            ids += [batch[k] for k in have]
            parts.append(vecs[have])
            if job and job.cancel.is_set():
                return
        person = dict.fromkeys(score, 0)
        if ids:
            X = _unit(np.concatenate(parts))
            order = sorted(range(len(ids)), key=lambda k: -score[ids[k]])
            if job:
                job.total = len(ids)

            def step(n):
                if job:
                    job.done = n
                    if job.cancel.is_set():
                        raise InterruptedError

            try:
                labels = group_faces(X[order], step)
            except InterruptedError:
                return
            groups: dict[int, list[int]] = {}
            for k, label in zip(order, labels):
                if label >= 0:
                    groups.setdefault(int(label), []).append(ids[k])
            for members in groups.values():  # named after its oldest face, so that links survive an update
                person.update(dict.fromkeys(members, min(members)))
        with db.tx() as c:
            c.executemany("UPDATE faces SET person_id=? WHERE id=?", [(p, f) for f, p in person.items()])
        if job:
            job.done = len(ids)

    def list(self, offset: int = 0, limit: int = 200, only: int | None = None) -> dict:
        db = self.app.db
        # with max() SQLite takes the other columns from the row of the maximum: the clearest face stands for the person
        sql = ("SELECT f.person_id AS id, f.id AS face_id, count(DISTINCT f.media_id) AS count, max(f.score), count(*) OVER () AS total FROM faces f JOIN media m ON m.id = f.media_id "
               f"WHERE m.hidden = 0 AND f.person_id {'= ?' if only else '> 0'} GROUP BY f.person_id")
        args = [only] if only else []
        rows = db.q(f"{sql} {'' if only else 'HAVING count > 1'} ORDER BY count DESC, f.person_id LIMIT ? OFFSET ?", [*args, limit, offset])
        new = db.one("SELECT count(*) FROM faces WHERE person_id IS NULL")[0]
        return {"items": [{k: r[k] for k in ("id", "face_id", "count")} for r in rows], "new": new,
                "built": db.one("SELECT 1 FROM faces WHERE person_id IS NOT NULL LIMIT 1") is not None,
                "total": rows[0]["total"] if rows else 0}
