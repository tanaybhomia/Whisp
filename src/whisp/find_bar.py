import gettext
from typing import TYPE_CHECKING, Any
from gi.repository import Gtk, Gdk, GLib, Adw

from whisp.text_search import find_match_spans, expand_replacements_for_spans

if TYPE_CHECKING:
    from whisp.window import WhispWindow
    from whisp.editor import NoteEditor

_ = gettext.gettext


class FindBar(Gtk.Revealer):
    """Floating adaptive in-note find and replace toolbar inspired by GNOME Text Editor mockups."""

    def __init__(self, parent_window: "WhispWindow"):
        super().__init__()
        self.parent_window = parent_window
        self.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.set_transition_duration(200)
        self.set_reveal_child(False)
        self.set_visible(False)
        self.set_valign(Gtk.Align.END)
        self.set_halign(Gtk.Align.FILL)
        self.connect("notify::child-revealed", self._on_child_revealed_changed)

        self.matches: list[tuple[int, int]] = []
        self.current_index: int = -1
        self._bound_editor: "NoteEditor | None" = None
        self._buffer_changed_id: int = 0
        self._refresh_timeout_id: int = 0
        self._is_compact: bool = False
        self._replace_mode: bool = False
        self._syncing_mode: bool = False

        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        outer.add_css_class("whisp-find-bar")
        outer.set_halign(Gtk.Align.FILL)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(540)
        clamp.set_tightening_threshold(340)
        clamp.set_hexpand(True)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("whisp-find-card")
        card.set_hexpand(True)

        # Row 1: Unified Search pill (entry + count + options button) + [Prev][Next][Close]
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        controls.set_valign(Gtk.Align.CENTER)
        controls.set_hexpand(True)

        search_field = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        search_field.add_css_class("whisp-find-field")
        search_field.set_hexpand(True)
        search_field.set_valign(Gtk.Align.CENTER)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text(_("Search"))
        self.search_entry.set_hexpand(True)
        self.search_entry.add_css_class("whisp-find-entry")
        if hasattr(self.search_entry, "set_search_delay"):
            self.search_entry.set_search_delay(50)
        self.search_entry.connect("search-changed", self.on_search_changed)
        self.search_entry.connect("stop-search", lambda e: self.close_find())

        entry_key_ctrl = Gtk.EventControllerKey.new()
        entry_key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        entry_key_ctrl.connect("key-pressed", self.on_entry_key_pressed)
        self.search_entry.add_controller(entry_key_ctrl)
        search_field.append(self.search_entry)

        self.match_label = Gtk.Label()
        self.match_label.add_css_class("caption")
        self.match_label.add_css_class("dim-label")
        self.match_label.add_css_class("whisp-find-count")
        self.match_label.set_visible(False)
        search_field.append(self.match_label)

        # Options popover: Search/Replace mode + Regular Expressions, Case Sensitive, Whole Word
        options_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        options_box.set_margin_top(6)
        options_box.set_margin_bottom(6)
        options_box.set_margin_start(6)
        options_box.set_margin_end(6)

        self.mode_search_radio = Gtk.CheckButton.new_with_label(_("Search"))
        self.mode_search_radio.set_active(True)
        self.mode_search_radio.connect("toggled", self._on_mode_radio_toggled, False)
        options_box.append(self.mode_search_radio)

        self.mode_replace_radio = Gtk.CheckButton.new_with_label(_("Replace"))
        self.mode_replace_radio.set_group(self.mode_search_radio)
        self.mode_replace_radio.connect("toggled", self._on_mode_radio_toggled, True)
        options_box.append(self.mode_replace_radio)

        options_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        options_sep.set_margin_top(2)
        options_sep.set_margin_bottom(2)
        options_box.append(options_sep)

        self.regex_check = Gtk.CheckButton.new_with_mnemonic(_("Re_gular Expressions"))
        self.regex_check.connect("toggled", self.on_option_toggled)
        options_box.append(self.regex_check)

        self.case_check = Gtk.CheckButton.new_with_mnemonic(_("_Case Sensitive"))
        self.case_check.connect("toggled", self.on_option_toggled)
        options_box.append(self.case_check)

        self.whole_word_check = Gtk.CheckButton.new_with_mnemonic(_("Match Whole _Word Only"))
        self.whole_word_check.connect("toggled", self.on_option_toggled)
        options_box.append(self.whole_word_check)

        self.options_popover = Gtk.Popover()
        self.options_popover.set_child(options_box)
        self.options_popover.add_css_class("menu")

        self.options_btn = Gtk.MenuButton()
        self.options_btn.set_icon_name("emblem-system-symbolic")
        self.options_btn.add_css_class("flat")
        self.options_btn.add_css_class("circular")
        self.options_btn.add_css_class("whisp-find-inline-btn")
        self.options_btn.set_direction(Gtk.ArrowType.UP)
        self.options_btn.set_popover(self.options_popover)
        self.options_btn.set_tooltip_text(_("Search Options"))
        search_field.append(self.options_btn)

        controls.append(search_field)

        self.search_actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.search_actions_box.set_valign(Gtk.Align.CENTER)
        self.search_actions_box.set_halign(Gtk.Align.END)

        search_btns_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        search_btns_inner.set_halign(Gtk.Align.END)
        search_btns_inner.set_hexpand(True)

        self.prev_btn = Gtk.Button.new_from_icon_name("go-up-symbolic")
        self.prev_btn.add_css_class("flat")
        self.prev_btn.add_css_class("circular")
        self.prev_btn.add_css_class("whisp-find-btn")
        self.prev_btn.set_sensitive(False)
        self.prev_btn.set_tooltip_text(_("Previous Match (Shift+Enter)"))
        self.prev_btn.connect("clicked", lambda b: self.find_prev())
        search_btns_inner.append(self.prev_btn)

        self.next_btn = Gtk.Button.new_from_icon_name("go-down-symbolic")
        self.next_btn.add_css_class("flat")
        self.next_btn.add_css_class("circular")
        self.next_btn.add_css_class("whisp-find-btn")
        self.next_btn.set_sensitive(False)
        self.next_btn.set_tooltip_text(_("Next Match (Enter)"))
        self.next_btn.connect("clicked", lambda b: self.find_next())
        search_btns_inner.append(self.next_btn)

        self.close_btn = Gtk.Button.new_from_icon_name("window-close-symbolic")
        self.close_btn.add_css_class("flat")
        self.close_btn.add_css_class("circular")
        self.close_btn.add_css_class("whisp-find-btn")
        self.close_btn.set_tooltip_text(_("Close Search (Esc)"))
        self.close_btn.connect("clicked", lambda b: self.close_find())
        search_btns_inner.append(self.close_btn)

        self.search_actions_box.append(search_btns_inner)
        controls.append(self.search_actions_box)
        card.append(controls)

        # Row 2: Replace entry (+ Replace / Replace All inline on wide screens)
        self.replace_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.replace_row.set_valign(Gtk.Align.CENTER)
        self.replace_row.set_hexpand(True)
        self.replace_row.set_visible(False)

        self.replace_entry = Gtk.Entry()
        self.replace_entry.set_placeholder_text(_("Replace"))
        self.replace_entry.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, "edit-find-replace-symbolic")
        self.replace_entry.set_hexpand(True)
        self.replace_entry.add_css_class("whisp-find-field")
        self.replace_entry.add_css_class("whisp-replace-entry")
        self.replace_entry.connect("activate", lambda e: self.replace_current())
        self.replace_entry.connect("changed", self._on_replace_changed)

        replace_key_ctrl = Gtk.EventControllerKey.new()
        replace_key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        replace_key_ctrl.connect("key-pressed", self.on_replace_key_pressed)
        self.replace_entry.add_controller(replace_key_ctrl)
        self.replace_row.append(self.replace_entry)

        self.replace_actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.replace_actions_box.set_valign(Gtk.Align.CENTER)

        self.replace_btn = Gtk.Button(label=_("Replace"))
        self.replace_btn.add_css_class("whisp-replace-btn")
        self.replace_btn.set_sensitive(False)
        self.replace_btn.set_tooltip_text(_("Replace Current Match (Enter)"))
        self.replace_btn.connect("clicked", lambda b: self.replace_current())
        self.replace_actions_box.append(self.replace_btn)

        self.replace_all_btn = Gtk.Button(label=_("Replace All"))
        self.replace_all_btn.add_css_class("whisp-replace-btn")
        self.replace_all_btn.set_sensitive(False)
        self.replace_all_btn.set_tooltip_text(_("Replace All Matches"))
        self.replace_all_btn.connect("clicked", lambda b: self.replace_all())
        self.replace_actions_box.append(self.replace_all_btn)

        # Wide default: align edges of search and replace fields via horizontal SizeGroup
        self._actions_size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        self._actions_size_group.add_widget(self.search_actions_box)
        self._actions_size_group.add_widget(self.replace_actions_box)
        self.replace_row.append(self.replace_actions_box)

        card.append(self.replace_row)

        # Row 3 (narrow screens only): container for full-width Replace / Replace All buttons
        self.narrow_actions_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.narrow_actions_row.set_hexpand(True)
        self.narrow_actions_row.set_visible(False)
        card.append(self.narrow_actions_row)

        clamp.set_child(card)
        outer.append(clamp)
        self.set_child(outer)

    def _on_mode_radio_toggled(self, btn: Gtk.CheckButton, enable_replace: bool) -> None:
        if self._syncing_mode or not btn.get_active():
            return
        self._set_replace_mode(enable_replace)
        if enable_replace and self.get_reveal_child():
            self.replace_entry.grab_focus()

    def _set_replace_mode(self, replace: bool) -> None:
        self._replace_mode = replace
        self._syncing_mode = True
        try:
            self.mode_replace_radio.set_active(replace)
            self.mode_search_radio.set_active(not replace)
        finally:
            self._syncing_mode = False
        self.replace_row.set_visible(replace)
        self.narrow_actions_row.set_visible(replace and self._is_compact)

    def set_compact_mode(self, compact: bool) -> None:
        """Switch between wide 2-row aligned toolbar and narrow 3-row mobile layout."""
        compact = bool(compact)
        if compact == self._is_compact:
            return
        self._is_compact = compact

        parent = self.replace_actions_box.get_parent()
        if parent is not None:
            parent.remove(self.replace_actions_box)

        if compact:
            self._actions_size_group.remove_widget(self.replace_actions_box)
            self.replace_actions_box.set_homogeneous(True)
            self.replace_actions_box.set_hexpand(True)
            self.replace_btn.set_hexpand(True)
            self.replace_all_btn.set_hexpand(True)
            self.narrow_actions_row.append(self.replace_actions_box)
            self.narrow_actions_row.set_visible(self._replace_mode)
        else:
            self.narrow_actions_row.set_visible(False)
            self.replace_actions_box.set_homogeneous(False)
            self.replace_actions_box.set_hexpand(False)
            self.replace_btn.set_hexpand(False)
            self.replace_all_btn.set_hexpand(False)
            self.replace_row.append(self.replace_actions_box)
            self._actions_size_group.add_widget(self.replace_actions_box)

    def _on_child_revealed_changed(self, *_: Any) -> None:
        if not self.get_reveal_child() and not self.get_child_revealed():
            self.set_visible(False)

    def _get_active_editor(self) -> "NoteEditor | None":
        if hasattr(self.parent_window, "get_current_editor"):
            return self.parent_window.get_current_editor()
        return None

    def _bind_editor(self, editor: "NoteEditor | None") -> None:
        if self._bound_editor is editor:
            return
        self._unbind_editor()
        if editor is not None and hasattr(editor, "buffer"):
            self._bound_editor = editor
            self._buffer_changed_id = editor.buffer.connect("changed", self._on_editor_buffer_changed)

    def _unbind_editor(self) -> None:
        if self._bound_editor is not None and self._buffer_changed_id:
            try:
                self._bound_editor.buffer.disconnect(self._buffer_changed_id)
            except Exception:
                pass
        self._bound_editor = None
        self._buffer_changed_id = 0

    def _on_editor_buffer_changed(self, *_: Any) -> None:
        if not self.get_reveal_child():
            return
        if self._refresh_timeout_id:
            GLib.source_remove(self._refresh_timeout_id)
        self._refresh_timeout_id = GLib.timeout_add(100, self._on_refresh_timeout)

    def _on_refresh_timeout(self) -> bool:
        self._refresh_timeout_id = 0
        self.update_search(jump_to_match=False)
        return False

    def _set_match_controls_sensitive(self, sensitive: bool) -> None:
        self.prev_btn.set_sensitive(sensitive)
        self.next_btn.set_sensitive(sensitive)
        self.replace_btn.set_sensitive(sensitive)
        self.replace_all_btn.set_sensitive(sensitive)

    def _on_replace_changed(self, *_: Any) -> None:
        self.replace_entry.remove_css_class("error")
        self.replace_entry.set_tooltip_text(None)

    def open_find(self, replace: bool = False) -> None:
        """Reveal the bottom find (or find & replace) bar and focus the active entry."""
        was_revealed = self.get_reveal_child()
        editor = self._get_active_editor()
        if editor is not None and hasattr(editor, "buffer"):
            bounds = editor.buffer.get_selection_bounds()
            if bounds:
                sel_text = editor.buffer.get_text(bounds[0], bounds[1], False)
                if sel_text and "\n" not in sel_text and len(sel_text) <= 200:
                    self.search_entry.set_text(sel_text)

        self._set_replace_mode(replace)
        self.set_visible(True)
        self.set_reveal_child(True)
        self._bind_editor(editor)
        self.update_search(jump_to_match=bool(self.search_entry.get_text()))

        if replace and was_revealed and self.search_entry.get_text():
            self.replace_entry.grab_focus()
            if self.replace_entry.get_text():
                self.replace_entry.select_region(0, -1)
        else:
            self.search_entry.grab_focus()
            if self.search_entry.get_text():
                self.search_entry.select_region(0, -1)

    def close_find(self) -> None:
        """Hide the bottom find bar, clear search highlights, and return focus to the editor."""
        if self._refresh_timeout_id:
            GLib.source_remove(self._refresh_timeout_id)
            self._refresh_timeout_id = 0

        old_editor = self._bound_editor or self._get_active_editor()
        self._unbind_editor()
        self.set_reveal_child(False)
        self.matches = []
        self.current_index = -1
        self.search_entry.remove_css_class("error")
        self.search_entry.set_tooltip_text(None)
        self.replace_entry.remove_css_class("error")
        self.replace_entry.set_tooltip_text(None)
        self.match_label.set_visible(False)
        self._set_match_controls_sensitive(False)

        if old_editor is not None and hasattr(old_editor, "set_search_highlight"):
            old_editor.set_search_highlight("")

        active_editor = self._get_active_editor()
        if active_editor is not None and hasattr(active_editor, "set_search_highlight"):
            active_editor.set_search_highlight("")
            if hasattr(active_editor, "textview"):
                active_editor.textview.grab_focus()

    def on_active_editor_changed(self, previous_editor: "NoteEditor | None" = None) -> None:
        """Clear old note highlights and re-apply search when switching carousel pages."""
        if previous_editor is not None and hasattr(previous_editor, "set_search_highlight"):
            previous_editor.set_search_highlight("")
        if not self.get_reveal_child():
            return
        editor = self._get_active_editor()
        self._bind_editor(editor)
        self.update_search(jump_to_match=False)

    def on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        if not self.get_reveal_child():
            return
        self.update_search(jump_to_match=True)

    def on_option_toggled(self, btn: Gtk.CheckButton) -> None:
        if not self.get_reveal_child():
            return
        self.update_search(jump_to_match=True)

    def on_entry_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close_find()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if state & Gdk.ModifierType.SHIFT_MASK:
                self.find_prev()
            else:
                self.find_next()
            return True
        if (state & Gdk.ModifierType.CONTROL_MASK) and keyval in (Gdk.KEY_g, Gdk.KEY_G):
            if state & Gdk.ModifierType.SHIFT_MASK:
                self.find_prev()
            else:
                self.find_next()
            return True
        return False

    def on_replace_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close_find()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.replace_current()
            return True
        if (state & Gdk.ModifierType.CONTROL_MASK) and keyval in (Gdk.KEY_g, Gdk.KEY_G):
            if state & Gdk.ModifierType.SHIFT_MASK:
                self.find_prev()
            else:
                self.find_next()
            return True
        return False

    def update_search(self, jump_to_match: bool = True) -> None:
        """Recompute matches in the active editor and update highlights and status UI."""
        editor = self._get_active_editor()
        query = self.search_entry.get_text()
        regex = self.regex_check.get_active()
        case_sensitive = self.case_check.get_active()
        whole_word = self.whole_word_check.get_active()

        if editor is None or not hasattr(editor, "buffer") or not query:
            self.matches = []
            self.current_index = -1
            self.search_entry.remove_css_class("error")
            self.search_entry.set_tooltip_text(None)
            self.match_label.set_visible(False)
            self._set_match_controls_sensitive(False)
            if editor is not None and hasattr(editor, "set_search_highlight"):
                editor.set_search_highlight("")
            return

        start, end = editor.buffer.get_bounds()
        text = editor.buffer.get_text(start, end, True)
        spans, err = find_match_spans(
            text,
            query,
            regex=regex,
            case_sensitive=case_sensitive,
            whole_word=whole_word,
        )

        if err is not None:
            self.matches = []
            self.current_index = -1
            self.search_entry.add_css_class("error")
            self.search_entry.set_tooltip_text(err)
            self.match_label.set_visible(False)
            self._set_match_controls_sensitive(False)
            editor.set_search_highlight("")
            return

        self.search_entry.remove_css_class("error")
        self.search_entry.set_tooltip_text(None)
        self.matches = spans

        if not spans:
            self.current_index = -1
            self.match_label.set_text(_("No results"))
            self.match_label.set_visible(True)
            self._set_match_controls_sensitive(False)
            editor.set_search_highlight("")
            return

        # Choose the match closest to or after the current cursor position
        insert_iter = editor.buffer.get_iter_at_mark(editor.buffer.get_insert())
        cursor_offset = insert_iter.get_offset()
        chosen = 0
        for idx, (m_start, _m_end) in enumerate(spans):
            if m_start >= cursor_offset:
                chosen = idx
                break
        self.current_index = chosen

        self._apply_active_match(editor, query, regex, case_sensitive, whole_word, scroll=jump_to_match)

    def _apply_active_match(
        self,
        editor: "NoteEditor",
        query: str,
        regex: bool,
        case_sensitive: bool,
        whole_word: bool,
        scroll: bool = True,
    ) -> None:
        if not self.matches or self.current_index < 0 or self.current_index >= len(self.matches):
            return

        active_span = self.matches[self.current_index]
        self.match_label.set_text(f"{self.current_index + 1}/{len(self.matches)}")
        self.match_label.set_visible(True)
        self._set_match_controls_sensitive(True)

        editor.set_search_highlight(
            query,
            regex=regex,
            case_sensitive=case_sensitive,
            whole_word=whole_word,
            active_span=active_span,
        )

        if scroll:
            s_iter = editor.buffer.get_iter_at_offset(active_span[0])
            e_iter = editor.buffer.get_iter_at_offset(active_span[1])
            editor.buffer.select_range(s_iter, e_iter)
            if hasattr(editor, "textview"):
                editor.textview.scroll_to_mark(editor.buffer.get_insert(), 0.15, False, 0.0, 0.0)

    def find_next(self) -> None:
        """Advance to the next match in the active note, wrapping around."""
        editor = self._get_active_editor()
        if editor is None or not self.matches:
            return
        self.current_index = (self.current_index + 1) % len(self.matches)
        self._apply_active_match(
            editor,
            self.search_entry.get_text(),
            self.regex_check.get_active(),
            self.case_check.get_active(),
            self.whole_word_check.get_active(),
            scroll=True,
        )

    def find_prev(self) -> None:
        """Move to the previous match in the active note, wrapping around."""
        editor = self._get_active_editor()
        if editor is None or not self.matches:
            return
        self.current_index = (self.current_index - 1) % len(self.matches)
        self._apply_active_match(
            editor,
            self.search_entry.get_text(),
            self.regex_check.get_active(),
            self.case_check.get_active(),
            self.whole_word_check.get_active(),
            scroll=True,
        )

    def replace_current(self) -> bool:
        """Replace the active match and advance to the next match."""
        editor = self._get_active_editor()
        if editor is None or not self.matches or self.current_index < 0 or self.current_index >= len(self.matches):
            return False

        span = self.matches[self.current_index]
        start, end = editor.buffer.get_bounds()
        text = editor.buffer.get_text(start, end, True)
        expanded, err = expand_replacements_for_spans(
            text,
            [span],
            self.replace_entry.get_text(),
            self.search_entry.get_text(),
            regex=self.regex_check.get_active(),
            case_sensitive=self.case_check.get_active(),
            whole_word=self.whole_word_check.get_active(),
        )
        if err is not None or not expanded:
            self.replace_entry.add_css_class("error")
            self.replace_entry.set_tooltip_text(err)
            return False

        self.replace_entry.remove_css_class("error")
        self.replace_entry.set_tooltip_text(None)
        rep = expanded[0]

        editor.buffer.begin_user_action()
        try:
            s_iter = editor.buffer.get_iter_at_offset(span[0])
            e_iter = editor.buffer.get_iter_at_offset(span[1])
            editor.buffer.delete(s_iter, e_iter)
            ins_iter = editor.buffer.get_iter_at_offset(span[0])
            editor.buffer.insert(ins_iter, rep)
            after_iter = editor.buffer.get_iter_at_offset(span[0] + len(rep))
            editor.buffer.place_cursor(after_iter)
        finally:
            editor.buffer.end_user_action()

        self.update_search(jump_to_match=True)
        return True

    def replace_all(self) -> int:
        """Replace all matches atomically so a single undo reverts the operation."""
        editor = self._get_active_editor()
        if editor is None or not self.matches:
            return 0

        start, end = editor.buffer.get_bounds()
        text = editor.buffer.get_text(start, end, True)
        spans = list(self.matches)
        expanded, err = expand_replacements_for_spans(
            text,
            spans,
            self.replace_entry.get_text(),
            self.search_entry.get_text(),
            regex=self.regex_check.get_active(),
            case_sensitive=self.case_check.get_active(),
            whole_word=self.whole_word_check.get_active(),
        )
        if err is not None:
            self.replace_entry.add_css_class("error")
            self.replace_entry.set_tooltip_text(err)
            return 0

        self.replace_entry.remove_css_class("error")
        self.replace_entry.set_tooltip_text(None)

        editor.buffer.begin_user_action()
        try:
            for (m_start, m_end), rep in reversed(list(zip(spans, expanded))):
                s_iter = editor.buffer.get_iter_at_offset(m_start)
                e_iter = editor.buffer.get_iter_at_offset(m_end)
                editor.buffer.delete(s_iter, e_iter)
                ins_iter = editor.buffer.get_iter_at_offset(m_start)
                editor.buffer.insert(ins_iter, rep)
        finally:
            editor.buffer.end_user_action()

        self.update_search(jump_to_match=False)
        return len(spans)
