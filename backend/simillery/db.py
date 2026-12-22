"""SQLite storage: one file, WAL mode, one connection per thread."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS roots (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    added_at REAL NOT NULL,
    last_scan REAL
);
CREATE TABLE IF NOT EXISTS galleries (
    id INTEGER PRIMARY KEY,
    root_id INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
    path TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    parent TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    cover_ids TEXT NOT NULL DEFAULT '[]',
    mtime REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS media (
    id INTEGER PRIMARY KEY,
    root_id INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
    gallery_id INTEGER REFERENCES galleries(id) ON DELETE SET NULL,
    path TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,              -- image | video
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    width INTEGER, height INTEGER,
    duration REAL,
    taken_at REAL,                   -- epoch seconds (EXIF or file mtime)
    camera TEXT,
    added_at REAL NOT NULL,
    favorite INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    thumb_ok INTEGER NOT NULL DEFAULT 0,  -- 0 pending, 1 done, -1 failed
    embed_ok INTEGER NOT NULL DEFAULT 0,
    faces_ok INTEGER NOT NULL DEFAULT 0,
    face_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    seen INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_media_gallery ON media(gallery_id);
CREATE INDEX IF NOT EXISTS ix_media_root ON media(root_id);
CREATE INDEX IF NOT EXISTS ix_media_taken ON media(taken_at);
CREATE INDEX IF NOT EXISTS ix_media_added ON media(added_at);
CREATE INDEX IF NOT EXISTS ix_media_camera ON media(camera);
CREATE INDEX IF NOT EXISTS ix_media_thumb ON media(thumb_ok);
CREATE INDEX IF NOT EXISTS ix_media_embed ON media(embed_ok);
CREATE INDEX IF NOT EXISTS ix_media_faces ON media(faces_ok);
CREATE INDEX IF NOT EXISTS ix_media_fav ON media(favorite) WHERE favorite = 1;

CREATE TABLE IF NOT EXISTS tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS media_tags (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (media_id, tag_id)
);
CREATE INDEX IF NOT EXISTS ix_media_tags_tag ON media_tags(tag_id);

CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,  -- 0..1 of frame
    score REAL NOT NULL,
    age REAL, gender TEXT,
    frame REAL                       -- video position 0..1, NULL for images
);
CREATE INDEX IF NOT EXISTS ix_faces_media ON faces(media_id);
CREATE INDEX IF NOT EXISTS ix_faces_attr ON faces(gender, age);

CREATE TABLE IF NOT EXISTS clusters (
    id INTEGER PRIMARY KEY,
    size INTEGER NOT NULL,
    cover_ids TEXT NOT NULL DEFAULT '[]',
    centroid BLOB,
    x REAL, y REAL
);
CREATE TABLE IF NOT EXISTS cluster_members (
    media_id INTEGER PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
    cluster_id INTEGER NOT NULL REFERENCES clusters(id) ON DELETE CASCADE,
    dist REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_cm_cluster ON cluster_members(cluster_id, dist);
CREATE TABLE IF NOT EXISTS cluster_edges (a INTEGER NOT NULL, b INTEGER NOT NULL, sim REAL NOT NULL);

CREATE TABLE IF NOT EXISTS downloads (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER,
    dest TEXT,
    log TEXT NOT NULL DEFAULT '',
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5(name, path, note, tags, tokenize='unicode61 remove_diacritics 2');
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._local = threading.local()
        self.write_lock = threading.RLock()
        with self.write_lock:
            self.conn().executescript(SCHEMA)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.conn = c
        return c

    @contextmanager
    def tx(self):
        """Serialised write transaction."""
        with self.write_lock:
            c = self.conn()
            try:
                c.execute("BEGIN IMMEDIATE")
                yield c
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        return self.conn().execute(sql, args).fetchall()

    def one(self, sql: str, args=()) -> sqlite3.Row | None:
        return self.conn().execute(sql, args).fetchone()

    def refresh_fts(self, c: sqlite3.Connection, media_ids: list[int]) -> None:
        """Rebuild the full-text row of the given media (name, path, note, tags)."""
        for i in range(0, len(media_ids), 500):
            chunk = media_ids[i : i + 500]
            marks = ",".join("?" * len(chunk))
            c.execute(f"DELETE FROM media_fts WHERE rowid IN ({marks})", chunk)
            c.execute(
                f"""INSERT INTO media_fts(rowid, name, path, note, tags)
                SELECT m.id, m.name, m.path, m.note,
                       COALESCE((SELECT group_concat(t.name, ' ') FROM media_tags mt
                                 JOIN tags t ON t.id = mt.tag_id WHERE mt.media_id = m.id), '')
                FROM media m WHERE m.id IN ({marks})""",
                chunk,
            )
