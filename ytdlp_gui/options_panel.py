"""The options side panel: one widget per ``Options`` field.

Every widget is created together with its binding (how to read and show its
field), so the panel can hand out an ``Options`` and display one without a
separate field-to-widget table or guessing what a widget holds.
"""

from dataclasses import dataclass
from typing import Callable

from gi.repository import Gtk

from .options import AUDIO_FORMATS, RESOLUTIONS, FormatMode, Options
from .widgets import choose_path, frame, label_grid, spacer


@dataclass
class _Binding:
    read: Callable  # () -> value
    show: Callable  # value -> None


class OptionsPanel(Gtk.Box):
    """Edits every ``Options`` field.

    ``playlist_check`` is created here, but the window places it next to the
    URL box.
    """

    def __init__(self, parent):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.set_size_request(300, -1)
        self._parent = parent
        self._bindings = {}
        self._rules = []  # (predicate on Options, widgets it enables)

        self.playlist_check = self._check(
            "playlist",
            "Include playlists",
            "When adding a URL directly, download the whole playlist.\n"
            "Use Playlist… to choose individual items instead.",
        )
        for section in (
            self._format_section(),
            self._output_section(),
            self._subtitles_section(),
            self._advanced_section(),
        ):
            self.pack_start(section, False, False, 0)
        self.pack_start(spacer(), True, True, 0)
        self.set_options(Options())

    # ------------------------------------------------------------ public API

    def get_options(self):
        return Options(**{name: b.read() for name, b in self._bindings.items()})

    def set_options(self, options):
        for name, binding in self._bindings.items():
            binding.show(getattr(options, name))
        self._update_sensitivity()

    @property
    def advanced_expanded(self):
        return self._advanced_toggle.get_active()

    @advanced_expanded.setter
    def advanced_expanded(self, value):
        self._advanced_toggle.set_active(value)

    # ------------------------------------------------------------- sections

    def _format_section(self):
        mode = self._choice(
            "format_mode",
            [
                (FormatMode.BEST, "Best available"),
                (FormatMode.RESOLUTION, "Specific resolution"),
                (FormatMode.AUDIO, "Audio only"),
            ],
        )
        quality = self._choice("quality", [(r, f"{r}p") for r in RESOLUTIONS])
        audio = self._choice("audio_format", [(f, f) for f in AUDIO_FORMATS])
        audio_quality = self._choice(
            "audio_quality",
            [(0, "Best (0)"), *((i, str(i)) for i in range(1, 10)), (10, "Worst (10)")],
        )
        self._enable_when(lambda o: o.format_mode is FormatMode.RESOLUTION, quality)
        self._enable_when(
            lambda o: o.format_mode is FormatMode.AUDIO, audio, audio_quality
        )
        mode.connect("changed", self._update_sensitivity)
        return frame(
            "Format",
            label_grid(
                [
                    ("Mode:", mode),
                    ("Resolution:", quality),
                    ("Audio format:", audio),
                    ("Audio quality:", audio_quality),
                ]
            ),
        )

    def _output_section(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(
            self._path_entry(
                "output_dir",
                "Choose output folder",
                Gtk.FileChooserAction.SELECT_FOLDER,
                button_label="Browse…",
            ),
            False,
            False,
            0,
        )
        box.pack_start(Gtk.Label(label="Filename template:", xalign=0), False, False, 0)
        box.pack_start(
            self._entry(
                "template",
                tooltip="yt-dlp output template, e.g. %(title)s [%(id)s].%(ext)s",
            ),
            False,
            False,
            0,
        )
        return frame("Output", box)

    def _subtitles_section(self):
        subtitles = self._check("subtitles", "Download subtitles")
        langs_label = Gtk.Label(label="Subtitle languages:", xalign=0)
        langs = self._entry(
            "subtitle_langs",
            placeholder="en.*,de",
            tooltip="Comma-separated language codes or regexes, e.g. en.*,de",
        )
        auto = self._check("auto_subs", "Include auto-generated")
        embed = self._check("embed_subs", "Embed subtitles")
        self._enable_when(lambda o: o.subtitles, langs_label, langs, auto, embed)
        subtitles.connect("toggled", self._update_sensitivity)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (subtitles, langs_label, langs, auto, embed):
            box.pack_start(widget, False, False, 0)
        box.pack_start(Gtk.Separator(), False, False, 3)
        for name, label in (
            ("embed_metadata", "Embed metadata"),
            ("embed_thumbnail", "Embed thumbnail"),
            ("embed_chapters", "Embed chapters"),
        ):
            box.pack_start(self._check(name, label), False, False, 0)
        return frame("Subtitles & metadata", box)

    def _advanced_section(self):
        fragments = self._spin("fragments", 0, 32)
        fragments.set_tooltip_text("Concurrent fragment downloads (DASH/HLS)")
        body = label_grid(
            [
                (
                    "Cookies file:",
                    self._path_entry(
                        "cookies",
                        "Choose cookies file",
                        Gtk.FileChooserAction.OPEN,
                        placeholder="cookies.txt",
                        patterns=("*.txt",),
                    ),
                ),
                ("Proxy:", self._entry("proxy", placeholder="http://user:pass@host:port")),
                ("Rate limit:", self._entry("rate_limit", placeholder="e.g. 1M")),
                ("Retries:", self._spin("retries", 0, 20)),
                ("Fragments:", fragments),
                (
                    "Extra args:",
                    self._entry(
                        "extra_args",
                        placeholder="--write-thumbnail --embed-thumbnail …",
                        tooltip="Extra yt-dlp arguments, appended verbatim",
                    ),
                ),
            ]
        )
        body.set_border_width(2)
        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        revealer.set_transition_duration(150)
        revealer.add(body)

        toggle = Gtk.ToggleButton(label="Show advanced options")

        def on_toggled(button):
            revealer.set_reveal_child(button.get_active())
            button.set_label(
                "Hide advanced options" if button.get_active() else "Show advanced options"
            )

        toggle.connect("toggled", on_toggled)
        self._advanced_toggle = toggle

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(toggle, False, False, 0)
        box.pack_start(revealer, False, False, 0)
        return frame("Advanced", box)

    # ------------------------------------------------------- bound widgets

    def _bind(self, name, widget, read, show):
        self._bindings[name] = _Binding(read, show)
        return widget

    def _entry(self, name, placeholder="", tooltip=None):
        entry = Gtk.Entry()
        entry.set_width_chars(8)
        entry.set_hexpand(True)
        entry.set_placeholder_text(placeholder)
        entry.set_tooltip_text(tooltip)
        return self._bind(name, entry, lambda: entry.get_text().strip(), entry.set_text)

    def _path_entry(self, name, title, action, button_label="…", placeholder="",
                    patterns=()):
        entry = self._entry(name, placeholder)
        button = Gtk.Button(label=button_label)

        def browse(_button):
            path = choose_path(self._parent, title, action, entry.get_text().strip(), patterns)
            if path:
                entry.set_text(path)

        button.connect("clicked", browse)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.pack_start(entry, True, True, 0)
        row.pack_start(button, False, False, 0)
        return row

    def _check(self, name, label, tooltip=None):
        check = Gtk.CheckButton(label=label)
        check.set_tooltip_text(tooltip)
        return self._bind(name, check, check.get_active, check.set_active)

    def _spin(self, name, low, high):
        spin = Gtk.SpinButton.new_with_range(low, high, 1)
        return self._bind(name, spin, spin.get_value_as_int, spin.set_value)

    def _choice(self, name, choices):
        """A combo box over ``(value, label)`` pairs; it reads and shows values."""
        values = [value for value, _label in choices]
        combo = Gtk.ComboBoxText()
        combo.set_hexpand(True)
        for _value, label in choices:
            combo.append_text(label)
        return self._bind(
            name,
            combo,
            lambda: values[max(combo.get_active(), 0)],
            lambda value: combo.set_active(values.index(value)),
        )

    # ---------------------------------------------------------- sensitivity

    def _enable_when(self, predicate, *widgets):
        self._rules.append((predicate, widgets))

    def _update_sensitivity(self, *_args):
        options = self.get_options()
        for predicate, widgets in self._rules:
            for widget in widgets:
                widget.set_sensitive(predicate(options))
