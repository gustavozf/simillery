"""Tiny in-process job registry so the UI can show progress and cancel work."""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field, fields


@dataclass
class Job:
    id: int
    kind: str  # scan | thumbs | embed | faces | clusters | download
    label: str
    status: str = "running"  # running | done | failed | cancelled
    done: int = 0
    total: int | None = None
    error: str | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name != "cancel"}


class Jobs:
    def __init__(self):
        self._ids = itertools.count(1)
        self._jobs: dict[int, Job] = {}
        self._lock = threading.Lock()

    def start(self, kind: str, label: str, total: int | None = None) -> Job:
        with self._lock:
            j = Job(next(self._ids), kind, label, total=total)
            self._jobs[j.id] = j
            # keep the registry small: drop finished jobs older than 10 minutes
            cutoff = time.time() - 600
            for k in [k for k, v in self._jobs.items() if v.finished and v.finished < cutoff]:
                del self._jobs[k]
            return j

    def finish(self, job: Job, error: str | None = None) -> None:
        job.finished = time.time()
        if job.cancel.is_set():
            job.status = "cancelled"
        elif error:
            job.status, job.error = "failed", error
        else:
            job.status = "done"

    def cancel(self, job_id: int) -> bool:
        j = self._jobs.get(job_id)
        if j and j.status == "running":
            j.cancel.set()
            return True
        return False

    def cancel_kind(self, *kinds: str) -> None:
        for j in list(self._jobs.values()):
            if j.kind in kinds and j.status == "running":
                j.cancel.set()

    def running(self, kind: str | None = None) -> list[Job]:
        return [j for j in self._jobs.values() if j.status == "running" and (kind is None or j.kind == kind)]

    def list(self) -> list[dict]:
        return [j.public() for j in sorted(self._jobs.values(), key=lambda j: -j.id)]
