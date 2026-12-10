"""Typed views of yt-dlp's JSON metadata (no GTK here)."""

from dataclasses import dataclass


def format_duration(seconds):
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _text(value):
    return "" if value is None else str(value)


@dataclass
class VideoInfo:
    title: str
    uploader: str
    duration: str
    views: str
    likes: str
    thumbnail: str
    id: str

    @classmethod
    def from_json(cls, data):
        return cls(
            title=_text(data.get("title")),
            uploader=_text(data.get("uploader") or data.get("channel")),
            duration=_text(data.get("duration_string"))
            or format_duration(data.get("duration")),
            views=_text(data.get("view_count")),
            likes=_text(data.get("like_count")),
            thumbnail=_text(data.get("thumbnail")),
            id=_text(data.get("id")),
        )

    def details(self):
        """(label, value) pairs worth showing, empty values skipped."""
        rows = (
            ("Uploader", self.uploader),
            ("Duration", self.duration),
            ("Views", self.views),
            ("Likes", self.likes),
            ("ID", self.id),
        )
        return [(label, value) for label, value in rows if value]


@dataclass
class PlaylistItem:
    url: str
    title: str
    channel: str
    duration: str


def _item_url(entry):
    url = entry.get("webpage_url") or entry.get("url")
    if not url:
        return None
    url = str(url)
    if (
        not url.startswith(("http://", "https://"))
        and entry.get("ie_key") == "Youtube"
        and entry.get("id")
    ):
        url = f"https://www.youtube.com/watch?v={entry['id']}"
    return url


def parse_playlist(data):
    """Return (title, items) from ``--flat-playlist -J`` output."""
    if isinstance(data, list):
        entries, title = data, "Playlist"
    else:
        entries = data.get("entries") or []
        title = data.get("title") or data.get("id") or "Playlist"
    items = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        url = _item_url(entry)
        if url is None:
            continue
        items.append(
            PlaylistItem(
                url=url,
                title=_text(entry.get("title") or entry.get("id") or url),
                channel=_text(
                    entry.get("uploader")
                    or entry.get("channel")
                    or entry.get("uploader_id")
                ),
                duration=format_duration(entry.get("duration")),
            )
        )
    return str(title), items
