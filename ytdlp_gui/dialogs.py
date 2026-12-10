"""Modal dialogs for metadata: the video preview and the playlist picker."""

from dataclasses import dataclass

from gi.repository import GLib, Gtk

from .info import PlaylistItem
from .widgets import Column, dim, object_list, scrolled, show_uri


def _content(dialog, border, spacing):
    content = dialog.get_content_area()
    content.set_border_width(border)
    content.set_spacing(spacing)
    return content


def _heading(markup):
    label = Gtk.Label()
    label.set_markup(markup)
    label.set_xalign(0)
    label.set_line_wrap(True)
    return label


def show_preview(parent, info):
    """Show a ``VideoInfo`` in a modal dialog."""
    dialog = Gtk.Dialog(title="Video info", transient_for=parent, modal=True)
    dialog.set_default_size(480, -1)
    dialog.add_button(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
    dialog.set_default_response(Gtk.ResponseType.CLOSE)
    content = _content(dialog, 12, 10)

    title = _heading(
        "<big><b>%s</b></big>" % GLib.markup_escape_text(info.title or "(untitled)")
    )
    title.set_selectable(True)
    content.pack_start(title, False, False, 0)

    details = Gtk.Grid(column_spacing=10, row_spacing=4)
    for row, (key, value) in enumerate(info.details()):
        key_label = dim(Gtk.Label(label=f"{key}:", xalign=0))
        key_label.set_size_request(80, -1)
        value_label = Gtk.Label(label=value, xalign=0)
        value_label.set_selectable(True)
        value_label.set_line_wrap(True)
        details.attach(key_label, 0, row, 1, 1)
        details.attach(value_label, 1, row, 1, 1)
    content.pack_start(details, False, False, 0)

    if info.thumbnail:
        link = Gtk.Label(xalign=0)
        link.set_markup(
            '<a href="%s">View thumbnail</a>' % GLib.markup_escape_text(info.thumbnail)
        )

        def on_link(_label, uri):
            show_uri(dialog, uri)
            return True

        link.connect("activate-link", on_link)
        content.pack_start(link, False, False, 0)

    dialog.show_all()
    dialog.run()
    dialog.destroy()


@dataclass(eq=False)
class _Pick:
    item: PlaylistItem
    selected: bool = True


def choose_playlist_items(parent, title, items):
    """Let the user tick playlist items; return the chosen ``PlaylistItem``s."""
    picks = [_Pick(item) for item in items]
    store, view = object_list(
        [
            Column("Title", lambda p: p.item.title),
            Column("Channel", lambda p: p.item.channel, width=160),
            Column("Duration", lambda p: p.item.duration, width=80),
        ],
        numbered=True,
    )
    for pick in picks:
        store.append([pick])

    dialog = Gtk.Dialog(title="Select playlist items", transient_for=parent, modal=True)
    dialog.set_default_size(820, 540)
    dialog.add_button(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL)
    add_btn = dialog.add_button("Add Selected", Gtk.ResponseType.ACCEPT)
    add_btn.get_style_context().add_class("suggested-action")
    dialog.set_default_response(Gtk.ResponseType.ACCEPT)

    def refresh():
        add_btn.set_sensitive(any(pick.selected for pick in picks))
        view.queue_draw()

    toggle = Gtk.CellRendererToggle()
    toggle_column = Gtk.TreeViewColumn("", toggle)
    toggle_column.set_fixed_width(34)
    toggle_column.set_cell_data_func(
        toggle,
        lambda _c, cell, model, it, _d: cell.set_property("active", model[it][0].selected),
    )
    view.insert_column(toggle_column, 0)

    def on_toggle(_renderer, path):
        pick = store[path][0]
        pick.selected = not pick.selected
        refresh()

    def set_all(value):
        for pick in picks:
            pick.selected = value
        refresh()

    toggle.connect("toggled", on_toggle)

    select_all = Gtk.Button(label="Select All")
    select_none = Gtk.Button(label="Select None")
    select_all.connect("clicked", lambda _b: set_all(True))
    select_none.connect("clicked", lambda _b: set_all(False))
    utility = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    utility.pack_start(select_all, False, False, 0)
    utility.pack_start(select_none, False, False, 0)

    content = _content(dialog, 10, 8)
    content.pack_start(
        _heading("<b>%s</b>" % GLib.markup_escape_text(title)), False, False, 0
    )
    content.pack_start(
        dim(
            Gtk.Label(
                label=f"{len(items)} item(s). Uncheck anything you do not want.",
                xalign=0,
            )
        ),
        False,
        False,
        0,
    )
    content.pack_start(utility, False, False, 0)
    content.pack_start(scrolled(view), True, True, 0)

    refresh()
    dialog.show_all()
    accepted = dialog.run() == Gtk.ResponseType.ACCEPT
    dialog.destroy()
    return [pick.item for pick in picks if pick.selected] if accepted else []
