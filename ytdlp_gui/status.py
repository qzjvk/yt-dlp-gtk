"""Task status: the one vocabulary shared by the worker, the queue and history.

Nothing here touches GTK.
"""

from enum import Enum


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
    def is_finished(self):
        return self in (Status.COMPLETED, Status.FAILED, Status.CANCELLED)
