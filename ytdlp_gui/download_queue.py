"""The download queue: tasks, their status, and when workers run.

Every status change goes through ``DownloadQueue``, which emits a signal for
it, so views never have to remember to refresh themselves.
"""

import os
import time
from dataclasses import dataclass
from enum import Enum

from gi.repository import GObject

from .downloader import DownloadWorker


class Status(Enum):
    PENDING = "pending"
    STARTING = "starting"
    FETCHING_INFO = "fetching info"
    DOWNLOADING = "downloading"
    MERGING = "merging"
    EXTRACTING_AUDIO = "extracting audio"
    POST_PROCESSING = "post-processing"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def color(self):
        return _STATUS_COLORS[self]

    @property
    def is_finished(self):
        return self in (Status.COMPLETED, Status.FAILED, Status.CANCELLED)


# Mid-dark so they stay readable on both light and dark system themes.
_STATUS_COLORS = {
    Status.PENDING: "#616161",
    Status.STARTING: "#1565c0",
    Status.FETCHING_INFO: "#1565c0",
    Status.DOWNLOADING: "#c62828",
    Status.MERGING: "#6a1b9a",
    Status.EXTRACTING_AUDIO: "#6a1b9a",
    Status.POST_PROCESSING: "#6a1b9a",
    Status.PAUSED: "#ef6c00",
    Status.COMPLETED: "#2e7d32",
    Status.FAILED: "#b71c1c",
    Status.CANCELLED: "#616161",
}


def status_color(text):
    """Color for a status stored as text (e.g. in history), or None."""
    try:
        return Status(text).color
    except ValueError:
        return None


_AUDIO_EXTENSIONS = (".mp3", ".m4a", ".opus", ".ogg", ".wav", ".flac", ".aac")


def _final_path(destination):
    """Audio conversion changes the extension; find the file that exists."""
    if not destination or os.path.exists(destination):
        return destination
    base, _ = os.path.splitext(destination)
    for extension in _AUDIO_EXTENSIONS:
        if os.path.exists(base + extension):
            return base + extension
    return destination


@dataclass(eq=False)
class Task:
    url: str
    name: str
    args: list[str]
    status: Status = Status.PENDING
    pct: float = 0.0
    speed: str = ""
    eta: str = ""
    size: str = ""
    destination: str = ""
    worker: DownloadWorker | None = None

    @property
    def running(self):
        return self.worker is not None


class DownloadQueue(GObject.GObject):
    """Owns the tasks and decides when each one runs.

    Signals:
      task-added / task-changed / task-removed (task)
      task-log (task, line)
      task-stopped (task, message): the task left the running state or was
        cancelled before it started; its status says how.
    """

    __gsignals__ = {
        "task-added": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "task-changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "task-removed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "task-log": (GObject.SignalFlags.RUN_FIRST, None, (object, str)),
        "task-stopped": (GObject.SignalFlags.RUN_FIRST, None, (object, str)),
    }

    def __init__(self):
        super().__init__()
        self.tasks: list[Task] = []
        self._max_running = 1
        self._closed = False

    # ------------------------------------------------------------- queries

    @property
    def running(self):
        return [task for task in self.tasks if task.running]

    def counts(self):
        """Return (running, completed, failed)."""
        return (
            len(self.running),
            sum(1 for task in self.tasks if task.status is Status.COMPLETED),
            sum(1 for task in self.tasks if task.status is Status.FAILED),
        )

    # ------------------------------------------------------------- commands

    def set_max_running(self, count):
        self._max_running = count
        self._fill()

    def add(self, items, args):
        """Queue ``(url, name)`` pairs, all downloaded with ``args``."""
        for url, name in items:
            task = Task(url=url, name=name or url, args=list(args))
            self.tasks.append(task)
            self.emit("task-added", task)
        self._fill()

    def pause(self, tasks):
        for task in tasks:
            if task.running:
                task.worker.request_pause()

    def resume(self, tasks):
        for task in tasks:
            if task.status is Status.PAUSED:
                self._set_status(task, Status.PENDING)
        self._fill()

    def cancel(self, tasks):
        for task in tasks:
            if task.running:
                task.worker.request_cancel()
            elif task.status is Status.PENDING:
                self._stop(task, Status.CANCELLED, "Cancelled")

    def remove(self, tasks):
        """Remove tasks that are not running."""
        for task in tasks:
            if not task.running and task in self.tasks:
                self.tasks.remove(task)
                self.emit("task-removed", task)

    def clear_finished(self):
        self.remove([task for task in self.tasks if task.status.is_finished])

    def shutdown(self, timeout):
        """Stop starting new tasks, cancel running ones, wait for them."""
        self._closed = True
        running = self.running
        for task in running:
            task.worker.request_cancel()
        deadline = time.monotonic() + timeout
        for task in running:
            task.worker.wait(max(0.0, deadline - time.monotonic()))

    # ------------------------------------------------------------ internals

    def _set_status(self, task, status):
        task.status = status
        self.emit("task-changed", task)

    def _stop(self, task, status, message):
        self._set_status(task, status)
        self.emit("task-stopped", task, message)

    def _fill(self):
        if self._closed:
            return
        while len(self.running) < self._max_running:
            task = next(
                (task for task in self.tasks if task.status is Status.PENDING), None
            )
            if task is None:
                return
            self._start(task)

    def _start(self, task):
        worker = DownloadWorker(task.url, task.args)
        worker.connect("log", lambda _w, line: self.emit("task-log", task, line))
        worker.connect(
            "progress",
            lambda _w, pct, speed, eta, size: self._on_progress(
                task, pct, speed, eta, size
            ),
        )
        worker.connect(
            "state-changed", lambda _w, state: self._set_status(task, Status(state))
        )
        worker.connect(
            "destination", lambda _w, path: self._on_destination(task, path)
        )
        worker.connect(
            "finished",
            lambda _w, status, message: self._on_finished(task, status, message),
        )
        task.worker = worker
        self._set_status(task, Status.STARTING)
        worker.start()

    def _on_progress(self, task, pct, speed, eta, size):
        task.pct = pct
        task.speed = speed
        task.eta = eta
        task.size = size
        self.emit("task-changed", task)

    def _on_destination(self, task, path):
        task.destination = path
        if task.name == task.url:
            task.name = os.path.splitext(os.path.basename(path))[0]
            self.emit("task-changed", task)

    def _on_finished(self, task, status, message):
        worker = task.worker
        task.worker = None
        # The thread has already emitted its final signal; make sure it is
        # fully gone before dropping our last reference.
        worker.wait(5.0)
        status = Status(status)
        if status is Status.COMPLETED:
            task.pct = 100.0
            task.speed = ""
            task.eta = ""
            task.destination = _final_path(task.destination)
        self._stop(task, status, message)
        self._fill()
