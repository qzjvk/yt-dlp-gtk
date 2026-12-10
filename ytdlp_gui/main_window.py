"""Main window for the yt-dlp GUI frontend (GTK 3)."""

import os
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .download_queue import DownloadQueue, Status, status_color  # noqa: E402
from .downloader import InfoWorker, ytdlp_version  # noqa: E402
from .history import History  # noqa: E402
from .info import VideoInfo, parse_playlist  # noqa: E402
from .options import (  # noqa: E402
    AUDIO_FORMATS,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_TEMPLATE,
    RESOLUTIONS,
    FormatMode,
    Options,
    build_args,
)
from .settings import Settings  # noqa: E402


def open_path(path):
    """Open a file or folder with the system handler."""
    try:
        if sys.platform.startswith("linux"):
            subprocess.Popen(["xdg-open", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            os.startfile(path)  # type: ignore[attr-defined]
    except Exception:
        pass


def _install_css():
    provider = Gtk.CssProvider()
    provider.load_from_data(
        b".ytdlp-dim { opacity: 0.55; }\n"
        b".compact-button { padding-left: 4px; padding-right: 4px; }\n"
    )
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )


def _frame(title):
    frame = Gtk.Frame()
    label = Gtk.Label()
    label.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
    label.set_margin_start(2)
    frame.set_label_widget(label)
    return frame


def _set_combo_text(combo, text):
    model = combo.get_model()
    if model is None:
        return
    for index, row in enumerate(model):
        if row[0] == text:
            combo.set_active(index)
            return


# Option widgets hold their Options field directly. A combo box holds an
# index when the field is an int and its visible text otherwise.
# SpinButton subclasses Entry, so it must be checked first.

def _widget_value(widget, like):
    if isinstance(widget, Gtk.ToggleButton):
        return widget.get_active()
    if isinstance(widget, Gtk.SpinButton):
        return widget.get_value_as_int()
    if isinstance(widget, Gtk.ComboBoxText):
        if isinstance(like, int):
            return widget.get_active()
        return widget.get_active_text() or ""
    return widget.get_text().strip()


def _set_widget_value(widget, value):
    if isinstance(widget, Gtk.ToggleButton):
        widget.set_active(value)
    elif isinstance(widget, Gtk.SpinButton):
        widget.set_value(value)
    elif isinstance(widget, Gtk.ComboBoxText):
        if isinstance(value, int):
            widget.set_active(int(value))
        else:
            _set_combo_text(widget, value)
    else:
        widget.set_text(value)


def _url_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, application=None):
        super().__init__(application=application, title="yt-dlp Frontend")
        self.settings = Settings()
        self.queue = DownloadQueue()
        self._rows: dict = {}  # Task -> Gtk.TreeRowReference
        self.preview_worker: InfoWorker | None = None
        self.playlist_worker: InfoWorker | None = None
        self.history = History()
        self.history_dialog = None
        self._history_store = None
        self._history_view = None
        self._history_search = None
        self._log_mark = None

        self.set_default_size(1080, 720)
        self.set_size_request(900, 560)

        _install_css()
        self._setup_ui()
        self._load_settings()
        self._update_statusbar()

        self.queue.connect("task-added", self._on_task_added)
        self.queue.connect("task-changed", self._on_task_changed)
        self.queue.connect("task-removed", self._on_task_removed)
        self.queue.connect("task-log", self._on_task_log)
        self.queue.connect("task-stopped", self._on_task_stopped)

        self.connect("delete-event", self._on_delete_event)

    # ------------------------------------------------------------------ UI

    def _setup_ui(self):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(12)
        root.set_margin_bottom(8)
        root.set_margin_start(12)
        root.set_margin_end(12)

        root.pack_start(self._build_url_group(), False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        options_scroll = Gtk.ScrolledWindow()
        options_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        options_scroll.set_size_request(300, -1)
        options_scroll.set_shadow_type(Gtk.ShadowType.NONE)
        options_scroll.add(self._build_options_panel())
        body.pack_start(options_scroll, False, True, 0)
        body.pack_start(self._build_queue_panel(), True, True, 0)
        root.pack_start(body, True, True, 0)

        self.statusbar = Gtk.Statusbar()
        self.status_label = Gtk.Label(label="")
        self.status_label.set_xalign(0)
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.counts_label = Gtk.Label(label="")
        self.ytdlp_label = Gtk.Label(label=f"yt-dlp {ytdlp_version()}")
        self.ytdlp_label.get_style_context().add_class("ytdlp-dim")
        area = self.statusbar.get_message_area()
        area.pack_start(self.status_label, True, True, 6)
        area.pack_end(self.ytdlp_label, False, False, 6)
        area.pack_end(self.counts_label, False, False, 6)
        root.pack_end(self.statusbar, False, False, 0)

        self.add(root)
        self.set_default(self.add_btn)

        # Each Options field and the widget that edits it.
        self._option_widgets = {
            "output_dir": self.dir_edit,
            "template": self.template_edit,
            "format_mode": self.format_combo,
            "quality": self.quality_combo,
            "audio_format": self.audio_combo,
            "audio_quality": self.audio_quality_combo,
            "playlist": self.playlist_cb,
            "cookies": self.cookies_edit,
            "proxy": self.proxy_edit,
            "rate_limit": self.rate_edit,
            "retries": self.retries_spin,
            "fragments": self.frag_spin,
            "extra_args": self.extra_edit,
            "subtitles": self.subs_cb,
            "subtitle_langs": self.subs_langs_edit,
            "auto_subs": self.auto_subs_cb,
            "embed_subs": self.embed_subs_cb,
            "embed_metadata": self.embed_metadata_cb,
            "embed_thumbnail": self.embed_thumbnail_cb,
            "embed_chapters": self.embed_chapters_cb,
        }

    def _build_url_group(self):
        frame = _frame("Video URL(s) — one per line")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(8)

        self.url_edit = Gtk.TextView()
        self.url_edit.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.url_edit.set_left_margin(6)
        self.url_edit.set_right_margin(6)
        self.url_edit.set_top_margin(4)
        self.url_edit.set_bottom_margin(4)
        self.url_edit.set_tooltip_text(
            "Works with any site yt-dlp supports (YouTube, X, Instagram, …).\n"
            "X and Instagram often need a cookies file — set it under Advanced."
        )
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_size_request(-1, 58)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(self.url_edit)

        placeholder = Gtk.Label(label="Paste video URLs — YouTube, X, Instagram, …  (Ctrl+Return to add)")
        placeholder.set_halign(Gtk.Align.START)
        placeholder.set_valign(Gtk.Align.START)
        placeholder.set_margin_start(8)
        placeholder.set_margin_top(5)
        placeholder.set_can_focus(False)
        placeholder.get_style_context().add_class("ytdlp-dim")

        self.url_overlay = Gtk.Overlay()
        self.url_overlay.add(scroll)
        self.url_overlay.add_overlay(placeholder)
        self._url_placeholder = placeholder

        buffer = self.url_edit.get_buffer()
        buffer.connect("changed", self._update_url_placeholder)
        self.url_edit.connect("key-press-event", self._on_url_key_press)
        box.pack_start(self.url_overlay, False, False, 0)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.preview_btn = Gtk.Button(label="Preview")
        self.preview_btn.set_tooltip_text(
            "Fetch title, uploader, duration and more without downloading"
        )
        self.playlist_btn = Gtk.Button(label="Playlist…")
        self.playlist_btn.set_tooltip_text(
            "Load the first URL as a playlist and choose which items to queue"
        )
        self.add_btn = Gtk.Button(label="Add to Queue")
        self.add_btn.set_tooltip_text("Add the URLs above to the download queue (Ctrl+Return)")
        self.add_btn.set_can_default(True)
        self.add_btn.get_style_context().add_class("suggested-action")
        self.playlist_cb = Gtk.CheckButton(label="Include playlists")
        self.playlist_cb.set_tooltip_text(
            "When adding a URL directly, download the whole playlist.\n"
            "Use Playlist… to choose individual items instead."
        )
        row.pack_start(self.preview_btn, False, False, 0)
        row.pack_start(self.playlist_btn, False, False, 0)
        row.pack_start(self.add_btn, False, False, 0)
        row.pack_start(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), True, True, 0)
        row.pack_end(self.playlist_cb, False, False, 0)
        box.pack_start(row, False, False, 0)

        self.preview_btn.connect("clicked", self._preview)
        self.playlist_btn.connect("clicked", self._load_playlist)
        self.add_btn.connect("clicked", self.add_to_queue)
        frame.add(box)
        return frame

    def _build_options_panel(self):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        panel.set_size_request(300, -1)

        # --- Format
        fmt_group = _frame("Format")
        fmt_grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        fmt_grid.set_border_width(8)
        self.format_combo = Gtk.ComboBoxText()
        for item in ("Best available", "Specific resolution", "Audio only"):
            self.format_combo.append_text(item)
        self.format_combo.set_hexpand(True)

        self.quality_combo = Gtk.ComboBoxText()
        for resolution in RESOLUTIONS:
            self.quality_combo.append_text(f"{resolution}p")
        self.quality_combo.set_hexpand(True)

        self.audio_combo = Gtk.ComboBoxText()
        for audio_format in AUDIO_FORMATS:
            self.audio_combo.append_text(audio_format)
        self.audio_combo.set_hexpand(True)

        self.audio_quality_combo = Gtk.ComboBoxText()
        for index in range(11):
            if index == 0:
                label = "Best (0)"
            elif index == 10:
                label = "Worst (10)"
            else:
                label = str(index)
            self.audio_quality_combo.append_text(label)
        self.audio_quality_combo.set_hexpand(True)

        format_rows = (
            ("Mode:", self.format_combo),
            ("Resolution:", self.quality_combo),
            ("Audio format:", self.audio_combo),
            ("Audio quality:", self.audio_quality_combo),
        )
        for row, (text, widget) in enumerate(format_rows):
            label = Gtk.Label(label=text, xalign=0)
            fmt_grid.attach(label, 0, row, 1, 1)
            fmt_grid.attach(widget, 1, row, 1, 1)
        self.format_combo.connect("changed", self._on_format_changed)
        fmt_group.add(fmt_grid)
        panel.pack_start(fmt_group, False, False, 0)

        # --- Output
        out_group = _frame("Output")
        out_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        out_box.set_border_width(8)
        dir_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.dir_edit = Gtk.Entry()
        self.dir_edit.set_hexpand(True)
        self.dir_edit.set_width_chars(8)
        self.dir_edit.set_placeholder_text(DEFAULT_OUTPUT_DIR)
        self.dir_btn = Gtk.Button(label="Browse…")
        self.dir_btn.set_size_request(80, -1)
        dir_row.pack_start(self.dir_edit, True, True, 0)
        dir_row.pack_start(self.dir_btn, False, False, 0)
        out_box.pack_start(dir_row, False, False, 0)
        out_box.pack_start(Gtk.Label(label="Filename template:", xalign=0), False, False, 0)
        self.template_edit = Gtk.Entry()
        self.template_edit.set_width_chars(8)
        self.template_edit.set_placeholder_text(DEFAULT_TEMPLATE)
        self.template_edit.set_tooltip_text(
            "yt-dlp output template, e.g. %(title)s [%(id)s].%(ext)s"
        )
        out_box.pack_start(self.template_edit, False, False, 0)
        self.dir_btn.connect("clicked", self._browse_dir)
        out_group.add(out_box)
        panel.pack_start(out_group, False, False, 0)

        # --- Subtitles & metadata
        subs_group = _frame("Subtitles & metadata")
        subs_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        subs_box.set_border_width(8)
        self.subs_cb = Gtk.CheckButton(label="Download subtitles")
        self.subs_langs_edit = Gtk.Entry()
        self.subs_langs_edit.set_width_chars(8)
        self.subs_langs_edit.set_placeholder_text("en.*,de")
        self.subs_langs_edit.set_tooltip_text(
            "Comma-separated language codes or regexes, e.g. en.*,de"
        )
        self.subs_langs_label = Gtk.Label(label="Subtitle languages:", xalign=0)
        self.auto_subs_cb = Gtk.CheckButton(label="Include auto-generated")
        self.embed_subs_cb = Gtk.CheckButton(label="Embed subtitles")
        self.embed_metadata_cb = Gtk.CheckButton(label="Embed metadata")
        self.embed_thumbnail_cb = Gtk.CheckButton(label="Embed thumbnail")
        self.embed_chapters_cb = Gtk.CheckButton(label="Embed chapters")
        subs_box.pack_start(self.subs_cb, False, False, 0)
        subs_box.pack_start(self.subs_langs_label, False, False, 0)
        subs_box.pack_start(self.subs_langs_edit, False, False, 0)
        subs_box.pack_start(self.auto_subs_cb, False, False, 0)
        subs_box.pack_start(self.embed_subs_cb, False, False, 0)
        subs_box.pack_start(
            Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 3
        )
        subs_box.pack_start(self.embed_metadata_cb, False, False, 0)
        subs_box.pack_start(self.embed_thumbnail_cb, False, False, 0)
        subs_box.pack_start(self.embed_chapters_cb, False, False, 0)
        self.subs_cb.connect("toggled", self._on_subtitles_toggled)
        subs_group.add(subs_box)
        panel.pack_start(subs_group, False, False, 0)

        # --- Advanced
        adv_group = _frame("Advanced")
        adv_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        adv_box.set_border_width(8)
        self.adv_toggle = Gtk.ToggleButton(label="Show advanced options")
        self.adv_body = Gtk.Grid(column_spacing=8, row_spacing=6)
        self.adv_body.set_border_width(2)

        self.cookies_edit = Gtk.Entry()
        self.cookies_edit.set_width_chars(8)
        self.cookies_edit.set_placeholder_text("cookies.txt")
        self.cookies_edit.set_hexpand(True)
        self.cookies_btn = Gtk.Button(label="…")
        self.cookies_btn.set_size_request(32, -1)
        self.proxy_edit = Gtk.Entry()
        self.proxy_edit.set_width_chars(8)
        self.proxy_edit.set_placeholder_text("http://user:pass@host:port")
        self.rate_edit = Gtk.Entry()
        self.rate_edit.set_width_chars(8)
        self.rate_edit.set_placeholder_text("e.g. 1M")
        self.retries_spin = Gtk.SpinButton.new_with_range(0, 20, 1)
        self.frag_spin = Gtk.SpinButton.new_with_range(0, 32, 1)
        self.frag_spin.set_tooltip_text("Concurrent fragment downloads (DASH/HLS)")
        self.extra_edit = Gtk.Entry()
        self.extra_edit.set_width_chars(8)
        self.extra_edit.set_placeholder_text("--write-thumbnail --embed-thumbnail …")
        self.extra_edit.set_tooltip_text("Extra yt-dlp arguments, appended verbatim")

        cookies_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cookies_row.pack_start(self.cookies_edit, True, True, 0)
        cookies_row.pack_start(self.cookies_btn, False, False, 0)

        adv_rows = (
            ("Cookies file:", cookies_row),
            ("Proxy:", self.proxy_edit),
            ("Rate limit:", self.rate_edit),
            ("Retries:", self.retries_spin),
            ("Fragments:", self.frag_spin),
            ("Extra args:", self.extra_edit),
        )
        for row, (text, widget) in enumerate(adv_rows):
            label = Gtk.Label(label=text, xalign=0)
            self.adv_body.attach(label, 0, row, 1, 1)
            self.adv_body.attach(widget, 1, row, 1, 1)

        self.adv_revealer = Gtk.Revealer()
        self.adv_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.adv_revealer.set_transition_duration(150)
        self.adv_revealer.add(self.adv_body)

        adv_box.pack_start(self.adv_toggle, False, False, 0)
        adv_box.pack_start(self.adv_revealer, False, False, 0)
        adv_group.add(adv_box)
        panel.pack_start(adv_group, False, False, 0)

        self.adv_toggle.connect("toggled", self._on_advanced_toggled)
        self.cookies_btn.connect("clicked", self._browse_cookies)

        panel.pack_start(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), True, True, 0)
        return panel

    def _build_queue_panel(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.pause_btn = Gtk.Button(label="Pause")
        self.pause_btn.set_tooltip_text("Stop the selected downloads; partial files are kept")
        self.resume_btn = Gtk.Button(label="Resume")
        self.cancel_btn = Gtk.Button(label="Cancel")
        self.open_btn = Gtk.Button(label="Open Folder")
        self.remove_btn = Gtk.Button(label="Remove")
        self.clear_btn = Gtk.Button(label="Clear Completed")
        self.history_btn = Gtk.Button(label="History")
        self.history_btn.set_tooltip_text("Show saved download history")
        for button in (
            self.pause_btn,
            self.resume_btn,
            self.cancel_btn,
            self.open_btn,
            self.remove_btn,
            self.clear_btn,
            self.history_btn,
        ):
            button.get_style_context().add_class("compact-button")
            bar.pack_start(button, False, False, 0)
        bar.pack_start(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), True, True, 0)
        self.max_concurrent_spin = Gtk.SpinButton.new_with_range(1, 8, 1)
        self.max_concurrent_spin.set_tooltip_text("Maximum simultaneous downloads")
        bar.pack_end(self.max_concurrent_spin, False, False, 0)
        bar.pack_end(Gtk.Label(label="Concurrent:"), False, False, 0)
        box.pack_start(bar, False, False, 0)

        # One column holding the Task; cells render straight from it.
        self.store = Gtk.ListStore(object)
        self.table = Gtk.TreeView(model=self.store)
        self.table.set_headers_visible(True)
        self.table.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
        selection = self.table.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)

        self._append_column("#", lambda _task, index: str(index + 1), fixed=40)
        self._append_column(
            "Name",
            lambda task, _index: task.name,
            expand=True,
            ellipsize=Pango.EllipsizeMode.END,
            min_width=100,
        )
        self._append_column(
            "Status", lambda task, _index: task.status.value, fixed=120, colored=True
        )
        self._append_progress_column()
        self._append_column("Speed", lambda task, _index: task.speed, fixed=100)
        self._append_column("ETA", lambda task, _index: task.eta, fixed=90)
        self._append_column("Size", lambda task, _index: task.size, fixed=110)
        self.table.connect("row-activated", self._on_row_activated)

        table_scroll = Gtk.ScrolledWindow()
        table_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        table_scroll.set_shadow_type(Gtk.ShadowType.IN)
        table_scroll.add(self.table)
        box.pack_start(table_scroll, True, True, 0)

        log_group = _frame("Log")
        log_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        log_box.set_border_width(8)
        log_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.log_edit = Gtk.TextView()
        self.log_edit.set_editable(False)
        self.log_edit.set_cursor_visible(False)
        self.log_edit.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_edit.set_left_margin(4)
        self.log_edit.set_right_margin(4)
        self.log_edit.override_font(Pango.FontDescription("Monospace"))
        self.log_buffer = self.log_edit.get_buffer()
        self._log_mark = self.log_buffer.create_mark(
            None, self.log_buffer.get_end_iter(), False
        )
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        log_scroll.set_size_request(-1, 140)
        log_scroll.set_shadow_type(Gtk.ShadowType.IN)
        log_scroll.add(self.log_edit)
        clear_log_btn = Gtk.Button(label="Clear")
        clear_log_btn.set_size_request(70, -1)
        clear_log_btn.set_valign(Gtk.Align.START)
        log_row.pack_start(log_scroll, True, True, 0)
        log_row.pack_start(clear_log_btn, False, False, 0)
        log_box.pack_start(log_row, True, True, 0)
        log_group.add(log_box)
        box.pack_start(log_group, False, False, 0)

        self.pause_btn.connect("clicked", self._pause_selected)
        self.resume_btn.connect("clicked", self._resume_selected)
        self.cancel_btn.connect("clicked", self._cancel_selected)
        self.open_btn.connect("clicked", self._open_folder)
        self.remove_btn.connect("clicked", self._remove_selected)
        self.clear_btn.connect("clicked", self._clear_completed)
        self.history_btn.connect("clicked", self._show_history)
        clear_log_btn.connect("clicked", self._clear_log)
        self.max_concurrent_spin.connect(
            "value-changed",
            lambda spin: self.queue.set_max_running(spin.get_value_as_int()),
        )
        return box

    def _append_column(self, title, text_of, fixed=None, expand=False,
                       ellipsize=None, min_width=None, colored=False):
        """Add a text column; ``text_of(task, row_index)`` gives its text."""
        renderer = Gtk.CellRendererText()
        if ellipsize is not None:
            renderer.set_property("ellipsize", ellipsize)
        view_column = Gtk.TreeViewColumn(title, renderer)

        def render(_column, cell, model, tree_iter, _data):
            task = model[tree_iter][0]
            index = model.get_path(tree_iter).get_indices()[0]
            cell.set_property("text", text_of(task, index))
            if colored:
                cell.set_property("foreground", task.status.color)

        view_column.set_cell_data_func(renderer, render)
        if fixed is not None:
            view_column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            view_column.set_fixed_width(fixed)
        if min_width is not None:
            view_column.set_min_width(min_width)
        view_column.set_expand(expand)
        self.table.append_column(view_column)

    def _append_progress_column(self):
        renderer = Gtk.CellRendererProgress()
        view_column = Gtk.TreeViewColumn("Progress", renderer)

        def render(_column, cell, model, tree_iter, _data):
            pct = model[tree_iter][0].pct
            cell.set_property("value", int(max(0.0, min(100.0, pct))))
            cell.set_property("text", f"{pct:.0f}%" if pct else "")

        view_column.set_cell_data_func(renderer, render)
        view_column.set_expand(True)
        self.table.append_column(view_column)

    def _update_url_placeholder(self, buffer):
        self._url_placeholder.set_visible(buffer.get_char_count() == 0)

    def _on_url_key_press(self, _widget, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        if ctrl and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.add_to_queue()
            return True
        return False

    def _on_advanced_toggled(self, button):
        active = button.get_active()
        self.adv_revealer.set_reveal_child(active)
        button.set_label(
            "Hide advanced options" if active else "Show advanced options"
        )

    # ------------------------------------------------------------- settings

    def _read_options(self):
        defaults = Options()
        return Options(
            **{
                name: _widget_value(widget, getattr(defaults, name))
                for name, widget in self._option_widgets.items()
            }
        )

    def _show_options(self, options):
        for name, widget in self._option_widgets.items():
            _set_widget_value(widget, getattr(options, name))

    def _load_settings(self):
        settings = self.settings
        # Show the defaults first, so a stale saved value that matches no
        # combo entry still leaves a valid choice selected.
        self._show_options(Options())
        self._show_options(Options.load(settings))
        self.max_concurrent_spin.set_value(settings.getint("max_concurrent", 1))
        self.queue.set_max_running(self.max_concurrent_spin.get_value_as_int())
        self.adv_toggle.set_active(settings.getbool("advanced", False))
        self._on_format_changed(self.format_combo)
        self._on_subtitles_toggled(self.subs_cb)

        width = settings.getint("window_width", 1080)
        height = settings.getint("window_height", 720)
        self.set_default_size(max(width, 900), max(height, 560))
        if settings.getbool("window_maximized", False):
            self.maximize()

    def _save_settings(self):
        settings = self.settings
        self._read_options().save(settings)
        settings.set("max_concurrent", self.max_concurrent_spin.get_value_as_int())
        settings.set("advanced", self.adv_toggle.get_active())
        width, height = self.get_size()
        settings.set("window_width", width)
        settings.set("window_height", height)
        settings.set("window_maximized", self.is_maximized())
        settings.save()

    # -------------------------------------------------------------- helpers

    def _on_format_changed(self, _combo):
        mode = self.format_combo.get_active()
        self.quality_combo.set_sensitive(mode == FormatMode.RESOLUTION)
        self.audio_combo.set_sensitive(mode == FormatMode.AUDIO)
        self.audio_quality_combo.set_sensitive(mode == FormatMode.AUDIO)

    def _on_subtitles_toggled(self, button):
        active = button.get_active()
        self.subs_langs_label.set_sensitive(active)
        self.subs_langs_edit.set_sensitive(active)
        self.auto_subs_cb.set_sensitive(active)
        self.embed_subs_cb.set_sensitive(active)

    def _browse_dir(self, _button=None):
        dialog = Gtk.FileChooserDialog(
            title="Choose output folder",
            transient_for=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            "Select",
            Gtk.ResponseType.ACCEPT,
        )
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)
        current = os.path.expanduser(self.dir_edit.get_text().strip())
        if current and os.path.isdir(current):
            dialog.set_current_folder(current)
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            self.dir_edit.set_text(dialog.get_filename() or "")
        dialog.destroy()

    def _browse_cookies(self, _button=None):
        dialog = Gtk.FileChooserDialog(
            title="Choose cookies file",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN,
            Gtk.ResponseType.ACCEPT,
        )
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)
        cookies_filter = Gtk.FileFilter()
        cookies_filter.set_name("Cookies (*.txt)")
        cookies_filter.add_pattern("*.txt")
        dialog.add_filter(cookies_filter)
        current = self.cookies_edit.get_text().strip()
        if current:
            folder = os.path.dirname(os.path.expanduser(current))
            if os.path.isdir(folder):
                dialog.set_current_folder(folder)
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            self.cookies_edit.set_text(dialog.get_filename() or "")
        dialog.destroy()

    def _warn(self, title, text, secondary=None):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.CLOSE,
            text=text,
        )
        dialog.set_title(title)
        if secondary:
            dialog.format_secondary_text(secondary)
        dialog.run()
        dialog.destroy()

    def _selected_tasks(self):
        model, paths = self.table.get_selection().get_selected_rows()
        return [model[path][0] for path in paths]

    def _append_log(self, text):
        end = self.log_buffer.get_end_iter()
        self.log_buffer.insert(end, text + "\n")
        line_count = self.log_buffer.get_line_count()
        if line_count > 5000:
            start = self.log_buffer.get_start_iter()
            cut = self.log_buffer.get_iter_at_line(line_count - 5000)
            self.log_buffer.delete(start, cut)
        self.log_buffer.move_mark(self._log_mark, self.log_buffer.get_end_iter())
        self.log_edit.scroll_to_mark(self._log_mark, 0.0, True, 0.0, 1.0)

    def _clear_log(self, _button=None):
        self.log_buffer.set_text("")

    def _update_statusbar(self):
        running, completed, failed = self.queue.counts()
        self.counts_label.set_text(
            f"Active: {running}    Completed: {completed}    Failed: {failed}"
        )

    def _urls(self):
        buffer = self.url_edit.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        return _url_lines(text)

    # --------------------------------------------------------------- queue

    def add_to_queue(self, _button=None):
        urls = self._urls()
        if not urls:
            self.status_label.set_text("Paste at least one URL first.")
            return
        if self._enqueue([(url, None) for url in urls]):
            self.url_edit.get_buffer().set_text("")
            self.status_label.set_text(f"Added {len(urls)} item(s) to the queue.")

    def _enqueue(self, items):
        """Queue ``(url, name)`` pairs with the options as they are now.

        Returns False (and queues nothing) if the options are unusable.
        """
        options = self._read_options()
        try:
            args = build_args(options)
        except ValueError as exc:
            self._warn("Extra args", f"Cannot parse the extra arguments:\n{exc}")
            return False
        try:
            os.makedirs(options.resolved_output_dir, exist_ok=True)
        except OSError as exc:
            self._warn("Output folder", f"Cannot create output folder:\n{exc}")
        self.queue.add(items, args)
        return True

    # ----------------------------------------------------------- task events

    def _on_task_added(self, _queue, task):
        tree_iter = self.store.append([task])
        self._rows[task] = Gtk.TreeRowReference.new(
            self.store, self.store.get_path(tree_iter)
        )
        self._update_statusbar()

    def _on_task_changed(self, _queue, task):
        ref = self._rows.get(task)
        if ref is not None and ref.valid():
            path = ref.get_path()
            self.store.row_changed(path, self.store.get_iter(path))
        self._update_statusbar()

    def _on_task_removed(self, _queue, task):
        ref = self._rows.pop(task, None)
        if ref is not None and ref.valid():
            self.store.remove(self.store.get_iter(ref.get_path()))
        self._update_statusbar()

    def _on_task_log(self, _queue, task, line):
        self._append_log(f"[{task.name[:48]}] {line}")

    def _on_task_stopped(self, _queue, task, message):
        if task.status.is_finished:
            self.history.add(
                url=task.url,
                name=task.name,
                status=task.status.value,
                destination=task.destination,
                size=task.size,
                message=message,
            )
            if self.history_dialog is not None:
                self._refresh_history_store()
        self.status_label.set_text(f"{task.name[:60]}: {message}")

    # ------------------------------------------------------------- actions

    def _pause_selected(self, _button=None):
        self.queue.pause(self._selected_tasks())

    def _resume_selected(self, _button=None):
        self.queue.resume(self._selected_tasks())

    def _cancel_selected(self, _button=None):
        self.queue.cancel(self._selected_tasks())

    def _open_folder_for(self, task):
        if task.destination and os.path.exists(task.destination):
            open_path(os.path.dirname(task.destination))
        else:
            open_path(self._read_options().resolved_output_dir)

    def _open_folder(self, _button=None):
        tasks = self._selected_tasks()
        if tasks:
            self._open_folder_for(tasks[0])

    def _remove_selected(self, _button=None):
        self.queue.remove(self._selected_tasks())

    def _clear_completed(self, _button=None):
        self.queue.clear_finished()

    # ------------------------------------------------------------- history

    def _show_history(self, _button=None):
        if self.history_dialog is not None:
            self.history_dialog.present()
            return

        dialog = Gtk.Dialog(
            title="Download History",
            transient_for=self,
            modal=False,
        )
        dialog.set_default_size(900, 540)
        dialog.add_button(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
        dialog.connect("response", lambda d, _response: d.destroy())

        content = dialog.get_content_area()
        content.set_border_width(10)
        content.set_spacing(8)

        search = Gtk.SearchEntry()
        search.set_placeholder_text("Filter by title, URL, path or status")
        content.pack_start(search, False, False, 0)

        store = Gtk.ListStore(str, str, str, str, str, str, object)
        view = Gtk.TreeView(model=store)
        view.set_headers_visible(True)
        view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)

        for index, label, width, expand in (
            (0, "Date", 135, False),
            (1, "Name", 260, True),
            (2, "Status", 90, False),
            (3, "Size", 90, False),
            (4, "Saved to", 300, True),
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            if index == 2:
                column = Gtk.TreeViewColumn(
                    label, renderer, text=index, foreground=5
                )
            else:
                column = Gtk.TreeViewColumn(label, renderer, text=index)
            if width > 0:
                column.set_fixed_width(width)
            if expand:
                column.set_expand(True)
            view.append_column(column)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(view)
        content.pack_start(scroll, True, True, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_btn = Gtk.Button(label="Add to Queue")
        open_btn = Gtk.Button(label="Open Folder")
        remove_btn = Gtk.Button(label="Remove")
        clear_btn = Gtk.Button(label="Clear History")
        add_btn.set_tooltip_text("Queue the selected download URLs again")
        open_btn.set_tooltip_text("Open the folder containing the selected file")
        remove_btn.set_tooltip_text("Remove the selected history entries")
        clear_btn.set_tooltip_text("Delete the entire download history")
        for button in (add_btn, open_btn, remove_btn):
            actions.pack_start(button, False, False, 0)
        actions.pack_start(
            Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), True, True, 0
        )
        actions.pack_end(clear_btn, False, False, 0)
        content.pack_start(actions, False, False, 0)

        def selected_entries():
            model, paths = view.get_selection().get_selected_rows()
            return [model[path][6] for path in paths]

        def requeue(_button):
            items = [
                (entry["url"], entry.get("name"))
                for entry in selected_entries()
                if entry.get("url")
            ]
            if items and self._enqueue(items):
                self.status_label.set_text(
                    f"Added {len(items)} item(s) from history to the queue."
                )

        def open_folder(_button):
            entries = selected_entries()
            if not entries:
                return
            destination = entries[0].get("destination") or ""
            if destination:
                open_path(os.path.dirname(destination))
            else:
                open_path(self._read_options().resolved_output_dir)

        def remove(_button):
            entries = selected_entries()
            if not entries:
                return
            self.history.remove_entries(entries)
            self._refresh_history_store()

        def clear(_button):
            if not self.history.entries:
                return
            confirm = Gtk.MessageDialog(
                transient_for=dialog,
                flags=Gtk.DialogFlags.MODAL,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.YES_NO,
                text="Clear download history?",
            )
            confirm.format_secondary_text(
                "This removes all saved history entries. Downloaded files "
                "are not deleted."
            )
            confirm.set_default_response(Gtk.ResponseType.NO)
            response = confirm.run()
            confirm.destroy()
            if response == Gtk.ResponseType.YES:
                self.history.clear()
                self._refresh_history_store()

        add_btn.connect("clicked", requeue)
        open_btn.connect("clicked", open_folder)
        remove_btn.connect("clicked", remove)
        clear_btn.connect("clicked", clear)
        search.connect(
            "search-changed",
            lambda _entry: self._refresh_history_store(search.get_text()),
        )
        view.connect(
            "row-activated",
            lambda _view, _path, _column: open_folder(None),
        )

        self.history_dialog = dialog
        self._history_store = store
        self._history_view = view
        self._history_search = search
        dialog.connect("destroy", self._on_history_destroyed)
        self._refresh_history_store()
        dialog.show_all()

    def _on_history_destroyed(self, _dialog):
        self.history_dialog = None
        self._history_store = None
        self._history_view = None
        self._history_search = None

    def _refresh_history_store(self, text=None):
        if self._history_store is None:
            return
        if text is None:
            text = (
                self._history_search.get_text()
                if self._history_search is not None
                else ""
            )
        needle = text.strip().lower()
        store = self._history_store
        store.clear()
        for entry in self.history.entries:
            haystack = " ".join(
                str(entry.get(key, ""))
                for key in ("name", "url", "destination", "status", "message")
            ).lower()
            if needle and needle not in haystack:
                continue
            try:
                date_text = time.strftime(
                    "%Y-%m-%d %H:%M",
                    time.localtime(float(entry.get("time", 0))),
                )
            except (TypeError, ValueError, OSError):
                date_text = ""
            status = entry.get("status") or ""
            store.append(
                [
                    date_text,
                    entry.get("name") or entry.get("url") or "",
                    status,
                    entry.get("size") or "",
                    entry.get("destination") or "",
                    status_color(status),
                    entry,
                ]
            )

    def _on_row_activated(self, _tree, path, _column):
        task = self.store[path][0]
        if task.status is Status.COMPLETED:
            self._open_folder_for(task)
        elif task.status is Status.PAUSED:
            self.queue.resume([task])

    # ------------------------------------------------------------ playlist

    def _start_info_worker(self, url, args, timeout, on_done):
        options = self._read_options()
        worker = InfoWorker(
            url, args, cookies=options.cookies, proxy=options.proxy, timeout=timeout
        )
        worker.connect("finished", on_done)
        worker.start()
        return worker

    def _load_playlist(self, _button=None):
        urls = self._urls()
        if not urls:
            self.status_label.set_text("Paste a playlist URL first.")
            return
        if self.playlist_worker is not None:
            return
        self.playlist_btn.set_sensitive(False)
        self.status_label.set_text("Loading playlist…")
        self.playlist_worker = self._start_info_worker(
            urls[0], ["--flat-playlist"], 120, self._on_playlist_loaded
        )

    def _on_playlist_loaded(self, _worker, ok, error, data):
        self.playlist_btn.set_sensitive(True)
        self.playlist_worker = None
        if not ok:
            self._warn("Playlist failed", error)
            return
        title, items = parse_playlist(data)
        if not items:
            self._warn(
                "Playlist",
                "No playlist items found for this URL.\n"
                "Use Add to Queue to download a single video.",
            )
            return
        self._show_playlist_dialog(title, items)

    def _show_playlist_dialog(self, title, items):
        # Selected, #, title, channel, duration, URL
        store = Gtk.ListStore(bool, str, str, str, str, str)
        for index, item in enumerate(items, 1):
            store.append(
                [True, str(index), item.title, item.channel, item.duration, item.url]
            )

        dialog = Gtk.Dialog(
            title="Select playlist items",
            transient_for=self,
            modal=True,
        )
        dialog.set_default_size(820, 540)
        dialog.add_button(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL)
        add_btn = dialog.add_button("Add Selected", Gtk.ResponseType.ACCEPT)
        add_btn.get_style_context().add_class("suggested-action")
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)

        content = dialog.get_content_area()
        content.set_border_width(10)
        content.set_spacing(8)

        heading = Gtk.Label()
        heading.set_markup(
            "<b>%s</b>" % GLib.markup_escape_text(title)
        )
        heading.set_xalign(0)
        heading.set_line_wrap(True)
        content.pack_start(heading, False, False, 0)
        summary = Gtk.Label(
            label=f"{len(items)} item(s). Uncheck anything you do not want.",
            xalign=0,
        )
        summary.get_style_context().add_class("ytdlp-dim")
        content.pack_start(summary, False, False, 0)

        view = Gtk.TreeView(model=store)
        view.set_headers_visible(True)

        toggle = Gtk.CellRendererToggle()
        column = Gtk.TreeViewColumn("", toggle, active=0)
        column.set_fixed_width(34)
        view.append_column(column)
        for index, label, fixed in (
            (1, "#", 42),
            (2, "Title", -1),
            (3, "Channel", 160),
            (4, "Duration", 80),
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            col = Gtk.TreeViewColumn(label, renderer, text=index)
            if fixed > 0:
                col.set_fixed_width(fixed)
            else:
                col.set_expand(True)
            view.append_column(col)

        def on_toggle(_renderer, path):
            store[path][0] = not store[path][0]

        def update_add_state(*_args):
            add_btn.set_sensitive(any(row[0] for row in store))

        toggle.connect("toggled", on_toggle)
        store.connect("row-changed", update_add_state)

        utility = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        select_all = Gtk.Button(label="Select All")
        select_none = Gtk.Button(label="Select None")
        utility.pack_start(select_all, False, False, 0)
        utility.pack_start(select_none, False, False, 0)
        content.pack_start(utility, False, False, 0)

        def set_all(value):
            for row in store:
                row[0] = value

        select_all.connect("clicked", lambda _b: set_all(True))
        select_none.connect("clicked", lambda _b: set_all(False))

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(view)
        content.pack_start(scroll, True, True, 0)

        update_add_state()
        dialog.show_all()
        response = dialog.run()
        selected = [
            (row[5], row[2]) for row in store if row[0]
        ] if response == Gtk.ResponseType.ACCEPT else []
        dialog.destroy()

        if response != Gtk.ResponseType.ACCEPT or not selected:
            return
        if self._enqueue(selected):
            self.url_edit.get_buffer().set_text("")
            self.status_label.set_text(
                f"Added {len(selected)} playlist item(s) to the queue."
            )

    # ------------------------------------------------------------- preview

    def _preview(self, _button=None):
        urls = self._urls()
        if not urls:
            self.status_label.set_text("Paste a URL to preview.")
            return
        self.preview_btn.set_sensitive(False)
        self.preview_worker = self._start_info_worker(
            urls[0], ["--no-playlist"], 90, self._on_preview_done
        )

    def _on_preview_done(self, _worker, ok, error, data):
        self.preview_btn.set_sensitive(True)
        self.preview_worker = None
        if not ok:
            self._warn("Preview failed", error)
            return
        info = VideoInfo.from_json(data)

        dialog = Gtk.Dialog(
            title="Video info", transient_for=self, modal=True
        )
        dialog.set_default_size(480, -1)
        dialog.add_button(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(10)

        title_label = Gtk.Label()
        title_label.set_markup(
            "<big><b>%s</b></big>"
            % GLib.markup_escape_text(info.title or "(untitled)")
        )
        title_label.set_xalign(0)
        title_label.set_line_wrap(True)
        title_label.set_selectable(True)
        content.pack_start(title_label, False, False, 0)

        details = Gtk.Grid(column_spacing=10, row_spacing=4)
        for row, (key, value) in enumerate(info.details()):
            key_label = Gtk.Label(label=f"{key}:", xalign=0)
            key_label.set_size_request(80, -1)
            key_label.get_style_context().add_class("ytdlp-dim")
            value_label = Gtk.Label(label=value, xalign=0)
            value_label.set_selectable(True)
            value_label.set_line_wrap(True)
            details.attach(key_label, 0, row, 1, 1)
            details.attach(value_label, 1, row, 1, 1)
        content.pack_start(details, False, False, 0)

        if info.thumbnail:
            link = Gtk.Label()
            link.set_markup(
                '<a href="%s">View thumbnail</a>'
                % GLib.markup_escape_text(info.thumbnail)
            )
            link.set_xalign(0)
            link.connect("activate-link", self._on_link_activated)
            content.pack_start(link, False, False, 0)

        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def _on_link_activated(self, _label, uri):
        try:
            Gtk.show_uri_on_window(self, uri, Gtk.get_current_event_time())
        except AttributeError:
            Gtk.show_uri(None, uri, Gtk.get_current_event_time())
        return True

    # -------------------------------------------------------------- closing

    def _on_delete_event(self, _window, _event):
        running = self.queue.running
        if running:
            dialog = Gtk.MessageDialog(
                transient_for=self,
                flags=Gtk.DialogFlags.MODAL,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.YES_NO,
                text="Downloads running",
            )
            dialog.format_secondary_text(
                f"{len(running)} download(s) still running.\n"
                "Quit anyway? Partial files are kept."
            )
            dialog.set_default_response(Gtk.ResponseType.NO)
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.YES:
                return True
        self.queue.shutdown(timeout=3.0)
        self._save_settings()
        return False
