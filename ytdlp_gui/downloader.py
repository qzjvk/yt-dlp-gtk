"""yt-dlp subprocess workers for the GTK application.

Each download runs in a plain Python thread. Instead of scraping yt-dlp's
human-readable output, the worker asks yt-dlp for machine-readable lines
(``PROTOCOL_ARGS``): JSON progress, the title before downloading, and the
final file path after merging, conversion and moving. Results are marshalled
to the GTK main loop with ``GLib.idle_add`` before GObject signals are
emitted, which keeps all UI updates on the main thread.

Pausing terminates the yt-dlp process group (yt-dlp keeps its ``.part`` file)
and resuming simply restarts it, which continues from the partial file.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass

from gi.repository import GLib, GObject

from .status import Status

_PROGRESS = "[ytdlp-gui:progress] "
_TITLE = "[ytdlp-gui:title] "
_FILE = "[ytdlp-gui:file] "

# Placed before the user's options. ``--print`` implies ``--quiet``, so
# ``--no-quiet --progress`` keep the normal log and progress output.
PROTOCOL_ARGS = [
    "--newline",
    "--no-colors",
    "--progress-template",
    f"download:{_PROGRESS}%(progress)j",
    "--print",
    f"before_dl:{_TITLE}%(title)s",
    "--print",
    f"after_move:{_FILE}%(filepath)s",
    "--no-quiet",
    "--progress",
]

# Log-line prefixes that mark the stage yt-dlp is in.
_STAGES = (
    ("[download]", Status.DOWNLOADING),
    ("[Merger]", Status.MERGING),
    ("[ExtractAudio]", Status.EXTRACTING_AUDIO),
    ("[ffmpeg]", Status.POST_PROCESSING),
    ("[info]", Status.FETCHING_INFO),
)


@dataclass(frozen=True)
class Progress:
    """Download progress, as shown in the queue table."""

    pct: float = 0.0
    speed: str = ""
    eta: str = ""
    size: str = ""

    @classmethod
    def from_json(cls, data):
        """Build from yt-dlp's ``%(progress)j`` dictionary."""

        def text(key):
            value = str(data.get(key) or "").strip()
            return "" if value == "N/A" else value

        done = data.get("downloaded_bytes") or 0
        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        pct = data.get("_percent")
        if pct is None:
            pct = 100.0 * done / total if total else 0.0
        size = text("_total_bytes_str")
        if not size and text("_total_bytes_estimate_str"):
            size = "~" + text("_total_bytes_estimate_str")
        return cls(
            pct=float(pct),
            speed=text("_speed_str"),
            eta=text("_eta_str"),
            size=size,
        )


def find_ytdlp():
    """Return the command prefix for yt-dlp, or None if not found."""
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import yt_dlp  # noqa: F401

        return [sys.executable, "-m", "yt_dlp"]
    except ImportError:
        return None


def ytdlp_version():
    cmd = find_ytdlp()
    if not cmd:
        return "not found"
    try:
        out = subprocess.run(
            cmd + ["--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


class _ProcessWorker(GObject.GObject):
    """Base class: a GObject with a daemon thread and idle-loop signalling."""

    def __init__(self):
        super().__init__()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def wait(self, timeout=None):
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _run(self):
        raise NotImplementedError

    def _emit(self, signal_name, *args):
        """Emit a signal from the GTK main loop (thread-safe)."""
        GLib.idle_add(self.emit, signal_name, *args)


class DownloadWorker(_ProcessWorker):
    """Runs one yt-dlp download and reports what happens via signals.

    Signals:
      log (line), progress (Progress), status (Status): the current stage,
      title (str), file (final path), finished (Status, message): the final
      status is COMPLETED, FAILED, PAUSED or CANCELLED.
    """

    __gsignals__ = {
        "log": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "progress": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "status": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "title": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "file": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "finished": (GObject.SignalFlags.RUN_FIRST, None, (object, str)),
    }

    def __init__(self, url, args):
        super().__init__()
        self.url = url
        self.args = args
        self._proc = None
        # PAUSED or CANCELLED once the user asked to stop; the last request wins.
        self._stop_as = None
        self._last_status = None

    def request_pause(self):
        self._request_stop(Status.PAUSED)

    def request_cancel(self):
        self._request_stop(Status.CANCELLED)

    def _request_stop(self, status):
        self._stop_as = status
        self._signal_process_group(signal.SIGTERM)

    def _signal_process_group(self, sig):
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            if os.name == "posix":
                # yt-dlp may have spawned ffmpeg; take the whole group down.
                os.killpg(os.getpgid(proc.pid), sig)
            elif sig == signal.SIGTERM:
                proc.terminate()
            else:
                proc.kill()
        except (OSError, ProcessLookupError):
            pass

    def _emit_status(self, status):
        if status is not self._last_status:
            self._last_status = status
            self._emit("status", status)

    def _handle(self, line):
        if line.startswith(_PROGRESS):
            try:
                data = json.loads(line[len(_PROGRESS):])
            except ValueError:
                return
            self._emit("progress", Progress.from_json(data))
            self._emit("log", f"[download] {str(data.get('_default_template', '')).strip()}")
            self._emit_status(Status.DOWNLOADING)
        elif line.startswith(_TITLE):
            self._emit("title", line[len(_TITLE):])
        elif line.startswith(_FILE):
            self._emit("file", line[len(_FILE):])
        else:
            self._emit("log", line)
            for prefix, status in _STAGES:
                if line.startswith(prefix):
                    self._emit_status(status)
                    break

    def _run(self):
        cmd_prefix = find_ytdlp()
        if not cmd_prefix:
            self._emit("finished", Status.FAILED, "yt-dlp executable not found")
            return
        cmd = cmd_prefix + PROTOCOL_ARGS + self.args + [self.url]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=(os.name == "posix"),
            )
        except OSError as exc:
            self._emit("finished", Status.FAILED, f"Failed to start yt-dlp: {exc}")
            return

        try:
            if self._stop_as is not None:
                self._signal_process_group(signal.SIGTERM)
            for line in self._proc.stdout:
                self._handle(line.rstrip("\n"))
                if self._stop_as is not None:
                    break
        finally:
            self._signal_process_group(signal.SIGTERM)
            try:
                rc = self._proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self._signal_process_group(signal.SIGKILL)
                rc = self._proc.wait()

        if self._stop_as is Status.PAUSED:
            self._emit("finished", Status.PAUSED, "Paused — partial file kept")
        elif self._stop_as is Status.CANCELLED:
            self._emit("finished", Status.CANCELLED, "Cancelled")
        elif rc == 0:
            self._emit("finished", Status.COMPLETED, "Completed")
        else:
            self._emit("finished", Status.FAILED, f"yt-dlp exited with code {rc}")


class InfoWorker(_ProcessWorker):
    """Fetches yt-dlp's JSON metadata (``-J``) for a URL without downloading.

    ``finished`` carries (ok, error message, parsed JSON or None).
    """

    __gsignals__ = {
        "finished": (GObject.SignalFlags.RUN_FIRST, None, (bool, str, object)),
    }

    def __init__(self, url, args, timeout=120):
        super().__init__()
        self.url = url
        self.args = args
        self.timeout = timeout

    def _run(self):
        cmd_prefix = find_ytdlp()
        if not cmd_prefix:
            self._emit("finished", False, "yt-dlp executable not found", None)
            return
        cmd = cmd_prefix + ["--dump-single-json", "--no-warnings", *self.args, self.url]
        try:
            out = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
            )
        except Exception as exc:
            self._emit("finished", False, str(exc), None)
            return
        if out.returncode != 0:
            lines = [line for line in out.stderr.splitlines() if line.strip()]
            message = lines[-1] if lines else f"yt-dlp exited with code {out.returncode}"
            self._emit("finished", False, message, None)
            return
        try:
            data = json.loads(out.stdout)
        except ValueError as exc:
            self._emit("finished", False, f"Invalid data from yt-dlp: {exc}", None)
            return
        self._emit("finished", True, "", data)
