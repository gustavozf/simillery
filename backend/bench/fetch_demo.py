"""Download the demo library used for the README screenshots and benchmark: public-domain and CC0 images only.

    uv run python bench/fetch_demo.py ~/Pictures/simillery-demo

demo_photos.tsv lists every image with its source and license (picked from the PD12M dataset).
"""
from __future__ import annotations

import csv
import io
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image


def fetch(row: dict, dest: Path) -> str | None:
    out = dest / row["folder"] / row["file"]
    if out.exists():
        return None
    try:
        with urllib.request.urlopen(row["url"], timeout=60) as r:
            im = Image.open(io.BytesIO(r.read())).convert("RGB")
        im.thumbnail((1600, 1600))
        out.parent.mkdir(parents=True, exist_ok=True)
        im.save(out, quality=88)
    except Exception as e:
        return f"{row['file']}: {type(e).__name__}: {e}"
    return None


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    dest = Path(sys.argv[1]).expanduser()
    with open(Path(__file__).with_name("demo_photos.tsv"), newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    with ThreadPoolExecutor(12) as pool:
        errors = [e for e in pool.map(lambda r: fetch(r, dest), rows) if e]
    print(f"{len(rows) - len(errors)} of {len(rows)} images in {dest}")
    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    main()
