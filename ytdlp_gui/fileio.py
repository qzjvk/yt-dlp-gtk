"""Small file helpers (no GTK here)."""

import os
import tempfile


def atomic_write(path, write):
    """Replace ``path`` with what ``write(handle)`` writes, atomically.

    The data goes to a temporary file in the same directory, which then
    replaces ``path``, so a crash can never leave a truncated file. Persistence
    is a convenience for this app: an OSError is swallowed and reported by
    returning False.
    """
    directory = os.path.dirname(path) or "."
    name = os.path.basename(path)
    tmp_path = None
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=f".{name}-", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            write(handle)
        os.replace(tmp_path, path)
        tmp_path = None
        return True
    except OSError:
        return False
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
