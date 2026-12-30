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
CREATE TABLE IF NOT EXISTS excluded (path TEXT PRIMARY KEY);  -- folders inside the library that are left out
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
    seen INTEGER NOT NULL DEFAULT 1,
    fp TEXT,                         -- content fingerprint, see media.fingerprint
    phash INTEGER,                   -- what the picture looks like (64-bit difference hash); 0 = too plain to compare
    meta_ok INTEGER                  -- NULL: a video indexed before its date and camera were read
);
CREATE INDEX IF NOT EXISTS ix_media_gallery ON media(gallery_id);
CREATE INDEX IF NOT EXISTS ix_media_root ON media(root_id);
CREATE INDEX IF NOT EXISTS ix_media_taken ON media(taken_at);
CREATE INDEX IF NOT EXISTS ix_media_added ON media(added_at);
CREATE INDEX IF NOT EXISTS ix_media_camera ON media(camera);
CREATE INDEX IF NOT EXISTS ix_media_thumb ON media(thumb_ok);
CREATE INDEX IF NOT EXISTS ix_media_embed ON media(embed_ok);
CREATE INDEX IF NOT EXISTS ix_media_faces ON media(faces_ok);
CREATE INDEX IF NOT EXISTS ix_media_size ON media(size);
CREATE INDEX IF NOT EXISTS ix_media_hidden ON media(id) WHERE hidden = 1;
CREATE INDEX IF NOT EXISTS ix_media_fav ON media(favorite) WHERE favorite = 1;
-- browsing newest first: whole library and one gallery. The expression must match SORTS["taken"] in search.py.
-- Partial, not led by `hidden`: SQLite would pick such an index for every query that skips hidden items, and most get slower.
CREATE INDEX IF NOT EXISTS ix_media_browse ON media(COALESCE(taken_at, mtime), id) WHERE hidden = 0;
CREATE INDEX IF NOT EXISTS ix_media_gallery_browse ON media(gallery_id, COALESCE(taken_at, mtime), id) WHERE hidden = 0;
-- everything the status poll sums up, so it does not read the whole table every few seconds
CREATE INDEX IF NOT EXISTS ix_media_status ON media(thumb_ok, embed_ok, faces_ok, face_count);

CREATE TABLE IF NOT EXISTS tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS media_tags (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (media_id, tag_id)
);
CREATE INDEX IF NOT EXISTS ix_media_tags_tag ON media_tags(tag_id);

CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS album_items (
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    at REAL NOT NULL,
    PRIMARY KEY (album_id, media_id)
);
CREATE INDEX IF NOT EXISTS ix_album_items_media ON album_items(media_id);
CREATE TABLE IF NOT EXISTS searches (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, query TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,  -- 0..1 of frame
    score REAL NOT NULL,
    age REAL, gender TEXT,
    frame REAL,                      -- video position 0..1, NULL for images
    person_id INTEGER                -- see people.py: 0 = nobody who appears twice, NULL = not looked at yet
);
CREATE INDEX IF NOT EXISTS ix_faces_person ON faces(person_id, media_id);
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

-- What the user made (favorite, tags, note...) for files that are not in the library now:
-- 'removed' = taken out by the user, rescans skip it; 'missing' = the file disappeared, given back if it returns.
CREATE TABLE IF NOT EXISTS shelf (
    id INTEGER PRIMARY KEY,
    reason TEXT NOT NULL,
    root_id INTEGER REFERENCES roots(id) ON DELETE CASCADE,  -- NULL: from a backup, its folder is not in the library
    path TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    fp TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_shelf_size ON shelf(size);
CREATE INDEX IF NOT EXISTS ix_shelf_reason ON shelf(reason, id);

CREATE TABLE IF NOT EXISTS dup_groups (id INTEGER PRIMARY KEY, kind TEXT NOT NULL);  -- exact | near
CREATE TABLE IF NOT EXISTS dup_members (
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES dup_groups(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, media_id)
);
CREATE INDEX IF NOT EXISTS ix_dup_media ON dup_members(media_id);
CREATE TABLE IF NOT EXISTS dup_dismissed (key TEXT PRIMARY KEY);

-- Highest id ever used per table. SQLite reuses the id of a deleted last row, and browsers keep thumbnails by id.
CREATE TABLE IF NOT EXISTS ids (name TEXT PRIMARY KEY, last INTEGER NOT NULL);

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


# columns added after the first release: (table, column, type)
ADDED_COLUMNS = [("media", "fp", "TEXT"), ("media", "phash", "INTEGER"), ("faces", "person_id", "INTEGER"), ("media", "meta_ok", "INTEGER")]


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._local = threading.local()
        self.write_lock = threading.RLock()
        with self.write_lock:
            self._add_columns()
            old_shelf = any(r["name"] == "root_id" and r["notnull"] for r in self.q("PRAGMA table_info(shelf)"))
            if old_shelf:  # made while this table was being developed: its root_id could not be empty
                self.conn().executescript("DROP INDEX IF EXISTS ix_shelf_size; DROP INDEX IF EXISTS ix_shelf_reason; ALTER TABLE shelf RENAME TO shelf_old")
            self.conn().executescript(SCHEMA)
            if old_shelf:
                self.conn().executescript("INSERT INTO shelf SELECT * FROM shelf_old; DROP TABLE shelf_old")

    def _add_columns(self) -> None:
        """Bring a library made by an older version up to date, in place."""
        for table, col, typ in ADDED_COLUMNS:
            have = {r["name"] for r in self.q(f"PRAGMA table_info({table})")}
            if have and col not in have:
                self.conn().execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=30000")
            # a shuffle that keeps its order from page to page (int hashes are the same in every run)
            c.create_function("shuffle", 2, lambda i, seed: hash((i, seed)), deterministic=True)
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

    @staticmethod
    def new_id(c: sqlite3.Connection, table: str) -> int:
        """An id that was never used before."""
        top = f"(SELECT COALESCE(max(id), 0) FROM {table})"
        return c.execute(f"INSERT INTO ids(name, last) VALUES (?, {top} + 1) "
                         f"ON CONFLICT(name) DO UPDATE SET last = max(last, {top}) + 1 RETURNING last", (table,)).fetchone()[0]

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
