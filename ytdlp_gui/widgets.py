"""Small GTK building blocks shared by the window and its dialogs."""

import os
from dataclasses import dataclass
from typing import Callable

from gi.repository import Gdk, GLib, Gtk, Pango

from .status import Status

# Mid-dark so they stay readable on both light and dark system themes.
STATUS_COLORS = {
    Status.PENDING: "#616161",
    Status.STARTING: "#1565c0",
    Status.FETCHING_INFO: "#1565c0",
    Status.DOWNLOADING: "#c62828",
    Status.MERGING: "#6a1b9a",
    Status.EXTRACTING_AUDIO: "#6a1b9a",
    Status.POST_PROCESSING: "#6a1b9a",
    Status.PAUSED: "#ef6c00",
    Status.COMPLETED: "#2e7d32",
    Status.FAILED: "#b71c1c",
    Status.CANCELLED: "#616161",
}


def install_css():
    provider = Gtk.CssProvider()
    provider.load_from_data(
        b".ytdlp-dim { opacity: 0.55; }\n"
        b".compact-button { padding-left: 4px; padding-right: 4px; }\n"
    )
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


def frame(title, child):
    """A frame with a bold title around ``child``."""
    widget = Gtk.Frame()
    label = Gtk.Label()
    label.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
    label.set_margin_start(2)
    widget.set_label_widget(label)
    child.set_border_width(8)
    widget.add(child)
    return widget


def scrolled(child, min_height=-1):
    window = Gtk.ScrolledWindow()
    window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    window.set_shadow_type(Gtk.ShadowType.IN)
    window.set_size_request(-1, min_height)
    window.add(child)
    return window


def dim(widget):
    widget.get_style_context().add_class("ytdlp-dim")
    return widget


def spacer():
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)


def label_grid(rows):
    """A two-column grid of ``(label text, widget)`` rows."""
    grid = Gtk.Grid(column_spacing=8, row_spacing=6)
    for row, (text, widget) in enumerate(rows):
        grid.attach(Gtk.Label(label=text, xalign=0), 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)
    return grid


# --------------------------------------------------------------- object lists


@dataclass
class Column:
    """A text column of an object list; ``text(obj)`` gives the cell text."""

    title: str
    text: Callable | None  # None: the row number
    width: int | None = None  # fixed width; None means the column expands
    color: Callable | None = None  # obj -> foreground color or None


def object_list(columns, numbered=False, multiple=True):
    """A TreeView over a one-column ``ListStore(object)``.

    Cells render straight from the stored objects, so there are no column
    indices to keep in sync. ``numbered`` adds a leading "#" column.
    """
    store = Gtk.ListStore(object)
    view = Gtk.TreeView(model=store)
    view.set_headers_visible(True)
    view.get_selection().set_mode(
        Gtk.SelectionMode.MULTIPLE if multiple else Gtk.SelectionMode.SINGLE
    )
    if numbered:
        columns = [Column("#", None, width=40), *columns]
    for column in columns:
        view.append_column(_text_column(column))
    return store, view


def _text_column(column):
    renderer = Gtk.CellRendererText()
    renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
    view_column = Gtk.TreeViewColumn(column.title, renderer)

    def render(_column, cell, model, tree_iter, _data):
        if column.text is None:
            text = str(model.get_path(tree_iter).get_indices()[0] + 1)
        else:
            text = column.text(model[tree_iter][0])
        cell.set_property("text", text)
        if column.color is not None:
            cell.set_property("foreground", column.color(model[tree_iter][0]))

    view_column.set_cell_data_func(renderer, render)
    if column.width is None:
        view_column.set_expand(True)
        view_column.set_min_width(100)
    else:
        view_column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        view_column.set_fixed_width(column.width)
    return view_column


def selected_objects(view):
    model, paths = view.get_selection().get_selected_rows()
    return [model[path][0] for path in paths]


# -------------------------------------------------------------------- dialogs


def warn(parent, title, text):
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        flags=Gtk.DialogFlags.MODAL,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.CLOSE,
        text=text,
    )
    dialog.set_title(title)
    dialog.run()
    dialog.destroy()


def confirm(parent, text, secondary):
    """Ask a yes/no question (default: no); return True for yes."""
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        flags=Gtk.DialogFlags.MODAL,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.YES_NO,
        text=text,
    )
    dialog.format_secondary_text(secondary)
    dialog.set_default_response(Gtk.ResponseType.NO)
    response = dialog.run()
    dialog.destroy()
    return response == Gtk.ResponseType.YES


def choose_path(parent, title, action, current="", patterns=()):
    """Run a file chooser; return the chosen path or None."""
    dialog = Gtk.FileChooserDialog(title=title, transient_for=parent, action=action)
    dialog.add_buttons(
        Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Select", Gtk.ResponseType.ACCEPT
    )
    dialog.set_default_response(Gtk.ResponseType.ACCEPT)
    if patterns:
        file_filter = Gtk.FileFilter()
        file_filter.set_name(", ".join(patterns))
        for pattern in patterns:
            file_filter.add_pattern(pattern)
        dialog.add_filter(file_filter)
    current = os.path.expanduser(current)
    folder = current if action == Gtk.FileChooserAction.SELECT_FOLDER else os.path.dirname(current)
    if folder and os.path.isdir(folder):
        dialog.set_current_folder(folder)
    path = dialog.get_filename() if dialog.run() == Gtk.ResponseType.ACCEPT else None
    dialog.destroy()
    return path


# ------------------------------------------------------------ opening things


def show_uri(window, uri):
    """Open a URI with the desktop's handler; failures are ignored."""
    try:
        Gtk.show_uri_on_window(window, uri, Gtk.get_current_event_time())
    except GLib.Error:
        pass


def open_containing_folder(window, path, fallback_dir):
    """Open the folder holding ``path``, or ``fallback_dir`` if it is gone."""
    folder = os.path.dirname(path) if path else ""
    if not os.path.isdir(folder):
        folder = fallback_dir
    show_uri(window, GLib.filename_to_uri(os.path.abspath(folder), None))
