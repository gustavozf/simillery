"""Run Simillery: `uv run simillery` starts the engine and opens the app in your browser.

Options: --port 47821, --data-dir DIR, --no-browser (just print the link),
--setup (prepare the data folder, Qdrant and the models, then exit; used by setup.sh).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn


def _browser_token(data_dir: Path) -> str:
    """A token kept in the data folder, so the browser's cookie stays valid across restarts."""
    f = data_dir / "browser-token"
    if f.exists() and (t := f.read_text().strip()):
        return t
    t = secrets.token_urlsafe(24)
    f.write_text(t)
    try:
        f.chmod(0o600)
    except OSError:
        pass
    return t


def _running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
            return json.load(r).get("app") == "simillery"
    except (OSError, ValueError, AttributeError):
        return False


def setup(data_dir: Path | None) -> None:
    """One-time preparation: data folder and SQLite schema, vector database, AI models. Safe to run again."""
    from .app import App
    from .vectors import FACES, MEDIA

    sg = App(data_dir, start_downloads=False)  # creates the folders and the SQLite schema
    print(f"Data folder: {sg.paths.data}", flush=True)
    hw = sg.hardware
    print(f"Hardware: {hw['name']}" + ("" if hw["gpu"] else " (no GPU found: indexing will be slower)"), flush=True)
    print("Downloading / loading the image model (SigLIP 2)...", flush=True)
    sg.clip._load()
    print("Downloading / loading the face models (InsightFace buffalo_l)...", flush=True)
    sg.faces._load()
    if sg.faces.running_on:
        print(f"Faces run on: {sg.faces.running_on.removesuffix('ExecutionProvider')}", flush=True)
    if sg.vectors.mode == "server":
        print(f"Waiting for Qdrant at {sg.vectors.url} (starting the Docker container if needed)...", flush=True)
        for _ in range(120):  # App() is already starting the container in the background
            if sg.vectors.healthy():
                break
            time.sleep(1)
        else:
            raise SystemExit(f"Qdrant did not come up: {sg.vectors.error}")
    sg.vectors.ensure(MEDIA, sg.clip.dim)
    sg.vectors.ensure(FACES, 512)
    print(f"Vector database ready ({sg.vectors.mode}).", flush=True)
    sg.playable.close()
    if sg.downloads:
        sg.downloads.close()
    sg.vectors.close()


def main() -> None:
    ap = argparse.ArgumentParser(prog="simillery")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=47821)
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser")
    ap.add_argument("--setup", action="store_true", help="prepare data folder, vector database and models, then exit")
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Simillery only listens on this computer (127.0.0.1).")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.setup:
        return setup(a.data_dir)

    if _running(a.port):  # started twice: show the one that runs
        from .config import Paths

        login = f"http://127.0.0.1:{a.port}/api/auth/login?token={_browser_token(Paths(a.data_dir).data)}"
        print(f"Simillery is already running. Open: {login}", flush=True)
        if not a.no_browser:
            webbrowser.open(login)
        return

    from .app import App
    from .server import create_app, static_dir

    sg = App(a.data_dir)
    token = os.environ["SG_TOKEN"] if "SG_TOKEN" in os.environ else _browser_token(sg.paths.data)
    api = create_app(sg, token=token)
    url = f"http://127.0.0.1:{a.port}"
    login = f"{url}/api/auth/login?token={token}"

    if not a.no_browser:
        if not static_dir():
            print("The UI is not built yet. Run once:  cd frontend && npm install && npm run build", flush=True)

        def open_when_ready():
            for _ in range(120):
                try:
                    urllib.request.urlopen(f"{url}/api/health", timeout=1).close()
                    webbrowser.open(login)
                    return
                except OSError:
                    time.sleep(0.5)

        threading.Thread(target=open_when_ready, daemon=True).start()
    print(f"Simillery is running. Open: {login}", flush=True)
    print(f"SG_READY {a.port}", flush=True)
    uvicorn.run(api, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
