"""Bulk edits, whole-result selection, problem files, backup, downloads that fill several folders."""
import json
import sqlite3
import sys

import pytest
from PIL import Image

import simillery.downloads as D
from simillery.app import App
from test_library import Lib, picture
from test_pipeline import wait_idle


@pytest.fixture()
def lib(tmp_path):
    lib = Lib(tmp_path)
    yield lib
    lib.app.vectors.close()


def test_bulk_edits_and_hidden_view(lib):
    ids = lib.post("/api/search/ids", {"sort": "name", "order": "asc"})["ids"]
    assert ids == [i["id"] for i in lib.post("/api/search", {"sort": "name", "order": "asc"})["items"]] and len(ids) == 5
    assert ids[::-1] == lib.post("/api/search/ids", {"sort": "name", "order": "desc"})["ids"]
    lib.post("/api/media/bulk", {"ids": ids, "favorite": True, "add_tags": ["a", "b"]})
    lib.post("/api/media/bulk", {"ids": ids[:2], "favorite": False, "remove_tags": ["a"], "hidden": True})
    assert lib.post("/api/media/summary", {"ids": ids}) == {"favorite": 3, "hidden": 2, "tags": [{"name": "b", "count": 5}, {"name": "a", "count": 3}]}
    total = lambda h: lib.post("/api/search", {"filters": {"hidden": h} if h else {}})["total"]
    assert (total(None), total(True), total("only")) == (3, 5, 2)
    assert lib.post("/api/search", {"text": "x", "filters": {"hidden": "only"}})["total"] == 2
    assert set(lib.post("/api/search/ids", {"text": "x"})["ids"]) == set(ids[2:])
    lib.app.clusters.build()
    q = lambda f: sum(c["count"] for c in lib.post("/api/clusters/query", {"filters": f})["clusters"])
    assert (q({}), q({"hidden": "only"})) == (3, 2)


def test_problem_files_can_be_retried(lib):
    bad = lib.b / "bad.jpg"
    bad.write_bytes(b"nope")
    mtime = bad.stat().st_mtime
    lib.rescan()
    p = lib.c.get("/api/problems").json()
    assert p["total"] == 1 and "UnidentifiedImageError" in p["items"][0]["error"]
    assert lib.c.get("/api/status").json()["counts"]["failed"] == 1
    lib.post("/api/problems/retry")
    wait_idle(lib.app)
    assert lib.c.get("/api/problems").json()["total"] == 1
    picture(9).save(bad)
    lib.post("/api/problems/retry", {"ids": [p["items"][0]["id"]]})
    wait_idle(lib.app)
    assert lib.c.get("/api/problems").json()["total"] == 0
    assert lib.app.db.one("SELECT thumb_ok, embed_ok, faces_ok, error FROM media WHERE name='bad.jpg'")[:] == (1, 1, 1, None)


def test_backup_goes_to_another_library(lib, tmp_path):
    for n in ("0.jpg", "1.jpg", "2.jpg"):
        lib.mark(n)
    lib.post("/api/media/remove", {"ids": [lib.id("2.jpg")]})
    backup = json.loads(lib.c.get("/api/backup").text)
    assert len(backup["items"]) == 3
    # a new library where one file moved and one is not there yet
    (tmp_path / "new").mkdir()
    other = Lib(tmp_path / "new")
    try:
        (other.a / "x" / "0.jpg").rename(other.b / "elsewhere.jpg")
        two = other.a / "x" / "2.jpg"
        data = two.read_bytes()
        two.unlink()
        other.rescan()
        assert other.post("/api/backup/restore", backup) == {"restored": 2, "waiting": 1}
        assert other.marked("elsewhere.jpg") and other.marked("1.jpg")
        assert other.post("/api/backup/restore", backup) == {"restored": 2, "waiting": 1}  # twice does no harm
        assert other.c.get(f"/api/media/{other.id('1.jpg')}").json()["note"] == "note 1.jpg"
        (other.b / "late.jpg").write_bytes(data)
        other.rescan()
        assert other.marked("late.jpg")
        for junk in ({}, {"app": "simillery", "items": [{}]}, {"app": "simillery", "items": [3]}):
            assert other.c.post("/api/backup/restore", json=junk).status_code == 400
    finally:
        other.app.vectors.close()


def test_first_shelf_table_is_converted(tmp_path):
    from simillery import db as D2

    con = sqlite3.connect(tmp_path / "l.db")
    con.executescript(D2.SCHEMA.replace("root_id INTEGER REFERENCES roots(id) ON DELETE CASCADE,  -- NULL", "root_id INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,  -- NULL"))
    con.executescript("INSERT INTO roots VALUES (1,'/a',0,0); INSERT INTO shelf VALUES (1,'removed',1,'/a/b.jpg','image',1,1,NULL,'{}',0)")
    con.close()
    db = D2.Database(tmp_path / "l.db")
    assert db.one("SELECT path FROM shelf")[0] == "/a/b.jpg"
    assert not any(r["notnull"] for r in db.q("PRAGMA table_info(shelf)") if r["name"] == "root_id")
    assert {"ix_shelf_size", "ix_shelf_reason"} <= {r[0] for r in db.q("SELECT name FROM sqlite_master WHERE tbl_name='shelf'")}


FAKE_DL = """
import os, sys
from PIL import Image
if "-g" in sys.argv:
    print("http://x/1"); print("http://x/2"); sys.exit()
root = sys.argv[sys.argv.index("-d") + 1]
for s in ("one", "two"):
    p = os.path.join(root, "site", s); os.makedirs(p, exist_ok=True); p += "/i.jpg"
    Image.new("RGB", (99, 99)).save(p); print(p, flush=True)
"""


def test_download_that_fills_several_folders_is_indexed_whole(tmp_path, monkeypatch):
    fake = tmp_path / "dl.py"
    fake.write_text(FAKE_DL)
    monkeypatch.setattr(D, "_gallery_dl", lambda: [sys.executable, str(fake)])
    app = App(tmp_path / "data")
    try:
        app.downloads.add(["http://x/g"])
        import time

        for _ in range(100):
            if app.downloads.list()[0]["status"] == "done":
                break
            time.sleep(0.1)
        wait_idle(app)
        assert {r[0] for r in app.db.q("SELECT g.name FROM media m JOIN galleries g ON g.id=m.gallery_id")} == {"one", "two"}
    finally:
        app.vectors.close()
