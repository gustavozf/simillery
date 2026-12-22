"""Run Simillery: `uv run simillery` starts the engine and opens the app in your browser.

Options: --port 47821, --data-dir DIR, --no-browser (just print the link).
"""
from __future__ import annotations

import argparse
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


def main() -> None:
    ap = argparse.ArgumentParser(prog="simillery")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=47821)
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser")
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Simillery only listens on this computer (127.0.0.1).")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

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
