from datetime import datetime
import math
import re
import uuid
import gettext
import locale
from pathlib import Path
import weakref
import gi
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, GLib, Gdk, Adw, Graphene, Pango, PangoCairo, Gio
import threading

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from whisp.window import WhispWindow

from whisp.attachments import attachments_markdown, file_uri_exists, file_uri_name, is_file_uri
from whisp.code_highlighter import (
    find_code_note_header,
    find_fenced_code_blocks,
    format_language_label,
)
from whisp.config import config
from whisp.highlighter import MarkdownHighlighter, get_system_accent_colors
from whisp.text_search import body_match_offsets
from whisp.stats import tracker
from whisp.reminders import (
    reminder_manager,
    parse_reminder_line,
    is_reminder_draft_line,
    format_due_datetime,
)
from whisp.editor_helpers import EditorListMixin, EditorExpansionsMixin, EditorPasteMixin, extract_text_from_image, HAS_OCR

try:
    locale.setlocale(locale.LC_ALL, '')
except locale.Error:
    pass

_ = gettext.gettext

class AutocompleteRow(Gtk.ListBoxRow):
    cmd_match: str = ""

class NoteEditor(Gtk.Overlay, EditorListMixin, EditorPasteMixin, EditorExpansionsMixin):
    window: "WhispWindow | None"

    def __init__(self, file_path=None, on_title_changed=None):
        super().__init__()
        self.window = None
        self.set_hexpand(True)
        self.set_vexpand(True)
        
        self.file_path = Path(file_path) if file_path else config.data_dir / f"{uuid.uuid4().hex}.md"
        self.on_title_changed = on_title_changed
        
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.set_propagate_natural_width(False)
        self.set_child(self.scrolled)
        
        self.textview = Gtk.TextView()
        self.textview.add_css_class("editor-textview")
        self.textview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.textview.set_left_margin(32)
        self.textview.set_right_margin(32)
        self.textview.set_top_margin(32)
        self.textview.set_bottom_margin(60) # Modest overscroll padding
        self.textview.add_css_class(f"paper-{config.get('paper_theme', 'blank')}")
        self.textview.set_has_tooltip(True)
        self.textview.connect("query-tooltip", self.on_query_reminder_tooltip)
        self.scrolled.set_child(self.textview)

        self.divider_layer = Gtk.DrawingArea()
        self.divider_layer.set_can_target(False)
        self.divider_layer.set_draw_func(self.draw_dividers)
        self.add_overlay(self.divider_layer)
        self.scrolled.get_vadjustment().connect(
            "value-changed", lambda adjustment: self.divider_layer.queue_draw()
        )

        self.buffer = self.textview.get_buffer()
        self.reminder_manager = reminder_manager
        self._reminder_sync_timeout_id = 0
        self._updating_reminder_strike = False
        self._code_copy_rects = []
        self._copied_code_span = None
        self._copy_reset_timeout_id = 0
        self._hovering_copy_rect = None
        self._expanded_link_marks = []
        self.last_toast_message = None
        self.highlighter = MarkdownHighlighter(self.buffer, editor=self)
        self._connect_style_manager()

        self.load_file()

        self.buffer.connect("changed", self.on_buffer_changed)
        self.save_timeout_id = 0

        # Re-tag search highlight for the new viewport on scroll.
        self.search_scroll_timeout_id = 0
        self.scrolled.get_vadjustment().connect("value-changed", self.on_editor_scrolled)
        
        # Use ShortcutController for capture-phase keys to avoid breaking IMContext
        self.shortcut_ctrl = Gtk.ShortcutController()
        self.shortcut_ctrl.set_scope(Gtk.ShortcutScope.LOCAL)
        self.textview.add_controller(self.shortcut_ctrl)

        def add_sc(keyval, mods, cb):
            trigger = Gtk.KeyvalTrigger.new(keyval, mods)
            action = Gtk.CallbackAction.new(cb)
            shortcut = Gtk.Shortcut.new(trigger, action)
            self.shortcut_ctrl.add_shortcut(shortcut)
            
        def on_backspace(w, a):
            if not self.buffer.get_has_selection():
                insert_mark = self.buffer.get_insert()
                cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
                line_start = cursor_iter.copy()
                line_start.set_line_offset(0)
                line_end = cursor_iter.copy()
                line_end.forward_to_line_end()
                
                text_before = self.buffer.get_text(line_start, cursor_iter, False)
                full_line = self.buffer.get_text(line_start, line_end, False)
                
                if self.is_list_note():
                    if re.match(r'^\s*[☐☑]\s*$', text_before):
                        if re.match(r'^\s*[☐☑]\s*$', full_line):
                            self.buffer.delete(line_start, line_end)
                            if line_start.backward_char() and line_start.get_char() == '\n':
                                t = line_start.copy()
                                t.forward_char()
            return False
            
        def on_ctrl_backspace(w, a):
            return self.handle_ctrl_backspace()

        def on_ctrl_delete(w, a):
            return self.handle_ctrl_delete()
            
        def on_hash(w, a):
            if not self.buffer.get_has_selection():
                insert_mark = self.buffer.get_insert()
                cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
                line_start = cursor_iter.copy()
                line_start.set_line_offset(0)
                text_before = self.buffer.get_text(line_start, cursor_iter, False)
                
                if self.is_list_note() and re.match(r'^\s*[☐☑]\s*$', text_before):
                    self.buffer.delete(line_start, cursor_iter)
            return False
            
        add_sc(Gdk.KEY_BackSpace, 0, on_backspace)
        add_sc(Gdk.KEY_BackSpace, Gdk.ModifierType.CONTROL_MASK, on_ctrl_backspace)
        add_sc(Gdk.KEY_Delete, Gdk.ModifierType.CONTROL_MASK, on_ctrl_delete)
        add_sc(Gdk.KEY_numbersign, 0, on_hash)
        
        def cb_copy(w, a):
            if self.handle_shortened_link_copy():
                return True
            return self.handle_code_copy_shortcut()
        add_sc(Gdk.KEY_c, Gdk.ModifierType.CONTROL_MASK, cb_copy)
        add_sc(Gdk.KEY_C, Gdk.ModifierType.CONTROL_MASK, cb_copy)

        def cb_paste(w, a):
            self.handle_smart_paste()
            return True
        add_sc(Gdk.KEY_v, Gdk.ModifierType.CONTROL_MASK, cb_paste)
        add_sc(Gdk.KEY_V, Gdk.ModifierType.CONTROL_MASK, cb_paste)
        
        def cb_paste_plain(w, a):
            self.paste_plain_text()
            return True
        add_sc(Gdk.KEY_v, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK, cb_paste_plain)
        add_sc(Gdk.KEY_V, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK, cb_paste_plain)
        
        def cb_link(w, a):
            self.shorten_link()
            return True
        add_sc(Gdk.KEY_l, Gdk.ModifierType.CONTROL_MASK, cb_link)
        add_sc(Gdk.KEY_L, Gdk.ModifierType.CONTROL_MASK, cb_link)
        add_sc(Gdk.KEY_l, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK, cb_link)
        add_sc(Gdk.KEY_L, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK, cb_link)
        
        def cb_up(w, a):
            return self.move_line(-1)
        add_sc(Gdk.KEY_Up, Gdk.ModifierType.ALT_MASK, cb_up)
        
        def cb_down(w, a):
            return self.move_line(1)
        add_sc(Gdk.KEY_Down, Gdk.ModifierType.ALT_MASK, cb_down)
        
        # Add keyboard shortcuts (Bubble phase for normal shortcuts)
        key_ctrl_bubble = Gtk.EventControllerKey()
        controllers = self.textview.observe_controllers()
        for i in range(controllers.get_n_items()):
            c = controllers.get_item(i)
            if isinstance(c, Gtk.EventControllerKey) and c.get_im_context():
                key_ctrl_bubble.set_im_context(c.get_im_context())
                break
        key_ctrl_bubble.connect("key-pressed", self.on_key_pressed_bubble)
        key_ctrl_bubble.connect("key-released", self.on_key_released)
        self.textview.add_controller(key_ctrl_bubble)
        # Add gesture click for link opening
        self.click_gesture = Gtk.GestureClick()
        self.click_gesture.set_button(Gdk.BUTTON_PRIMARY)
        self.click_gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.click_gesture.connect("pressed", self.on_click_pressed)
        self.textview.add_controller(self.click_gesture)

        self.file_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        self.file_drop.connect("drop", self.on_files_dropped)
        self.textview.add_controller(self.file_drop)
        
        # Add motion controller for cursor
        self.last_mouse_x = None
        self.last_mouse_y = None
        self.last_mouse_state = 0
        self.cursor_pointer = Gdk.Cursor.new_from_name("pointer")
        self.is_pointer_cursor = False
        
        self.motion_controller = Gtk.EventControllerMotion()
        self.motion_controller.connect("motion", self.on_mouse_motion)
        self.motion_controller.connect("leave", self.on_mouse_leave)
        self.textview.add_controller(self.motion_controller)
        # Autocomplete Hint Overlay
        self.autocomplete_list = Gtk.ListBox()
        self.autocomplete_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.autocomplete_list.connect("row-activated", self.on_autocomplete_row_activated)
        self.autocomplete_list.connect("row-selected", self.on_autocomplete_row_selected)
        
        self.autocomplete_scroll = Gtk.ScrolledWindow()
        self.autocomplete_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.autocomplete_scroll.set_max_content_height(250)
        self.autocomplete_scroll.set_max_content_width(260)
        self.autocomplete_scroll.set_propagate_natural_height(True)
        self.autocomplete_scroll.set_propagate_natural_width(False)
        self.autocomplete_scroll.set_margin_top(6)
        self.autocomplete_scroll.set_margin_bottom(6)
        self.autocomplete_scroll.set_margin_start(6)
        self.autocomplete_scroll.set_margin_end(6)
        self.autocomplete_scroll.set_child(self.autocomplete_list)
        
        self.autocomplete_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.autocomplete_box.add_css_class("autocomplete-overlay")
        self.autocomplete_box.set_halign(Gtk.Align.START)
        self.autocomplete_box.set_valign(Gtk.Align.START)
        self.autocomplete_box.append(self.autocomplete_scroll)
        self.autocomplete_box.set_visible(False)
        self.add_overlay(self.autocomplete_box)

    def set_compact_margins(self, compact: bool):
        margin = 14 if compact else 32
        self.textview.set_left_margin(margin)
        self.textview.set_right_margin(margin)
        if hasattr(self, "highlighter"):
            self.highlighter.highlight()

    def on_autocomplete_row_activated(self, listbox, row):
        if hasattr(row, 'cmd_match'):
            self.apply_autocomplete(row.cmd_match, " ")
            self.textview.grab_focus()

    def on_autocomplete_row_selected(self, listbox, row):
        if row and hasattr(row, 'cmd_match'):
            self.current_top_match = row.cmd_match
            # Ensure the row is visible
            alloc = row.get_allocation()
            adj = self.autocomplete_scroll.get_vadjustment()
            if alloc.y < adj.get_value():
                adj.set_value(alloc.y)
            elif alloc.y + alloc.height > adj.get_value() + adj.get_page_size():
                adj.set_value(alloc.y + alloc.height - adj.get_page_size())

    def _textview_point_to_overlay(self, x: float, y: float) -> tuple[float, float]:
        if hasattr(self.textview, "compute_point"):
            pt = Graphene.Point()
            pt.init(float(x), float(y))
            ok, out = self.textview.compute_point(self.divider_layer, pt)
            if ok:
                return float(out.x), float(out.y)
        return float(x), float(y)

    def _find_copy_rect_at(self, tx: float, ty: float):
        ox, oy = self._textview_point_to_overlay(tx, ty)
        for rect in self._code_copy_rects:
            rx, ry, rw, rh, cs, ce = rect
            if rx <= ox <= rx + rw and ry <= oy <= ry + rh:
                return rect
        return None

    def handle_ctrl_backspace(self) -> bool:
        """Delete previous word on current line without crossing onto the line above."""
        if self.buffer.get_has_selection():
            return False
        cursor_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        line_start = cursor_iter.copy()
        line_start.set_line_offset(0)

        if cursor_iter.equal(line_start):
            return True

        text_before = self.buffer.get_text(line_start, cursor_iter, False)
        target = cursor_iter.copy()
        moved = target.backward_word_start()
        if (
            not moved
            or target.compare(line_start) < 0
            or re.match(r'^(\s*[-*+]|\s*[☐☑])\s*$', text_before)
        ):
            self.buffer.begin_user_action()
            try:
                self.buffer.delete(line_start, cursor_iter)
            finally:
                self.buffer.end_user_action()
            return True
        return False

    def handle_ctrl_delete(self) -> bool:
        """Delete next word on current line without crossing onto the line below."""
        if self.buffer.get_has_selection():
            return False
        cursor_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        line_end = cursor_iter.copy()
        if not line_end.ends_line():
            line_end.forward_to_line_end()

        if cursor_iter.equal(line_end):
            return True

        target = cursor_iter.copy()
        moved = target.forward_word_end()
        if not moved or target.compare(line_end) > 0:
            self.buffer.begin_user_action()
            try:
                self.buffer.delete(cursor_iter, line_end)
            finally:
                self.buffer.end_user_action()
            return True
        return False

    def _is_link_expanded(self, start_off: int, end_off: int) -> bool:
        alive = []
        found = False
        for s_mark, e_mark in getattr(self, "_expanded_link_marks", []):
            if s_mark.get_deleted() or e_mark.get_deleted():
                continue
            ms = self.buffer.get_iter_at_mark(s_mark).get_offset()
            me = self.buffer.get_iter_at_mark(e_mark).get_offset()
            if me <= ms:
                self.buffer.delete_mark(s_mark)
                self.buffer.delete_mark(e_mark)
                continue
            alive.append((s_mark, e_mark))
            if not (end_off <= ms or start_off >= me):
                found = True
        self._expanded_link_marks = alive
        return found

    def _find_bare_url_span_at_offset(self, offset: int):
        for entry in getattr(self.highlighter, "bare_url_spans", []):
            u_start, u_end = entry[0], entry[1]
            if u_start <= offset <= u_end:
                return entry
        return None

    def _find_md_link_span_at_offset(self, offset: int):
        for entry in getattr(self.highlighter, "md_link_spans", []):
            full_s, full_e = entry[0], entry[1]
            if full_s <= offset <= full_e:
                return entry
        return None

    def _hit_test_link(self, buffer_x: float, buffer_y: float):
        """Return ``(full_s, full_e, vis_s, vis_e, url, kind)`` without calling get_iter_at_location."""
        if getattr(self.highlighter, "code_note_header", None) is not None:
            return None
        detect_links = bool(config.get("detect_links", True))

        line_iter, _top = self.textview.get_line_at_y(int(buffer_y))
        ly, lh = self.textview.get_line_yrange(line_iter)
        if buffer_y < ly or buffer_y > ly + lh:
            return None

        line_start = line_iter.get_offset()
        line_end_it = line_iter.copy()
        if not line_end_it.ends_line():
            line_end_it.forward_to_line_end()
        line_end = line_end_it.get_offset()
        buf_len = self.buffer.get_char_count()

        candidates = []
        for entry in getattr(self.highlighter, "md_link_spans", []):
            full_s, full_e, vis_s, vis_e, url = entry
            if (detect_links or is_file_uri(url)) and full_e >= line_start and full_s <= line_end:
                candidates.append((full_s, full_e, vis_s, vis_e, url, "md"))
        if detect_links:
            for entry in getattr(self.highlighter, "bare_url_spans", []):
                u_start, u_end, vis_start, vis_end, url, _sh, _dup = entry
                if u_end >= line_start and u_start <= line_end:
                    candidates.append((u_start, u_end, vis_start, vis_end, url, "bare"))

        for full_s, full_e, vis_s, vis_e, url, kind in candidates:
            s_off = max(0, min(vis_s, buf_len))
            e_off = max(s_off, min(vis_e, buf_len))
            if e_off <= s_off:
                continue
            r_start = self.textview.get_iter_location(self.buffer.get_iter_at_offset(s_off))
            r_last = self.textview.get_iter_location(self.buffer.get_iter_at_offset(e_off - 1))
            right_x = float(r_last.x + max(1, r_last.width))

            if r_start.y == r_last.y:
                if (
                    r_start.y <= buffer_y <= r_start.y + r_start.height
                    and r_start.x <= buffer_x <= right_x
                ):
                    return (full_s, full_e, vis_s, vis_e, url, kind)
            else:
                if (
                    (r_start.y <= buffer_y < r_start.y + r_start.height and buffer_x >= r_start.x)
                    or (r_start.y + r_start.height <= buffer_y < r_last.y)
                    or (r_last.y <= buffer_y <= r_last.y + r_last.height and buffer_x <= right_x)
                ):
                    return (full_s, full_e, vis_s, vis_e, url, kind)

        return None

    def toggle_link_expanded_at_iter(self, iter_pos) -> bool:
        """Toggle persistent expansion for the bare URL or Markdown link at ``iter_pos``."""
        if not config.get("detect_links", True) or self._cursor_in_code_block():
            return False
        offset = iter_pos.get_offset()
        entry = self._find_bare_url_span_at_offset(offset)
        if entry is not None:
            u_start, u_end, _vis_s, _vis_e, url, _is_shortened, _dup = entry
            if len(url) <= 30:
                return False
        else:
            md_entry = self._find_md_link_span_at_offset(offset)
            if md_entry is None:
                return False
            u_start, u_end, _vis_s, _vis_e, _url = md_entry

        kept = []
        was_expanded = False
        for s_mark, e_mark in getattr(self, "_expanded_link_marks", []):
            if s_mark.get_deleted() or e_mark.get_deleted():
                continue
            ms = self.buffer.get_iter_at_mark(s_mark).get_offset()
            me = self.buffer.get_iter_at_mark(e_mark).get_offset()
            if not (u_end <= ms or u_start >= me):
                self.buffer.delete_mark(s_mark)
                self.buffer.delete_mark(e_mark)
                was_expanded = True
            else:
                kept.append((s_mark, e_mark))
        self._expanded_link_marks = kept

        if was_expanded:
            # Move cursor just outside the URL if it was inside so shortening/hiding applies immediately.
            cur_off = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()
            if u_start <= cur_off <= u_end:
                buf_end = self.buffer.get_end_iter().get_offset()
                if u_end < buf_end:
                    self.buffer.place_cursor(self.buffer.get_iter_at_offset(u_end + 1))
                elif u_start > 0:
                    self.buffer.place_cursor(self.buffer.get_iter_at_offset(u_start - 1))
        else:
            s_it = self.buffer.get_iter_at_offset(u_start)
            e_it = self.buffer.get_iter_at_offset(u_end)
            self._expanded_link_marks.append((
                self.buffer.create_mark(None, s_it, True),
                self.buffer.create_mark(None, e_it, False),
            ))
            self.buffer.place_cursor(iter_pos)

        self.highlighter.highlight()
        return True

    def handle_shortened_link_copy(self) -> bool:
        """Ensure copying a visually shortened URL places the full URL on the clipboard."""
        if not self.buffer.get_has_selection():
            return False
        sel_start, sel_end = self.buffer.get_selection_bounds()
        s_off = sel_start.get_offset()
        e_off = sel_end.get_offset()
        copy_s, copy_e = s_off, e_off

        for entry in getattr(self.highlighter, "bare_url_spans", []):
            u_start, u_end, vis_start, vis_end, _url, is_shortened, _dup = entry
            if is_shortened and s_off < vis_end and e_off > vis_start:
                copy_s = min(copy_s, u_start)
                copy_e = max(copy_e, u_end)

        if (copy_s, copy_e) == (s_off, e_off):
            return False

        full_text = self.buffer.get_text(
            self.buffer.get_iter_at_offset(copy_s),
            self.buffer.get_iter_at_offset(copy_e),
            True,
        )
        self.textview.get_clipboard().set(full_text)
        return True

    def handle_code_copy_shortcut(self) -> bool:
        """With no selection inside a code block or code note, Ctrl+C copies its code."""
        if self.buffer.get_has_selection():
            return False
        cursor_offset = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()
        start, end = self.buffer.get_bounds()
        text = self.buffer.get_text(start, end, True)

        for b in find_fenced_code_blocks(text):
            if b.fence_start <= cursor_offset <= b.block_end:
                if b.code_end > b.code_start:
                    self._copy_code_block_span(b.code_start, b.code_end)
                else:
                    self.textview.get_clipboard().set("")
                    self._show_reminder_toast(_("Code copied"))
                return True

        hdr = find_code_note_header(text)
        if hdr is not None and cursor_offset >= hdr.body_start:
            self._copy_code_block_span(hdr.body_start, len(text))
            return True

        return False

    def _copy_code_block_span(self, cs: int, ce: int):
        start_iter = self.buffer.get_iter_at_offset(cs)
        end_iter = self.buffer.get_iter_at_offset(ce)
        code_text = self.buffer.get_text(start_iter, end_iter, True)
        self.textview.get_clipboard().set(code_text)
        self._copied_code_span = (cs, ce)
        if self._copy_reset_timeout_id:
            GLib.source_remove(self._copy_reset_timeout_id)

        def _reset_copied():
            self._copy_reset_timeout_id = 0
            self._copied_code_span = None
            self.divider_layer.queue_draw()
            return False

        self._copy_reset_timeout_id = GLib.timeout_add(1200, _reset_copied)
        self.divider_layer.queue_draw()
        self._show_reminder_toast(_("Code copied"))

    def on_click_pressed(self, gesture, n_press, x, y):
        hit = self._find_copy_rect_at(x, y)
        if hit is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._copy_code_block_span(hit[4], hit[5])
            return

        state = gesture.get_current_event_state()
        if state & Gdk.ModifierType.CONTROL_MASK:
            window_x = int(x)
            window_y = int(y)
            buffer_x, buffer_y = self.textview.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, window_x, window_y)
            link_hit = self._hit_test_link(buffer_x, buffer_y)

            if link_hit is not None:
                _full_s, _full_e, vis_s, _vis_e, url, _kind = link_hit
                if state & Gdk.ModifierType.SHIFT_MASK:
                    click_iter = self.buffer.get_iter_at_offset(vis_s)
                    if self.toggle_link_expanded_at_iter(click_iter):
                        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                    return

                if url:
                    gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                    self.open_uri(url)

    def open_uri(self, url):
        if is_file_uri(url):
            exists = file_uri_exists(url)
            if self.highlighter._file_exists_cache.get(url) != exists:
                self.highlighter.refresh_file_links()
            if not exists:
                name = GLib.markup_escape_text(file_uri_name(url))
                self._display_toast(Adw.Toast.new(_("File does not exist: {name}").format(name=name)))
                return
        parent = self.window if isinstance(self.window, Gtk.Window) else None
        try:
            if is_file_uri(url) and hasattr(Gtk, "FileLauncher"):
                Gtk.FileLauncher.new(Gio.File.new_for_uri(url)).launch(parent, None, None)
            elif hasattr(Gtk, "UriLauncher"):
                Gtk.UriLauncher.new(url).launch(parent, None, None)
            else:
                Gio.AppInfo.launch_default_for_uri(url, None)
        except Exception as e:
            print(f"Failed to open URL: {e}")

    def attach_file(self):
        dialog = Gtk.FileDialog()
        dialog.set_title(_("Attach File"))
        dialog.open(self.window, None, self.on_attach_file_chosen)

    def on_attach_file_chosen(self, dialog, result):
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error as e:
            if "dismissed" not in str(e).lower():
                print(f"Attach file error: {e}")
            return
        if gfile:
            self.insert_attachments([gfile])
            self.textview.grab_focus()

    def on_files_dropped(self, target, value, x, y):
        _bx, by = self.textview.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        drop_iter, _top = self.textview.get_line_at_y(by)
        if not drop_iter.ends_line():
            drop_iter.forward_to_line_end()
        return self.insert_attachments(value.get_files(), drop_iter)

    def insert_attachments(self, files, at_iter=None):
        """Insert Markdown links for local files at ``at_iter`` or the selection."""
        markdown = attachments_markdown(files)
        if not markdown:
            return False
        self.buffer.begin_user_action()
        try:
            if at_iter is None:
                self.buffer.delete_selection(True, self.textview.get_editable())
                at_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
            self.buffer.insert(at_iter, self._pad_inline(at_iter, markdown))
            self.buffer.place_cursor(at_iter)
        finally:
            self.buffer.end_user_action()
        return True

    def _pad_inline(self, at_iter, text):
        if not at_iter.starts_line():
            previous = at_iter.copy()
            previous.backward_char()
            if not previous.get_char().isspace():
                text = " " + text
        if not at_iter.ends_line() and not at_iter.get_char().isspace():
            text += " "
        return text

    def extract_url_at_iter(self, iter):
        off = iter.get_offset()
        bare_entry = self._find_bare_url_span_at_offset(off)
        if bare_entry is not None:
            return bare_entry[4]
        md_entry = self._find_md_link_span_at_offset(off)
        if md_entry is not None:
            return md_entry[4]

        line_start = iter.copy()
        line_start.set_line_offset(0)
        line_end = line_start.copy()
        line_end.forward_to_line_end()
        line_text = self.buffer.get_text(line_start, line_end, False)
        
        line_offset = iter.get_line_offset()
        
        # Check Markdown links [text](url)
        for m in re.finditer(r'\[([^\]\n]*)\]\(((?:[^()\s\n]|\([^()\s\n]*\))+)\)', line_text):
            if m.start(0) <= line_offset <= m.end(0):
                return m.group(2)
                
        # Check bare URLs
        for m in re.finditer(r'https?://[^\s<>]+', line_text):
            if m.start(0) <= line_offset <= m.end(0):
                url = m.group(0)
                while url and url[-1] in ".,;:!?)":
                    if url[-1] == ")" and url.count("(") >= url.count(")"):
                        break
                    url = url[:-1]
                return url
                
        return None

    def on_mouse_motion(self, controller, x, y):
        self.last_mouse_x = x
        self.last_mouse_y = y
        self.last_mouse_state = controller.get_current_event_state()
        self.update_cursor()

    def on_mouse_leave(self, controller):
        self.last_mouse_x = None
        self.last_mouse_y = None
        if self.is_pointer_cursor:
            self.textview.set_cursor(None)
            self.is_pointer_cursor = False

    def update_cursor(self):
        if self.last_mouse_x is None or self.last_mouse_y is None:
            return
            
        is_ctrl = bool(self.last_mouse_state & Gdk.ModifierType.CONTROL_MASK)
        should_be_pointer = False

        copy_hit = self._find_copy_rect_at(self.last_mouse_x, self.last_mouse_y)
        if copy_hit != self._hovering_copy_rect:
            self._hovering_copy_rect = copy_hit
            self.divider_layer.queue_draw()
        if copy_hit is not None:
            should_be_pointer = True

        if (
            not should_be_pointer
            and is_ctrl
            and getattr(self.highlighter, "code_note_header", None) is None
        ):
            buffer_x, buffer_y = self.textview.window_to_buffer_coords(
                Gtk.TextWindowType.WIDGET, int(self.last_mouse_x), int(self.last_mouse_y)
            )
            if self._hit_test_link(buffer_x, buffer_y) is not None:
                should_be_pointer = True
                
        if should_be_pointer and not self.is_pointer_cursor:
            self.textview.set_cursor(self.cursor_pointer)
            self.is_pointer_cursor = True
        elif not should_be_pointer and self.is_pointer_cursor:
            self.textview.set_cursor(None)
            self.is_pointer_cursor = False

    def on_query_reminder_tooltip(self, _widget, x, y, keyboard_mode, tooltip):
        if not keyboard_mode and self._find_copy_rect_at(x, y) is not None:
            tooltip.set_text(_("Copy code"))
            return True
        if not getattr(self.highlighter, "reminder_overlays", None):
            return False
        if keyboard_mode:
            cursor_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        else:
            _bx, by = self.textview.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
            cursor_iter, _line_top = self.textview.get_line_at_y(by)
        line_text = self.get_line_text(cursor_iter.get_line())
        entry = self.get_active_reminder_for_line(line_text)
        if not isinstance(entry, dict) or not entry.get("due_at"):
            return False
        try:
            due_str = format_due_datetime(datetime.fromisoformat(entry["due_at"]))
        except Exception:
            return False
        tooltip.set_text(_("Reminder: {due}").format(due=due_str))
        return True

    def on_buffer_changed(self, buffer):
        self.convert_markdown_checkboxes()
        self.auto_renumber_ordered_lists()
        if not getattr(self, "_updating_reminder_strike", False):
            self._schedule_reminder_sync()
        if self.save_timeout_id:
            GLib.source_remove(self.save_timeout_id)
        self.save_timeout_id = GLib.timeout_add(1000, self._on_save_timeout)
        
        if self.on_title_changed:
            self.on_title_changed(self)
            
        self.check_autocomplete()

    def is_reminder_line_active(self, line_text: str) -> bool:
        return self.reminder_manager.is_line_active(self.file_path, line_text)

    def get_active_reminder_for_line(self, line_text: str):
        return self.reminder_manager.get_active_for_line(self.file_path, line_text)

    def _connect_style_manager(self):
        try:
            sm = Adw.StyleManager.get_default()
        except Exception:
            return
        editor_ref = weakref.ref(self)

        def _on_style_changed(*_args):
            ed = editor_ref()
            if ed is None:
                return
            ed.highlighter.update_accent_colors()
            ed.highlighter.highlight()
            ed.divider_layer.queue_draw()

        sig_dark = sm.connect("notify::dark", _on_style_changed)
        sig_accent = sm.connect("notify::accent-color", _on_style_changed) if hasattr(sm, "get_accent_color") else 0

        def _on_destroy(_w):
            if sig_dark:
                sm.disconnect(sig_dark)
            if sig_accent:
                sm.disconnect(sig_accent)

        self.connect("destroy", _on_destroy)

    def _show_reminder_toast(self, message: str):
        self.last_toast_message = message
        win = getattr(self, "window", None)
        if win is not None and hasattr(win, "toast_overlay"):
            if getattr(win, "current_toast", None):
                try:
                    win.current_toast.dismiss()
                except Exception:
                    pass
            toast = Adw.Toast.new(message)
            win.current_toast = toast
            win.toast_overlay.add_toast(toast)

    def _schedule_reminder_sync(self):
        if self._reminder_sync_timeout_id:
            GLib.source_remove(self._reminder_sync_timeout_id)
        self._reminder_sync_timeout_id = GLib.timeout_add(250, self._on_reminder_sync_timeout)

    def _on_reminder_sync_timeout(self) -> bool:
        self._reminder_sync_timeout_id = 0
        self.sync_note_reminders()
        return False

    def sync_note_reminders(self, silent: bool = False) -> list[dict]:
        if not self.reminder_manager.get_active_for_file(self.file_path):
            return []
        start, end = self.buffer.get_bounds()
        lines = self.buffer.get_text(start, end, True).split("\n")
        deactivated = self.reminder_manager.sync_note_lines(self.file_path, lines)
        if deactivated:
            self.highlighter.highlight()
            if not silent:
                count = len(deactivated)
                msg = _("Reminder deactivated") if count == 1 else _("{n} reminders deactivated").format(n=count)
                self._show_reminder_toast(msg)
        return deactivated

    def handle_reminder_return(self) -> bool:
        insert_mark = self.buffer.get_insert()
        cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
        line_num = cursor_iter.get_line()
        line_text = self.get_line_text(line_num)

        if not is_reminder_draft_line(line_text):
            return False

        parsed = parse_reminder_line(line_text)
        if parsed is None:
            # Translators: Keep the syntax examples "at 6pm" and "tomorrow" in English; the reminder parser only recognizes English time expressions.
            self._show_reminder_toast(_("Add a time (e.g. at 6pm, tomorrow) to set reminder"))
            return False

        entry, status = self.reminder_manager.upsert_for_line(self.file_path, line_text)
        if entry is None:
            return False

        if self.save_timeout_id:
            GLib.source_remove(self.save_timeout_id)
            self.save_timeout_id = 0
        self.save_file()
        self.highlighter.highlight()

        if status == "updated":
            msg = _("Reminder updated for {time}").format(time=parsed.formatted_due)
        else:
            msg = _("Reminder set for {time}").format(time=parsed.formatted_due)
        self._show_reminder_toast(msg)

        # Advance to end of the reminder line so Enter never splits an active reminder.
        end_iter = cursor_iter.copy()
        if not end_iter.ends_line():
            end_iter.forward_to_line_end()
        self.buffer.place_cursor(end_iter)
        self.buffer.insert_at_cursor("\n")
        self.textview.scroll_to_mark(self.buffer.get_insert(), 0.05, False, 0.0, 0.0)

        win = getattr(self, "window", None)
        if win is not None and hasattr(win, "prompt_background_for_reminders"):
            win.prompt_background_for_reminders()
        return True

    @staticmethod
    def _draw_rounded_rect(cr, x, y, w, h, r):
        r = max(0.0, min(r, w / 2.0, h / 2.0))
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
        cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
        cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
        cr.close_path()

    def _buffer_point_to_overlay(self, area, bx, by):
        wx, wy = self.textview.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, int(bx), int(by))
        if hasattr(self.textview, "compute_point"):
            pt = Graphene.Point()
            pt.init(float(wx), float(wy))
            ok, out = self.textview.compute_point(area, pt)
            if ok:
                return float(out.x), float(out.y)
        return float(wx), float(wy)

    @staticmethod
    def _draw_symbolic_icon(area, cr, icon_name, x, y, size, rgba):
        display = Gdk.Display.get_default()
        if display is None:
            return
        icon_theme = Gtk.IconTheme.get_for_display(display)
        if icon_theme is None or not icon_theme.has_icon(icon_name):
            return
        scale = max(1, int(area.get_scale_factor() or 1))
        paintable = icon_theme.lookup_icon(
            icon_name,
            None,
            int(size),
            scale,
            Gtk.TextDirection.NONE,
            Gtk.IconLookupFlags.NONE,
        )
        if paintable is None:
            return
        snap = Gtk.Snapshot()
        paintable.snapshot_symbolic(snap, float(size), float(size), [rgba])
        node = snap.to_node()
        if node is None:
            return
        cr.save()
        cr.translate(float(x), float(y))
        node.draw(cr)
        cr.restore()

    def draw_dividers(self, area, cr, width, height):
        if not hasattr(self, 'highlighter'):
            return
        self._code_copy_rects = []
        visible = self.textview.get_visible_rect()

        if hasattr(self.textview, "get_color"):
            fg_rgba = self.textview.get_color()
        else:
            fg_rgba = Gdk.RGBA()
            fg_rgba.parse("#888888")

        pill_rgba, text_rgba = get_system_accent_colors()
        is_dark = False
        try:
            is_dark = bool(Adw.StyleManager.get_default().get_dark())
        except Exception:
            pass
        is_wysiwyg = self.is_wysiwyg_enabled() if hasattr(self, "is_wysiwyg_enabled") else False

        # Draw GNOME Adwaita code cards, language pill, and Copy button in WYSIWYG mode only
        if is_wysiwyg:
            buf_len = self.buffer.get_char_count()
            margin_left = float(self.textview.get_left_margin())
            margin_right = float(self.textview.get_right_margin())
            for block_info in getattr(self.highlighter, "code_block_overlays", []):
                fence_start, fence_line_end, code_start, code_end, block_end, language, _closed, fence_hidden = block_info
                fence_start = min(fence_start, buf_len)
                code_start = min(code_start, buf_len)
                code_end = min(code_end, buf_len)
                block_end = min(block_end, buf_len)
                top_iter = self.buffer.get_iter_at_offset(fence_start)
                top_rect = self.textview.get_iter_location(top_iter)
                _tx, top_y = self._buffer_point_to_overlay(area, top_rect.x, top_rect.y)

                bot_off = max(code_start, code_end) if (fence_hidden and code_end >= code_start) else block_end
                bot_iter = self.buffer.get_iter_at_offset(min(bot_off, buf_len))
                bot_rect = self.textview.get_iter_location(bot_iter)
                _bx, bot_y = self._buffer_point_to_overlay(area, bot_rect.x, bot_rect.y)
                bot_bottom = bot_y + float(bot_rect.height)

                if bot_bottom < -12 or top_y > height + 12:
                    continue

                card_x = margin_left
                card_w = max(80.0, float(width) - margin_left - margin_right)
                card_y = top_y - 3.0
                card_h = max(28.0, bot_bottom - top_y + 8.0)

                self._draw_rounded_rect(cr, card_x, card_y, card_w, card_h, 12.0)
                if is_dark:
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.045)
                else:
                    cr.set_source_rgba(0.0, 0.0, 0.0, 0.025)
                cr.fill_preserve()
                cr.set_line_width(1.0)
                if is_dark:
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
                else:
                    cr.set_source_rgba(0.0, 0.0, 0.0, 0.11)
                cr.stroke()

                header_h = float(top_rect.height)

                if fence_hidden and language:
                    pretty_lang = format_language_label(language)
                    layout = PangoCairo.create_layout(cr)
                    lbl_desc = Pango.FontDescription.from_string("Sans 9")
                    lbl_desc.set_weight(Pango.Weight.SEMIBOLD)
                    layout.set_font_description(lbl_desc)
                    layout.set_text(pretty_lang, -1)
                    _ink, logical = layout.get_pixel_extents()
                    badge_pad_x = 8.0
                    badge_h = max(18.0, min(22.0, float(logical.height) + 4.0))
                    badge_w = float(logical.width) + badge_pad_x * 2.0
                    badge_x = card_x + 12.0
                    badge_y = top_y + (header_h - badge_h) / 2.0

                    self._draw_rounded_rect(cr, badge_x, badge_y, badge_w, badge_h, 6.0)
                    cr.set_source_rgba(fg_rgba.red, fg_rgba.green, fg_rgba.blue, 0.06)
                    cr.fill()

                    cr.move_to(badge_x + badge_pad_x, badge_y + (badge_h - float(logical.height)) / 2.0)
                    cr.set_source_rgba(fg_rgba.red, fg_rgba.green, fg_rgba.blue, 0.70)
                    PangoCairo.show_layout(cr, layout)

                if code_end > code_start:
                    hit_w = 26.0
                    hit_h = max(22.0, min(26.0, header_h + 2.0))
                    hit_x = card_x + card_w - hit_w - 8.0
                    hit_y = top_y + (header_h - hit_h) / 2.0
                    is_copied = self._copied_code_span == (code_start, code_end)
                    is_hovered = (
                        self._hovering_copy_rect is not None
                        and self._hovering_copy_rect[4] == code_start
                        and self._hovering_copy_rect[5] == code_end
                    )
                    self._draw_rounded_rect(cr, hit_x, hit_y, hit_w, hit_h, 6.0)
                    if is_copied:
                        cr.set_source_rgba(pill_rgba.red, pill_rgba.green, pill_rgba.blue, 0.18)
                        cr.fill_preserve()
                        cr.set_line_width(1.0)
                        cr.set_source_rgba(pill_rgba.red, pill_rgba.green, pill_rgba.blue, 0.35)
                        cr.stroke()
                    elif is_hovered:
                        cr.set_source_rgba(fg_rgba.red, fg_rgba.green, fg_rgba.blue, 0.11)
                        cr.fill()
                    else:
                        cr.set_source_rgba(fg_rgba.red, fg_rgba.green, fg_rgba.blue, 0.05)
                        cr.fill()

                    icon_size = 14
                    icon_x = hit_x + (hit_w - icon_size) / 2.0
                    icon_y = hit_y + (hit_h - icon_size) / 2.0
                    icon_name = "object-select-symbolic" if is_copied else "edit-copy-symbolic"
                    if is_copied:
                        icon_rgba = text_rgba
                    else:
                        icon_rgba = Gdk.RGBA(
                            red=fg_rgba.red,
                            green=fg_rgba.green,
                            blue=fg_rgba.blue,
                            alpha=0.90 if is_hovered else 0.65,
                        )
                    self._draw_symbolic_icon(area, cr, icon_name, icon_x, icon_y, icon_size, icon_rgba)
                    self._code_copy_rects.append((hit_x, hit_y, hit_w, hit_h, code_start, code_end))

        cr.set_source_rgba(0.5, 0.5, 0.5, 0.6)
        cr.set_line_width(1)
        for offset in getattr(self.highlighter, 'divider_offsets', []):
            line_iter = self.buffer.get_iter_at_offset(offset)
            y, line_height = self.textview.get_line_yrange(line_iter)
            y = y - visible.y + line_height / 2
            if 0 <= y <= height:
                cr.move_to(self.textview.get_left_margin(), y)
                cr.line_to(width - self.textview.get_right_margin(), y)
                cr.stroke()

        overlays = getattr(self.highlighter, "reminder_overlays", [])
        for entry in overlays:
            kw_start_off, kw_end_off = entry[0], entry[1]
            has_icon_gap = entry[2] if len(entry) > 2 else False
            kw_start_iter = self.buffer.get_iter_at_offset(kw_start_off)
            kw_end_iter = self.buffer.get_iter_at_offset(kw_end_off)
            r_start = self.textview.get_iter_location(kw_start_iter)
            r_end = self.textview.get_iter_location(kw_end_iter)

            x1, y1 = self._buffer_point_to_overlay(area, r_start.x, r_start.y)
            x2, y2 = self._buffer_point_to_overlay(area, r_end.x, r_end.y)
            line_h = float(r_start.height)

            if y1 == y2 and 0 <= y1 + line_h and y1 <= height:
                icon_size = max(12, min(16, int(round(line_h * 0.65)))) if has_icon_gap else 0
                px = x1 - 5.0
                py = y1 + 1.0
                if has_icon_gap:
                    pw = max(12.0, (x2 - x1) + 14.0 + icon_size)
                else:
                    pw = max(12.0, (x2 - x1) + 10.0)
                ph = max(10.0, line_h - 2.0)
                self._draw_rounded_rect(cr, px, py, pw, ph, 6.0)
                cr.set_source_rgba(pill_rgba.red, pill_rgba.green, pill_rgba.blue, 0.16)
                cr.fill_preserve()
                cr.set_line_width(1.0)
                cr.set_source_rgba(pill_rgba.red, pill_rgba.green, pill_rgba.blue, 0.32)
                cr.stroke()

                if has_icon_gap:
                    icon_x = x2 + 4.0
                    icon_y = y1 + (line_h - icon_size) / 2.0
                    self._draw_symbolic_icon(area, cr, "alarm-symbolic", icon_x, icon_y, icon_size, text_rgba)

        link_overlays = getattr(self.highlighter, "shortened_link_overlays", [])
        if link_overlays:
            buf_len = self.buffer.get_char_count()
            base_desc = self.textview.get_pango_context().get_font_description()
            badge_desc = Pango.FontDescription.from_string("Sans 8")
            badge_desc.set_weight(Pango.Weight.SEMIBOLD)
            for tail_off, is_truncated, dup_num in link_overlays:
                if tail_off < 0 or tail_off + 1 > buf_len:
                    continue
                tail_it = self.buffer.get_iter_at_offset(tail_off)
                next_it = self.buffer.get_iter_at_offset(tail_off + 1)
                tail_rect = self.textview.get_iter_location(tail_it)
                lx, ly = self._buffer_point_to_overlay(area, tail_rect.x, tail_rect.y)
                line_h = float(tail_rect.height)
                if ly + line_h < -10 or ly > height + 10:
                    continue

                ch_text = self.buffer.get_text(tail_it, next_it, False)
                ch_layout = PangoCairo.create_layout(cr)
                if base_desc:
                    ch_layout.set_font_description(base_desc)
                ch_layout.set_text(ch_text, -1)
                _ink, ch_logical = ch_layout.get_pixel_extents()
                draw_x = lx + float(ch_logical.width)

                if is_truncated:
                    el_layout = PangoCairo.create_layout(cr)
                    if base_desc:
                        el_layout.set_font_description(base_desc)
                    el_layout.set_text("…", -1)
                    _ink, el_log = el_layout.get_pixel_extents()
                    cr.move_to(draw_x, ly + (line_h - float(el_log.height)) / 2.0)
                    cr.set_source_rgba(0.506, 0.631, 0.757, 1.0)
                    PangoCairo.show_layout(cr, el_layout)
                    draw_x += float(el_log.width) + 3.0

                if dup_num >= 2:
                    badge_layout = PangoCairo.create_layout(cr)
                    badge_layout.set_font_description(badge_desc)
                    badge_layout.set_text(f"[{dup_num}]", -1)
                    _ink, b_log = badge_layout.get_pixel_extents()
                    bh = max(14.0, min(line_h - 4.0, float(b_log.height) + 4.0))
                    bw = float(b_log.width) + 6.0
                    by = ly + (line_h - bh) / 2.0
                    self._draw_rounded_rect(cr, draw_x, by, bw, bh, 4.0)
                    cr.set_source_rgba(fg_rgba.red, fg_rgba.green, fg_rgba.blue, 0.08)
                    cr.fill()
                    cr.move_to(draw_x + 3.0, by + (bh - float(b_log.height)) / 2.0)
                    cr.set_source_rgba(fg_rgba.red, fg_rgba.green, fg_rgba.blue, 0.70)
                    PangoCairo.show_layout(cr, badge_layout)

    def is_wysiwyg_enabled(self):
        scope = config.get("wysiwyg_scope", "global")
        if scope == "global":
            return config.get("wysiwyg_mode", False)
        else:
            if hasattr(self, 'window') and self.window:
                return self.window.metadata.get(self.file_path.name, {}).get("wysiwyg", False)
            return False

    def check_autocomplete(self):
        insert_mark = self.buffer.get_insert()
        cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
        
        word_start = cursor_iter.copy()
        while word_start.backward_char():
            if word_start.get_char() in (' ', '\n', '\t'):
                word_start.forward_char()
                break
                
        word = self.buffer.get_text(word_start, cursor_iter, False)
        line_start = cursor_iter.copy()
        line_start.set_line_offset(0)
        prefix_before_word = self.buffer.get_text(line_start, word_start, False)

        is_col_cmd = word.startswith("::") and len(word) >= 2
        is_at_cmd = (
            word.startswith("@")
            and not prefix_before_word.strip()
            and "@remindme".startswith(word.lower())
        )

        if is_col_cmd or is_at_cmd:
            # Anchor the popup to the start of the word (the '::') so it doesn't jump as you type
            rect = self.textview.get_iter_location(word_start)
            win_x, win_y = self.textview.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, rect.x, rect.y + rect.height)
            
            trans = self.textview.translate_coordinates(self, win_x, win_y)
            if trans:
                x, y = trans
            else:
                x, y = win_x, win_y
                
            x, y = int(x), int(y)
            
            while child := self.autocomplete_list.get_first_child():
                self.autocomplete_list.remove(child)
                
            suggestions = [
                ("::paste", _("Toggle AutoPaste clipboard collector")),
                ("::count", _("Insert word count of current note")),
                ("::today", _("Current date")),
                ("::today(5)", _("Date offset (+/- days)")),
                ("::tomorrow", _("Tomorrow's date")),
                ("::yesterday", _("Yesterday's date")),
                ("::date", _("Current date")),
                ("::date(5)", _("Date offset (+/- days)")),
                ("::timestamp", _("Current date and time")),
                ("::now", _("Current time")),
                ("::time", _("Current time")),
                ("::random(int,20)", _("Random numbers")),
                ("::random(str,20)", _("Random letters")),
                ("::random(alnum,20)", _("Random alphanumeric")),
                ("::random_quote", _("Insert a random inspirational quote")),
                ("::random_wiki", _("Open a random Wikipedia page")),
                ("::magic8ball", _("Ask the Magic 8-Ball")),
                ("::lorem", _("Insert standard placeholder text")),
                ("::password", _("Generate a secure 16-char password")),
                ("::uuid", _("Generate a standard developer UUID")),
                ("::roll(20)", _("Roll a 20-sided die")),
                ("::roll(d20)", _("Roll a d20 die")),
                ("::roll(4d6)", _("Roll 4 d6 dice")),
                ("::uppercase", _("Convert document to uppercase")),
                ("::lowercase", _("Convert document to lowercase")),
                ("::sentence_case", _("Convert document to sentence case")),
                ("::title_case", _("Convert document to title case")),
                ("::capitalize_first", _("Capitalize first letter")),
                ("::remove_quotes", _("Strip surrounding quotes")),
                ("::append(text)", _("Add text to the end of every line")),
                ("::prepend(text)", _("Add text to the beginning of every line")),
                ("::replace(old,new)", _("Find and replace text")),
                ("::sort_lines_alpha", _("Sort lines alphabetically")),
                ("::sort_lines_number", _("Sort lines by first number")),
                ("::sort_lines_reverse", _("Reverse line order")),
                ("::remove_lines_empty", _("Remove empty lines")),
                ("::remove_lines_with(text)", _("Remove lines containing text")),
                ("::remove_lines_without(text)", _("Remove lines not containing text")),
                ("::keep_lines_with(text)", _("Keep only lines containing text")),
                ("::keep_lines_without(text)", _("Keep only lines not containing text")),
                ("::trim_each_whitespace", _("Trim whitespace from all lines")),
                ("::dedupe_lines", _("Remove duplicate lines")),
                ("::get_dupes", _("Find and group duplicate lines")),
                ("::commas_to_list", _("Convert comma-separated items to list")),
                ("::commas_to(delim)", _("Convert commas to custom delimiter")),
                ("::lines_to_commas", _("Convert lines to comma-separated")),
                ("::lines_to(delim)", _("Convert lines to custom delimiter")),
                ("::checked_to_bottom", _("Move checked items to bottom")),
                ("::remove_checked", _("Remove all checked items"))
            ]
            
            if is_at_cmd:
                # Translators: Keep "@remindme" and the time syntax "at 6pm" in English; the reminder parser only recognizes English keywords. "Take out trash" is an example task and may be translated.
                matches = [("@remindme", _("Set a reminder (e.g. @remindme Take out trash at 6pm)"))]
            else:
                matches = [s for s in suggestions if s[0].startswith(word.lower())]
            if matches:
                self.current_top_match = matches[0][0]
                first_row = None
                for cmd, desc in matches:
                    row_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    row_box.set_margin_start(12)
                    row_box.set_margin_end(12)
                    row_box.set_margin_top(8)
                    row_box.set_margin_bottom(8)
                    
                    cmd_lbl = Gtk.Label(label=f"<b>{cmd}</b>")
                    cmd_lbl.set_use_markup(True)
                    from gi.repository import Pango
                    cmd_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                    cmd_lbl.set_halign(Gtk.Align.START)
                    
                    desc_lbl = Gtk.Label(label=f"<small>{desc}</small>")
                    desc_lbl.set_use_markup(True)
                    desc_lbl.add_css_class("dim-label")
                    desc_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                    desc_lbl.set_halign(Gtk.Align.START)
                    
                    row_box.append(cmd_lbl)
                    row_box.append(desc_lbl)
                    
                    row = AutocompleteRow()
                    row.set_child(row_box)
                    row.cmd_match = cmd
                    self.autocomplete_list.append(row)
                    
                    if first_row is None:
                        first_row = row
                        
                if first_row:
                    self.autocomplete_list.select_row(first_row)
                    
                # Ensure the dropdown doesn't get cut off on the right or bottom
                # Estimate height since GTK layout is lazy and nat_req might return stale values
                box_h = min(300, len(matches) * 56 + 12) # Taller estimate for vertical layout
                
                editor_w = self.get_width()
                editor_h = self.get_height()
                
                # Use a stable assumed width for bounds checking to prevent X-coordinate jitter
                assumed_box_w = 260
                final_x = x - 8 # Shift left to align text inside the popover with editor text
                if editor_w > 0 and final_x + assumed_box_w > editor_w - 16:
                    final_x = max(16, editor_w - assumed_box_w - 16)
                final_x = max(8, final_x)
                    
                self.autocomplete_box.set_margin_start(final_x)
                
                if editor_w > 0:
                    available_w = max(100, editor_w - final_x - 16)
                    target_w = min(260, available_w)
                    self.autocomplete_scroll.set_size_request(target_w, -1)
                else:
                    self.autocomplete_scroll.set_size_request(260, -1)
                    
                final_y = y + 16 # Add 16px gap for dropdown to clear shadow
                if editor_h > 0:
                    # Subtract a buffer to guarantee a visual gap at the bottom of the screen
                    space_below = editor_h - final_y - 32
                    space_above = y - rect.height - 16 - 32
                    self.autocomplete_box.set_margin_bottom(32)
                    
                    # Heavily prefer dropping DOWN. Only drop UP if space below is tiny (< 160px)
                    if space_below < 160 and space_above > space_below and box_h > space_below:
                        # Drop up!
                        actual_box_h = min(box_h, space_above)
                        # We use 32px gap here (instead of 16px) because the popup casts a 16px shadow DOWNWARDS.
                        # This extra 16px ensures the visual gap above the text perfectly matches the dropdown!
                        final_y = max(16, y - rect.height - 32 - actual_box_h)
                        self.autocomplete_scroll.set_max_content_height(int(actual_box_h))
                    else:
                        # Drop down but strictly constrain to space below
                        self.autocomplete_scroll.set_max_content_height(int(min(300, max(50, space_below))))
                else:
                    self.autocomplete_scroll.set_max_content_height(300)
                        
                self.autocomplete_box.set_margin_top(int(final_y))
                    
                self.autocomplete_box.set_visible(True)
            else:
                self.autocomplete_box.set_visible(False)
        else:
            self.autocomplete_box.set_visible(False)

    def on_key_released(self, controller, keyval, keycode, state):
        if keyval in (Gdk.KEY_Control_L, Gdk.KEY_Control_R):
            self.last_mouse_state &= ~Gdk.ModifierType.CONTROL_MASK
            self.update_cursor()
        return False

    def on_key_pressed_bubble(self, controller, keyval, keycode, state):
        if keyval in (Gdk.KEY_Control_L, Gdk.KEY_Control_R):
            self.last_mouse_state |= Gdk.ModifierType.CONTROL_MASK
            self.update_cursor()
        if state & Gdk.ModifierType.CONTROL_MASK:
            if state & Gdk.ModifierType.SHIFT_MASK:
                if keyval == Gdk.KEY_c or keyval == Gdk.KEY_C:
                    self.buffer.insert_at_cursor("☐ ")
                    return True
                elif keyval == Gdk.KEY_s or keyval == Gdk.KEY_S:
                    self.wrap_text("~~", "~~", "strikethrough")
                    return True
                    
            if keyval == Gdk.KEY_b or keyval == Gdk.KEY_B:
                self.wrap_text("**", "**", "bold")
                return True
            elif keyval == Gdk.KEY_i or keyval == Gdk.KEY_I:
                self.wrap_text("*", "*", "italic")
                return True
            elif keyval == Gdk.KEY_u or keyval == Gdk.KEY_U:
                self.wrap_text("_", "_", "underline")
                return True
            elif (keyval == Gdk.KEY_k or keyval == Gdk.KEY_K) and not (state & Gdk.ModifierType.SHIFT_MASK):
                return self.insert_markdown_link()
                
        if keyval == Gdk.KEY_bracketright:
            insert_mark = self.buffer.get_insert()
            cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
            line_start = cursor_iter.copy()
            line_start.set_line_offset(0)
            line_text = self.buffer.get_text(line_start, cursor_iter, False) + "]"
            m_empty = re.match(r"^(\s*)([-*+])\s*\[\s*\]$", line_text)
            if m_empty:
                self.buffer.delete(line_start, cursor_iter)
                self.buffer.insert_at_cursor(m_empty.group(1) + "☐ ")
                return True
            m_checked = re.match(r"^(\s*)([-*+])\s*\[[xX]\]$", line_text)
            if m_checked:
                self.buffer.delete(line_start, cursor_iter)
                self.buffer.insert_at_cursor(m_checked.group(1) + "☑ ")
                return True

        if keyval == Gdk.KEY_Escape:
            if getattr(self, "is_autopaste_active", False):
                self.stop_autopaste()
                return True
            if self.autocomplete_box.get_visible():
                self.autocomplete_box.set_visible(False)
                return True
            win = getattr(self, "window", None)
            if win is not None and hasattr(win, "find_bar") and win.find_bar.get_reveal_child():
                win.find_bar.close_find()
                return True
                
        if keyval == Gdk.KEY_Down and self.autocomplete_box.get_visible():
            row = self.autocomplete_list.get_selected_row()
            if row:
                next_row = self.autocomplete_list.get_row_at_index(row.get_index() + 1)
                if next_row:
                    self.autocomplete_list.select_row(next_row)
            return True
            
        if keyval == Gdk.KEY_Up and self.autocomplete_box.get_visible():
            row = self.autocomplete_list.get_selected_row()
            if row and row.get_index() > 0:
                prev_row = self.autocomplete_list.get_row_at_index(row.get_index() - 1)
                if prev_row:
                    self.autocomplete_list.select_row(prev_row)
            return True
                
        if keyval == Gdk.KEY_Return or keyval == Gdk.KEY_KP_Enter:
            if not (state & Gdk.ModifierType.SHIFT_MASK):
                if self.autocomplete_box.get_visible() and getattr(self, 'current_top_match', None):
                    self.apply_autocomplete(self.current_top_match, " ")
                    return True
                        
                if self.handle_expansion("\n"):
                    return True
                in_code = self._cursor_in_code_block()
                if not in_code and self.handle_reminder_return():
                    return True
                if self.handle_code_block_return():
                    return True
                if not in_code and self.handle_paste_return():
                    return True
                return self.handle_return()
            
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab, Gdk.KEY_ISO_Left_Tab):
            if (state & Gdk.ModifierType.SHIFT_MASK) or keyval == Gdk.KEY_ISO_Left_Tab or (state & Gdk.ModifierType.CONTROL_MASK):
                return self.handle_shift_tab()
            else:
                return self.handle_tab()
                
        if keyval == Gdk.KEY_space and not (state & Gdk.ModifierType.SHIFT_MASK):
            if self.autocomplete_box.get_visible() and getattr(self, 'current_top_match', None):
                insert_mark = self.buffer.get_insert()
                cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
                word_start = cursor_iter.copy()
                while word_start.backward_char():
                    if word_start.get_char() in (' ', '\n', '\t'):
                        word_start.forward_char()
                        break
                word = self.buffer.get_text(word_start, cursor_iter, False)
                
                if word not in ("::", "@"):
                    self.apply_autocomplete(self.current_top_match, " ")
                    return True
                else:
                    self.autocomplete_box.set_visible(False)
                    
            if self.handle_expansion(" "):
                return True
            
        return False

    def handle_code_block_return(self) -> bool:
        """Auto-close new fenced blocks on Enter and preserve indentation inside code blocks."""
        insert_mark = self.buffer.get_insert()
        cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
        cursor_offset = cursor_iter.get_offset()
        line_start = cursor_iter.copy()
        line_start.set_line_offset(0)
        line_before_cursor = self.buffer.get_text(line_start, cursor_iter, False)
        line_end = cursor_iter.copy()
        if not line_end.ends_line():
            line_end.forward_to_line_end()
        full_line = self.buffer.get_text(line_start, line_end, False)

        # Ensure blocks and code note headers are fresh even before idle highlighter runs.
        start, end = self.buffer.get_bounds()
        text = self.buffer.get_text(start, end, True)
        hdr = find_code_note_header(text)
        if hdr is not None and cursor_offset >= hdr.body_start:
            m_ind = re.match(r"^([ \t]*)", line_before_cursor)
            indent = m_ind.group(1) if m_ind else ""
            trimmed = line_before_cursor.rstrip()
            if trimmed.endswith(":") or trimmed.endswith("{"):
                indent += "    "
            self.buffer.insert_at_cursor(f"\n{indent}")
            self.textview.scroll_to_mark(self.buffer.get_insert(), 0.05, False, 0.0, 0.0)
            return True

        blocks = find_fenced_code_blocks(text)

        for b in blocks:
            if b.fence_start <= cursor_offset <= b.fence_line_end and not b.closed and cursor_offset == b.fence_line_end:
                m = re.match(r"^([ \t]*)(`{3,}|~{3,})", full_line)
                if m:
                    indent, fence = m.group(1), m.group(2)
                    self.buffer.begin_user_action()
                    try:
                        self.buffer.insert_at_cursor(f"\n{indent}\n{indent}{fence}")
                        mid = self.buffer.get_iter_at_offset(cursor_offset + 1 + len(indent))
                        self.buffer.place_cursor(mid)
                    finally:
                        self.buffer.end_user_action()
                    self.textview.scroll_to_mark(self.buffer.get_insert(), 0.05, False, 0.0, 0.0)
                    return True
            if b.code_start <= cursor_offset <= b.close_line_start:
                m_ind = re.match(r"^([ \t]*)", line_before_cursor)
                indent = m_ind.group(1) if m_ind else ""
                trimmed = line_before_cursor.rstrip()
                if trimmed.endswith(":") or trimmed.endswith("{"):
                    indent += "    "
                self.buffer.insert_at_cursor(f"\n{indent}")
                self.textview.scroll_to_mark(self.buffer.get_insert(), 0.05, False, 0.0, 0.0)
                return True
        return False

    def apply_autocomplete(self, match_str, insert_char):
        insert_mark = self.buffer.get_insert()
        cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
        
        word_start = cursor_iter.copy()
        while word_start.backward_char():
            if word_start.get_char() in (' ', '\n', '\t'):
                word_start.forward_char()
                break
                
        self.buffer.delete(word_start, cursor_iter)
        
        if "(" in match_str:
            self.buffer.insert_at_cursor(match_str)
            
            insert_mark = self.buffer.get_insert()
            cursor_iter = self.buffer.get_iter_at_mark(insert_mark)
            cursor_iter.backward_char()
            
            open_paren = cursor_iter.copy()
            while open_paren.backward_char():
                if open_paren.get_char() == '(':
                    open_paren.forward_char()
                    break
            
            self.buffer.select_range(open_paren, cursor_iter)
            self.autocomplete_box.set_visible(False)
        else:
            self.buffer.insert_at_cursor(match_str)
            if not self.handle_expansion(insert_char):
                self.buffer.insert_at_cursor(insert_char)
                self.autocomplete_box.set_visible(False)
            self.textview.scroll_to_mark(self.buffer.get_insert(), 0.05, False, 0.0, 0.0)

    def insert_markdown_link(self) -> bool:
        """Insert a Markdown ``[](url)`` template smartly around the selection or cursor."""
        if self._cursor_in_code_block():
            return False

        bounds = self.buffer.get_selection_bounds()
        self.buffer.begin_user_action()
        try:
            if not bounds:
                pos = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()
                self.buffer.insert_at_cursor("[]()")
                self.buffer.place_cursor(self.buffer.get_iter_at_offset(pos + 1))
                return True

            start, end = bounds
            selected = self.buffer.get_text(start, end, False)
            start_off = start.get_offset()
            self.buffer.delete(start, end)
            ins = self.buffer.get_iter_at_offset(start_off)

            if re.match(r'^https?://[^\s<>]+$', selected.strip()):
                url = selected.strip()
                self.buffer.insert(ins, f"[]({url})")
                self.buffer.place_cursor(self.buffer.get_iter_at_offset(start_off + 1))
            else:
                self.buffer.insert(ins, f"[{selected}]()")
                self.buffer.place_cursor(self.buffer.get_iter_at_offset(start_off + len(selected) + 3))
        finally:
            self.buffer.end_user_action()
        return True

    def wrap_text(self, prefix, suffix, default_text):
        bounds = self.buffer.get_selection_bounds()
        if not bounds:
            insert_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
            
            check_start = insert_iter.copy()
            check_start.backward_chars(len(prefix))
            check_end = insert_iter.copy()
            check_end.forward_chars(len(suffix))
            
            text_before = self.buffer.get_text(check_start, insert_iter, False)
            text_after = self.buffer.get_text(insert_iter, check_end, False)
            
            if text_before == prefix and text_after == suffix:
                self.buffer.delete(check_start, check_end)
                return
                
            if text_after == suffix:
                insert_iter.forward_chars(len(suffix))
                self.buffer.place_cursor(insert_iter)
                return
                
            self.buffer.insert(insert_iter, prefix + suffix)
            insert_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
            insert_iter.backward_chars(len(suffix))
            self.buffer.place_cursor(insert_iter)
            return
            
        start, end = bounds
        text = self.buffer.get_text(start, end, False)
        self.buffer.delete(start, end)
        
        start = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        
        # Check if the text is already wrapped
        if text.startswith(prefix) and text.endswith(suffix) and len(text) >= len(prefix) + len(suffix):
            # Toggle off (unwrap)
            new_text = text[len(prefix):-len(suffix)]
        else:
            # Toggle on (wrap)
            new_text = f"{prefix}{text}{suffix}"
            
        self.buffer.insert(start, new_text)
        
        # Re-select the newly modified text
        insert_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        insert_iter.backward_chars(len(new_text))
        bound_iter = insert_iter.copy()
        bound_iter.forward_chars(len(new_text))
        self.buffer.select_range(insert_iter, bound_iter)

    def load_file(self):
        if self.file_path.exists():
            content = self.file_path.read_text(encoding='utf-8')
            self.buffer.set_text(content)
            self.highlighter.highlight()
            self.last_word_count = len(content.split())
        else:
            self.last_word_count = 0

    def set_search_highlight(
        self,
        term,
        regex=False,
        case_sensitive=False,
        whole_word=False,
        active_span=None,
    ):
        self.highlighter.set_search_term(
            term,
            regex=regex,
            case_sensitive=case_sensitive,
            whole_word=whole_word,
            active_span=active_span,
        )

    def on_editor_scrolled(self, vadj):
        # Throttle (not debounce) so highlights refresh during a continuous scroll.
        if not self.highlighter.search_term:
            return
        if self.search_scroll_timeout_id:
            return
        self.search_scroll_timeout_id = GLib.timeout_add(16, self._reapply_search_highlight)

    def _reapply_search_highlight(self):
        self.search_scroll_timeout_id = 0
        self.highlighter.highlight_search()
        return False

    def scroll_to_match(self, term, occurrence_index):
        # Search the live buffer, not a disk offset (an open editor can diverge).
        if not term:
            return
        # Defer + retry: a just-inserted editor has no layout to scroll to yet.
        def do_scroll():
            start, end = self.buffer.get_bounds()
            offsets = body_match_offsets(self.buffer.get_text(start, end, True), term)
            if not offsets:
                return False
            offset = offsets[min(occurrence_index, len(offsets) - 1)]
            s_iter = self.buffer.get_iter_at_offset(offset)
            e_iter = self.buffer.get_iter_at_offset(offset + len(term))
            self.buffer.select_range(s_iter, e_iter)
            self.textview.scroll_to_mark(self.buffer.get_insert(), 0.1, True, 0.0, 0.3)
            self.textview.grab_focus()
            return False
        GLib.idle_add(do_scroll)
        GLib.timeout_add(80, do_scroll)
        GLib.timeout_add(180, do_scroll)

    def _on_save_timeout(self):
        self.save_timeout_id = 0
        self.save_file()
        return False

    def save_file(self):
        if self.save_timeout_id:
            GLib.source_remove(self.save_timeout_id)
            self.save_timeout_id = 0
        start, end = self.buffer.get_bounds()
        text = self.buffer.get_text(start, end, True)
        self.file_path.write_text(text, encoding='utf-8')
        
        current_words = len(text.split())
        diff = current_words - getattr(self, 'last_word_count', 0)
        if diff > 0:
            tracker.increment("total_words_written", diff)
        self.last_word_count = current_words
        
        return False

    def get_title(self, max_length=50):
        start, end = self.buffer.get_bounds()
        text = self.buffer.get_text(start, end, True)
        first_line = text.split('\n')[0].strip() if text else ""
        first_line = re.sub(r'^#+\s*', '', first_line)
        if first_line and len(first_line) > max_length:
            first_line = first_line[:max_length].rstrip() + "…"
        return first_line if first_line else "New Note"
