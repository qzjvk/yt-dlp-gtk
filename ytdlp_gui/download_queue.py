"""The download queue: tasks, their status, and when workers run.

Every status change goes through ``DownloadQueue``, which emits a signal for
it, so views never have to remember to refresh themselves.
"""

import time
from dataclasses import dataclass, field, replace

from gi.repository import GObject

from .downloader import DownloadWorker, Progress
from .status import Status


@dataclass(eq=False)
class Task:
    url: str
    args: list[str]
    title: str | None = None  # known up front (playlist, history) or from yt-dlp
    status: Status = Status.PENDING
    progress: Progress = field(default_factory=Progress)
    destination: str = ""  # the final file, once yt-dlp has finished with it
    worker: DownloadWorker | None = None

    @property
    def display_name(self):
        return self.title or self.url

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

    def running_tasks(self):
        return [task for task in self.tasks if task.running]

    def counts(self):
        """Return (running, completed, failed)."""
        return (
            len(self.running_tasks()),
            sum(1 for task in self.tasks if task.status is Status.COMPLETED),
            sum(1 for task in self.tasks if task.status is Status.FAILED),
        )

    # ------------------------------------------------------------- commands

    def set_max_running(self, count):
        self._max_running = count
        self._fill()

    def add(self, items, args):
        """Queue ``(url, title or None)`` pairs, all downloaded with ``args``."""
        for url, title in items:
            task = Task(url=url, args=list(args), title=title or None)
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
                self._update(task, status=Status.PENDING)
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
        running = self.running_tasks()
        for task in running:
            task.worker.request_cancel()
        deadline = time.monotonic() + timeout
        for task in running:
            task.worker.wait(max(0.0, deadline - time.monotonic()))

    # ------------------------------------------------------------ internals

    def _update(self, task, **changes):
        for name, value in changes.items():
            setattr(task, name, value)
        self.emit("task-changed", task)

    def _stop(self, task, status, message):
        self._update(task, status=status)
        self.emit("task-stopped", task, message)

    def _fill(self):
        if self._closed:
            return
        while len(self.running_tasks()) < self._max_running:
            task = next(
                (task for task in self.tasks if task.status is Status.PENDING), None
            )
            if task is None:
                return
            self._start(task)

    def _start(self, task):
        worker = DownloadWorker(task.url, task.args)
        worker.connect("log", lambda _w, line: self.emit("task-log", task, line))
        worker.connect("progress", lambda _w, p: self._update(task, progress=p))
        worker.connect("status", lambda _w, s: self._update(task, status=s))
        worker.connect("title", lambda _w, title: self._update(task, title=title))
        worker.connect("file", lambda _w, path: self._update(task, destination=path))
        worker.connect("finished", lambda _w, s, msg: self._on_finished(task, s, msg))
        task.worker = worker
        self._update(task, status=Status.STARTING)
        worker.start()

    def _on_finished(self, task, status, message):
        task.worker = None
        if status is Status.COMPLETED:
            task.progress = replace(task.progress, pct=100.0, speed="", eta="")
        self._stop(task, status, message)
        self._fill()
