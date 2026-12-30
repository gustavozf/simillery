"""The library must not lose what the user made: unplugged drives, moved files, removing, duplicates."""
import os
import shutil

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageFilter

from simillery.app import App
from simillery.server import create_app
from test_pipeline import wait_idle


def picture(seed: int, size=(640, 480)) -> Image.Image:
    rng = np.random.default_rng(seed)
    small = Image.fromarray(rng.integers(0, 255, (6, 8, 3), np.uint8))
    return small.resize(size, Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(2))


class Lib:
    def __init__(self, tmp):
        self.tmp, self.a, self.b = tmp, tmp / "driveA", tmp / "driveB"
        for d in (self.a / "x", self.b / "y"):
            d.mkdir(parents=True)
        for i in range(4):
            picture(i).save(self.a / "x" / f"{i}.jpg", quality=95)
        picture(50).save(self.b / "y" / "other.jpg")
        self.app = App(tmp / "data", start_downloads=False)
        self.c = TestClient(create_app(self.app, token=""))
        for d in (self.a, self.b):
            self.post("/api/roots", {"path": str(d), "scan": False})
        self.rescan()

    def post(self, url, body=None):
        r = self.c.post(url, json=body or {})
        assert r.status_code == 200, r.text
        return r.json()

    def rescan(self, *roots):
        ids = [self.app.db.one("SELECT id FROM roots WHERE path=?", (str(r),))[0] for r in roots]
        self.post("/api/rescan", {"root_ids": ids})
        wait_idle(self.app)

    def mark(self, name):
        mid = self.id(name)
        self.c.patch(f"/api/media/{mid}", json={"favorite": True, "note": f"note {name}"})
        self.c.put(f"/api/media/{mid}/tags", json={"tags": ["mine", name]})
        return mid

    def id(self, name):
        return self.app.db.one("SELECT id FROM media WHERE name=?", (name,))[0]

    def names(self):
        return sorted(i["name"] for i in self.post("/api/search")["items"])

    def marked(self, name):
        d = self.c.get(f"/api/media/{self.id(name)}").json()
        return bool(d["favorite"]) and "mine" in d["tags"] and "note" in d["note"]


@pytest.fixture()
def lib(tmp_path):
    lib = Lib(tmp_path)
    yield lib
    lib.app.vectors.close()


@pytest.mark.parametrize("left_behind", [False, True])
def test_unplugged_drive_changes_nothing(lib, left_behind):
    lib.mark("0.jpg")
    lib.a.rename(lib.tmp / "away")
    if left_behind:
        lib.a.mkdir()  # an empty mount point
    lib.rescan()
    assert len(lib.names()) == 5 and lib.marked("0.jpg")
    assert [r["exists"] for r in lib.c.get("/api/roots").json()] == [False, True]
    assert any("not connected" in (j["error"] or "") for j in lib.app.jobs.list())
    assert lib.c.get(f"/api/media/{lib.id('0.jpg')}").json()["available"] is False
    if left_behind:
        lib.a.rmdir()
    (lib.tmp / "away").rename(lib.a)
    lib.rescan()
    assert len(lib.names()) == 5 and lib.marked("0.jpg")


def test_unplugged_while_indexing_stays_pending(lib):
    with lib.app.db.tx() as c:
        c.execute("UPDATE media SET thumb_ok=0, embed_ok=0, faces_ok=0")
    lib.a.rename(lib.tmp / "away")
    lib.app.indexer.process()
    wait_idle(lib.app)
    count = lambda w: lib.app.db.one(f"SELECT count(*) FROM media WHERE {w}")[0]
    assert count("thumb_ok=0") == 4 and count("thumb_ok=-1") == 0 and count("thumb_ok=1") == 1
    (lib.tmp / "away").rename(lib.a)
    lib.rescan()
    assert count("thumb_ok=1 AND embed_ok=1 AND faces_ok=1") == 5


def test_folder_in_a_new_place(lib):
    mid = lib.mark("0.jpg")
    rid = lib.app.db.one("SELECT id FROM roots WHERE path=?", (str(lib.a),))[0]
    lib.post("/api/media/remove", {"ids": [lib.id("3.jpg")]})
    new = lib.tmp / "Drive Z" / "driveA"
    new.parent.mkdir()
    lib.a.rename(new)
    assert lib.c.put(f"/api/roots/{rid}", json={"path": str(lib.b)}).status_code == 400
    assert lib.c.put(f"/api/roots/{rid}", json={"path": str(new)}).status_code == 200
    wait_idle(lib.app)
    assert lib.id("0.jpg") == mid and lib.names() == ["0.jpg", "1.jpg", "2.jpg", "other.jpg"]
    assert lib.c.get(f"/api/media/{mid}").json()["path"] == str(new / "x" / "0.jpg")
    assert lib.c.get(f"/api/media/{mid}").json()["gallery"]["path"] == str(new / "x")
    assert lib.post("/api/search", {"text": "Drive Z", "mode": "exact"})["total"] == 3


@pytest.mark.parametrize("legacy", [False, True])
def test_moved_file_keeps_its_entry(lib, legacy):
    mid = lib.mark("0.jpg")
    if legacy:  # libraries from before fingerprints
        with lib.app.db.tx() as c:
            c.execute("UPDATE media SET fp=NULL, phash=NULL")
    shutil.move(lib.a / "x" / "0.jpg", lib.b / "y" / "renamed.jpg")
    lib.rescan(lib.b)  # only the folder it went to
    assert lib.id("renamed.jpg") == mid and lib.marked("renamed.jpg")
    lib.rescan()
    assert lib.names() == ["1.jpg", "2.jpg", "3.jpg", "other.jpg", "renamed.jpg"]
    counts = {g["name"]: g["count"] for g in lib.c.get("/api/galleries").json()["items"]}
    assert counts == {"x": 3, "y": 2}
    assert lib.post("/api/search", {"text": "renamed", "mode": "exact"})["total"] == 1


def test_deleted_file_gets_its_data_back_when_it_returns(lib):
    lib.mark("1.jpg")
    shutil.copy(lib.a / "x" / "1.jpg", lib.tmp / "kept.jpg")
    (lib.a / "x" / "1.jpg").unlink()
    lib.rescan()
    assert "1.jpg" not in lib.names()
    shutil.copy(lib.tmp / "kept.jpg", lib.b / "back.jpg")
    lib.rescan()
    assert lib.marked("back.jpg")
    assert lib.app.db.one("SELECT count(*) FROM shelf")[0] == 0


def test_remove_from_library_and_restore(lib):
    old = lib.mark("0.jpg")
    before = {p: (p.stat().st_mtime, p.stat().st_size) for p in lib.a.rglob("*")}
    out = lib.post("/api/media/remove", {"ids": [old, lib.id("1.jpg")]})["removed"]
    assert len(out) == 2 and lib.names() == ["2.jpg", "3.jpg", "other.jpg"]
    lib.rescan()
    assert lib.names() == ["2.jpg", "3.jpg", "other.jpg"]  # rescans skip them
    listed = lib.c.get("/api/removed").json()
    assert listed["total"] == 2 and lib.c.get(f"/api/removed/{listed['items'][0]['id']}/thumb").status_code == 200
    assert before == {p: (p.stat().st_mtime, p.stat().st_size) for p in lib.a.rglob("*")}
    assert lib.app.vectors.get("media", [old]) == {}

    # a removed file that is moved stays removed; a new copy of one that is still there does not
    shutil.move(lib.a / "x" / "1.jpg", lib.b / "moved.jpg")
    shutil.copy(lib.a / "x" / "0.jpg", lib.b / "copy.jpg")
    lib.rescan()
    assert lib.names() == ["2.jpg", "3.jpg", "copy.jpg", "other.jpg"]
    assert lib.c.get("/api/removed").json()["total"] == 2

    (lib.b / "moved.jpg").unlink()
    assert lib.post("/api/removed/restore") == {"restored": 1, "missing": 1}
    wait_idle(lib.app)
    assert lib.marked("0.jpg") and lib.id("0.jpg") > old  # a new id: browsers keep thumbnails by id
    assert lib.app.db.one("SELECT embed_ok FROM media WHERE name='0.jpg'")[0] == 1


def test_duplicates(lib):
    x = lib.a / "x"
    shutil.copy(x / "0.jpg", lib.b / "same.jpg")
    picture(1).resize((320, 240)).save(lib.b / "small.jpg", quality=80)
    lib.rescan()
    lib.mark("same.jpg")
    # the stand-in image model knows nothing about likeness, so give the two sizes the same vector
    ids = [lib.id("1.jpg"), lib.id("small.jpg")]
    lib.app.vectors.upsert("media", ids, np.stack([lib.app.vectors.get("media", ids[:1])[ids[0]]] * 2))
    find = lambda: (lib.post("/api/duplicates/find"), wait_idle(lib.app))
    get = lambda kind: lib.c.get("/api/duplicates", params={"kind": kind}).json()
    find()
    exact, near = get("exact"), get("near")
    assert [sorted(i["name"] for i in g["items"]) for g in exact["groups"]] == [["0.jpg", "same.jpg"]]
    assert [[i["name"] for i in g["items"]] for g in near["groups"]] == [["1.jpg", "small.jpg"]]  # biggest first
    assert exact["copies"] == 1 and exact["counts"] == {"exact": 1, "near": 1}

    # one copy always stays
    assert lib.c.post("/api/duplicates/resolve", json={"groups": [{"id": exact["groups"][0]["id"], "keep": []}]}).status_code == 400
    # what the user made moves to the copy that stays
    lib.post("/api/duplicates/resolve", {"groups": [{"id": exact["groups"][0]["id"], "keep": [lib.id("0.jpg")]}]})
    assert "same.jpg" not in lib.names() and lib.marked("0.jpg") and (lib.b / "same.jpg").exists()
    assert get("exact")["total"] == 0
    lib.post(f"/api/duplicates/{near['groups'][0]['id']}/dismiss")
    find()
    assert get("near")["total"] == 0 and get("exact")["total"] == 0


def test_all_exact_copies_at_once(lib):
    for i in range(3):
        shutil.copy(lib.a / "x" / f"{i}.jpg", lib.b / f"copy{i}.jpg")
    lib.rescan()
    lib.post("/api/duplicates/find")
    wait_idle(lib.app)
    assert len(lib.post("/api/duplicates/resolve", {"all_exact": True})["removed"]) == 3
    lib.rescan()
    assert len(lib.names()) == 5


def test_close_pairs_finds_every_pair_once():
    from simillery.duplicates import MAX_BITS, _close_pairs

    rng = np.random.default_rng(0)
    base = rng.integers(0, 2**63, 300, dtype=np.uint64)
    flips = [np.bitwise_or.reduce(np.uint64(1) << rng.choice(64, n, replace=False).astype(np.uint64)) for n in rng.integers(1, 7, 300)]
    h = np.unique(np.concatenate([base, base ^ np.array(flips, dtype=np.uint64)]))
    want = {(int(a), int(b)) for i, a in enumerate(h) for b in h[i + 1 :] if bin(int(a) ^ int(b)).count("1") <= MAX_BITS}
    got = [tuple(sorted(p)) for p in _close_pairs(h)]
    assert len(got) == len(set(got)) and set(got) == want and want


def test_older_library_is_upgraded_in_place(tmp_path):
    import re
    import sqlite3

    from simillery import db as D

    con = sqlite3.connect(tmp_path / "l.db")
    con.executescript(re.sub("--.*", "", D.SCHEMA) + "DROP INDEX ix_faces_person;" + "".join(f"ALTER TABLE {t} DROP COLUMN {c};" for t, c, _ in D.ADDED_COLUMNS))
    assert "phash" not in [r[1] for r in con.execute("PRAGMA table_info(media)")]
    con.close()
    db = D.Database(tmp_path / "l.db")
    assert all(col in {r["name"] for r in db.q(f"PRAGMA table_info({table})")} for table, col, _ in D.ADDED_COLUMNS)
