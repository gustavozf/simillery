"""Reading media files (read-only): metadata, downscaled images, video frames."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

try:  # optional HEIC/HEIF support
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

Image.MAX_IMAGE_PIXELS = 300_000_000  # large panoramas are fine; still guards bombs

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".wmv", ".mpg", ".mpeg", ".3gp"}
THUMB_SIDE = 400
FACE_SIDE = 1280
VIDEO_FRAMES = (0.15, 0.38, 0.62, 0.85)  # composite + face sampling positions
PREVIEW_FRAMES = tuple((i + 0.5) / 8 for i in range(8))  # hover preview: 8 evenly spaced frames

def kind_of(path: str) -> str | None:
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return None


def open_image(path: str | Path, max_side: int) -> Image.Image:
    """Open, honour EXIF orientation and downscale (cheaply for JPEG via draft)."""
    im = Image.open(path)
    if im.format == "JPEG":
        im.draft("RGB", (max_side, max_side))
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return im


def image_meta(path: str | Path) -> dict:
    """Width, height, date taken and camera from EXIF (falls back gracefully)."""
    out: dict = {}
    with Image.open(path) as im:
        w, h = im.size
        exif = im.getexif()
        orient = exif.get(0x0112, 1)
        out["width"], out["height"] = (h, w) if orient in (5, 6, 7, 8) else (w, h)
        sub = exif.get_ifd(0x8769) if exif else {}
        raw = sub.get(36867) or sub.get(36868) or exif.get(306)  # DateTimeOriginal/Digitized/DateTime
        if raw:
            try:
                out["taken_at"] = dt.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").timestamp()
            except ValueError:
                pass
        make = str(exif.get(271, "") or "").strip().strip("\x00")
        model = str(exif.get(272, "") or "").strip().strip("\x00")
        if model and make and model.lower().startswith(make.lower().split()[0]):
            make = ""  # "Canon Canon EOS R5" -> "Canon EOS R5"
        cam = f"{make} {model}".strip()
        if cam:
            out["camera"] = cam
    return out


def video_read(path: str | Path, fractions=VIDEO_FRAMES, max_side: int = FACE_SIDE) -> tuple[dict, list[Image.Image]]:
    """Return (meta, frames) for a video using OpenCV; frames are RGB PIL images."""
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError("cannot open video")
    try:
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        meta = {
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0) or None,
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0) or None,
            "duration": (n / fps) if fps > 0 and n > 0 else None,
        }
        frames = []
        for f in fractions:
            if n > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, min(n - 1, int(n * f))))
            ok, frame = cap.read()
            if not ok:
                continue
            im = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            frames.append(im)
        if not frames:
            raise ValueError("no decodable frames")
        return meta, frames
    finally:
        cap.release()


def composite(frames: list[Image.Image], side: int = 448) -> Image.Image:
    """Tile up to 4 frames into one square image: the single input for a video embedding."""
    grid = Image.new("RGB", (side, side))
    cell = side // 2
    picks = (frames * 4)[:4] if frames else []
    for i, fr in enumerate(picks):
        tile = ImageOps.fit(fr, (cell, cell), Image.Resampling.LANCZOS)
        grid.paste(tile, ((i % 2) * cell, (i // 2) * cell))
    return grid


def save_preview(frames: list[Image.Image], out: Path, side: int = THUMB_SIDE) -> None:
    """Animated WebP of the frames, shown when hovering a video thumbnail."""
    small = []
    for fr in frames:
        im = fr.copy()
        im.thumbnail((side, side), Image.Resampling.LANCZOS)
        small.append(im.resize(small[0].size) if small and im.size != small[0].size else im)
    small[0].save(out, "WEBP", save_all=True, append_images=small[1:], duration=450, loop=0, quality=70, method=4)


def to_array(im: Image.Image) -> np.ndarray:
    return np.asarray(im.convert("RGB"))
