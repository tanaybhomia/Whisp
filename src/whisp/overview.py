import os
import re
import time
from pathlib import Path
from typing import cast, TYPE_CHECKING
import gettext

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib, Pango

from whisp.config import config
from whisp.notes import NoteIndex, match_all_terms

_ = gettext.gettext

MAX_INITIAL_CARDS = 60
LOAD_MORE_BATCH = 40
MAX_SEARCH_CARDS = 80
PREWARM_HYDRATE_BUDGET = 28
HYDRATE_BUFFER_PX = 420.0
DEHYDRATE_FAR_PX = 1100.0
DEHYDRATE_PAGE_THRESHOLD = 40

if TYPE_CHECKING:
    from whisp.window import WhispWindow
    from whisp.editor import NoteEditor


def _clean_body_lines(lines: list[str]) -> list[str]:
    """Strip common markdown markers from non-empty body lines."""
    body_lines = []
    for line in lines:
        clean = line.strip()
        if not clean:
            continue
        clean = re.sub(r"^#+\s*", "", clean)
        clean = re.sub(r"^[-*+]\s+", "", clean)
        clean = re.sub(r"^(\[[ xX]\]|[☐☑])\s*", "", clean)
        clean = re.sub(r"\*\*|__|~~|`", "", clean)
        if clean:
            body_lines.append(clean)
    return body_lines


def _search_terms(query: str) -> list[str]:
    """Return search phrase and non-empty tokens ordered longest-first for highlighting."""
    q = query.strip()
    if not q:
        return []
    terms = [q]
    tokens = [t for t in q.split() if t]
    for tok in tokens:
        if tok.lower() != q.lower():
            terms.append(tok)
    return sorted(dict.fromkeys(terms), key=len, reverse=True)


def highlight_pango_markup(text: str, query: str) -> str:
    """Return Pango-escaped text with case-insensitive query matches highlighted in yellow."""
    q = query.strip()
    if not q or not text:
        return GLib.markup_escape_text(text, -1)

    q_lower = q.lower()
    if q_lower in text.lower():
        pattern = re.compile(re.escape(q), re.IGNORECASE)
    else:
        tokens = [t for t in q.split() if t]
        if not tokens:
            return GLib.markup_escape_text(text, -1)
        pattern = re.compile("|".join(re.escape(t) for t in sorted(tokens, key=len, reverse=True)), re.IGNORECASE)

    parts: list[str] = []
    last_end = 0
    for match in pattern.finditer(text):
        if match.start() > last_end:
            parts.append(GLib.markup_escape_text(text[last_end:match.start()], -1))
        matched_text = GLib.markup_escape_text(match.group(0), -1)
        parts.append(f'<span background="#f5c211" foreground="#000000" weight="bold">{matched_text}</span>')
        last_end = match.end()

    if last_end < len(text):
        parts.append(GLib.markup_escape_text(text[last_end:], -1))
    return "".join(parts)


def extract_note_preview(content: str, max_lines: int = 12, query: str = "") -> tuple[str, str]:
    """Extract clean title and multi-line body preview, centered around query matches when given."""
    if not content.strip():
        return (_("New Note"), "")
    lines = content.strip().split("\n")
    first_line = lines[0].strip()
    title = re.sub(r"^#+\s*", "", first_line).strip() or _("Untitled Note")

    body_lines = _clean_body_lines(lines[1:])
    q = query.strip()
    if q and body_lines:
        terms = _search_terms(q)
        match_idx = None
        match_pos = 0
        for idx, line in enumerate(body_lines):
            lower_line = line.lower()
            for term in terms:
                pos = lower_line.find(term.lower())
                if pos != -1:
                    match_idx = idx
                    match_pos = pos
                    break
            if match_idx is not None:
                break

        if match_idx is not None:
            matched_line = body_lines[match_idx]
            if match_pos > 110:
                snippet_start = max(0, match_pos - 40)
                body_lines = list(body_lines)
                body_lines[match_idx] = "…" + matched_line[snippet_start:].lstrip()
            start_idx = 0
            if match_idx >= max_lines or match_idx > 2:
                start_idx = max(0, match_idx - 1)
            selected = body_lines[start_idx : start_idx + max_lines]
            if start_idx > 0 and selected and not selected[0].startswith("…"):
                selected[0] = "… " + selected[0]
            return title, "\n".join(selected)

    return title, "\n".join(body_lines[:max_lines])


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


def _find_descendants_by_type_name(widget: Gtk.Widget, type_name_part: str) -> list[Gtk.Widget]:
    """Locate all descendant widgets whose GType/Python class name contains type_name_part."""
    matches: list[Gtk.Widget] = []
    if type_name_part in type(widget).__name__:
        matches.append(widget)
    child = widget.get_first_child()
    while child:
        matches.extend(_find_descendants_by_type_name(child, type_name_part))
        child = child.get_next_sibling()
    return matches


def _find_in_overview_chrome(tab_overview: Adw.TabOverview, widget_type: type):
    """Locate a widget of widget_type inside Adw.TabOverview's own UI, skipping user child."""
    user_child = tab_overview.get_child()
    user_bin = user_child.get_parent() if user_child is not None else None
    child = tab_overview.get_first_child()
    while child:
        if child is not user_child and child is not user_bin:
            found = _find_descendant(child, widget_type)
            if found is not None:
                return found
        child = child.get_next_sibling()
    return None


def _find_overview_scrolled_window(tab_overview: Adw.TabOverview) -> Gtk.ScrolledWindow | None:
    """Locate Adw.TabOverview's grid ScrolledWindow inside its internal chrome."""
    user_child = tab_overview.get_child()
    user_bin = user_child.get_parent() if user_child is not None else None
    child = tab_overview.get_first_child()
    while child:
        if child is not user_child and child is not user_bin:
            for sw in _find_descendants_by_type_name(child, "ScrolledWindow"):
                if isinstance(sw, Gtk.ScrolledWindow):
                    inner = sw.get_child()
                    if inner is not None and "AdwTabOverviewScrollable" in type(inner).__name__:
                        return sw
        child = child.get_next_sibling()
    return None


class NoteThumbnail(Gtk.Box):
    """Lightweight paper-styled page rendered inside Adw.TabOverview thumbnails."""

    def __init__(
        self,
        title: str,
        preview: str,
        raw_content: str = "",
        content_provider=None,
        hydrated: bool = True,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("editor-textview")
        self.add_css_class(f"paper-{config.get('paper_theme', 'blank')}")
        self.add_css_class("whisp-note-thumbnail")
        self.set_vexpand(True)
        self.set_hexpand(True)

        self._title = title if hydrated else ""
        self._preview = preview if hydrated else ""
        self._raw_content = raw_content if hydrated else ""
        self._content_provider = content_provider
        self._hydrated = hydrated
        self._query = ""

        self.title_label = Gtk.Label(label=self._title, xalign=0)
        self.title_label.add_css_class("whisp-note-thumbnail-title")
        self.title_label.set_wrap(True)
        self.title_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.title_label.set_lines(2)
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.append(self.title_label)

        self.body_label = Gtk.Label(label=self._preview, xalign=0, yalign=0)
        self.body_label.add_css_class("whisp-note-thumbnail-body")
        self.body_label.set_wrap(True)
        self.body_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.body_label.set_lines(12)
        self.body_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.body_label.set_vexpand(True)
        self.append(self.body_label)

    def _get_raw_content(self) -> str:
        if self._raw_content:
            return self._raw_content
        if self._content_provider is not None:
            return self._content_provider() or ""
        return ""

    def _render_labels(self) -> None:
        if not self._hydrated:
            return
        q = self._query.strip()
        if q:
            raw = self._get_raw_content()
            if raw:
                title, preview = extract_note_preview(raw, query=q)
            else:
                title, preview = self._title, self._preview
            self.title_label.set_markup(highlight_pango_markup(title, q))
            self.body_label.set_markup(highlight_pango_markup(preview, q))
        else:
            self.title_label.set_use_markup(False)
            self.title_label.set_text(self._title)
            self.body_label.set_use_markup(False)
            self.body_label.set_text(self._preview)

    def set_content(self, title: str, preview: str, raw_content: str = "", content_provider=None) -> None:
        self._title = title
        self._preview = preview
        if content_provider is not None:
            self._content_provider = content_provider
        if raw_content:
            self._raw_content = raw_content
        self._hydrated = True
        self._render_labels()

    def dehydrate(self) -> None:
        """Release label text and Pango layout memory for far-offscreen thumbnails."""
        if not self._hydrated and not self._title and not self._preview:
            return
        self._hydrated = False
        self._title = ""
        self._preview = ""
        self._raw_content = ""
        self._query = ""
        self.title_label.set_use_markup(False)
        self.title_label.set_text("")
        self.body_label.set_use_markup(False)
        self.body_label.set_text("")

    def set_search_query(self, query: str) -> bool:
        """Update displayed snippet/highlighting for query; return True if query changed."""
        if query == self._query:
            return False
        self._query = query
        if self._hydrated:
            self._render_labels()
        return True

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
        self._ordered_all: list[tuple[Path, bool]] = []
        self._unloaded_prefix: list[Path] = []
        self._search_injected: set[str] = set()
        self._last_search_query: str = ""
        self._total_note_count: int = 0
        self._draft_page: Adw.TabPage | None = None
        self._populating = False
        self._populated_once = False
        self._creating_tab = False
        self._page_selected_in_overview = False
        self._opened_from_blank = False
        self._search_signals_connected = False
        self._scroll_signals_connected = False
        self._loading_more = False
        self._chrome_customized = False
        self._updating_overview_title = False
        self._overview_title_widget: Adw.WindowTitle | None = None
        self._scroll_timeout_id: int | None = None
        self._focus_timeout_id: int | None = None
        self._search_reset_timeout_id: int | None = None
        self._populate_idle_id: int | None = None
        self._hydration_idle_id: int | None = None

        self.tab_view.connect("page-reordered", self._on_page_reordered)
        self.tab_view.connect("close-page", self._on_close_page)
        self.tab_view.connect("notify::selected-page", self._on_selected_page_changed)
        self.tab_view.connect("notify::n-pages", self._on_n_pages_changed)
        self.tab_overview.connect("create-tab", self._on_create_tab)
        self.tab_overview.connect("notify::open", self._on_overview_open_changed)
        self._ensure_search_listeners()
        self._customize_overview_chrome()

    def _sync_overview_title(self) -> None:
        wt = self._overview_title_widget
        if wt is None or self._updating_overview_title:
            return
        n = max(self.tab_view.get_n_pages(), self._total_note_count)
        desired = _("1 Note") if n == 1 else _("{count} Notes").format(count=n)
        if wt.get_title() != desired:
            self._updating_overview_title = True
            try:
                wt.set_title(desired)
            finally:
                self._updating_overview_title = False

    def _on_n_pages_changed(self, *args) -> None:
        self._sync_overview_title()

    def _customize_overview_chrome(self) -> None:
        """Customize Adw.TabOverview labels/placeholders for notes."""
        btn_content = _find_in_overview_chrome(self.tab_overview, Adw.ButtonContent)
        if isinstance(btn_content, Adw.ButtonContent):
            btn_content.set_label(_("New _Note"))

        entry = _find_in_overview_chrome(self.tab_overview, Gtk.SearchEntry)
        if isinstance(entry, Gtk.SearchEntry):
            entry.set_placeholder_text(_("Search notes"))

        if not self._chrome_customized:
            wt = _find_in_overview_chrome(self.tab_overview, Adw.WindowTitle)
            if isinstance(wt, Adw.WindowTitle):
                self._overview_title_widget = wt
                wt.connect("notify::title", lambda *a: self._sync_overview_title())
                self._chrome_customized = True
        self._sync_overview_title()

    def _ensure_search_listeners(self) -> None:
        if self._search_signals_connected:
            return
        entry = _find_in_overview_chrome(self.tab_overview, Gtk.SearchEntry)
        search_bar = _find_in_overview_chrome(self.tab_overview, Gtk.SearchBar)
        if isinstance(entry, Gtk.SearchEntry):
            entry.connect("search-changed", self._on_overview_search_changed)
            entry.connect("notify::text", self._on_overview_search_changed)
            if isinstance(search_bar, Gtk.SearchBar):
                search_bar.connect("notify::search-mode-enabled", self._on_overview_search_mode_changed)
            self._search_signals_connected = True

    def _ensure_scroll_listeners(self) -> None:
        if self._scroll_signals_connected:
            return
        sw = _find_overview_scrolled_window(self.tab_overview)
        if isinstance(sw, Gtk.ScrolledWindow):
            sw.get_vadjustment().connect("value-changed", self._on_overview_scroll_changed)
            self._scroll_signals_connected = True

    def _on_overview_scroll_changed(self, vadj: Gtk.Adjustment) -> None:
        if not self.tab_overview.get_open():
            return
        if (
            not self._loading_more
            and self._unloaded_prefix
            and vadj.get_value() < 260.0
            and not self._active_search_query().strip()
        ):
            self._load_older_batch()
        self._schedule_viewport_hydration()

    def _active_search_query(self) -> str:
        if not self.tab_overview.get_open():
            return ""
        entry = _find_in_overview_chrome(self.tab_overview, Gtk.SearchEntry)
        return entry.get_text() if isinstance(entry, Gtk.SearchEntry) else ""

    def _on_overview_search_changed(self, entry: Gtk.SearchEntry, *args) -> None:
        query = entry.get_text() if self.tab_overview.get_open() else ""
        if query == self._last_search_query:
            return
        self._last_search_query = query
        if query.strip():
            self._ensure_search_matches_materialized(query)
        else:
            self._trim_search_injected_pages()
        self._apply_search_highlight(query)
        if not query.strip() and self.tab_overview.get_open():
            self._schedule_viewport_hydration()

    def _on_overview_search_mode_changed(self, search_bar: Gtk.SearchBar, *args) -> None:
        if not search_bar.get_search_mode():
            self._last_search_query = ""
            self._apply_search_highlight("")
            self._trim_search_injected_pages()
            if self.tab_overview.get_open():
                self._schedule_viewport_hydration()

    @staticmethod
    def _page_matches_query(page: Adw.TabPage, query: str) -> bool:
        terms = [t.lower().strip() for t in query.split() if t.strip()]
        if not terms:
            return True
        haystack = f"{page.get_title() or ''}\n{page.get_keyword() or ''}".lower()
        return all(t in haystack for t in terms)

    def _apply_search_highlight(self, query: str) -> None:
        q = query.strip()
        for i in range(self.tab_view.get_n_pages()):
            page = self.tab_view.get_nth_page(i)
            if page is self._draft_page:
                continue
            child = page.get_child()
            if not isinstance(child, NoteThumbnail):
                continue
            if not q:
                if child._query:
                    if child.set_search_query(""):
                        page.invalidate_thumbnail()
                continue
            if not self._page_matches_query(page, q):
                continue
            hydrated_now = self._hydrate_page(page, query=query)
            if child.set_search_query(query) or hydrated_now:
                page.invalidate_thumbnail()

    def _cancel_pending_populate(self) -> None:
        if self._populate_idle_id is not None:
            GLib.source_remove(self._populate_idle_id)
            self._populate_idle_id = None

    def _cancel_pending_hydration(self) -> None:
        if self._hydration_idle_id is not None:
            GLib.source_remove(self._hydration_idle_id)
            self._hydration_idle_id = None

    def _cancel_pending_scroll(self) -> None:
        if self._scroll_timeout_id is not None:
            GLib.source_remove(self._scroll_timeout_id)
            self._scroll_timeout_id = None

    def _cancel_pending_focus(self) -> None:
        if self._focus_timeout_id is not None:
            GLib.source_remove(self._focus_timeout_id)
            self._focus_timeout_id = None

    def _cancel_pending_search_reset(self) -> None:
        if self._search_reset_timeout_id is not None:
            GLib.source_remove(self._search_reset_timeout_id)
            self._search_reset_timeout_id = None

    def _reset_search_state(self) -> None:
        self._last_search_query = ""
        self._apply_search_highlight("")
        search_bar = _find_in_overview_chrome(self.tab_overview, Gtk.SearchBar)
        if isinstance(search_bar, Gtk.SearchBar) and search_bar.get_search_mode():
            search_bar.set_search_mode(False)
        entry = _find_in_overview_chrome(self.tab_overview, Gtk.SearchEntry)
        if isinstance(entry, Gtk.SearchEntry) and entry.get_text():
            entry.set_text("")
        self._trim_search_injected_pages()

    def _schedule_search_reset(self) -> None:
        self._cancel_pending_search_reset()

        def reset_after_close() -> bool:
            self._search_reset_timeout_id = None
            if not self.tab_overview.get_open():
                self._reset_search_state()
            return False

        self._search_reset_timeout_id = GLib.timeout_add(320, reset_after_close)

    def _focus_editor_after_transition(self, editor: "NoteEditor | None") -> None:
        if editor is None:
            return
        self._cancel_pending_focus()

        def try_focus() -> bool:
            if not self.tab_overview.get_open():
                current = self.parent_window.get_current_editor()
                find_bar = getattr(self.parent_window, "find_bar", None)
                find_focused = bool(find_bar and find_bar.get_reveal_child() and find_bar.search_entry.has_focus())
                if current == editor and not find_focused:
                    editor.textview.grab_focus()
            return False

        GLib.idle_add(try_focus)

        def after_anim() -> bool:
            self._focus_timeout_id = None
            return try_focus()

        self._focus_timeout_id = GLib.timeout_add(280, after_anim)

    def _scroll_overview_to_active_now(self) -> bool:
        """Synchronously center the active note card inside TabOverview's ScrolledWindow."""
        search_bar = _find_in_overview_chrome(self.tab_overview, Gtk.SearchBar)
        if isinstance(search_bar, Gtk.SearchBar) and search_bar.get_search_mode():
            return True

        sw = _find_overview_scrolled_window(self.tab_overview)
        if not isinstance(sw, Gtk.ScrolledWindow):
            return False
        vadj = sw.get_vadjustment()
        upper = vadj.get_upper()
        page_size = vadj.get_page_size()
        if page_size <= 0 or upper <= 0 or upper <= page_size:
            return False

        max_val = max(0.0, upper - page_size)
        if self._opened_from_blank:
            vadj.set_value(max_val)
            return True

        selected = self.tab_view.get_selected_page()
        if selected is None:
            return False

        for thumb_widget in _find_descendants_by_type_name(sw, "AdwTabThumbnail"):
            try:
                if thumb_widget.get_property("page") == selected:
                    ok, rect = thumb_widget.compute_bounds(sw)
                    if ok and rect.size.height > 0:
                        abs_y = vadj.get_value() + rect.origin.y
                        desired = abs_y + (rect.size.height - page_size) / 2.0
                        vadj.set_value(max(0.0, min(desired, max_val)))
                        return True
                    return False
            except Exception:
                continue
        return False

    def _schedule_scroll_to_active(self) -> None:
        self._cancel_pending_scroll()
        state = {"retries": 0}

        def do_scroll() -> bool:
            self._scroll_timeout_id = None
            if not self.tab_overview.get_open():
                return False
            if self._scroll_overview_to_active_now():
                return False
            if state["retries"] < 4:
                state["retries"] += 1
                self._scroll_timeout_id = GLib.timeout_add(25, do_scroll)
            return False

        self._scroll_timeout_id = GLib.timeout_add(25, do_scroll)

    def _ensure_draft_page(self) -> Adw.TabPage:
        """Return (creating/moving to end if needed) the persistent trailing 'Default' card."""
        if self._draft_page is not None:
            n_pages = self.tab_view.get_n_pages()
            last_idx = max(0, n_pages - 1)
            if n_pages > 0 and self.tab_view.get_nth_page(last_idx) is not self._draft_page:
                self._populating = True
                try:
                    self.tab_view.reorder_page(self._draft_page, last_idx)
                finally:
                    self._populating = False
            return self._draft_page
        self._populating = True
        try:
            thumb = NoteThumbnail("", "")
            page = self.tab_view.append(thumb)
            page.set_title(_("Default"))
            page.set_live_thumbnail(True)
            self._draft_page = page
            return page
        finally:
            self._populating = False

    def sync_selected_editor(self, editor: "NoteEditor | None") -> None:
        """Keep TabView's selected page aligned with the active carousel editor."""
        if self.tab_overview.get_open() or editor is None or not editor.file_path:
            return
        if editor.is_empty():
            target_page = self._ensure_draft_page()
        else:
            target_page = self._path_to_page.get(Path(editor.file_path).name)
        if target_page is not None and self.tab_view.get_selected_page() is not target_page:
            self._populating = True
            try:
                self.tab_view.set_selected_page(target_page)
            finally:
                self._populating = False

    def schedule_populate(self) -> None:
        """Defer initial overview population until after the editor window finishes presenting."""
        self._cancel_pending_populate()

        def run_populate() -> bool:
            self._populate_idle_id = None
            self.populate()
            if hasattr(self.parent_window, "get_current_editor"):
                self.sync_selected_editor(self.parent_window.get_current_editor())
            return False

        self._populate_idle_id = GLib.idle_add(run_populate)

    def _open_editors_map(self) -> dict[str, "NoteEditor"]:
        open_editors: dict[str, "NoteEditor"] = {}
        carousel = getattr(self.parent_window, "carousel", None)
        if carousel is not None:
            for i in range(carousel.get_n_pages()):
                ed = cast("NoteEditor", carousel.get_nth_page(i))
                if ed.file_path:
                    open_editors[Path(ed.file_path).name] = ed
        return open_editors

    def _get_content_for_path(
        self, f: Path | None, open_editors: dict[str, "NoteEditor"] | None = None
    ) -> str | None:
        if f is None:
            return None
        editors = open_editors if open_editors is not None else self._open_editors_map()
        if f.name in editors:
            ed = editors[f.name]
            start, end = ed.buffer.get_bounds()
            content = ed.buffer.get_text(start, end, True)
            return content if content.strip() else None
        entry = self.note_index.load(f)
        if entry is None or entry.get("blank", False):
            return None
        return entry.get("content", "")

    def _make_content_provider(self, f: Path):
        return lambda: self._get_content_for_path(f) or ""

    def _hydrate_page(self, page: Adw.TabPage, query: str = "") -> bool:
        if page is self._draft_page:
            return False
        child = page.get_child()
        if not isinstance(child, NoteThumbnail):
            return False
        changed = False
        if not child._hydrated:
            f = self._page_to_path.get(page)
            content = self._get_content_for_path(f)
            if content is None:
                content = page.get_keyword() or page.get_title() or ""
            title, preview = extract_note_preview(content)
            child.set_content(
                title,
                preview,
                content_provider=self._make_content_provider(f) if f is not None else None,
            )
            if query:
                child.set_search_query(query)
            changed = True
        if not page.get_live_thumbnail():
            page.set_live_thumbnail(True)
            changed = True
        if changed:
            page.invalidate_thumbnail()
        return changed

    def _dehydrate_page(self, page: Adw.TabPage) -> None:
        if page is self._draft_page or page.get_selected():
            return
        child = page.get_child()
        if isinstance(child, NoteThumbnail) and child._hydrated:
            child.dehydrate()
        if page.get_live_thumbnail():
            page.set_live_thumbnail(False)

    def _prewarm_initial_hydration(self, active_page: Adw.TabPage | None) -> None:
        """Hydrate cards likely visible immediately on open (top, bottom, and around active note)."""
        n_pages = self.tab_view.get_n_pages()
        if n_pages == 0:
            return
        if n_pages <= DEHYDRATE_PAGE_THRESHOLD:
            for i in range(n_pages):
                self._hydrate_page(self.tab_view.get_nth_page(i))
            return

        keep_indices: set[int] = set(range(0, min(8, n_pages)))
        keep_indices.update(range(max(0, n_pages - 14), n_pages))
        if active_page is not None:
            for idx in range(n_pages):
                if self.tab_view.get_nth_page(idx) is active_page:
                    keep_indices.update(range(max(0, idx - 6), min(n_pages, idx + 7)))
                    break

        for idx in range(n_pages):
            page = self.tab_view.get_nth_page(idx)
            if idx in keep_indices:
                self._hydrate_page(page)
            else:
                self._dehydrate_page(page)

    def _schedule_viewport_hydration(self) -> None:
        if self._hydration_idle_id is not None:
            return

        def run_sync() -> bool:
            self._hydration_idle_id = None
            self._sync_visible_hydration()
            return False

        self._hydration_idle_id = GLib.idle_add(run_sync)

    def _sync_visible_hydration(self) -> None:
        if not self.tab_overview.get_open():
            return
        sw = _find_overview_scrolled_window(self.tab_overview)
        if not isinstance(sw, Gtk.ScrolledWindow):
            return
        page_size = sw.get_vadjustment().get_page_size()
        if page_size <= 0:
            return
        n_pages = self.tab_view.get_n_pages()
        active_query = self._active_search_query()
        has_query = bool(active_query.strip())

        for thumb_widget in _find_descendants_by_type_name(sw, "AdwTabThumbnail"):
            if not thumb_widget.get_visible():
                continue
            try:
                page = thumb_widget.get_property("page")
            except Exception:
                continue
            if not isinstance(page, Adw.TabPage) or page is self._draft_page:
                continue
            ok, rect = thumb_widget.compute_bounds(sw)
            if not ok or rect.size.height <= 0:
                continue
            top_y = rect.origin.y
            bot_y = rect.origin.y + rect.size.height
            if bot_y >= -HYDRATE_BUFFER_PX and top_y <= page_size + HYDRATE_BUFFER_PX:
                self._hydrate_page(page, query=active_query)
            elif (
                n_pages > DEHYDRATE_PAGE_THRESHOLD
                and not has_query
                and (bot_y < -DEHYDRATE_FAR_PX or top_y > page_size + DEHYDRATE_FAR_PX)
            ):
                self._dehydrate_page(page)

    def _load_older_batch(self) -> None:
        if self._loading_more or not self._unloaded_prefix:
            return
        sw = _find_overview_scrolled_window(self.tab_overview)
        vadj = sw.get_vadjustment() if isinstance(sw, Gtk.ScrolledWindow) else None
        old_upper = vadj.get_upper() if vadj is not None else 0.0
        old_val = vadj.get_value() if vadj is not None else 0.0

        batch = self._unloaded_prefix[-LOAD_MORE_BATCH:]
        self._unloaded_prefix = self._unloaded_prefix[:-LOAD_MORE_BATCH]
        open_editors = self._open_editors_map()
        insert_pos = self.tab_view.get_n_pinned_pages()

        self._loading_more = True
        self._populating = True
        try:
            for f in batch:
                if f.name in self._path_to_page:
                    self._search_injected.discard(f.name)
                    continue
                content = self._get_content_for_path(f, open_editors)
                if content is None:
                    continue
                self._insert_note_page(f, False, content, position=insert_pos, hydrate=False)
                insert_pos += 1
        finally:
            self._populating = False
            self._loading_more = False

        if vadj is not None and old_upper > 0:
            def restore_scroll() -> bool:
                new_upper = vadj.get_upper()
                delta = new_upper - old_upper
                if delta > 0:
                    vadj.set_value(old_val + delta)
                self._sync_visible_hydration()
                return False
            GLib.idle_add(restore_scroll)

    def _ensure_search_matches_materialized(self, query: str) -> None:
        if not self._unloaded_prefix:
            return
        terms = [t.lower().strip() for t in query.split() if t.strip()]
        if not terms:
            return

        selected = self.tab_view.get_selected_page()
        self._populating = True
        try:
            # First prune previously search-injected pages that no longer match the narrowed query
            for name in list(self._search_injected):
                page = self._path_to_page.get(name)
                if page is None:
                    self._search_injected.discard(name)
                    continue
                if page is selected or self._page_matches_query(page, query):
                    continue
                self._path_to_page.pop(name, None)
                self._page_to_path.pop(page, None)
                self.tab_view.close_page(page)
                self._search_injected.discard(name)

            if len(self._search_injected) >= MAX_SEARCH_CARDS:
                return

            open_editors = self._open_editors_map()
            insert_pos = self.tab_view.get_n_pinned_pages()
            for f in self._unloaded_prefix:
                if f.name in self._path_to_page:
                    continue
                if f.name in open_editors:
                    content = self._get_content_for_path(f, open_editors)
                    if not content:
                        continue
                    haystack = content.lower()
                    if not all(t in haystack for t in terms):
                        continue
                else:
                    entry = self.note_index.load(f)
                    if entry is None or entry.get("blank", False):
                        continue
                    if not match_all_terms(entry, terms):
                        continue
                    content = entry.get("content", "")
                self._insert_note_page(f, False, content, position=insert_pos, hydrate=False)
                self._search_injected.add(f.name)
                insert_pos += 1
                if len(self._search_injected) >= MAX_SEARCH_CARDS:
                    break
        finally:
            self._populating = False

    def _trim_search_injected_pages(self) -> None:
        if not self._search_injected:
            return
        unloaded_names = {p.name for p in self._unloaded_prefix}
        selected = self.tab_view.get_selected_page()
        self._populating = True
        try:
            for name in list(self._search_injected):
                if name not in unloaded_names:
                    self._search_injected.discard(name)
                    continue
                page = self._path_to_page.get(name)
                if page is None or page is selected:
                    continue
                self._path_to_page.pop(name, None)
                self._page_to_path.pop(page, None)
                self.tab_view.close_page(page)
                self._search_injected.discard(name)
        finally:
            self._populating = False

    def open_overview(self, search_active: bool = False, initial_search: str | None = None) -> None:
        """Flush pending unsaved buffer, sync thumbnails, and open native Adw.TabOverview."""
        self._ensure_search_listeners()
        self._customize_overview_chrome()
        self._cancel_pending_populate()
        self._cancel_pending_focus()
        self._cancel_pending_search_reset()

        if hasattr(self.parent_window, "find_bar") and self.parent_window.find_bar.get_reveal_child():
            self.parent_window.find_bar.close_find()

        current_editor = self.parent_window.get_current_editor()
        if current_editor is not None and not current_editor.is_empty():
            save_tid = getattr(current_editor, "save_timeout_id", 0)
            if save_tid:
                GLib.source_remove(save_tid)
                current_editor.save_file()

        self.populate()

        active_path = current_editor.file_path if current_editor else None
        self._opened_from_blank = bool(current_editor and current_editor.is_empty())

        if self._opened_from_blank:
            page = self._ensure_draft_page()
        else:
            page = self._path_to_page.get(Path(active_path).name) if active_path is not None else None
            if page is None and active_path is not None:
                ap = Path(active_path)
                content = self._get_content_for_path(ap)
                if content is not None:
                    is_pinned = self.parent_window.metadata.get(ap.name, {}).get("pinned", False)
                    insert_pos = 0 if is_pinned else self.tab_view.get_n_pinned_pages()
                    self._populating = True
                    try:
                        page = self._insert_note_page(ap, is_pinned, content, position=insert_pos, hydrate=True)
                        if ap in self._unloaded_prefix:
                            self._unloaded_prefix.remove(ap)
                    finally:
                        self._populating = False

        if page is not None and self.tab_view.get_selected_page() is not page:
            self._populating = True
            try:
                self.tab_view.set_selected_page(page)
            finally:
                self._populating = False

        self._prewarm_initial_hydration(page)
        self._page_selected_in_overview = False
        self._creating_tab = False

        if hasattr(self.parent_window, "view_stack") and isinstance(self.parent_window.view_stack, Gtk.Stack):
            self.parent_window.view_stack.set_transition_type(Gtk.StackTransitionType.NONE)
            self.parent_window.view_stack.set_visible_child_name("overview_backing")
        elif hasattr(self.parent_window, "carousel") and hasattr(self.parent_window.carousel, "set_visible"):
            self.parent_window.carousel.set_visible(False)

        self.tab_view.set_can_target(True)
        self.tab_view.set_can_focus(True)

        if getattr(self.parent_window, "is_slate_mode", False):
            self.parent_window.toolbar_view.set_reveal_top_bars(True)

        positioned = False
        if not search_active:
            self._reset_search_state()
            positioned = self._scroll_overview_to_active_now()

        self.tab_overview.set_open(True)
        self._ensure_scroll_listeners()

        if search_active:
            self.activate_search(initial_search)
        elif not positioned:
            self._schedule_scroll_to_active()
        self._schedule_viewport_hydration()

    def activate_search(self, initial_search: str | None = None) -> None:
        """Activate Adw.TabOverview's built-in search bar and optionally pre-fill query."""
        self._ensure_search_listeners()
        search_bar = _find_in_overview_chrome(self.tab_overview, Gtk.SearchBar)
        if isinstance(search_bar, Gtk.SearchBar):
            search_bar.set_search_mode(True)
        entry = _find_in_overview_chrome(self.tab_overview, Gtk.SearchEntry)
        if isinstance(entry, Gtk.SearchEntry):
            if initial_search is not None:
                entry.set_text(initial_search)
                entry.set_position(-1)
            q = entry.get_text()
            if q.strip():
                self._ensure_search_matches_materialized(q)
            self._apply_search_highlight(q)
            entry.grab_focus()

    def on_shown(self) -> None:
        self.open_overview(search_active=False)

    def open_search(self, terms: str) -> None:
        """Open TabOverview with search pre-filled."""
        self.open_overview(search_active=True, initial_search=terms)

    def _current_page_spec(self) -> list[tuple[str, bool]] | None:
        """Return [(filename, is_pinned), ...] for real note pages, or None if rebuild is needed."""
        n_pages = self.tab_view.get_n_pages()
        if n_pages == 0:
            return []
        spec: list[tuple[str, bool]] = []
        for i in range(n_pages):
            page = self.tab_view.get_nth_page(i)
            if page is self._draft_page:
                continue
            path = self._page_to_path.get(page)
            if path is None:
                return None
            spec.append((path.name, page.get_pinned()))
        return spec

    def _real_note_pages(self) -> list[Adw.TabPage]:
        pages: list[Adw.TabPage] = []
        for i in range(self.tab_view.get_n_pages()):
            page = self.tab_view.get_nth_page(i)
            if page is not self._draft_page:
                pages.append(page)
        return pages

    def _update_page_in_place(self, page: Adw.TabPage, f: Path, content: str) -> None:
        title, preview = extract_note_preview(content)
        if page.get_title() != title:
            page.set_title(title)
        if page.get_keyword() != content:
            page.set_keyword(content)
        child = page.get_child()
        if isinstance(child, NoteThumbnail):
            if child._hydrated:
                child.set_content(title, preview, content_provider=self._make_content_provider(f))
            else:
                child._content_provider = self._make_content_provider(f)
        self._page_to_path[page] = f
        self._path_to_page[f.name] = page

    def _insert_note_page(
        self,
        f: Path,
        is_pinned: bool,
        content: str,
        position: int | None = None,
        hydrate: bool = True,
    ) -> Adw.TabPage:
        title, preview = extract_note_preview(content)
        thumb = NoteThumbnail(
            title,
            preview,
            content_provider=self._make_content_provider(f),
            hydrated=hydrate,
        )
        if position is None:
            page = self.tab_view.append(thumb)
        else:
            page = self.tab_view.insert(thumb, position)
        page.set_title(title)
        page.set_keyword(content)
        page.set_live_thumbnail(hydrate)
        if is_pinned:
            self.tab_view.set_page_pinned(page, True)

        self._page_to_path[page] = f
        self._path_to_page[f.name] = page
        return page

    def _append_note_page(self, f: Path, is_pinned: bool, content: str, hydrate: bool = True) -> Adw.TabPage:
        return self._insert_note_page(f, is_pinned, content, position=None, hydrate=hydrate)

    def populate(self) -> None:
        """Sync Adw.TabView with pinned and queue-ordered notes, windowing huge libraries."""
        self._cancel_pending_populate()
        self._populating = True
        try:
            pinned_files, queue_files = self._get_ordered_files()
            open_editors = self._open_editors_map()

            valid_paths = pinned_files + queue_files
            self.note_index.prune(valid_paths)

            pinned_entries: list[tuple[Path, bool, str]] = []
            queue_entries: list[tuple[Path, bool, str]] = []
            for is_pinned, group, target_list in (
                (True, pinned_files, pinned_entries),
                (False, queue_files, queue_entries),
            ):
                for f in group:
                    content = self._get_content_for_path(f, open_editors)
                    if content is None:
                        continue
                    target_list.append((f, is_pinned, content))

            all_entries = pinned_entries + queue_entries
            self._ordered_all = [(f, pin) for f, pin, _ in all_entries]
            self._populated_once = True

            if not all_entries:
                self._unloaded_prefix = []
                self._search_injected.clear()
                self._total_note_count = 1
                if self.tab_view.get_n_pages() == 1 and not self._page_to_path:
                    self._sync_overview_title()
                    return
                self._draft_page = None
                while self.tab_view.get_n_pages() > 0:
                    page = self.tab_view.get_nth_page(0)
                    self.tab_view.set_page_pinned(page, False)
                    self.tab_view.close_page(page)
                self._page_to_path.clear()
                self._path_to_page.clear()
                thumb = NoteThumbnail("", "")
                page = self.tab_view.append(thumb)
                page.set_title(_("Default"))
                page.set_live_thumbnail(True)
                self._draft_page = page
                self._sync_overview_title()
                return

            self._total_note_count = len(all_entries) + 1
            if len(queue_entries) > MAX_INITIAL_CARDS:
                prefix_entries = queue_entries[:-MAX_INITIAL_CARDS]
                tail_queue = queue_entries[-MAX_INITIAL_CARDS:]
                self._unloaded_prefix = [f for f, _pin, _c in prefix_entries]
                desired_entries = pinned_entries + tail_queue
            else:
                self._unloaded_prefix = []
                desired_entries = all_entries

            self._search_injected.clear()
            desired_spec = [(f.name, pin) for f, pin, _ in desired_entries]
            current_spec = self._current_page_spec()

            if current_spec == desired_spec:
                self._path_to_page.clear()
                for page, (f, _pin, content) in zip(self._real_note_pages(), desired_entries):
                    self._update_page_in_place(page, f, content)
                self._ensure_draft_page()
                self._sync_overview_title()
                return

            if (
                current_spec is not None
                and len(current_spec) > 0
                and len(desired_entries) == len(current_spec) + 1
                and current_spec == desired_spec[:-1]
                and not desired_entries[-1][1]
            ):
                self._path_to_page.clear()
                for page, (f, _pin, content) in zip(self._real_note_pages(), desired_entries[:-1]):
                    self._update_page_in_place(page, f, content)
                last_f, last_pin, last_content = desired_entries[-1]
                self._append_note_page(last_f, last_pin, last_content, hydrate=True)
                self._ensure_draft_page()
                self._sync_overview_title()
                return

            self._draft_page = None
            while self.tab_view.get_n_pages() > 0:
                page = self.tab_view.get_nth_page(0)
                self.tab_view.set_page_pinned(page, False)
                self.tab_view.close_page(page)

            self._page_to_path.clear()
            self._path_to_page.clear()

            n_desired = len(desired_entries)
            eager_hydrate_all = n_desired <= DEHYDRATE_PAGE_THRESHOLD
            for idx, (f, is_pinned, content) in enumerate(desired_entries):
                hydrate = eager_hydrate_all or idx < 8 or idx >= n_desired - 14
                self._append_note_page(f, is_pinned, content, hydrate=hydrate)
            self._ensure_draft_page()
            self._sync_overview_title()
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
            is_pinned = self.parent_window.metadata.get(fname, {}).get("pinned", False)
            unloaded_idx = next((i for i, p in enumerate(self._unloaded_prefix) if p.name == fname), None)
            if unloaded_idx is not None:
                ap = self._unloaded_prefix.pop(unloaded_idx)
                insert_pos = 0 if is_pinned else self.tab_view.get_n_pinned_pages()
                self._populating = True
                try:
                    self._insert_note_page(ap, is_pinned, content, position=insert_pos, hydrate=True)
                finally:
                    self._populating = False
            elif self._draft_page is not None and not is_pinned:
                dp = self._draft_page
                self._draft_page = None
                self._update_page_in_place(dp, Path(editor.file_path), content)
                self._ensure_draft_page()
            else:
                self.populate()
            return

        title, preview = extract_note_preview(content)
        page.set_title(title)
        page.set_keyword(content)
        child = page.get_child()
        if isinstance(child, NoteThumbnail):
            child.set_content(title, preview, raw_content=content)

    def refresh_paper_themes(self) -> None:
        for i in range(self.tab_view.get_n_pages()):
            child = self.tab_view.get_nth_page(i).get_child()
            if isinstance(child, NoteThumbnail):
                child.apply_paper_theme()

    def _get_ordered_files(self) -> tuple[list[Path], list[Path]]:
        """Return (pinned_files, unpinned_queue_files) including unsaved live editors."""
        notes_dir = config.data_dir
        all_files = list(notes_dir.glob("*.md")) if notes_dir.exists() else []
        seen_names = {f.name for f in all_files}

        carousel = getattr(self.parent_window, "carousel", None)
        if carousel is not None:
            for i in range(carousel.get_n_pages()):
                ed = cast("NoteEditor", carousel.get_nth_page(i))
                if ed.file_path:
                    ed_path = Path(ed.file_path)
                    if ed_path.name not in seen_names and not ed.is_empty():
                        all_files.append(ed_path)
                        seen_names.add(ed_path.name)

        now = time.time()

        def mtime(f: Path) -> float:
            return os.path.getmtime(f) if f.exists() else now

        pinned_files: list[Path] = []
        unpinned_files: list[Path] = []

        for f in all_files:
            if self.parent_window.metadata.get(f.name, {}).get("pinned", False):
                pinned_files.append(f)
            else:
                unpinned_files.append(f)

        pinned_files.sort(key=lambda f: (-mtime(f), f.name))

        custom_order = self.parent_window.metadata.get("note_order", [])
        if custom_order and isinstance(custom_order, list):
            order_dict = {name: idx for idx, name in enumerate(custom_order)}
            unpinned_files.sort(
                key=lambda f: (
                    0 if f.name in order_dict else 1,
                    order_dict.get(f.name, 0),
                    mtime(f),
                    f.name,
                )
            )
        else:
            unpinned_files.sort(key=lambda f: (mtime(f), f.name))

        return pinned_files, unpinned_files

    def _on_selected_page_changed(self, tab_view: Adw.TabView, param) -> None:
        if not self._populating and self.tab_overview.get_open():
            self._page_selected_in_overview = True

    def _on_create_tab(self, tab_overview: Adw.TabOverview) -> Adw.TabPage:
        """Handle the native '+' New Note button by jumping to the persistent Default page."""
        self._creating_tab = True
        return self._ensure_draft_page()

    def _on_overview_open_changed(self, tab_overview: Adw.TabOverview, param) -> None:
        if tab_overview.get_open():
            self._cancel_pending_search_reset()
            return

        self._cancel_pending_scroll()
        self._cancel_pending_hydration()
        selected_page = self.tab_view.get_selected_page()
        selected_path = self._page_to_path.get(selected_page) if selected_page is not None else None

        # Keep search filter & highlights intact during the ~250ms zoom-in transition
        # so Adw.TabOverview zooms out of the isolated searched card location.
        self._schedule_search_reset()

        self.tab_view.set_can_target(False)
        self.tab_view.set_can_focus(False)
        if hasattr(self.parent_window, "view_stack") and isinstance(self.parent_window.view_stack, Gtk.Stack):
            self.parent_window.view_stack.set_transition_type(Gtk.StackTransitionType.NONE)
            self.parent_window.view_stack.set_visible_child_name("editor")
        elif hasattr(self.parent_window, "carousel") and hasattr(self.parent_window.carousel, "set_visible"):
            self.parent_window.carousel.set_visible(True)

        if getattr(self.parent_window, "is_slate_mode", False):
            self.parent_window.toolbar_view.set_reveal_top_bars(False)

        if self._creating_tab or (selected_page is not None and selected_page is self._draft_page):
            self._creating_tab = False
            self.parent_window.on_new_note(animate=False)
            n_pages = self.parent_window.carousel.get_n_pages()
            if n_pages > 0:
                last_ed = cast("NoteEditor", self.parent_window.carousel.get_nth_page(n_pages - 1))
                self.sync_selected_editor(last_ed)
                self._focus_editor_after_transition(last_ed)
            return

        if selected_path is not None and (self._page_selected_in_overview or not self._opened_from_blank):
            target = self.parent_window.open_note_at_match(selected_path, match_term="", animate=False)
            if target is not None:
                self._focus_editor_after_transition(target)
        else:
            editor = self.parent_window.get_current_editor()
            self._focus_editor_after_transition(editor)

    def _on_close_page(self, tab_view: Adw.TabView, page: Adw.TabPage) -> bool:
        """Handle clicking the close button on a card inside Adw.TabOverview."""
        if self._populating:
            tab_view.close_page_finish(page, True)
            return True

        file_path = self._page_to_path.get(page)
        if file_path is None:
            if page is self._draft_page:
                toast_overlay = getattr(self.parent_window, "toast_overlay", None)
                if toast_overlay is not None:
                    toast_overlay.add_toast(Adw.Toast.new(_("Cannot delete the default empty note")))
                tab_view.close_page_finish(page, False)
                return True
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
        self._search_injected.discard(file_path.name)
        self._unloaded_prefix = [p for p in self._unloaded_prefix if p.name != file_path.name]
        self._ordered_all = [(p, pin) for p, pin in self._ordered_all if p.name != file_path.name]
        if self._total_note_count > 0:
            self._total_note_count -= 1
        if hasattr(self.parent_window, "perform_delete_file"):
            self.parent_window.perform_delete_file(file_path)
        tab_view.close_page_finish(page, True)
        self._sync_overview_title()

    def _on_page_reordered(self, tab_view: Adw.TabView, page: Adw.TabPage, position: int) -> None:
        if self._populating:
            return
        self._sync_order_from_tab_view()

    def _sync_order_from_tab_view(self) -> None:
        visible_unpinned: list[str] = []
        for i in range(self.tab_view.get_n_pages()):
            page = self.tab_view.get_nth_page(i)
            if page is self._draft_page or page.get_pinned():
                continue
            path = self._page_to_path.get(page)
            if path is not None:
                visible_unpinned.append(path.name)

        visible_set = set(visible_unpinned)
        ordered_files = [p.name for p in self._unloaded_prefix if p.name not in visible_set] + visible_unpinned

        if self._draft_page is not None:
            n_pages = self.tab_view.get_n_pages()
            last_idx = max(0, n_pages - 1)
            if n_pages > 0 and self.tab_view.get_nth_page(last_idx) is not self._draft_page:
                self._populating = True
                try:
                    self.tab_view.reorder_page(self._draft_page, last_idx)
                finally:
                    self._populating = False

        self.parent_window.metadata["note_order"] = ordered_files
        self.parent_window.save_metadata()
        self.parent_window.reorder_carousel_to_match_notes(ordered_files)
