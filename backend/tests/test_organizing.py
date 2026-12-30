"""People, folder tree, timeline, albums, saved searches and the tag manager."""
import os
import time

import numpy as np
import pytest

from simillery.people import group_faces
from simillery.vectors import FACES
from test_library import Lib, picture
from test_pipeline import wait_idle


@pytest.fixture()
def lib(tmp_path):
    lib = Lib(tmp_path)
    yield lib
    lib.app.vectors.close()


def crowd(people: int, each: int, strangers: int, spread: float, seed=0):
    """Faces of some people (similarity of two faces of one person: about 1 / (1 + spread^2)) and faces seen once."""
    rng = np.random.default_rng(seed)
    unit = lambda x: x / np.linalg.norm(x, axis=-1, keepdims=True)
    base = unit(rng.normal(size=(people, 512)))
    X = np.repeat(base, each, 0) + spread * unit(rng.normal(size=(people * each, 512)))
    who = np.r_[np.repeat(np.arange(people), each), np.full(strangers, -1)]
    X = np.concatenate([unit(X), unit(rng.normal(size=(strangers, 512)))]).astype(np.float32)
    mix = rng.permutation(len(X))
    return X[mix], who[mix]


def test_faces_are_grouped_by_person():
    X, who = crowd(40, 50, 1500, spread=0.9)
    got = group_faces(X)
    assert (got[who < 0] < 0).mean() > 0.99
    for p in range(40):
        labels, n = np.unique(got[who == p], return_counts=True)
        assert n.max() >= 48 and labels[n.argmax()] >= 0
    assert len(np.unique(got[got >= 0])) == 40


def test_people_page(lib):
    app = lib.app
    X, _ = crowd(1, 4, 1, spread=0.7)
    ids = [lib.id(n) for n in ("0.jpg", "1.jpg", "2.jpg", "3.jpg", "other.jpg")]
    who = [i for i in range(5)]
    app.vectors.ensure(FACES, 512)
    with app.db.tx() as c:
        for k, mid in zip(who, ids):
            c.execute("INSERT INTO faces(id, media_id, x, y, w, h, score) VALUES (?,?,0,0,1,1,?)", (100 + k, mid, 0.5 + k / 10))
    app.vectors.upsert(FACES, [100 + k for k in who], X, [{"media_id": m} for m in ids])
    r = lib.c.get("/api/people").json()
    assert not r["built"] and r["new"] == 5
    lib.post("/api/people/find")
    wait_idle(app)
    r = lib.c.get("/api/people").json()
    assert r["built"] and r["new"] == 0 and r["total"] == 1 and r["items"][0]["count"] == 4
    pid = r["items"][0]["id"]
    q = {"filters": {"person_id": pid}}
    assert lib.post("/api/search", q)["total"] == 4
    hide = lib.post("/api/search", q)["items"][0]["id"]
    lib.post("/api/media/bulk", {"ids": [hide], "hidden": True})
    assert lib.c.get(f"/api/people/{pid}").json()["count"] == 3
    assert lib.c.get("/api/people/99999").status_code == 404


def test_folder_tree(lib):
    for d in ("x/deep/er", "x_y", "100%"):
        (lib.a / d).mkdir(parents=True, exist_ok=True)
    picture(20).save(lib.a / "x" / "deep" / "er" / "d.jpg")
    picture(21).save(lib.a / "x_y" / "e.jpg")
    picture(22).save(lib.a / "100%" / "f.jpg")
    lib.rescan()
    tree = lib.c.get("/api/folders", params={"path": str(lib.a)}).json()
    assert [(d["name"], d["count"], d["more"]) for d in tree] == [("100%", 1, False), ("x", 5, True), ("x_y", 1, False)]
    inside = lambda p, **f: sorted(i["name"] for i in lib.post("/api/search", {"filters": {"folder": str(p), **f}})["items"])
    assert inside(lib.a / "x") == ["0.jpg", "1.jpg", "2.jpg", "3.jpg", "d.jpg"]
    assert inside(lib.a / "x" / "deep") == ["d.jpg"]
    assert inside(lib.a / "x" / "") == inside(lib.a / "x")
    assert lib.post("/api/search", {"text": "x", "filters": {"folder": str(lib.a / "x_y")}})["total"] == 1


def test_timeline_matches_the_list(lib):
    for name, day in (("0.jpg", (2020, 1, 31)), ("1.jpg", (2020, 2, 1)), ("2.jpg", (2020, 2, 2)), ("3.jpg", (2021, 7, 1))):
        with lib.app.db.tx() as c:
            c.execute("UPDATE media SET taken_at=? WHERE name=?", (time.mktime((*day, 12, 0, 0, 0, 0, -1)), name))
    f = {"folder": str(lib.a)}
    r = lib.post("/api/timeline", {"filters": f, "sort": "taken", "order": "desc"})
    assert [(m["month"], m["count"]) for m in r] == [("2021-07", 1), ("2020-02", 2), ("2020-01", 1)]
    assert [m["month"] for m in lib.post("/api/timeline", {"filters": f, "sort": "taken", "order": "asc"})] == ["2020-01", "2020-02", "2021-07"]
    assert sum(m["count"] for m in lib.post("/api/timeline", {"text": "x", "sort": "taken"})) == 5
    assert sum(m["count"] for m in lib.post("/api/timeline", {})) == 5


def test_albums(lib):
    a, b = lib.id("0.jpg"), lib.id("1.jpg")
    r = lib.post("/api/albums", {"name": "Trip", "ids": [a, b, 99999]})
    assert r["added"] == 2
    assert lib.post("/api/albums", {"name": "trip", "ids": [a]}) == {"id": r["id"], "added": 0}
    assert lib.post("/api/search", {"filters": {"album_id": r["id"]}})["total"] == 2
    # membership survives removing, restoring and moving
    sid = lib.post("/api/media/remove", {"ids": [a]})["removed"]
    lib.c.put(f"/api/albums/{r['id']}", json={"name": "Holiday"})
    lib.post("/api/removed/restore", {"ids": sid})
    wait_idle(lib.app)
    os.rename(lib.a / "x" / "1.jpg", lib.a / "moved.jpg")
    lib.rescan()
    assert sorted(i["name"] for i in lib.post("/api/search", {"filters": {"album_id": r["id"]}})["items"]) == ["0.jpg", "moved.jpg"]
    [al] = lib.c.get("/api/albums").json()
    assert al["name"] == "Holiday" and al["count"] == 2 and len(al["cover_ids"]) == 2
    # backup and restore
    lib.post("/api/searches", {"name": "beach", "query": {"text": "beach"}})
    backup = lib.c.get("/api/backup").json()
    lib.c.delete(f"/api/albums/{r['id']}")
    lib.c.delete(f"/api/searches/{lib.c.get('/api/searches').json()[0]['id']}")
    assert lib.c.get("/api/albums").json() == [] and len(lib.names()) == 5
    lib.post("/api/backup/restore", backup)
    [al] = lib.c.get("/api/albums").json()
    assert al["name"] == "Holiday" and al["count"] == 2
    assert lib.c.get("/api/searches").json()[0]["query"] == {"text": "beach"}
    lib.post(f"/api/albums/{al['id']}/remove", {"ids": al["cover_ids"][:1]})
    assert lib.c.get("/api/albums").json()[0]["count"] == 1
    assert lib.c.post("/api/albums", json={"name": " "}).status_code == 400
    lib.post("/api/albums", {"name": "Other"})
    assert lib.c.put(f"/api/albums/{al['id']}", json={"name": "other"}).status_code == 400


def test_tags_rename_merge_delete(lib):
    a, b, gone = lib.id("0.jpg"), lib.id("1.jpg"), lib.id("2.jpg")
    lib.post("/api/media/bulk", {"ids": [a, b, gone], "add_tags": ["bech"]})
    lib.post("/api/media/bulk", {"ids": [a], "add_tags": ["sea"]})
    lib.post("/api/searches", {"name": "s", "query": {"filters": {"tags": ["bech"]}}})
    sid = lib.post("/api/media/remove", {"ids": [gone]})["removed"]
    lib.post("/api/tags/rename", {"name": "bech", "new": "Beach"})
    count = lambda: {t["name"]: t["count"] for t in lib.c.get("/api/tags").json()}
    assert count() == {"Beach": 2, "sea": 1}
    assert lib.c.get("/api/searches").json()[0]["query"]["filters"]["tags"] == ["Beach"]
    assert lib.post("/api/search", {"mode": "exact", "text": "beach"})["total"] == 2
    lib.post("/api/tags/rename", {"name": "Beach", "new": "beach"})
    lib.post("/api/tags/rename", {"name": "beach", "new": "sea"})
    assert count() == {"sea": 2}
    lib.post("/api/removed/restore", {"ids": sid})
    assert count() == {"sea": 3}
    lib.post("/api/tags/delete", {"name": "sea"})
    assert count() == {} and lib.post("/api/search", {"mode": "exact", "text": "sea"})["total"] == 0
    assert lib.c.post("/api/tags/delete", json={"name": "sea"}).status_code == 404


def test_saved_searches_follow_a_moved_folder(lib):
    lib.post("/api/searches", {"name": "x", "query": {"filters": {"folder": str(lib.a / "x")}}})
    os.rename(lib.a, lib.tmp / "other place")
    rid = lib.app.db.one("SELECT id FROM roots WHERE path=?", (str(lib.a),))[0]
    assert lib.c.put(f"/api/roots/{rid}", json={"path": str(lib.tmp / "other place")}).status_code == 200
    wait_idle(lib.app)
    q = lib.c.get("/api/searches").json()[0]["query"]
    assert q["filters"]["folder"] == str(lib.tmp / "other place" / "x") and lib.post("/api/search", q)["total"] == 4


def test_similar_to_an_item_that_is_gone_finds_nothing(lib):
    assert lib.post("/api/search", {"similar": [99999]})["total"] == 0
