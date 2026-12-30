"""Playable copies, searching with an outside image, and results beyond the first 2,000."""
import subprocess
import time
from io import BytesIO

import numpy as np
import pytest

from simillery import search
from simillery.models import Face
from simillery.playable import arguments, codecs, ffmpeg
from test_library import Lib, picture
from test_pipeline import wait_idle


@pytest.fixture()
def lib(tmp_path):
    lib = Lib(tmp_path)
    yield lib
    lib.app.vectors.close()


def video(path, *args, seconds=2):
    subprocess.run([ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=s=321x241:d={seconds}:r=10", "-f", "lavfi", "-i", f"sine=d={seconds}", *args, str(path)], check=True)


@pytest.mark.parametrize("name, args, copied", [
    ("old.avi", ["-c:v", "mpeg4", "-c:a", "mp3"], False),
    ("fine.mkv", ["-vf", "scale=320:240", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"], True),
])
def test_unplayable_video_gets_a_playable_copy(lib, name, args, copied):
    f = lib.b / name
    video(f, *args)
    before = f.stat().st_mtime
    lib.rescan()
    mid, exe = lib.id(name), ffmpeg()
    assert ("copy" in arguments(str(f), *codecs(exe, str(f)))[7:9]) == copied
    assert lib.c.get(f"/api/media/{mid}/playable").json()["state"] == "none"
    lib.post(f"/api/media/{mid}/playable")
    for _ in range(100):
        st = lib.c.get(f"/api/media/{mid}/playable").json()
        if st["state"] != "working":
            break
        time.sleep(0.1)
    assert st["state"] == "ready", st
    r = lib.c.get(f"/api/media/{mid}/playable.mp4", headers={"range": "bytes=0-99"})
    assert r.status_code == 206 and b"ftyp" in r.content
    made = lib.app.playable.file(mid, before)
    v, a = codecs(exe, str(made))
    assert v.startswith("h264") and "yuv420p" in v and a.startswith("aac")
    assert f.stat().st_mtime == before
    lib.post("/api/media/remove", {"ids": [mid]})
    assert not made.exists()


def test_conversion_stops_and_fails_cleanly(lib):
    video(lib.b / "long.avi", "-c:v", "mpeg4", seconds=20)
    lib.rescan()
    mid = lib.id("long.avi")
    lib.post(f"/api/media/{mid}/playable")
    lib.c.delete(f"/api/media/{mid}/playable")
    time.sleep(0.5)
    assert lib.c.get(f"/api/media/{mid}/playable").json()["state"] == "none"
    assert list(lib.app.paths.playable.iterdir()) == []
    for verb in (lib.c.post, lib.c.delete) * 3 + (lib.c.post,):  # stepping back and forth quickly
        verb(f"/api/media/{mid}/playable")
    time.sleep(0.3)
    assert lib.c.get(f"/api/media/{mid}/playable").json()["state"] in ("working", "ready")
    lib.app.playable.close()
    lib.app.playable.forget([mid])
    (lib.b / "long.avi").write_bytes(b"broken now")
    lib.post(f"/api/media/{mid}/playable")
    for _ in range(50):
        if (st := lib.c.get(f"/api/media/{mid}/playable").json())["state"] != "working":
            break
        time.sleep(0.1)
    assert st["state"] == "failed" and st["error"]


def test_search_with_an_outside_image(lib, monkeypatch):
    face = lambda k: Face((100, 100, 200, 200), 0.9, None, np.eye(512, dtype=np.float32)[k], 30.0, "male")
    monkeypatch.setattr(lib.app.faces, "analyze_batch", lambda ims: [[face(0)] for _ in ims])
    with lib.app.db.tx() as c:
        c.execute("UPDATE media SET faces_ok=0 WHERE name IN ('0.jpg','1.jpg')")
    lib.app.indexer.process()
    wait_idle(lib.app)
    monkeypatch.setattr(lib.app.faces, "analyze_batch", lambda ims: [[face(0), face(1)] for _ in ims])
    buf = BytesIO()
    picture(3).resize((300, 225)).save(buf, "PNG")
    r = lib.c.post("/api/probe", content=buf.getvalue())
    assert r.status_code == 200 and r.json()["faces"] == 2
    key = r.json()["id"]
    assert lib.c.get(f"/api/probe/{key}").status_code == lib.c.get(f"/api/probe/{key}?face=1").status_code == 200
    assert lib.post("/api/search", {"probe": key})["items"][0]["name"] == "3.jpg"
    same = lib.post("/api/search", {"probe": key, "probe_face": 0, "min_score": 0.5})
    assert sorted(i["name"] for i in same["items"]) == ["0.jpg", "1.jpg"]
    assert lib.post("/api/search", {"probe": key, "probe_face": 1, "min_score": 0.5})["total"] == 0
    assert len(lib.names()) == 5  # not added to the library
    assert lib.c.post("/api/probe", content=b"not an image").status_code == 400
    assert lib.c.post("/api/search", json={"probe": "gone"}).status_code == 410


def test_more_results_on_request(lib, monkeypatch):
    monkeypatch.setattr(search, "TOP_K", 3)
    r = lib.post("/api/search", {"text": "x"})
    assert r["total"] == 3 and r["capped"]
    r = lib.post("/api/search", {"text": "x", "top_k": 50})
    assert r["total"] == 5 and not r["capped"]
    r = lib.post("/api/search", {"text": "x", "top_k": 50, "sort": "name", "order": "asc"})
    assert [i["name"] for i in r["items"]] == ["0.jpg", "1.jpg", "2.jpg", "3.jpg", "other.jpg"]
