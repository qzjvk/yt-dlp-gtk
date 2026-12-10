"""The download history dialog."""

from gi.repository import Gtk

from .widgets import (
    STATUS_COLORS,
    Column,
    confirm,
    object_list,
    scrolled,
    selected_objects,
    spacer,
)


class HistoryDialog(Gtk.Dialog):
    """Browses a ``History`` and stays current through its ``changed`` signal.

    ``on_requeue(entries)`` and ``on_open_folder(entry)`` let the window act
    on the selection.
    """

    def __init__(self, parent, history, on_requeue, on_open_folder):
        super().__init__(title="Download History", transient_for=parent, modal=False)
        self._history = history
        self.set_default_size(900, 540)
        self.add_button(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
        self.connect("response", lambda dialog, _response: dialog.destroy())

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text("Filter by title, URL, path or status")
        self._search.connect("search-changed", self._refresh)

        self._store, self._view = object_list(
            [
                Column("Date", lambda e: e.date_text, width=135),
                Column("Name", lambda e: e.name),
                Column(
                    "Status",
                    lambda e: e.status.value,
                    width=90,
                    color=lambda e: STATUS_COLORS[e.status],
                ),
                Column("Size", lambda e: e.size, width=90),
                Column("Saved to", lambda e: e.destination),
            ]
        )

        def open_first(*_args):
            entries = selected_objects(self._view)
            if entries:
                on_open_folder(entries[0])

        def requeue(_button):
            entries = selected_objects(self._view)
            if entries:
                on_requeue(entries)

        self._view.connect("row-activated", open_first)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for label, tooltip, handler in (
            ("Add to Queue", "Queue the selected download URLs again", requeue),
            ("Open Folder", "Open the folder containing the selected file", open_first),
            (
                "Remove",
                "Remove the selected history entries",
                lambda _b: history.remove(selected_objects(self._view)),
            ),
        ):
            button = Gtk.Button(label=label)
            button.set_tooltip_text(tooltip)
            button.connect("clicked", handler)
            actions.pack_start(button, False, False, 0)
        actions.pack_start(spacer(), True, True, 0)
        clear = Gtk.Button(label="Clear History")
        clear.set_tooltip_text("Delete the entire download history")
        clear.connect("clicked", self._clear)
        actions.pack_end(clear, False, False, 0)

        content = self.get_content_area()
        content.set_border_width(10)
        content.set_spacing(8)
        content.pack_start(self._search, False, False, 0)
        content.pack_start(scrolled(self._view), True, True, 0)
        content.pack_start(actions, False, False, 0)

        handler_id = history.connect("changed", self._refresh)
        self.connect("destroy", lambda _d: history.disconnect(handler_id))
        self._refresh()

    def _refresh(self, *_args):
        needle = self._search.get_text().strip().lower()
        self._store.clear()
        for entry in self._history.entries:
            if entry.matches(needle):
                self._store.append([entry])

    def _clear(self, _button):
        if self._history.entries and confirm(
            self,
            "Clear download history?",
            "This removes all saved history entries. Downloaded files are not deleted.",
        ):
            self._history.clear()
