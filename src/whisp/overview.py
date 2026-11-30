import os
import re
from pathlib import Path
from typing import cast, TYPE_CHECKING
import gettext

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gdk, GLib, Pango, GObject

from whisp.config import config
from whisp.notes import (
    NoteIndex,
    match_all_terms,
    first_match_offset,
    build_snippet,
)

_ = gettext.gettext

if TYPE_CHECKING:
    from whisp.window import WhispWindow
    from whisp.editor import NoteEditor


def extract_note_preview(content: str) -> tuple[str, str]:
    """Extract clean title and 2-3 line body preview without markdown markers."""
    if not content.strip():
        return (_("New Note"), "")
    lines = content.strip().split("\n")
    first_line = lines[0].strip()
    title = re.sub(r"^#+\s*", "", first_line).strip() or _("Untitled Note")

    body_lines = []
    for line in lines[1:]:
        clean = line.strip()
        if not clean:
            continue
        clean = re.sub(r"^#+\s*", "", clean)
        clean = re.sub(r"^[-*+]\s+", "", clean)
        clean = re.sub(r"^(\[[ xX]\]|[☐☑])\s*", "", clean)
        clean = re.sub(r"\*\*|__|~~|`", "", clean)
        if clean:
            body_lines.append(clean)
        if len(body_lines) >= 3:
            break

    body_preview = "\n".join(body_lines)
    return title, body_preview


def build_highlighted_markup(text: str, search_text: str) -> str:
    """Highlight occurrences of search_text in text using Pango markup."""
    if not search_text or not text:
        return GLib.markup_escape_text(text)

    pattern = re.compile(re.escape(search_text), re.IGNORECASE)
    pos = 0
    pieces = []
    for match in pattern.finditer(text):
        start, end = match.span()
        pieces.append(GLib.markup_escape_text(text[pos:start]))
        pieces.append(
            f'<span background="#f9f06b" color="#000000">{GLib.markup_escape_text(text[start:end])}</span>'
        )
        pos = end
    pieces.append(GLib.markup_escape_text(text[pos:]))
    return "".join(pieces)


class NewNoteCard(Gtk.Box):
    """Card widget representing the '+ New Note' action tile in the grid."""

    def __init__(self, overview: "NotesOverview"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.overview = overview
        self.add_css_class("card")
        self.add_css_class("activatable")
        self.add_css_class("whisp-new-note-card")
        self.set_size_request(130, 115)

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        inner.set_valign(Gtk.Align.CENTER)
        inner.set_halign(Gtk.Align.CENTER)
        inner.set_hexpand(True)
        inner.set_vexpand(True)

        icon = Gtk.Image.new_from_icon_name("list-add-symbolic")
        icon.set_pixel_size(24)
        icon.add_css_class("accent")
        inner.append(icon)

        lbl = Gtk.Label(label=_("New Note"))
        lbl.add_css_class("heading")
        lbl.add_css_class("accent")
        inner.append(lbl)

        # Dynamic shortcut badge (e.g. Ctrl+N)
        shortcuts = config.get("shortcuts", {})
        accels = shortcuts.get("win.new-note", ["<Ctrl>n"]) if isinstance(shortcuts, dict) else ["<Ctrl>n"]
        accel_str = accels[0] if accels else "<Ctrl>n"
        success, key, mods = Gtk.accelerator_parse(accel_str)
        badge_text = Gtk.accelerator_get_label(key, mods) if success and key != 0 else "Ctrl+N"

        self.shortcut_badge = Gtk.Label(label=badge_text)
        self.shortcut_badge.add_css_class("caption")
        self.shortcut_badge.add_css_class("whisp-shortcut-badge")
        inner.append(self.shortcut_badge)

        self.append(inner)


class NoteCard(Gtk.Box):
    """Card widget representing an individual note with title, preview, and drag-and-drop."""

    def __init__(
        self,
        overview: "NotesOverview",
        file_path: Path,
        title: str,
        preview: str,
        is_pinned: bool = False,
        is_active: bool = False,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.overview = overview
        self.file_path = file_path
        self.title_text = title
        self.preview_text = preview
        self.is_pinned = is_pinned
        self.is_active = is_active

        self.add_css_class("card")
        self.add_css_class("activatable")
        self.add_css_class("whisp-note-card")
        if is_pinned:
            self.add_css_class("pinned-note")
        if is_active:
            self.add_css_class("active-note")
        self.set_size_request(130, 115)

        # Header row: Title + Pin icon
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.title_label = Gtk.Label(label=title, xalign=0)
        self.title_label.add_css_class("heading")
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.title_label.set_max_width_chars(14)
        self.title_label.set_hexpand(True)
        header.append(self.title_label)

        self.pin_icon = Gtk.Image.new_from_icon_name("io.github.tanaybhomia.Whisp-pin-symbolic")
        self.pin_icon.set_visible(is_pinned)
        self.pin_icon.set_pixel_size(14)
        self.pin_icon.add_css_class("accent" if is_pinned else "dim-label")
        header.append(self.pin_icon)
        self.append(header)

        # Body snippet preview
        self.body_label = Gtk.Label(label=preview, xalign=0, yalign=0)
        self.body_label.add_css_class("dim-label")
        self.body_label.set_wrap(True)
        self.body_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.body_label.set_lines(3)
        self.body_label.set_max_width_chars(14)
        self.body_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.body_label.set_vexpand(True)
        self.body_label.set_hexpand(True)
        self.append(self.body_label)

        self._setup_dnd()

    def set_content(self, title: str, preview: str, is_pinned: bool, is_active: bool = False):
        self.title_text = title
        self.preview_text = preview
        self.is_pinned = is_pinned
        self.is_active = is_active
        self.title_label.set_text(title)
        self.body_label.set_text(preview)
        self.pin_icon.set_visible(is_pinned)
        if is_pinned:
            self.add_css_class("pinned-note")
            self.pin_icon.remove_css_class("dim-label")
            self.pin_icon.add_css_class("accent")
        else:
            self.remove_css_class("pinned-note")
            self.pin_icon.remove_css_class("accent")
            self.pin_icon.add_css_class("dim-label")
        if is_active:
            self.add_css_class("active-note")
        else:
            self.remove_css_class("active-note")

    def set_highlighted(self, search_text: str, snippet: str | None = None):
        """Update labels with search highlight markup."""
        if not search_text:
            self.title_label.set_text(self.title_text)
            self.body_label.set_text(self.preview_text)
            return

        self.title_label.set_markup(build_highlighted_markup(self.title_text, search_text))
        text_to_show = snippet if snippet is not None else self.preview_text
        self.body_label.set_markup(build_highlighted_markup(text_to_show, search_text))

    def _setup_dnd(self):
        # Pinned cards are locked in the Pinned section and cannot be reordered via drag-and-drop.
        if self.is_pinned:
            return

        # Drag Source
        drag_source = Gtk.DragSource.new()
        drag_source.set_actions(Gdk.DragAction.MOVE)

        def on_prepare(source, x, y):
            if self.overview.is_searching:
                return None
            val = GObject.Value(str, str(self.file_path))
            return Gdk.ContentProvider.new_for_value(val)

        def on_drag_begin(source, drag):
            self.add_css_class("is-dragging")
            try:
                paintable = Gtk.WidgetPaintable.new(self)
                source.set_icon(paintable, 20, 20)
            except Exception:
                pass

        def on_drag_end(source, drag, delete_data):
            self.remove_css_class("is-dragging")

        drag_source.connect("prepare", on_prepare)
        drag_source.connect("drag-begin", on_drag_begin)
        drag_source.connect("drag-end", on_drag_end)
        self.add_controller(drag_source)

        # Drop Target
        drop_target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)

        def on_enter(target, x, y):
            if self.overview.is_searching:
                return Gdk.DragAction(0)
            self.add_css_class("drop-hover")
            return Gdk.DragAction.MOVE

        def on_leave(target):
            self.remove_css_class("drop-hover")

        def on_drop(target, value, x, y):
            self.remove_css_class("drop-hover")
            if self.overview.is_searching or not value:
                return False
            self.overview.on_card_reordered(value, self.file_path)
            return True

        drop_target.connect("enter", on_enter)
        drop_target.connect("leave", on_leave)
        drop_target.connect("drop", on_drop)
        self.add_controller(drop_target)


class NotesOverview(Gtk.Box):
    """Grid Overview view for browsing, filtering, and reordering notes."""

    def __init__(self, parent_window: "WhispWindow", search_entry: Gtk.SearchEntry | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("whisp-overview-view")
        self.parent_window = parent_window
        self.note_index = NoteIndex()
        self.is_searching = False
        self._search_timeout_id = 0

        if search_entry is not None:
            resolved_search_entry = search_entry
        elif hasattr(parent_window, "search_entry") and isinstance(parent_window.search_entry, Gtk.SearchEntry):
            resolved_search_entry = parent_window.search_entry
        else:
            resolved_search_entry = Gtk.SearchEntry()

        self.search_entry: Gtk.SearchEntry = resolved_search_entry
        self.search_entry.connect("search-changed", self.on_search_changed)
        self.search_entry.connect("stop-search", self.on_stop_search)

        # Content stack: Grid view or Empty search status
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(200)
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)
        self.append(self.stack)

        # Grid view inside ScrolledWindow
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.set_propagate_natural_width(False)
        self.scrolled.set_vexpand(True)
        self.scrolled.set_hexpand(True)

        grid_clamp = Adw.Clamp()
        grid_clamp.set_maximum_size(1000)
        grid_clamp.set_tightening_threshold(600)
        grid_clamp.set_margin_top(12)
        grid_clamp.set_margin_bottom(16)
        grid_clamp.set_margin_start(12)
        grid_clamp.set_margin_end(12)

        grid_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        # Pinned section (shown only when pinned notes exist)
        self.pinned_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        pinned_label = Gtk.Label(label=_("Pinned"), xalign=0)
        pinned_label.add_css_class("heading")
        pinned_label.add_css_class("dim-label")
        pinned_label.set_margin_start(4)
        self.pinned_section.append(pinned_label)

        self.pinned_flow_box = self._create_flow_box()
        self.pinned_section.append(self.pinned_flow_box)
        self.pinned_section.set_visible(False)
        grid_container.append(self.pinned_section)

        # Notes section header (shown when pinned section is also visible)
        self.notes_header = Gtk.Label(label=_("Notes"), xalign=0)
        self.notes_header.add_css_class("heading")
        self.notes_header.add_css_class("dim-label")
        self.notes_header.set_margin_start(4)
        self.notes_header.set_margin_top(4)
        self.notes_header.set_visible(False)
        grid_container.append(self.notes_header)

        # Main queue flow box (oldest -> newest, ending with '+ New Note')
        self.flow_box = self._create_flow_box()
        grid_container.append(self.flow_box)

        grid_clamp.set_child(grid_container)
        self.scrolled.set_child(grid_clamp)
        self.stack.add_named(self.scrolled, "grid")

        # Empty search results status page
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("system-search-symbolic")
        self.status_page.set_title(_("No Notes Found"))
        self.status_page.set_description(_("Try searching with different terms"))
        self.stack.add_named(self.status_page, "empty")

        self.stack.set_visible_child_name("grid")

        # Global key controller for Esc, Enter, etc.
        key_ctrl = Gtk.EventControllerKey.new()
        key_ctrl.connect("key-pressed", self.on_key_pressed)
        self.add_controller(key_ctrl)

        self.new_note_card: NewNoteCard | None = None
        self.new_note_child: Gtk.FlowBoxChild | None = None

    def _create_flow_box(self) -> Gtk.FlowBox:
        fb = Gtk.FlowBox()
        fb.set_selection_mode(Gtk.SelectionMode.NONE)
        fb.set_valign(Gtk.Align.START)
        fb.set_halign(Gtk.Align.FILL)
        fb.set_column_spacing(8)
        fb.set_row_spacing(8)
        fb.set_min_children_per_line(1)
        fb.set_max_children_per_line(4)
        fb.set_homogeneous(True)
        fb.connect("child-activated", self.on_child_activated)
        return fb

    def _scroll_to_bottom(self) -> bool:
        vadj = self.scrolled.get_vadjustment()
        if vadj:
            target = max(vadj.get_lower(), vadj.get_upper() - vadj.get_page_size())
            vadj.set_value(target)
        return False

    def _scroll_to_top(self) -> bool:
        vadj = self.scrolled.get_vadjustment()
        if vadj:
            vadj.set_value(vadj.get_lower())
        return False

    def on_shown(self):
        """Called whenever the overview becomes the active view."""
        self.populate()
        self.search_entry.grab_focus()

    def grab_search_focus(self):
        self.search_entry.grab_focus()

    def open_search(self, terms: str):
        """Pre-fill search entry and trigger filtering."""
        self.search_entry.set_text(terms)
        self.search_entry.grab_focus()

    def populate(self):
        """Populate pinned grid and chronological queue ending with '+ New Note'."""
        while child := self.pinned_flow_box.get_first_child():
            self.pinned_flow_box.remove(child)
        while child := self.flow_box.get_first_child():
            self.flow_box.remove(child)

        pinned_files, queue_files = self._get_ordered_files()

        current_editor = self.parent_window.get_current_editor()
        active_path = current_editor.file_path if current_editor else None

        open_editors = {}
        for i in range(self.parent_window.carousel.get_n_pages()):
            ed = cast("NoteEditor", self.parent_window.carousel.get_nth_page(i))
            if ed.file_path:
                open_editors[Path(ed.file_path).name] = ed

        def build_card(f: Path, is_pinned: bool) -> NoteCard | None:
            if f.name in open_editors:
                ed = open_editors[f.name]
                start, end = ed.buffer.get_bounds()
                content = ed.buffer.get_text(start, end, True)
                if not content.strip():
                    return None
                title, preview = extract_note_preview(content)
            else:
                entry = self.note_index.load(f)
                if entry is None or entry.get("blank", False):
                    return None
                title, preview = extract_note_preview(entry.get("content", ""))

            is_active = (active_path is not None and f.name == Path(active_path).name)
            return NoteCard(self, f, title, preview, is_pinned=is_pinned, is_active=is_active)

        pinned_count = 0
        for f in pinned_files:
            card = build_card(f, is_pinned=True)
            if card is not None:
                self.pinned_flow_box.append(card)
                pinned_count += 1

        for f in queue_files:
            card = build_card(f, is_pinned=False)
            if card is not None:
                self.flow_box.append(card)

        # Place '+ New Note' at the end (right of the latest note, matching swipe-right in carousel)
        self.new_note_card = NewNoteCard(self)
        self.flow_box.append(self.new_note_card)
        parent = self.new_note_card.get_parent()
        self.new_note_child = cast(Gtk.FlowBoxChild, parent) if isinstance(parent, Gtk.FlowBoxChild) else None

        self.pinned_section.set_visible(pinned_count > 0)
        self.notes_header.set_visible(pinned_count > 0)

        current_text = self.search_entry.get_text().strip()
        if current_text:
            self._filter_notes(current_text)
        else:
            self.is_searching = False
            self.stack.set_visible_child_name("grid")
            GLib.idle_add(self._scroll_to_bottom)

    def _get_ordered_files(self) -> tuple[list[Path], list[Path]]:
        """Return (pinned_files, unpinned_queue_files) matching left-to-right carousel order."""
        notes_dir = config.data_dir
        all_files = list(notes_dir.glob("*.md")) if notes_dir.exists() else []
        pinned_files: list[Path] = []
        unpinned_files: list[Path] = []

        for f in all_files:
            if self.parent_window.metadata.get(f.name, {}).get("pinned", False):
                pinned_files.append(f)
            else:
                unpinned_files.append(f)

        pinned_files.sort(
            key=lambda f: (-(os.path.getmtime(f) if f.exists() else 0), f.name)
        )

        custom_order = self.parent_window.metadata.get("note_order", [])
        if custom_order and isinstance(custom_order, list):
            order_dict = {name: idx for idx, name in enumerate(custom_order)}
            unpinned_files.sort(
                key=lambda f: (
                    0 if f.name in order_dict else 1,
                    order_dict.get(f.name, 0),
                    os.path.getmtime(f) if f.exists() else 0,
                    f.name,
                )
            )
        else:
            unpinned_files.sort(
                key=lambda f: (os.path.getmtime(f) if f.exists() else 0, f.name)
            )

        return pinned_files, unpinned_files

    def on_search_changed(self, entry: Gtk.SearchEntry):
        if self._search_timeout_id:
            GLib.source_remove(self._search_timeout_id)
        text = entry.get_text()
        self._search_timeout_id = GLib.timeout_add(150, self._on_search_timeout, text)

    def _on_search_timeout(self, text: str) -> bool:
        self._search_timeout_id = 0
        self._filter_notes(text)
        return False

    def on_stop_search(self, entry: Gtk.SearchEntry):
        if entry.get_text():
            entry.set_text("")
        else:
            self.parent_window.switch_to_editor()

    def _reset_flow_box_visibility(self, flow_box: Gtk.FlowBox):
        child = flow_box.get_first_child()
        while child:
            child.set_visible(True)
            if isinstance(child, Gtk.FlowBoxChild):
                widget = child.get_child()
                if isinstance(widget, NoteCard):
                    widget.set_highlighted("")
            child = child.get_next_sibling()

    def _filter_flow_box(self, flow_box: Gtk.FlowBox, query: str, terms: list[str]) -> int:
        match_count = 0
        child = flow_box.get_first_child()
        while child:
            if isinstance(child, Gtk.FlowBoxChild):
                widget = child.get_child()
                if isinstance(widget, NoteCard):
                    entry = self.note_index.load(widget.file_path)
                    if entry and match_all_terms(entry, terms):
                        match_count += 1
                        child.set_visible(True)

                        offset = first_match_offset(entry["content"], entry["low_content"], terms)
                        snippet = build_snippet(entry["content"], query, offset) if offset != -1 else None
                        widget.set_highlighted(query, snippet)
                    else:
                        child.set_visible(False)
            child = child.get_next_sibling()
        return match_count

    def _filter_notes(self, search_text: str):
        query = search_text.strip().lower()
        if not query:
            self.is_searching = False
            if self.new_note_child:
                self.new_note_child.set_visible(True)

            self._reset_flow_box_visibility(self.pinned_flow_box)
            self._reset_flow_box_visibility(self.flow_box)

            has_pinned = self.pinned_flow_box.get_first_child() is not None
            self.pinned_section.set_visible(has_pinned)
            self.notes_header.set_visible(has_pinned)
            self.stack.set_visible_child_name("grid")
            GLib.idle_add(self._scroll_to_bottom)
            return

        self.is_searching = True
        if self.new_note_child:
            self.new_note_child.set_visible(False)

        terms = query.split()
        pinned_matches = self._filter_flow_box(self.pinned_flow_box, query, terms)
        queue_matches = self._filter_flow_box(self.flow_box, query, terms)

        self.pinned_section.set_visible(pinned_matches > 0)
        self.notes_header.set_visible(pinned_matches > 0 and queue_matches > 0)

        if pinned_matches + queue_matches == 0:
            self.stack.set_visible_child_name("empty")
        else:
            self.stack.set_visible_child_name("grid")
            GLib.idle_add(self._scroll_to_top)

    def on_child_activated(self, flow_box: Gtk.FlowBox, child: Gtk.FlowBoxChild):
        widget = child.get_child()
        if isinstance(widget, NewNoteCard):
            self.parent_window.on_new_note()
            self.parent_window.switch_to_editor()
        elif isinstance(widget, NoteCard):
            search_term = self.search_entry.get_text().strip()
            self.parent_window.open_note_at_match(widget.file_path, match_term=search_term)
            self.parent_window.switch_to_editor()

    def on_card_reordered(self, source_path_str: str, target_path: Path):
        source_path = Path(source_path_str)
        if source_path == target_path:
            return

        source_child: Gtk.FlowBoxChild | None = None
        target_child: Gtk.FlowBoxChild | None = None

        child = self.flow_box.get_first_child()
        while child:
            if isinstance(child, Gtk.FlowBoxChild):
                w = child.get_child()
                if isinstance(w, NoteCard):
                    if w.file_path == source_path:
                        source_child = child
                    elif w.file_path == target_path:
                        target_child = child
            child = child.get_next_sibling()

        if source_child is None or target_child is None:
            return

        target_idx = target_child.get_index()
        self.flow_box.remove(source_child)
        self.flow_box.insert(source_child, target_idx)

        self._sync_order_from_flowbox()

    def _sync_order_from_flowbox(self):
        ordered_files = []
        child = self.flow_box.get_first_child()
        while child:
            if isinstance(child, Gtk.FlowBoxChild):
                w = child.get_child()
                if isinstance(w, NoteCard):
                    ordered_files.append(w.file_path.name)
            child = child.get_next_sibling()

        self.parent_window.metadata["note_order"] = ordered_files
        self.parent_window.save_metadata()
        self.parent_window.reorder_carousel_to_match_notes(ordered_files)

    def get_first_visible_note_card(self) -> NoteCard | None:
        for flow_box in (self.pinned_flow_box, self.flow_box):
            child = flow_box.get_first_child()
            while child:
                if child.get_visible() and isinstance(child, Gtk.FlowBoxChild):
                    w = child.get_child()
                    if isinstance(w, NoteCard):
                        return w
                child = child.get_next_sibling()
        return None

    def on_key_pressed(self, controller: Gtk.EventControllerKey, keyval: int, keycode: int, state: Gdk.ModifierType) -> bool:
        if keyval == Gdk.KEY_Escape:
            if self.search_entry.get_text():
                self.search_entry.set_text("")
            else:
                self.parent_window.switch_to_editor()
            return True

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.search_entry.has_focus():
                first_card = self.get_first_visible_note_card()
                if first_card:
                    self.parent_window.open_note_at_match(
                        first_card.file_path, match_term=self.search_entry.get_text().strip()
                    )
                    self.parent_window.switch_to_editor()
                    return True

        return False
