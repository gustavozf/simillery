"""Playable copies of videos that browsers cannot show (AVI, WMV, some MKV and MOV...), made with ffmpeg on request."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import discard

log = logging.getLogger("simillery.playable")
MAX_BYTES = 10 * 1024**3


def ffmpeg() -> str:
    if found := shutil.which("ffmpeg"):
        return found
    import imageio_ffmpeg  # brings its own ffmpeg program

    return imageio_ffmpeg.get_ffmpeg_exe()


def codecs(exe: str, path: str) -> tuple[str, str]:
    """(video, audio) lines of what ffmpeg says about a file, '' when there is none."""
    out = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60).stderr
    line = lambda kind: (re.search(rf"Stream .*{kind}: (.*)", out) or ["", ""])[1]
    return line("Video"), line("Audio")


def arguments(path: str, video: str, audio: str) -> list[str]:
    """Copy what browsers understand (takes seconds), convert the rest."""
    # an MP4 that fails although it holds plain H.264 has another problem, so it is converted
    copy = video.startswith("h264") and "yuv420p" in video and "yuv420p10" not in video and Path(path).suffix.lower() not in (".mp4", ".m4v", ".mov")
    v = ["-c:v", "copy"] if copy else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-vf", "scale='trunc(min(1920,iw)/2)*2':-2"]
    a = ["-c:a", "copy"] if audio.startswith("aac") else ["-c:a", "aac", "-b:a", "160k", "-ac", "2"]
    return ["-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", *v, *a, "-movflags", "+faststart", "-f", "mp4"]


@dataclass(eq=False)
class _Job:
    out: Path
    progress: float = 0.0
    proc: subprocess.Popen | None = None


class Playable:
    """One conversion at a time: asking for another video stops the current one."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._lock = threading.Lock()
        self._job: _Job | None = None
        self._errors: dict[Path, str] = {}
        for p in folder.glob("*.part"):  # left over from a crash
            discard(p)

    def file(self, mid: int, mtime: float) -> Path:
        return self.folder / f"{mid}-{int(mtime)}.mp4"

    def status(self, mid: int, mtime: float) -> dict:
        p = self.file(mid, mtime)
        if p.exists():
            return {"state": "ready", "progress": 1.0}
        if (job := self._job) and job.out == p:
            return {"state": "working", "progress": job.progress}
        if p in self._errors:
            return {"state": "failed", "progress": 0.0, "error": self._errors[p]}
        return {"state": "none", "progress": 0.0}

    def start(self, mid: int, mtime: float, path: str, duration: float | None) -> None:
        out = self.file(mid, mtime)
        with self._lock:
            if out.exists() or (self._job and self._job.out == out):
                return
            self._stop()
            self._errors.pop(out, None)
            job = self._job = _Job(out)
        threading.Thread(target=self._run, args=(job, path, duration), daemon=True, name="playable").start()

    def stop(self, mid: int, mtime: float) -> None:
        with self._lock:
            if self._job and self._job.out == self.file(mid, mtime):
                self._stop()

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        if self._job and self._job.proc:
            self._job.proc.kill()
        self._job = None

    def _run(self, job: _Job, path: str, duration: float | None) -> None:
        out = job.out
        part = out.with_suffix(f".{threading.get_ident()}.part")
        err = None
        try:
            exe = ffmpeg()
            cmd = [exe, "-hide_banner", "-loglevel", "error", "-y", "-i", path, *arguments(path, *codecs(exe, path)), "-progress", "pipe:1", str(part)]
            with self._lock:
                if self._job is not job:
                    return
                proc = job.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            said = ""
            for line in proc.stdout:
                if m := re.match(r"out_time_(?:us|ms)=(\d+)", line):
                    if duration:
                        job.progress = min(0.99, int(m[1]) / 1e6 / duration)
                elif "=" not in line:
                    said = line.strip() or said
            code = proc.wait()
            with self._lock:
                if self._job is not job:  # stopped
                    return
                if code == 0:
                    os.replace(part, out)
                else:
                    err = said or f"ffmpeg stopped with code {code}"
            self._prune(out)
        except Exception as e:
            log.exception("conversion failed")
            err = f"{type(e).__name__}: {e}"
        finally:
            discard(part)
            with self._lock:
                if self._job is job:
                    if err:
                        self._errors[out] = err
                    self._job = None

    def _prune(self, keep: Path) -> None:
        files = sorted(self.folder.glob("*.mp4"), key=lambda p: p.stat().st_mtime)
        size = sum(p.stat().st_size for p in files)
        for p in files:
            if size <= MAX_BYTES:
                return
            if p != keep:
                size -= p.stat().st_size
                discard(p)

    def forget(self, ids: list[int]) -> None:
        gone = set(map(str, ids))
        for p in self.folder.glob("*.mp4"):
            if p.name.split("-")[0] in gone:
                discard(p)
