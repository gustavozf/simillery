"""Reading media files (read-only): metadata, downscaled images, video frames."""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import subprocess
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

try:  # optional HEIC/HEIF support
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

Image.MAX_IMAGE_PIXELS = 300_000_000  # large panoramas are fine; still guards bombs

RAW_EXT = {".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".sr2", ".dng", ".raf", ".orf", ".rw2", ".pef", ".srw", ".rwl", ".3fr", ".iiq", ".erf", ".mrw"}
NOT_FOR_BROWSERS = RAW_EXT | {".heic", ".heif", ".tif", ".tiff"}
IMAGE_EXT = RAW_EXT | {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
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


def fingerprint(path: str | Path) -> str:
    """Identifies a file by its content, reading little of it: the size plus 64 KB from the start, middle and end.

    shortcut: big files that differ only in between look the same; hash everything if a format turns up where that happens."""
    part = 65536
    size = os.path.getsize(path)
    h = hashlib.blake2b(str(size).encode(), digest_size=16)
    with open(path, "rb") as f:
        if size <= 3 * part:
            h.update(f.read())
        else:
            for pos in (0, size // 2 - part // 2, size - part):
                f.seek(pos)
                h.update(f.read(part))
    return h.hexdigest()


def phash(im: Image.Image) -> int:
    """64-bit difference hash: copies that were resized or saved again differ in a few bits at most. 0 = too plain to compare."""
    g = np.asarray(im.convert("L").resize((9, 8), Image.Resampling.BOX), dtype=np.int16)
    if g.std() < 4:
        return 0
    bits = np.packbits((g[:, 1:] > g[:, :-1]).flatten())
    return int.from_bytes(bits.tobytes(), "big", signed=True)


def _is_raw(path) -> bool:
    return isinstance(path, (str, Path)) and os.path.splitext(path)[1].lower() in RAW_EXT


def _raw_preview(path: str | Path, side: int) -> tuple[Image.Image, tuple[int, int]]:
    """The preview a camera stores in its RAW file (developed here if there is none of a useful size), and the size of the photo."""
    import rawpy

    with rawpy.imread(os.fspath(path)) as raw:
        s = raw.sizes
        size = (s.height, s.width) if s.flip in (5, 6) else (s.width, s.height)
        try:
            thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                im = Image.open(BytesIO(thumb.data))
                if max(im.size) >= min(side, 1000):
                    return im, size
        except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError, OSError):
            pass
        return Image.fromarray(raw.postprocess(use_camera_wb=True, half_size=True)), size


def open_image(path: str | Path, max_side: int) -> Image.Image:
    """Open, honour EXIF orientation and downscale (cheaply for JPEG via draft)."""
    im = _raw_preview(path, max_side)[0] if _is_raw(path) else Image.open(path)
    if im.format == "JPEG":
        im.draft("RGB", (max_side, max_side))
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return im


def image_meta(path: str | Path) -> dict:
    """Width, height, date taken and camera from EXIF (falls back gracefully)."""
    if _is_raw(path):
        im, size = _raw_preview(path, 0)
        try:  # most RAW formats are TIFF files with ordinary EXIF; the preview has what LibRaw found in the others
            out = _exif_meta(Image.open(path))
        except OSError:
            out = {}
        return _exif_meta(im) | out | dict(zip(("width", "height"), size))
    with Image.open(path) as im:
        return _exif_meta(im)


def _exif_meta(im: Image.Image) -> dict:
    out: dict = {}
    with im:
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
        if cam := _camera(make, model):
            out["camera"] = cam
    return out


def video_tags(path: str | Path) -> dict:
    """Date taken and camera of a video, as far as the file says."""
    from .playable import ffmpeg

    try:
        text = subprocess.run([ffmpeg(), "-hide_banner", "-i", os.fspath(path)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=60).stderr
    except (OSError, RuntimeError, subprocess.TimeoutExpired):  # no ffmpeg for this computer: the date of the file has to do
        return {}
    tags: dict[str, str] = {}
    for m in re.finditer(r"^ +([\w.\-]+) *: (.+)$", text, re.M):
        tags.setdefault(m[1].lower(), m[2].strip())
    out: dict = {}
    for key in ("com.apple.quicktime.creationdate", "creation_time", "date"):  # the first has the time zone of the place
        try:
            d = dt.datetime.fromisoformat(tags[key].replace(" UTC", "+00:00"))
        except (KeyError, ValueError):
            continue
        if 1980 < d.year < 2100:  # cameras without a clock write 1904 or 1970
            out["taken_at"] = d.timestamp()
            break
    find = lambda *keys: next((tags[k] for k in keys if k in tags), "")
    if cam := _camera(find("com.apple.quicktime.make", "com.android.manufacturer", "make"), find("com.apple.quicktime.model", "com.android.model", "model")):
        out["camera"] = cam
    return out


def _camera(make: str, model: str) -> str:
    if model and make and model.lower().startswith(make.lower().split()[0]):
        make = ""  # "Canon Canon EOS R5" -> "Canon EOS R5"
    return f"{make} {model}".strip()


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


def face_crop(im: Image.Image, box) -> Image.Image:
    """A square picture of a face with some room around it."""
    x1, y1, x2, y2 = box
    pad = 0.35 * max(x2 - x1, y2 - y1)
    crop = im.crop((int(max(0, x1 - pad)), int(max(0, y1 - pad)), int(min(im.width, x2 + pad)), int(min(im.height, y2 + pad))))
    return ImageOps.fit(crop, (160, 160), Image.Resampling.LANCZOS)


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
