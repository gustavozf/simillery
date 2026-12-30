"""Video dates and cameras, camera RAW, folders left out, and downloads."""
import datetime as dt
import http.server
import io
import os
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from simillery import media as M
from simillery.app import App
from simillery.playable import ffmpeg
from test_library import Lib, picture
from test_pipeline import wait_idle


@pytest.fixture()
def lib(tmp_path):
    lib = Lib(tmp_path)
    yield lib
    lib.app.vectors.close()


def video(path, *args):
    subprocess.run([ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:d=1:r=10", *args, str(path)], check=True)


def test_video_date_and_camera(tmp_path):
    video(tmp_path / "a.mp4", "-metadata", "creation_time=2019-07-01T10:00:00Z")
    assert M.video_tags(tmp_path / "a.mp4") == {"taken_at": dt.datetime(2019, 7, 1, 10, tzinfo=dt.timezone.utc).timestamp()}
    video(tmp_path / "b.mov", "-movflags", "use_metadata_tags", "-metadata", "com.apple.quicktime.creationdate=2021-03-04T12:00:00+0200",
          "-metadata", "com.apple.quicktime.make=Apple", "-metadata", "com.apple.quicktime.model=iPhone 12", "-metadata", "creation_time=1904-01-01T00:00:00Z")
    assert M.video_tags(tmp_path / "b.mov") == {"taken_at": dt.datetime(2021, 3, 4, 10, tzinfo=dt.timezone.utc).timestamp(), "camera": "Apple iPhone 12"}
    video(tmp_path / "c.mp4", "-metadata", "creation_time=1970-01-01T00:00:00Z")
    assert M.video_tags(tmp_path / "c.mp4") == {}
    (tmp_path / "d.mp4").write_bytes(b"junk")
    assert M.video_tags(tmp_path / "d.mp4") == {}


def test_videos_of_an_older_library_get_their_date(lib):
    video(lib.b / "old.mp4", "-metadata", "creation_time=2019-07-01T10:00:00Z")
    lib.rescan()
    get = lambda: lib.app.db.one("SELECT taken_at, mtime, embed_ok, meta_ok FROM media WHERE name='old.mp4'")
    want = dt.datetime(2019, 7, 1, 10, tzinfo=dt.timezone.utc).timestamp()
    assert get()["taken_at"] == want and get()["meta_ok"] == 1
    with lib.app.db.tx() as c:
        c.execute("UPDATE media SET taken_at=mtime, meta_ok=NULL WHERE name='old.mp4'")
    lib.rescan()
    assert get()["taken_at"] == want and get()["meta_ok"] == 1


@pytest.mark.parametrize("stored", [True, False])
def test_camera_raw(lib, monkeypatch, stored):
    import rawpy

    exif = Image.Exif()
    exif[271], exif[272], exif[274], exif[306] = "Canon", "Canon EOS R5", 6, "2020:05:06 07:08:09"
    buf = io.BytesIO()
    picture(77, (1200, 800)).save(buf, "JPEG", exif=exif)

    class Raw:
        sizes = SimpleNamespace(width=6000, height=4000, flip=6)
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None

        def extract_thumb(self):
            if not stored:
                raise rawpy.LibRawNoThumbnailError
            return SimpleNamespace(format=rawpy.ThumbFormat.JPEG, data=buf.getvalue())

        def postprocess(self, **kw):
            return M.to_array(picture(77, (800, 1200)))

    monkeypatch.setattr(rawpy, "imread", lambda p: Raw())
    (lib.b / "shot.CR3").write_bytes(b"not a tiff" * 100)
    lib.rescan()
    d = lib.c.get(f"/api/media/{lib.id('shot.CR3')}").json()
    assert (d["width"], d["height"]) == (4000, 6000) and d["thumb_ok"] == 1 and d["embed_ok"] == 1
    if stored:
        assert d["camera"] == "Canon EOS R5" and d["taken_at"] == dt.datetime(2020, 5, 6, 7, 8, 9).timestamp()
    r = lib.c.get(f"/api/media/{d['id']}/file")
    im = Image.open(io.BytesIO(r.content))
    assert r.headers["content-type"] == "image/jpeg" and im.height > im.width


def test_leaving_a_folder_out(lib):
    (lib.a / "x" / "deep").mkdir()
    picture(9).save(lib.a / "x" / "deep" / "d.jpg")
    lib.rescan()
    lib.mark("0.jpg")
    x = str(lib.a / "x")
    lib.post("/api/excluded", {"path": x})
    wait_idle(lib.app)
    assert lib.names() == ["other.jpg"] and lib.c.get("/api/excluded").json() == [x]
    lib.rescan()
    assert lib.names() == ["other.jpg"] and (lib.a / "x" / "0.jpg").exists()
    lib.app.indexer.rescan([1], subpath=str(lib.a / "x" / "deep"))  # e.g. a download into it
    wait_idle(lib.app)
    assert lib.names() == ["other.jpg"]
    assert lib.c.post("/api/roots", json={"path": x}).status_code == 400
    assert lib.c.post("/api/excluded", json={"path": str(lib.a)}).status_code == 400
    assert lib.c.post("/api/excluded", json={"path": str(lib.tmp)}).status_code == 400
    lib.post("/api/excluded/include", {"path": x})
    wait_idle(lib.app)
    assert len(lib.names()) == 6 and lib.marked("0.jpg")


# ---------------------------------------------------------------- downloads
@pytest.fixture()
def site(tmp_path):
    """A small web server: slow.mp4 takes about 3 s, page.html has a video that only yt-dlp finds."""
    video(tmp_path / "v.mp4", "-c:v", "libx264")
    body = (tmp_path / "v.mp4").read_bytes()

    class H(http.server.BaseHTTPRequestHandler):
        log_message = lambda *a: None

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            html = self.path.endswith(".html")
            data = b'<html><title>clip</title><video src="/v.mp4"></video></html>' if html else body
            self.send_response(200)
            self.send_header("content-type", "text/html" if html else "video/mp4")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                for i in range(30 if "slow" in self.path else 1):
                    n = len(data) // 30 if "slow" in self.path else len(data)
                    self.wfile.write(data[i * n :] if i == 29 or n == len(data) else data[i * n : (i + 1) * n])
                    if "slow" in self.path:
                        time.sleep(0.1)
            except OSError:
                pass

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@pytest.fixture()
def loader(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    app = App(tmp_path / "data")
    app.settings.update({"downloads_dir": str(tmp_path / "dl")})
    yield app
    app.downloads.close()
    app.vectors.close()


def until(app, did, *status, timeout=40):
    t = time.time()
    while (r := app.db.one("SELECT * FROM downloads WHERE id=?", (did,)))["status"] not in status:
        assert time.time() - t < timeout, dict(r)
        time.sleep(0.05)
    return r


def test_a_video_site_is_downloaded_with_yt_dlp(loader, site):
    loader.downloads.add([f"{site}/page.html"])
    r = until(loader, 1, "done", "failed")
    assert r["status"] == "done", r["log"]
    wait_idle(loader)
    assert loader.db.one("SELECT kind, thumb_ok FROM media")[:] == ("video", 1)


def test_pausing_and_resuming(loader, site):
    d = loader.downloads
    d.add([f"{site}/slow.mp4", f"{site}/v.mp4"])
    until(loader, 1, "downloading")
    time.sleep(0.3)
    d.pause([1])
    assert until(loader, 2, "done", "failed")["status"] == "done"  # the next one goes on
    assert loader.db.one("SELECT status, error FROM downloads WHERE id=1")[:] == ("paused", None)
    d.resume([1])
    d.pause()
    d.resume()  # quickly back and forth
    assert until(loader, 1, "done", "failed")["status"] == "done"
    wait_idle(loader)
    assert loader.db.one("SELECT count(*) FROM media")[0] >= 1
    d.add([f"{site}/slow2.mp4"])
    until(loader, 3, "downloading")
    d.remove(3)
    d.add([f"{site}/v2.mp4"])
    time.sleep(0.2)
    assert loader.db.one("SELECT count(*) FROM downloads")[0] == 3
