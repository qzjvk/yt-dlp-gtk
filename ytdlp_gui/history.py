"""Persistent download history."""

import json
import os
import time
from dataclasses import asdict, dataclass, field

from gi.repository import GObject

from .fileio import atomic_write
from .status import Status


def history_path():
    """Return the per-user history file path (XDG state aware)."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "ytdlp-frontend", "history.json")


@dataclass(eq=False)
class HistoryEntry:
    """One finished download. Compared by identity, so removal is exact."""

    url: str
    name: str
    status: Status
    destination: str = ""
    size: str = ""
    message: str = ""
    time: float = field(default_factory=time.time)

    @classmethod
    def from_json(cls, data):
        """Build an entry from saved JSON, or return None if it is unusable."""
        if not isinstance(data, dict) or not data.get("url"):
            return None
        try:
            status = Status(data.get("status"))
            when = float(data.get("time", 0))
        except (TypeError, ValueError):
            return None
        return cls(
            url=str(data["url"]),
            name=str(data.get("name") or data["url"]),
            status=status,
            destination=str(data.get("destination") or ""),
            size=str(data.get("size") or ""),
            message=str(data.get("message") or ""),
            time=when,
        )

    def to_json(self):
        return {**asdict(self), "status": self.status.value}

    @property
    def date_text(self):
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.time))
        except (OverflowError, OSError, ValueError):
            return ""

    def matches(self, needle):
        """True if ``needle`` (lower case) occurs in any text field."""
        haystack = " ".join(
            (self.name, self.url, self.destination, self.status.value, self.message)
        )
        return needle in haystack.lower()


class History(GObject.GObject):
    """JSON-backed list of finished downloads, newest first.

    Emits ``changed`` after every modification, so views stay current
    without the code that records a download knowing about them.
    """

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    LIMIT = 1000

    def __init__(self, path=None):
        super().__init__()
        self.path = path or history_path()
        self.entries = self._load()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return []
        if isinstance(data, dict):
            data = data.get("entries", [])
        if not isinstance(data, list):
            return []
        entries = (HistoryEntry.from_json(item) for item in data)
        return [entry for entry in entries if entry is not None][: self.LIMIT]

    def add(self, entry):
        self.entries.insert(0, entry)
        del self.entries[self.LIMIT:]
        self._commit()

    def remove(self, entries):
        doomed = set(entries)
        if doomed:
            self.entries = [entry for entry in self.entries if entry not in doomed]
            self._commit()

    def clear(self):
        self.entries = []
        self._commit()

    def _commit(self):
        self.save()
        self.emit("changed")

    def save(self):
        payload = {"entries": [entry.to_json() for entry in self.entries]}
        atomic_write(
            self.path,
            lambda handle: json.dump(payload, handle, ensure_ascii=False, indent=2),
        )
