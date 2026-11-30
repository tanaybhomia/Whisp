import os
import re
from pathlib import Path
from typing import cast, TYPE_CHECKING
import gettext

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib, Pango

from whisp.config import config
from whisp.notes import NoteIndex

_ = gettext.gettext

if TYPE_CHECKING:
    from whisp.window import WhispWindow
    from whisp.editor import NoteEditor


def extract_note_preview(content: str, max_lines: int = 12) -> tuple[str, str]:
    """Extract clean title and multi-line body preview without markdown markers."""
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
        if len(body_lines) >= max_lines:
            break

    return title, "\n".join(body_lines)


def _find_descendant(widget: Gtk.Widget, widget_type: type):
    """Locate the first descendant widget of widget_type inside widget."""
    if isinstance(widget, widget_type):
        return widget
    child = widget.get_first_child()
    while child:
        found = _find_descendant(child, widget_type)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


class NoteThumbnail(Gtk.Box):
    """Lightweight paper-styled page rendered inside Adw.TabOverview thumbnails."""

    def __init__(self, title: str, preview: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("editor-textview")
        self.add_css_class(f"paper-{config.get('paper_theme', 'blank')}")
        self.add_css_class("whisp-note-thumbnail")
        self.set_vexpand(True)
        self.set_hexpand(True)

        self.title_label = Gtk.Label(label=title, xalign=0)
        self.title_label.add_css_class("whisp-note-thumbnail-title")
        self.title_label.set_wrap(True)
        self.title_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.title_label.set_lines(2)
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.append(self.title_label)

        self.body_label = Gtk.Label(label=preview, xalign=0, yalign=0)
        self.body_label.add_css_class("whisp-note-thumbnail-body")
        self.body_label.set_wrap(True)
        self.body_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.body_label.set_lines(12)
        self.body_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.body_label.set_vexpand(True)
        self.append(self.body_label)

    def set_content(self, title: str, preview: str) -> None:
        self.title_label.set_text(title)
        self.body_label.set_text(preview)

    def apply_paper_theme(self) -> None:
        for theme in ("blank", "dotted", "grid"):
            self.remove_css_class(f"paper-{theme}")
        self.add_css_class(f"paper-{config.get('paper_theme', 'blank')}")


class NotesOverview:
    """Manages Whisp's Adw.TabView and Adw.TabOverview integration."""

    def __init__(self, parent_window: "WhispWindow", tab_overview: Adw.TabOverview | None = None):
        self.parent_window = parent_window
        self.note_index = NoteIndex()
        self.tab_view = Adw.TabView()
        self.tab_overview = tab_overview if tab_overview is not None else Adw.TabOverview()
        self.tab_overview.set_view(self.tab_view)
        self.tab_overview.set_enable_search(True)
        self.tab_overview.set_enable_new_tab(True)

        self._page_to_path: dict[Adw.TabPage, Path] = {}
        self._path_to_page: dict[str, Adw.TabPage] = {}
        self._populating = False
        self._creating_tab = False
        self._page_selected_in_overview = False
        self._opened_from_blank = False

        self.tab_view.connect("page-reordered", self._on_page_reordered)
        self.tab_view.connect("close-page", self._on_close_page)
        self.tab_view.connect("notify::selected-page", self._on_selected_page_changed)
        self.tab_overview.connect("create-tab", self._on_create_tab)
        self.tab_overview.connect("notify::open", self._on_overview_open_changed)

    def open_overview(self, search_active: bool = False, initial_search: str | None = None) -> None:
        """Populate thumbnails, switch backing stack, and open native Adw.TabOverview."""
        if hasattr(self.parent_window, "find_bar") and self.parent_window.find_bar.get_reveal_child():
            self.parent_window.find_bar.close_find()

        self.populate()

        current_editor = self.parent_window.get_current_editor()
        active_path = current_editor.file_path if current_editor else None
        self._opened_from_blank = bool(current_editor and current_editor.is_empty())

        if active_path is not None and not self._opened_from_blank:
            page = self._path_to_page.get(Path(active_path).name)
            if page is not None:
                self._populating = True
                try:
                    self.tab_view.set_selected_page(page)
                finally:
                    self._populating = False

        self._page_selected_in_overview = False
        self._creating_tab = False

        if hasattr(self.parent_window, "view_stack"):
            self.parent_window.view_stack.set_transition_type(Gtk.StackTransitionType.NONE)
            self.parent_window.view_stack.set_visible_child_name("overview_backing")

        if getattr(self.parent_window, "is_slate_mode", False):
            self.parent_window.toolbar_view.set_reveal_top_bars(True)

        self.tab_overview.set_open(True)

        if search_active:
            self.activate_search(initial_search)

    def activate_search(self, initial_search: str | None = None) -> None:
        """Activate Adw.TabOverview's built-in search bar and optionally pre-fill query."""
        search_bar = _find_descendant(self.tab_overview, Gtk.SearchBar)
        if isinstance(search_bar, Gtk.SearchBar):
            search_bar.set_search_mode(True)
        entry = _find_descendant(self.tab_overview, Gtk.SearchEntry)
        if isinstance(entry, Gtk.SearchEntry):
            if initial_search is not None:
                entry.set_text(initial_search)
                entry.set_position(-1)
            entry.grab_focus()

    def on_shown(self) -> None:
        self.open_overview(search_active=False)

    def open_search(self, terms: str) -> None:
        """Open TabOverview with search pre-filled."""
        self.open_overview(search_active=True, initial_search=terms)

    def populate(self) -> None:
        """Sync Adw.TabView with pinned and queue-ordered notes from disk & live buffers."""
        self._populating = True
        try:
            while self.tab_view.get_n_pages() > 0:
                page = self.tab_view.get_nth_page(0)
                self.tab_view.set_page_pinned(page, False)
                self.tab_view.close_page(page)

            self._page_to_path.clear()
            self._path_to_page.clear()

            pinned_files, queue_files = self._get_ordered_files()

            open_editors: dict[str, "NoteEditor"] = {}
            carousel = getattr(self.parent_window, "carousel", None)
            if carousel is not None:
                for i in range(carousel.get_n_pages()):
                    ed = cast("NoteEditor", carousel.get_nth_page(i))
                    if ed.file_path:
                        open_editors[Path(ed.file_path).name] = ed

            def add_note_page(f: Path, is_pinned: bool) -> None:
                if f.name in open_editors:
                    ed = open_editors[f.name]
                    start, end = ed.buffer.get_bounds()
                    content = ed.buffer.get_text(start, end, True)
                    if not content.strip():
                        return
                else:
                    entry = self.note_index.load(f)
                    if entry is None or entry.get("blank", False):
                        return
                    content = entry.get("content", "")

                title, preview = extract_note_preview(content)
                thumb = NoteThumbnail(title, preview)
                page = self.tab_view.append(thumb)
                page.set_title(title)
                page.set_keyword(content)
                page.set_live_thumbnail(True)
                if is_pinned:
                    self.tab_view.set_page_pinned(page, True)

                self._page_to_path[page] = f
                self._path_to_page[f.name] = page

            for f in pinned_files:
                add_note_page(f, is_pinned=True)
            for f in queue_files:
                add_note_page(f, is_pinned=False)

            if self.tab_view.get_n_pages() == 0:
                thumb = NoteThumbnail(_("New Note"), "")
                page = self.tab_view.append(thumb)
                page.set_title(_("New Note"))
                page.set_live_thumbnail(True)
        finally:
            self._populating = False

    def update_editor_page(self, editor: "NoteEditor") -> None:
        """Fast O(1) update of an open note's TabPage title, keyword, and thumbnail."""
        if not editor.file_path or self.tab_overview.get_open():
            return
        fname = Path(editor.file_path).name
        start, end = editor.buffer.get_bounds()
        content = editor.buffer.get_text(start, end, True)
        is_blank = not content.strip()
        page = self._path_to_page.get(fname)

        if is_blank:
            if page is not None:
                self.populate()
            return

        if page is None:
            self.populate()
            return

        title, preview = extract_note_preview(content)
        page.set_title(title)
        page.set_keyword(content)
        child = page.get_child()
        if isinstance(child, NoteThumbnail):
            child.set_content(title, preview)

    def refresh_paper_themes(self) -> None:
        for i in range(self.tab_view.get_n_pages()):
            child = self.tab_view.get_nth_page(i).get_child()
            if isinstance(child, NoteThumbnail):
                child.apply_paper_theme()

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

    def _on_selected_page_changed(self, tab_view: Adw.TabView, param) -> None:
        if not self._populating and self.tab_overview.get_open():
            self._page_selected_in_overview = True

    def _on_create_tab(self, tab_overview: Adw.TabOverview) -> Adw.TabPage:
        """Handle the native '+' New Tab button in Adw.TabOverview."""
        self._creating_tab = True
        self._populating = True
        try:
            thumb = NoteThumbnail(_("New Note"), "")
            page = self.tab_view.append(thumb)
            page.set_title(_("New Note"))
            page.set_live_thumbnail(True)
            return page
        finally:
            self._populating = False

    def _on_overview_open_changed(self, tab_overview: Adw.TabOverview, param) -> None:
        if tab_overview.get_open():
            return

        selected_page = self.tab_view.get_selected_page()
        selected_path = self._page_to_path.get(selected_page) if selected_page is not None else None

        if hasattr(self.parent_window, "view_stack"):
            self.parent_window.view_stack.set_visible_child_name("editor")

        if getattr(self.parent_window, "is_slate_mode", False):
            self.parent_window.toolbar_view.set_reveal_top_bars(False)

        if self._creating_tab:
            self._creating_tab = False
            # Remove the temporary placeholder page so TabButton count stays accurate
            if selected_page is not None and selected_page not in self._page_to_path:
                self._populating = True
                try:
                    self.tab_view.close_page(selected_page)
                finally:
                    self._populating = False
            self.parent_window.on_new_note()
            n_pages = self.parent_window.carousel.get_n_pages()
            if n_pages > 0:
                last_ed = cast("NoteEditor", self.parent_window.carousel.get_nth_page(n_pages - 1))
                GLib.idle_add(lambda: [last_ed.textview.grab_focus(), False][-1])
            return

        if selected_path is not None and (self._page_selected_in_overview or not self._opened_from_blank):
            self.parent_window.open_note_at_match(selected_path, match_term="")
        else:
            editor = self.parent_window.get_current_editor()
            if editor is not None:
                GLib.idle_add(lambda: [editor.textview.grab_focus(), False][-1])

    def _on_close_page(self, tab_view: Adw.TabView, page: Adw.TabPage) -> bool:
        """Handle clicking the close button on a card inside Adw.TabOverview."""
        if self._populating:
            tab_view.close_page_finish(page, True)
            return True

        file_path = self._page_to_path.get(page)
        if file_path is None:
            tab_view.close_page_finish(page, True)
            return True

        if not config.get("confirm_delete", True):
            self._finish_delete_page(tab_view, page, file_path)
            return True

        title = page.get_title() or _("Untitled Note")
        dialog = Adw.AlertDialog(
            heading=_("Delete Note?"),
            body=_("“{title}” will be moved to the trash. You can undo this with Ctrl+Shift+T.").format(title=title),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(d, response):
            if response == "delete":
                self._finish_delete_page(tab_view, page, file_path)
            else:
                tab_view.close_page_finish(page, False)

        dialog.connect("response", on_response)
        dialog.present(self.parent_window)
        return True

    def _finish_delete_page(self, tab_view: Adw.TabView, page: Adw.TabPage, file_path: Path) -> None:
        self._page_to_path.pop(page, None)
        self._path_to_page.pop(file_path.name, None)
        if hasattr(self.parent_window, "perform_delete_file"):
            self.parent_window.perform_delete_file(file_path)
        tab_view.close_page_finish(page, True)

    def _on_page_reordered(self, tab_view: Adw.TabView, page: Adw.TabPage, position: int) -> None:
        if self._populating:
            return
        self._sync_order_from_tab_view()

    def _sync_order_from_tab_view(self) -> None:
        ordered_files: list[str] = []
        for i in range(self.tab_view.get_n_pages()):
            page = self.tab_view.get_nth_page(i)
            if page.get_pinned():
                continue
            path = self._page_to_path.get(page)
            if path is not None:
                ordered_files.append(path.name)

        self.parent_window.metadata["note_order"] = ordered_files
        self.parent_window.save_metadata()
        self.parent_window.reorder_carousel_to_match_notes(ordered_files)
