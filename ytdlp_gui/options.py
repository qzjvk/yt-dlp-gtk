"""Download options: one typed model, its defaults, and the yt-dlp args it implies.

Nothing here touches GTK, so ``build_args`` can be tested on its own.
"""

import os
import shlex
from dataclasses import dataclass, fields
from enum import IntEnum

RESOLUTIONS = ["2160", "1440", "1080", "720", "576", "480", "360", "240", "144"]
AUDIO_FORMATS = ["mp3", "m4a", "opus", "aac", "vorbis", "wav", "flac"]

DEFAULT_OUTPUT_DIR = os.path.expanduser("~/Downloads")
DEFAULT_TEMPLATE = "%(title)s [%(id)s].%(ext)s"
DEFAULT_SUB_LANGS = "en.*"


class FormatMode(IntEnum):
    BEST = 0
    RESOLUTION = 1
    AUDIO = 2


@dataclass
class Options:
    """Every download option. Field names are also the settings keys."""

    output_dir: str = DEFAULT_OUTPUT_DIR
    template: str = DEFAULT_TEMPLATE
    format_mode: FormatMode = FormatMode.BEST
    quality: str = "1080"  # a height from RESOLUTIONS
    audio_format: str = "mp3"
    audio_quality: int = 0
    playlist: bool = False
    cookies: str = ""
    proxy: str = ""
    rate_limit: str = ""
    retries: int = 3
    fragments: int = 4
    extra_args: str = ""
    subtitles: bool = False
    subtitle_langs: str = DEFAULT_SUB_LANGS
    auto_subs: bool = False
    embed_subs: bool = False
    embed_metadata: bool = False
    embed_thumbnail: bool = False
    embed_chapters: bool = False

    def __post_init__(self):
        """Normalize every field, so the rest of the app can trust them.

        Empty text means "use the default", and stale or hand-edited values
        fall back to a valid choice.
        """
        try:
            self.format_mode = FormatMode(self.format_mode)
        except ValueError:
            self.format_mode = FormatMode.BEST
        # Older versions stored the resolution as e.g. "1080p".
        self.quality = str(self.quality).strip().removesuffix("p")
        if self.quality not in RESOLUTIONS:
            self.quality = Options.quality
        if self.audio_format not in AUDIO_FORMATS:
            self.audio_format = Options.audio_format
        if not 0 <= self.audio_quality <= 10:
            self.audio_quality = Options.audio_quality
        self.output_dir = os.path.expanduser(
            self.output_dir.strip() or DEFAULT_OUTPUT_DIR
        )
        self.template = self.template.strip() or DEFAULT_TEMPLATE
        self.subtitle_langs = self.subtitle_langs.strip() or DEFAULT_SUB_LANGS

    @classmethod
    def load(cls, settings):
        readers = {bool: settings.getbool, int: settings.getint, str: settings.get}
        values = {}
        for field in fields(cls):
            # FormatMode is stored as its int value.
            kind = int if field.type is FormatMode else field.type
            values[field.name] = readers[kind](field.name, field.default)
        return cls(**values)

    def save(self, settings):
        for field in fields(self):
            value = getattr(self, field.name)
            settings.set(field.name, int(value) if isinstance(value, IntEnum) else value)

    def network_args(self):
        """Arguments every yt-dlp call needs to reach the site."""
        args = []
        for flag, value in (("--cookies", self.cookies), ("--proxy", self.proxy)):
            if value:
                args += [flag, value]
        return args


def _audio_quality_arg(audio_format, quality):
    if audio_format in ("wav", "flac"):
        return None
    if audio_format in ("m4a", "aac"):
        return {
            0: "192K",
            2: "160K",
            4: "128K",
            6: "96K",
            8: "64K",
            10: "48K",
        }.get(quality, "128K")
    return str(quality)


def build_args(options):
    """Return the yt-dlp download arguments for ``options`` (URL not included).

    Raises ValueError if the extra arguments cannot be parsed.
    """
    o = options
    args = o.network_args()
    if not o.playlist:
        args.append("--no-playlist")

    if o.format_mode is FormatMode.BEST:
        args += ["-f", "bv*+ba/b"]
    elif o.format_mode is FormatMode.RESOLUTION:
        height = o.quality
        args += ["-f", f"bv*[height<=?{height}]+ba/b[height<=?{height}]"]
    else:
        args += ["-f", "ba/b", "--extract-audio", "--audio-format", o.audio_format]
        quality = _audio_quality_arg(o.audio_format, o.audio_quality)
        if quality:
            args += ["--audio-quality", quality]

    args += ["-o", os.path.join(o.output_dir, o.template)]

    if o.rate_limit:
        args += ["--limit-rate", o.rate_limit]
    for flag, count in (
        ("--retries", o.retries),
        ("--concurrent-fragments", o.fragments),
    ):
        if count:
            args += [flag, str(count)]

    if o.subtitles:
        args.append("--write-subs")
        if o.auto_subs:
            args.append("--write-auto-subs")
        args += ["--sub-langs", o.subtitle_langs]
        if o.embed_subs:
            args.append("--embed-subs")
    for flag, enabled in (
        ("--embed-metadata", o.embed_metadata),
        ("--embed-thumbnail", o.embed_thumbnail),
        ("--embed-chapters", o.embed_chapters),
    ):
        if enabled:
            args.append(flag)

    if o.extra_args:
        args += shlex.split(o.extra_args)
    return args
