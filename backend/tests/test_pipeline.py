"""End-to-end self-check with fake models: scan -> thumbs -> embed/faces -> search -> clusters -> API."""
import os
import time

os.environ["SG_FAKE_MODELS"] = "1"
os.environ.setdefault("SG_QDRANT_URL", "")  # embedded store, no Docker needed for tests

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from simillery.app import App
from simillery.server import create_app


def wait_idle(app: App, timeout=60):
    t = time.time()
    time.sleep(0.2)
    while app.indexer.busy or app.jobs.running():
        assert time.time() - t < timeout, "indexing did not finish"
        time.sleep(0.1)


@pytest.fixture()
def lib(tmp_path):
    photos = tmp_path / "photos"
    (photos / "beach").mkdir(parents=True)
    (photos / "forest").mkdir(parents=True)
    for i in range(6):
        Image.new("RGB", (640, 480), (230, 200 - i, 120)).save(photos / "beach" / f"sand_{i}.jpg")
        Image.new("RGB", (480, 640), (20, 120 + i, 40)).save(photos / "forest" / f"tree_{i}.png")
    (photos / "notes.txt").write_text("not media")
    import cv2

    vw = cv2.VideoWriter(str(photos / "forest" / "clip.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 120))
    for i in range(20):  # frames differ slightly so the hover preview stays animated
        vw.write(np.full((120, 160, 3), (40, 130 + i, 20), np.uint8))
    vw.release()
    app = App(tmp_path / "data", start_downloads=False)
    yield app, photos
    app.vectors.close()


def test_full_flow(lib):
    app, photos = lib
    before = {p: p.stat().st_mtime for p in photos.rglob("*")}
    client = TestClient(create_app(app, token="t0k"))
    h = {"x-sg-token": "t0k"}

    assert client.get("/api/status").status_code == 401  # token required
    r = client.post("/api/roots", json={"path": str(photos)}, headers=h)
    assert r.status_code == 200, r.text
    wait_idle(app)

    st = client.get("/api/status", headers=h).json()["counts"]
    assert st["media"] == 13 and st["pending_thumbs"] == 0 and st["pending_embed"] == 0
    assert client.get("/api/galleries", headers=h).json()["total"] == 2

    # originals untouched
    assert before == {p: p.stat().st_mtime for p in photos.rglob("*")}

    # browse, exact search, filters
    all_ = client.post("/api/search", json={"sort": "name", "order": "asc"}, headers=h).json()
    assert all_["total"] == 13
    exact = client.post("/api/search", json={"text": "sand", "mode": "exact"}, headers=h).json()
    assert exact["total"] == 6
    vids = client.post("/api/search", json={"filters": {"kind": "video"}}, headers=h).json()
    assert vids["total"] == 1 and vids["items"][0]["duration"]
    prev = client.get(f"/api/media/{vids['items'][0]['id']}/preview", headers=h)
    assert prev.status_code == 200 and prev.content[:4] == b"RIFF" and b"ANIM" in prev.content[:64]  # animated WebP

    # similar: a beach image's neighbours are beach images
    beach_id = exact["items"][0]["id"]
    sim = client.post("/api/search", json={"similar": [beach_id]}, headers=h).json()
    assert beach_id not in [i["id"] for i in sim["items"]]
    assert all(i["name"].startswith("sand") for i in sim["items"][:5])
    # similarity threshold: the range is reported, and min_score cuts results to those at or above it
    lo, hi = sim["score_range"]
    assert lo <= hi
    mid = (lo + hi) / 2
    cut = client.post("/api/search", json={"similar": [beach_id], "min_score": mid}, headers=h).json()
    assert 0 < cut["total"] < sim["total"] and abs(cut["score_range"][1] - hi) < 1e-6
    assert client.post("/api/search", json={"similar": [beach_id], "min_score": hi + 0.01}, headers=h).json()["total"] == 0
    assert client.get(f"/api/media/{beach_id}", headers=h).json()["embed_ok"] == 1
    # semantic text + filter
    sem = client.post("/api/search", json={"text": "anything", "filters": {"kind": "image"}}, headers=h).json()
    assert sem["ranked"] and sem["total"] == 12

    # tags, notes, favorites -> searchable
    client.put(f"/api/media/{beach_id}/tags", json={"tags": ["holiday", "sun"]}, headers=h)
    client.patch(f"/api/media/{beach_id}", json={"favorite": True, "note": "great sunset"}, headers=h)
    assert client.post("/api/search", json={"filters": {"tags": ["holiday"]}}, headers=h).json()["total"] == 1
    assert client.post("/api/search", json={"text": "sunset", "mode": "exact"}, headers=h).json()["total"] == 1
    assert client.post("/api/search", json={"filters": {"favorite": True}}, headers=h).json()["total"] == 1
    client.post("/api/media/bulk", json={"ids": [beach_id], "hidden": True}, headers=h)
    assert client.post("/api/search", json={}, headers=h).json()["total"] == 12
    detail = client.get(f"/api/media/{beach_id}", headers=h).json()
    assert detail["tags"] == ["holiday", "sun"] and detail["hidden"] == 1

    # clusters
    app.clusters.build()
    cq = client.post("/api/clusters/query", json={}, headers=h).json()
    assert cq["built"] and sum(c["count"] for c in cq["clusters"]) == 12
    cq2 = client.post("/api/clusters/query", json={"filters": {"kind": "video"}}, headers=h).json()
    assert sum(c["count"] for c in cq2["clusters"]) == 1
    # cluster filters: a strict similarity leaves fewer members; opening a cluster shows the same members as its card
    dists = sorted(r[0] for r in app.db.q("SELECT dist FROM cluster_members"))
    assert dists[-1] > dists[0]
    cut = 1.0 - (dists[len(dists) // 2] + dists[-1]) / 2  # drops the least typical members
    client.put("/api/settings", json={"cluster_min_similarity": cut, "cluster_min_size": 1}, headers=h)
    strict = client.post("/api/clusters/query", json={}, headers=h).json()["clusters"]
    assert sum(c["count"] for c in strict) < 12
    for cl in strict:
        assert client.post("/api/search", json={"filters": {"cluster_id": cl["id"]}}, headers=h).json()["total"] == cl["count"]
    client.put("/api/settings", json={"cluster_min_similarity": 0.0, "cluster_min_size": 100}, headers=h)
    assert client.post("/api/clusters/query", json={}, headers=h).json()["clusters"] == []
    client.put("/api/settings", json={"cluster_min_size": 1}, headers=h)

    # thumbnails served; rescan picks up deletions in the index only
    assert client.get(f"/api/media/{beach_id}/thumb", headers=h).status_code == 200
    (photos / "forest" / "tree_0.png").unlink()
    client.post("/api/rescan", json={}, headers=h)
    wait_idle(app)
    assert client.get("/api/status", headers=h).json()["counts"]["media"] == 12

    # PIN lock
    r = client.post("/api/auth/pin", json={"new": "1234"}, headers=h).json()
    assert client.get("/api/status", headers=h).status_code == 423
    assert client.post("/api/auth/unlock", json={"pin": "0000"}, headers=h).status_code == 403
    sess = client.post("/api/auth/unlock", json={"pin": "1234"}, headers=h).json()["session"]
    assert client.get("/api/status", headers=h | {"x-sg-session": sess}).status_code == 200


def test_broad_filter_does_not_hide_matches(lib, monkeypatch):
    """In a big library the closest TOP_K items may all fail the filter; matches further away must still be found."""
    from simillery import search

    app, photos = lib
    app.ensure_root(str(photos))
    app.indexer.rescan()
    wait_idle(app)
    monkeypatch.setattr(search, "EXACT_FILTER_LIMIT", 0)
    monkeypatch.setattr(search, "TOP_K", 3)
    beach = app.db.one("SELECT id FROM media WHERE name='sand_0.jpg'")[0]
    found = app.searcher.search({"similar": [beach], "filters": {"kind": "video"}})
    assert [i["name"] for i in found["items"]] == ["clip.avi"]


def test_server_mode_reports_unreachable(tmp_path, monkeypatch):
    monkeypatch.setenv("SG_QDRANT_URL", "http://203.0.113.1:6333")  # remote + unroutable: no docker attempt
    app = App(tmp_path / "d", start_downloads=False)
    assert app.vectors.mode == "server"
    assert app.vectors.start_docker() is False
    st = app.vectors.status()
    assert not st["ok"] and "203.0.113.1" in st["error"]


def test_browser_login_cookie_and_folder_browser(lib):
    app, photos = lib
    client = TestClient(create_app(app, token="s3cret"))
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/auth/login?token=nope", follow_redirects=False).status_code == 401
    r = client.get("/api/auth/login?token=s3cret", follow_redirects=False)
    assert r.status_code == 303 and "samesite=strict" in r.headers["set-cookie"].lower()
    assert client.get("/api/status").status_code == 200  # cookie now sent automatically
    listing = client.get("/api/fs/list", params={"path": str(photos)}).json()
    assert [d["name"] for d in listing["dirs"]] == ["beach", "forest"] and listing["parent"] == str(photos.parent)


def test_docker_container_moved_to_data_folder(tmp_path, monkeypatch):
    """A Qdrant container that stores its data elsewhere is replaced by one bound to <data>/qdrant-server."""
    from simillery.vectors import Vectors

    log, storage = tmp_path / "docker.log", tmp_path / "qdrant-server"
    fake = tmp_path / "docker"
    fake.write_text(f'#!/bin/sh\necho "$@" >> {log}\n'
                    'case "$1" in inspect) echo "/old/volume|";; start) exit 1;; esac\nexit 0\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    Vectors(tmp_path / "emb", "http://localhost:6399", server_storage=storage)._start_docker(0)
    calls = log.read_text().splitlines()
    assert calls[1] == "rm -f simillery-qdrant"
    assert f"{storage.resolve()}:/qdrant/storage" in calls[-1] and calls[-1].startswith("run ")


def test_setup_prepares_data_folder(tmp_path):
    """`simillery --setup`: data folder, SQLite schema and both vector collections, ready before the first start."""
    from simillery.__main__ import setup
    from simillery.vectors import FACES, MEDIA

    setup(tmp_path / "data")
    setup(tmp_path / "data")  # running it again is harmless
    app = App(tmp_path / "data", start_downloads=False)
    try:
        assert app.db.one("SELECT count(*) FROM media")[0] == 0
        assert app.vectors.client.collection_exists(MEDIA) and app.vectors.client.collection_exists(FACES)
    finally:
        app.vectors.close()
