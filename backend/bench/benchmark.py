"""Measure Simillery on this machine. Never touches your library: everything goes to a temporary folder.

    uv run python bench/benchmark.py index ~/Pictures/some-folder   # real models, real files
    uv run python bench/benchmark.py scale --items 100000           # query times on a synthetic library

Uses a throwaway Qdrant container on port 6399 (removed at the end), or the embedded store with --embedded.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import numpy as np

CONTAINER, PORT = "simillery-bench-qdrant", 6399


@contextmanager
def qdrant(embedded: bool):
    """Start the container ourselves: the app would otherwise manage the user's own `simillery-qdrant`."""
    if embedded:
        os.environ["SG_QDRANT_URL"] = ""
        yield
        return
    from simillery.vectors import IMAGE, _docker

    docker = _docker() or raise_exit("Docker was not found. Start Docker Desktop or pass --embedded.")
    subprocess.run([docker, "run", "-d", "--rm", "--name", CONTAINER, "-e", "QDRANT__TELEMETRY_DISABLED=true",
                    "-p", f"127.0.0.1:{PORT}:6333", IMAGE],
                   check=True, stdout=subprocess.DEVNULL)
    try:
        url = f"http://localhost:{PORT}"
        for _ in range(60):
            try:
                urllib.request.urlopen(url + "/healthz", timeout=2).close()
                break
            except OSError:
                time.sleep(1)
        else:
            raise_exit("The benchmark's Qdrant container did not start.")
        os.environ["SG_QDRANT_URL"] = url
        yield
    finally:
        subprocess.run([docker, "stop", CONTAINER], stdout=subprocess.DEVNULL)


def raise_exit(msg: str):
    raise SystemExit(msg)


def make_app(tmp: Path):
    """An App in a temporary data folder that reuses model weights already downloaded for the real one."""
    from simillery.app import App
    from simillery.config import default_data_dir

    weights = default_data_dir() / "models"
    if weights.is_dir():
        (tmp / "models").symlink_to(weights, target_is_directory=True)
    return App(tmp, start_downloads=False)


def machine(app) -> dict:
    cpu = platform.processor() or platform.machine()
    if platform.system() == "Darwin":
        cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    return {"cpu": cpu, "os": f"{platform.system()} {platform.release()}", "model": app.settings.get("clip_model"),
            "embeddings_on": app.hardware["name"], "faces_on": app.faces.running_on or app.hardware["face_providers"][0], "vectors": app.vectors.mode}


def bench_index(app, folder: Path) -> dict:
    from PIL import Image

    t = time.perf_counter()
    app.clip.encode_images([Image.new("RGB", (256, 256))])
    app.faces.analyze(Image.new("RGB", (640, 640)))
    load = time.perf_counter() - t

    app.ensure_root(str(folder))
    t = time.perf_counter()
    app.indexer.rescan()
    time.sleep(0.2)
    while app.indexer.busy:
        time.sleep(0.05)
    wall = time.perf_counter() - t
    jobs = {j["kind"]: j for j in app.jobs.list()}
    if bad := [j["error"] for j in jobs.values() if j["error"]]:
        raise_exit(f"indexing failed: {bad}")
    n, videos, faces, failed = app.db.one(
        "SELECT count(*), sum(kind='video'), sum(face_count), sum(thumb_ok=-1 OR embed_ok=-1 OR faces_ok=-1) FROM media")
    return {"items": n, "videos": videos, "faces_found": faces, "failed": failed,
            "model_load_s": round(load, 1), "total_s": round(wall, 1), "items_per_s": round(n / wall, 1),
            # stages overlap, so their rates do not add up to the total
            "stage_items_per_s": {k: round(j["done"] / (j["finished"] - j["started"]), 1)
                                  for k, j in jobs.items() if k in ("thumbs", "embed", "faces")}}


def fill(app, n: int) -> None:
    """n rows and n vectors. Vectors are noisy copies of 1,000 random centres, so they have neighbours like photos do."""
    from simillery.vectors import MEDIA

    rng = np.random.default_rng(0)
    dim = app.clip.dim
    app.ensure_media_collection()
    centres = rng.standard_normal((1000, dim), dtype=np.float32)
    root = app.ensure_root("/bench")
    now = time.time()
    with app.db.tx() as c:
        c.executemany("INSERT INTO galleries(id, root_id, path, name, parent) VALUES (?,?,?,?,'/bench')",
                      [(g + 1, root, f"/bench/{g}", str(g)) for g in range(1000)])
    for start in range(0, n, 10_000):
        ids = np.arange(start, min(start + 10_000, n))
        with app.db.tx() as c:
            c.executemany(
                "INSERT INTO media(id, root_id, gallery_id, path, name, kind, size, mtime, taken_at, camera, added_at, thumb_ok, embed_ok, faces_ok) "
                "VALUES (?,?,?,?,?,?,1,?,?,?,?,1,1,1)",
                [(int(i) + 1, root, int(i) % 1000 + 1, f"/bench/{i % 1000}/IMG_{i}.jpg", f"IMG_{i}.jpg", "video" if i % 20 == 0 else "image",
                  now - int(i) * 60, now - int(i) * 60, f"Camera {i % 7}", now) for i in ids])
            app.db.refresh_fts(c, [int(i) + 1 for i in ids])
        vecs = centres[ids % 1000] + rng.standard_normal((len(ids), dim), dtype=np.float32)
        for k in range(0, len(ids), 1000):
            app.vectors.upsert(MEDIA, [int(i) + 1 for i in ids[k:k + 1000]], vecs[k:k + 1000])


def bench_scale(app, n: int) -> dict:
    from simillery.vectors import MEDIA

    t = time.perf_counter()
    fill(app, n)
    if app.vectors.mode == "server":  # wait for the HNSW index, or we would time the brute-force fallback
        green = 0
        while green < 3:
            green = green + 1 if str(app.vectors.client.get_collection(MEDIA).status.value) == "green" else 0
            time.sleep(1)
    setup = time.perf_counter() - t
    rng = np.random.default_rng(1)
    pick = lambda: int(rng.integers(1, n + 1))
    words = ["dog on a beach", "city at night", "snowy mountain", "birthday cake", "red car", "old steam train", "sunset over the sea"]
    queries = {
        "describe it (text search)": lambda k: {"text": f"{words[k % 7]} {k}"},
        "more like this": lambda k: {"similar": [pick()]},
        "more like this, videos only": lambda k: {"similar": [pick()], "filters": {"kind": "video"}},
        "file name (exact)": lambda k: {"text": f"IMG_{pick()}", "mode": "exact"},
        "browse, newest first": lambda k: {"sort": "taken", "offset": 200 * (k % 10)},
    }
    out = {}
    for name, make in queries.items():
        app.searcher.search(make(0))  # warm up
        ms = []
        for k in range(1, 31):
            q = make(k)
            t = time.perf_counter()
            assert app.searcher.search(q)["items"], name
            ms.append((time.perf_counter() - t) * 1000)
        out[name] = {"median_ms": round(float(np.median(ms)), 1), "p95_ms": round(float(np.percentile(ms, 95)), 1)}
    return {"items": n, "setup_s": round(setup, 1), "queries": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a_index = sub.add_parser("index")
    a_index.add_argument("folder", type=Path)
    a_scale = sub.add_parser("scale")
    a_scale.add_argument("--items", type=int, default=100_000)
    for p in (a_index, a_scale):
        p.add_argument("--embedded", action="store_true", help="embedded vector store instead of Docker")
    a = ap.parse_args()
    if a.cmd == "index" and not a.folder.is_dir():
        raise_exit(f"not a folder: {a.folder}")
    tmp = Path(tempfile.mkdtemp(prefix="simillery-bench-"))
    try:
        with qdrant(a.embedded):
            app = make_app(tmp)
            result = bench_index(app, a.folder.resolve()) if a.cmd == "index" else bench_scale(app, a.items)
            print(json.dumps({"machine": machine(app), a.cmd: result}, indent=2))
            app.vectors.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)  # the models symlink is removed, not followed


if __name__ == "__main__":
    main()
