"""Main window for the yt-dlp GUI frontend (GTK 3).

The window lays out the URL box, the options panel and the queue, and wires
them to the download queue and the history. The pieces themselves live in
their own modules.
"""

from gi.repository import Gdk, Gtk, Pango

from .dialogs import choose_playlist_items, show_preview
from .download_queue import DownloadQueue
from .downloader import InfoWorker, ytdlp_version
from .history import History, HistoryEntry
from .history_dialog import HistoryDialog
from .info import VideoInfo, parse_playlist
from .options import Options, build_args
from .options_panel import OptionsPanel
from .settings import Settings
from .status import Status
from .widgets import (
    STATUS_COLORS,
    Column,
    confirm,
    dim,
    frame,
    install_css,
    object_list,
    open_containing_folder,
    scrolled,
    selected_objects,
    spacer,
    warn,
)

LOG_LINES = 5000


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, application=None):
        super().__init__(application=application, title="yt-dlp Frontend")
        self.settings = Settings()
        self.queue = DownloadQueue()
        self.history = History()
        self._rows = {}  # Task -> Gtk.TreeRowReference
        self._history_dialog = None

        self.set_size_request(900, 560)
        install_css()
        self.options_panel = OptionsPanel(self)
        self._setup_ui()
        self._load_settings()
        self._update_counts()

        self.queue.connect("task-added", self._on_task_added)
        self.queue.connect("task-changed", self._on_task_changed)
        self.queue.connect("task-removed", self._on_task_removed)
        self.queue.connect("task-log", self._on_task_log)
        self.queue.connect("task-stopped", self._on_task_stopped)
        self.connect("delete-event", self._on_delete_event)

    # ------------------------------------------------------------------ UI

    def _setup_ui(self):
        options_scroll = Gtk.ScrolledWindow()
        options_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        options_scroll.set_size_request(300, -1)
        options_scroll.add(self.options_panel)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        body.pack_start(options_scroll, False, True, 0)
        body.pack_start(self._build_queue_panel(), True, True, 0)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(12)
        root.set_margin_bottom(8)
        root.set_margin_start(12)
        root.set_margin_end(12)
        root.pack_start(self._build_url_group(), False, False, 0)
        root.pack_start(body, True, True, 0)
        root.pack_end(self._build_statusbar(), False, False, 0)
        self.add(root)
        self.set_default(self.add_btn)

    def _build_url_group(self):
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
        self.url_edit.connect("key-press-event", self._on_url_key_press)

        placeholder = dim(
            Gtk.Label(
                label="Paste video URLs — YouTube, X, Instagram, …  (Ctrl+Return to add)"
            )
        )
        placeholder.set_halign(Gtk.Align.START)
        placeholder.set_valign(Gtk.Align.START)
        placeholder.set_margin_start(8)
        placeholder.set_margin_top(5)
        self.url_edit.get_buffer().connect(
            "changed", lambda buffer: placeholder.set_visible(buffer.get_char_count() == 0)
        )
        overlay = Gtk.Overlay()
        overlay.add(scrolled(self.url_edit, min_height=58))
        overlay.add_overlay(placeholder)

        self.preview_btn = Gtk.Button(label="Preview")
        self.preview_btn.set_tooltip_text(
            "Fetch title, uploader, duration and more without downloading"
        )
        self.preview_btn.connect("clicked", self._preview)
        self.playlist_btn = Gtk.Button(label="Playlist…")
        self.playlist_btn.set_tooltip_text(
            "Load the first URL as a playlist and choose which items to queue"
        )
        self.playlist_btn.connect("clicked", self._load_playlist)
        self.add_btn = Gtk.Button(label="Add to Queue")
        self.add_btn.set_tooltip_text("Add the URLs above to the download queue (Ctrl+Return)")
        self.add_btn.set_can_default(True)
        self.add_btn.get_style_context().add_class("suggested-action")
        self.add_btn.connect("clicked", self.add_to_queue)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for button in (self.preview_btn, self.playlist_btn, self.add_btn):
            row.pack_start(button, False, False, 0)
        row.pack_start(spacer(), True, True, 0)
        row.pack_end(self.options_panel.playlist_check, False, False, 0)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(overlay, False, False, 0)
        box.pack_start(row, False, False, 0)
        return frame("Video URL(s) — one per line", box)

    def _build_queue_panel(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        for label, tooltip, handler in (
            ("Pause", "Stop the selected downloads; partial files are kept",
             lambda _b: self.queue.pause(self._selected_tasks())),
            ("Resume", None, lambda _b: self.queue.resume(self._selected_tasks())),
            ("Cancel", None, lambda _b: self.queue.cancel(self._selected_tasks())),
            ("Open Folder", None, self._open_selected_folder),
            ("Remove", None, lambda _b: self.queue.remove(self._selected_tasks())),
            ("Clear Completed", None, lambda _b: self.queue.clear_finished()),
            ("History", "Show saved download history", self._show_history),
        ):
            button = Gtk.Button(label=label)
            button.set_tooltip_text(tooltip)
            button.get_style_context().add_class("compact-button")
            button.connect("clicked", handler)
            bar.pack_start(button, False, False, 0)
        bar.pack_start(spacer(), True, True, 0)
        self.max_concurrent_spin = Gtk.SpinButton.new_with_range(1, 8, 1)
        self.max_concurrent_spin.set_tooltip_text("Maximum simultaneous downloads")
        self.max_concurrent_spin.connect(
            "value-changed",
            lambda spin: self.queue.set_max_running(spin.get_value_as_int()),
        )
        bar.pack_end(self.max_concurrent_spin, False, False, 0)
        bar.pack_end(Gtk.Label(label="Concurrent:"), False, False, 0)

        self.store, self.table = object_list(
            [
                Column("Name", lambda t: t.display_name),
                Column(
                    "Status",
                    lambda t: t.status.value,
                    width=120,
                    color=lambda t: STATUS_COLORS[t.status],
                ),
                Column("Speed", lambda t: t.progress.speed, width=100),
                Column("ETA", lambda t: t.progress.eta, width=90),
                Column("Size", lambda t: t.progress.size, width=110),
            ],
            numbered=True,
        )
        self.table.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
        self.table.insert_column(self._progress_column(), 3)
        self.table.connect("row-activated", self._on_row_activated)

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
        clear_log_btn = Gtk.Button(label="Clear")
        clear_log_btn.set_size_request(70, -1)
        clear_log_btn.set_valign(Gtk.Align.START)
        clear_log_btn.connect("clicked", lambda _b: self.log_buffer.set_text(""))
        log_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        log_row.pack_start(scrolled(self.log_edit, min_height=140), True, True, 0)
        log_row.pack_start(clear_log_btn, False, False, 0)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.pack_start(bar, False, False, 0)
        box.pack_start(scrolled(self.table), True, True, 0)
        box.pack_start(frame("Log", log_row), False, False, 0)
        return box

    @staticmethod
    def _progress_column():
        renderer = Gtk.CellRendererProgress()
        column = Gtk.TreeViewColumn("Progress", renderer)

        def render(_column, cell, model, tree_iter, _data):
            pct = model[tree_iter][0].progress.pct
            cell.set_property("value", int(max(0.0, min(100.0, pct))))
            cell.set_property("text", f"{pct:.0f}%" if pct else "")

        column.set_cell_data_func(renderer, render)
        column.set_expand(True)
        return column

    def _build_statusbar(self):
        statusbar = Gtk.Statusbar()
        self.status_label = Gtk.Label(label="", xalign=0)
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.counts_label = Gtk.Label(label="")
        area = statusbar.get_message_area()
        area.pack_start(self.status_label, True, True, 6)
        area.pack_end(dim(Gtk.Label(label=f"yt-dlp {ytdlp_version()}")), False, False, 6)
        area.pack_end(self.counts_label, False, False, 6)
        return statusbar

    def _on_url_key_press(self, _widget, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        if ctrl and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.add_to_queue()
            return True
        return False

    # ------------------------------------------------------------- settings

    def _load_settings(self):
        settings = self.settings
        self.options_panel.set_options(Options.load(settings))
        self.options_panel.advanced_expanded = settings.getbool("advanced", False)
        self.max_concurrent_spin.set_value(settings.getint("max_concurrent", 1))
        self.queue.set_max_running(self.max_concurrent_spin.get_value_as_int())
        width = settings.getint("window_width", 1080)
        height = settings.getint("window_height", 720)
        self.set_default_size(max(width, 900), max(height, 560))
        if settings.getbool("window_maximized", False):
            self.maximize()

    def _save_settings(self):
        settings = self.settings
        self.options_panel.get_options().save(settings)
        settings.set("max_concurrent", self.max_concurrent_spin.get_value_as_int())
        settings.set("advanced", self.options_panel.advanced_expanded)
        width, height = self.get_size()
        settings.set("window_width", width)
        settings.set("window_height", height)
        settings.set("window_maximized", self.is_maximized())
        settings.save()

    # -------------------------------------------------------------- helpers

    def _selected_tasks(self):
        return selected_objects(self.table)

    def _urls(self):
        buffer = self.url_edit.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        return [line.strip() for line in text.splitlines() if line.strip()]

    def _open_folder(self, path):
        open_containing_folder(self, path, self.options_panel.get_options().output_dir)

    def _append_log(self, text):
        buffer = self.log_buffer
        buffer.insert(buffer.get_end_iter(), text + "\n")
        excess = buffer.get_line_count() - LOG_LINES
        if excess > 0:
            buffer.delete(buffer.get_start_iter(), buffer.get_iter_at_line(excess))
        buffer.move_mark(self._log_mark, buffer.get_end_iter())
        self.log_edit.scroll_to_mark(self._log_mark, 0.0, True, 0.0, 1.0)

    def _update_counts(self):
        running, completed, failed = self.queue.counts()
        self.counts_label.set_text(
            f"Active: {running}    Completed: {completed}    Failed: {failed}"
        )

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
        """Queue ``(url, title or None)`` pairs with the options as they are now.

        Returns False (and queues nothing) if the options are unusable.
        """
        try:
            args = build_args(self.options_panel.get_options())
        except ValueError as exc:
            warn(self, "Extra args", f"Cannot parse the extra arguments:\n{exc}")
            return False
        self.queue.add(items, args)
        return True

    def _open_selected_folder(self, _button=None):
        tasks = self._selected_tasks()
        if tasks:
            self._open_folder(tasks[0].destination)

    def _on_row_activated(self, _tree, path, _column):
        task = self.store[path][0]
        if task.status is Status.COMPLETED:
            self._open_folder(task.destination)
        elif task.status is Status.PAUSED:
            self.queue.resume([task])

    # ----------------------------------------------------------- task events

    def _on_task_added(self, _queue, task):
        tree_iter = self.store.append([task])
        self._rows[task] = Gtk.TreeRowReference.new(
            self.store, self.store.get_path(tree_iter)
        )
        self._update_counts()

    def _on_task_changed(self, _queue, task):
        ref = self._rows.get(task)
        if ref is not None and ref.valid():
            path = ref.get_path()
            self.store.row_changed(path, self.store.get_iter(path))
        self._update_counts()

    def _on_task_removed(self, _queue, task):
        ref = self._rows.pop(task, None)
        if ref is not None and ref.valid():
            self.store.remove(self.store.get_iter(ref.get_path()))
        self._update_counts()

    def _on_task_log(self, _queue, task, line):
        self._append_log(f"[{task.display_name[:48]}] {line}")

    def _on_task_stopped(self, _queue, task, message):
        if task.status.is_finished:
            self.history.add(
                HistoryEntry(
                    url=task.url,
                    name=task.display_name,
                    status=task.status,
                    destination=task.destination,
                    size=task.progress.size,
                    message=message,
                )
            )
        self.status_label.set_text(f"{task.display_name[:60]}: {message}")

    # ------------------------------------------------------------- history

    def _show_history(self, _button=None):
        if self._history_dialog is None:
            self._history_dialog = HistoryDialog(
                self,
                self.history,
                on_requeue=self._requeue_history,
                on_open_folder=lambda entry: self._open_folder(entry.destination),
            )
            self._history_dialog.connect("destroy", self._forget_history_dialog)
            self._history_dialog.show_all()
        self._history_dialog.present()

    def _forget_history_dialog(self, _dialog):
        self._history_dialog = None

    def _requeue_history(self, entries):
        if self._enqueue([(entry.url, entry.name) for entry in entries]):
            self.status_label.set_text(
                f"Added {len(entries)} item(s) from history to the queue."
            )

    # ------------------------------------------------------ preview/playlist

    def _fetch_info(self, button, args, timeout, busy_text, fail_title, on_data):
        """Run yt-dlp -J on the first URL; ``on_data(json)`` gets the result."""
        urls = self._urls()
        if not urls:
            self.status_label.set_text("Paste a URL first.")
            return
        network = self.options_panel.get_options().network_args()
        worker = InfoWorker(urls[0], args + network, timeout=timeout)

        def done(_worker, ok, error, data):
            button.set_sensitive(True)
            self.status_label.set_text("")
            if ok:
                on_data(data)
            else:
                warn(self, fail_title, error)

        worker.connect("finished", done)
        button.set_sensitive(False)
        self.status_label.set_text(busy_text)
        worker.start()

    def _preview(self, _button=None):
        self._fetch_info(
            self.preview_btn,
            ["--no-playlist"],
            90,
            "Fetching video info…",
            "Preview failed",
            lambda data: show_preview(self, VideoInfo.from_json(data)),
        )

    def _load_playlist(self, _button=None):
        self._fetch_info(
            self.playlist_btn,
            ["--flat-playlist"],
            120,
            "Loading playlist…",
            "Playlist failed",
            self._on_playlist_loaded,
        )

    def _on_playlist_loaded(self, data):
        title, items = parse_playlist(data)
        if not items:
            warn(
                self,
                "Playlist",
                "No playlist items found for this URL.\n"
                "Use Add to Queue to download a single video.",
            )
            return
        chosen = choose_playlist_items(self, title, items)
        if chosen and self._enqueue([(item.url, item.title) for item in chosen]):
            self.url_edit.get_buffer().set_text("")
            self.status_label.set_text(f"Added {len(chosen)} playlist item(s) to the queue.")

    # -------------------------------------------------------------- closing

    def _on_delete_event(self, _window, _event):
        running = self.queue.running_tasks()
        if running and not confirm(
            self,
            "Downloads running",
            f"{len(running)} download(s) still running.\n"
            "Quit anyway? Partial files are kept.",
        ):
            return True
        self.queue.shutdown(timeout=3.0)
        self._save_settings()
        return False
