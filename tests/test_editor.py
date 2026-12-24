import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from unittest.mock import MagicMock, patch
from gi.repository import Adw, GLib, Gtk
from whisp.editor import NoteEditor
from whisp.editor_helpers import editor_paste
from whisp.editor_helpers.editor_paste import strip_markdown
from whisp.editor_helpers.editor_lists import EditorListMixin


class TestMarkdownCheckboxConversion(unittest.TestCase):
    def test_conversion_preserves_hidden_text_and_line_breaks(self):
        editor = EditorListMixin()
        editor.buffer = Gtk.TextBuffer()
        editor.buffer.set_text("**Title**\n- [ ] Task\n- [x] Done")
        hidden = editor.buffer.create_tag(None, invisible=True)
        editor.buffer.apply_tag(hidden, editor.buffer.get_start_iter(), editor.buffer.get_iter_at_offset(2))

        editor.convert_markdown_checkboxes()

        self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), True), "**Title**\n☐ Task\n☑ Done")


class TestEditor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def test_im_context_attached(self):
        editor = NoteEditor()
        controllers = editor.textview.observe_controllers()
        im_ctrls = []
        for i in range(controllers.get_n_items()):
            c = controllers.get_item(i)
            if isinstance(c, Gtk.EventControllerKey) and c.get_im_context() is not None:
                im_ctrls.append(c)
        
        self.assertGreaterEqual(len(im_ctrls), 2, "Bubble key controller should share textview IMContext")


    def test_toggle_empty_checkbox_removes_prefix(self):
        editor = NoteEditor()
        editor.buffer.set_text("☐ ")
        editor.toggle_checkbox()
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "", "Empty checkbox line should revert to normal empty line on toggle")

    def test_toggle_checkbox_with_text(self):
        editor = NoteEditor()
        editor.buffer.set_text("☐ Buy milk")
        editor.toggle_checkbox()
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "☑ Buy milk", "Checkbox with text should toggle between unchecked and checked")

    def test_toggle_checkbox_cursor_remains_on_same_line(self):
        editor = NoteEditor()
        editor.buffer.set_text("☐ Buy milk\nSecond line")
        iter0 = editor.buffer.get_start_iter()
        editor.buffer.place_cursor(iter0)
        editor.toggle_checkbox()
        insert_iter = editor.buffer.get_iter_at_mark(editor.buffer.get_insert())
        self.assertEqual(insert_iter.get_line(), 0, "Cursor should remain on line 0 after toggling checkbox")


    def test_auto_convert_markdown_checkbox(self):
        editor = NoteEditor()
        editor.buffer.set_text("- [ ] Task")
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "☐ Task", "Markdown - [ ] should automatically convert to unicode ☐ checkbox")

    def test_slate_mode_mouse_motion_with_banner(self):
        from gi.repository import Adw
        app = Adw.Application(application_id="test.slate.app")
        test_self = self
        def on_activate(app):
            from whisp.window import WhispWindow
            win = WhispWindow(application=app)
            win.is_slate_mode = True
            banner = Adw.Banner(title="Test", button_label="Click")
            win.update_banner = banner
            banner.set_revealed(True)
            win.toolbar_view.add_top_bar(banner)
            win.toolbar_view.set_reveal_top_bars(True)
            
            win.on_mouse_motion(None, 0, 60)
            test_self.assertTrue(win.toolbar_view.get_reveal_top_bars(), "Top bars should stay revealed over banner area in Slate Mode")
            
            win.on_mouse_motion(None, 0, 150)
            test_self.assertFalse(win.toolbar_view.get_reveal_top_bars(), "Top bars should hide when cursor moves below top bars area")
            app.quit()
        app.connect("activate", on_activate)
        app.run([])

    def test_is_paste_note(self):
        editor = NoteEditor()
        editor.buffer.set_text("paste")
        self.assertTrue(editor.is_paste_note())

        editor.buffer.set_text(":paste")
        self.assertTrue(editor.is_paste_note())

        editor.buffer.set_text("# paste")
        self.assertTrue(editor.is_paste_note())

        editor.buffer.set_text("## :paste: my note")
        self.assertTrue(editor.is_paste_note())

        editor.buffer.set_text("Some normal note")
        self.assertFalse(editor.is_paste_note())

        editor.buffer.set_text("toothpaste")
        self.assertFalse(editor.is_paste_note())

    def test_paste_keyword_highlighting(self):
        editor = NoteEditor()
        editor.buffer.set_text("paste\nFirst item")
        editor.highlighter.highlight()
        start = editor.buffer.get_start_iter()
        tags = start.get_tags()
        tag_names = [t.get_property("name") for t in tags]
        self.assertIn("paste_keyword", tag_names)

    def test_start_and_stop_autopaste(self):
        editor = NoteEditor()
        self.assertFalse(editor.is_autopaste_active)

        editor.start_autopaste()
        self.assertTrue(editor.is_autopaste_active)
        toast = editor._autopaste_toast
        self.assertIsNotNone(toast)
        assert toast is not None
        self.assertEqual(toast.get_title(), "AutoPaste active")
        self.assertEqual(toast.get_button_label(), "Stop")

        editor.stop_autopaste(silent=True)
        self.assertFalse(editor.is_autopaste_active)
        self.assertIsNone(editor._autopaste_toast)

    def test_handle_paste_return_toggle(self):
        editor = NoteEditor()
        editor.buffer.set_text("paste")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())

        # First return should activate AutoPaste and add a newline
        res = editor.handle_paste_return()
        self.assertTrue(res)
        self.assertTrue(editor.is_autopaste_active)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "paste\n")

        # Typing paste again on next line and pressing return should disable AutoPaste and remove the command
        end_iter = editor.buffer.get_end_iter()
        editor.buffer.insert(end_iter, "paste")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())

        res2 = editor.handle_paste_return()
        self.assertTrue(res2)
        self.assertFalse(editor.is_autopaste_active)
        text2 = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text2, "paste\n")

    def test_autopaste_text_read_separates_instances_with_empty_line(self):
        class DummyClipboard:
            def __init__(self, text):
                self.text = text

            def read_text_finish(self, res):
                return self.text

        editor = NoteEditor()
        editor.buffer.set_text("paste\n")
        editor.start_autopaste()

        editor._on_autopaste_text_read(DummyClipboard("First copied line"), None)
        text1 = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text1, "paste\n\nFirst copied line\n")

        editor._on_autopaste_text_read(DummyClipboard("Second copied line"), None)
        text2 = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text2, "paste\n\nFirst copied line\n\nSecond copied line\n")

        # Duplicate copy should be ignored
        editor._on_autopaste_text_read(DummyClipboard("Second copied line"), None)
        text3 = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text3, "paste\n\nFirst copied line\n\nSecond copied line\n")

        editor.stop_autopaste(silent=True)

    def test_autopaste_middle_of_note(self):
        class DummyClipboard:
            def __init__(self, text):
                self.text = text

            def read_text_finish(self, res):
                return self.text

        editor = NoteEditor()
        editor.buffer.set_text("# Notes\nSome thoughts\n\npaste\n\n## Footer\nEnd of note")
        # Place cursor at end of 'paste' line
        paste_iter = editor.buffer.get_iter_at_offset(len("# Notes\nSome thoughts\n\npaste"))
        editor.buffer.place_cursor(paste_iter)

        res = editor.handle_paste_return()
        self.assertTrue(res)
        self.assertTrue(editor.is_autopaste_active)

        editor._on_autopaste_text_read(DummyClipboard("Middle clipped item"), None)
        full_text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertIn("paste\n\nMiddle clipped item\n", full_text)
        self.assertIn("## Footer\nEnd of note", full_text)

        editor.stop_autopaste(silent=True)

    def test_highlight_multiple_paste_keywords_in_note(self):
        editor = NoteEditor()
        editor.buffer.set_text(":paste\n\nFirst copied line\n\n:paste\n\nSecond copied line")
        editor.highlighter.highlight()

        # First :paste is tagged
        iter0 = editor.buffer.get_iter_at_offset(0)
        self.assertTrue(iter0.has_tag(editor.highlighter.tag_paste_keyword))

        # Body text below first :paste is not tagged
        content = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        offset_body1 = content.find("First copied line")
        iter_body1 = editor.buffer.get_iter_at_offset(offset_body1)
        self.assertFalse(iter_body1.has_tag(editor.highlighter.tag_paste_keyword))

        # Second :paste is tagged
        offset2 = content.find("\n:paste") + 1
        iter2 = editor.buffer.get_iter_at_offset(offset2)
        self.assertTrue(iter2.has_tag(editor.highlighter.tag_paste_keyword))

        # Body text below second :paste is not tagged
        offset_body2 = content.find("Second copied line")
        iter_body2 = editor.buffer.get_iter_at_offset(offset_body2)
        self.assertFalse(iter_body2.has_tag(editor.highlighter.tag_paste_keyword))

    def test_autopaste_undo(self):
        class DummyClipboard:
            def __init__(self, text):
                self.text = text

            def read_text_finish(self, res):
                return self.text

        editor = NoteEditor()
        editor.buffer.set_text("paste\n")
        editor.start_autopaste()

        editor._on_autopaste_text_read(DummyClipboard("Undoable item"), None)
        self.assertIn("Undoable item", editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False))

        if editor.buffer.get_can_undo():
            editor.buffer.undo()
            self.assertEqual(editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False), "paste\n")

        editor.stop_autopaste(silent=True)

    def test_autopaste_titled_header_and_midline_return(self):
        editor = NoteEditor()
        editor.buffer.set_text("# paste: Research Links")
        mid_iter = editor.buffer.get_iter_at_offset(7)
        editor.buffer.place_cursor(mid_iter)

        handled = editor.handle_paste_return()
        self.assertTrue(handled)
        self.assertTrue(editor.is_autopaste_active)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "# paste: Research Links\n")

        # Titled line should not accidentally stop AutoPaste when active
        top_iter = editor.buffer.get_start_iter()
        editor.buffer.place_cursor(top_iter)
        self.assertFalse(editor.handle_paste_return())
        self.assertTrue(editor.is_autopaste_active)

        # Standalone paste command on end line stops AutoPaste
        end_iter = editor.buffer.get_end_iter()
        editor.buffer.insert(end_iter, "paste")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())
        self.assertTrue(editor.handle_paste_return())
        self.assertFalse(editor.is_autopaste_active)

    def test_autopaste_activation_ensures_empty_line_above(self):
        editor = NoteEditor()
        editor.buffer.set_text("First paragraph.\n:paste")
        end_iter = editor.buffer.get_end_iter()
        editor.buffer.place_cursor(end_iter)

        handled = editor.handle_paste_return()
        self.assertTrue(handled)
        self.assertTrue(editor.is_autopaste_active)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "First paragraph.\n\n:paste\n")
        editor.stop_autopaste(silent=True)

    def test_autopaste_sync_and_ocr_dedup(self):
        class DummyFormats:
            def __init__(self, has_texture):
                self.has_texture = has_texture

            def contain_gtype(self, gtype):
                return self.has_texture

        class DummyBytes:
            def __init__(self, data):
                self._data = data

            def get_data(self):
                return self._data

        class DummyTexture:
            def __init__(self, payload):
                self._payload = payload

            def save_to_png_bytes(self):
                return DummyBytes(self._payload)

        class DummyClipboard:
            def __init__(self, payload=None, text=None):
                self.payload = payload
                self.text = text
                self._handler = None

            def connect(self, sig, cb):
                self._handler = cb
                return 1

            def disconnect(self, handler_id):
                self._handler = None

            def get_formats(self):
                return DummyFormats(self.payload is not None)

            def read_texture_async(self, cancellable, callback):
                callback(self, None)

            def read_texture_finish(self, res):
                return DummyTexture(self.payload)

            def read_text_async(self, cancellable, callback):
                callback(self, None)

            def read_text_finish(self, res):
                return self.text

        class ImmediateThread:
            def __init__(self, target=None, daemon=None):
                self._target = target

            def start(self):
                self._target()

        clip = DummyClipboard(payload=None, text="initial")
        fake_display = MagicMock()
        fake_display.get_clipboard.return_value = clip

        with patch.object(editor_paste.Gdk.Display, "get_default", return_value=fake_display), \
             patch.object(editor_paste, "HAS_OCR", True), \
             patch.object(editor_paste, "Image", MagicMock()), \
             patch.object(editor_paste, "extract_text_from_image", return_value="Captured OCR line") as mock_ocr, \
             patch.object(editor_paste.threading, "Thread", ImmediateThread):
            editor = NoteEditor()
            editor.buffer.set_text("paste\n")
            editor.start_autopaste()

            clip.payload = b"screenshot-bytes"
            editor.sync_autopaste_from_clipboard()
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)

            self.assertEqual(mock_ocr.call_count, 1)
            full_text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
            self.assertIn("Captured OCR line", full_text)

            # Refocus sync with identical screenshot must not run OCR or paste again
            editor.sync_autopaste_from_clipboard()
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            self.assertEqual(mock_ocr.call_count, 1)

            editor.stop_autopaste(silent=True)

    def test_strip_markdown_full(self):
        md = (
            "# Title ###\n"
            "> > Nested quote\n"
            "```python\n"
            "def f(x_val):\n"
            "    return x_val\n"
            "```\n"
            "- [x] Done task\n"
            "1. First item\n"
            "Text with **bold**, _italic_, `code`, ~~old~~, ==mark==, "
            "![alt](https://example.com/a.png), [link][ref], <https://whisp.app> and \\*escaped\\*.\n"
            "[ref]: https://example.com\n"
            "---\n"
            "<span>Inline HTML</span><br/>"
        )
        cleaned = strip_markdown(md)
        self.assertIn("Title\n", cleaned)
        self.assertIn("Nested quote\n", cleaned)
        self.assertIn("def f(x_val):", cleaned)
        self.assertIn("Done task\n", cleaned)
        self.assertIn("First item\n", cleaned)
        self.assertIn("Text with bold, italic, code, old, mark, alt, link, https://whisp.app and *escaped*.", cleaned)
        self.assertIn("Inline HTML", cleaned)
        self.assertNotIn("```", cleaned)
        self.assertNotIn("[ref]:", cleaned)
        self.assertNotIn("---", cleaned)
        self.assertNotIn("<span>", cleaned)

    def test_auto_renumber_ordered_lists_on_deletion(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n2. Second\n3. Third")
        _, start = editor.buffer.get_iter_at_line(1)
        _, end = editor.buffer.get_iter_at_line(2)
        editor.buffer.delete(start, end)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "1. First\n2. Third")

    def test_auto_renumber_ordered_lists_on_first_item_deletion(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n2. Second\n3. Third")
        _, start = editor.buffer.get_iter_at_line(0)
        _, end = editor.buffer.get_iter_at_line(1)
        editor.buffer.delete(start, end)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "1. Second\n2. Third")

    def test_auto_renumber_ordered_lists_on_insert(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n2. Second")
        _, insert_pos = editor.buffer.get_iter_at_line(1)
        editor.buffer.insert(insert_pos, "2. \n")
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "1. First\n2. \n3. Second")

    def test_auto_renumber_nested_sublists(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. Parent 1\n    1. Child 1\n    2. Child 2\n2. Parent 2")
        _, start = editor.buffer.get_iter_at_line(1)
        _, end = editor.buffer.get_iter_at_line(2)
        editor.buffer.delete(start, end)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "1. Parent 1\n    1. Child 2\n2. Parent 2")

    def test_auto_renumber_ignores_code_blocks(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n```python\n1. Inside\n2. Inside\n```\n3. Second")
        _, start = editor.buffer.get_iter_at_line(0)
        _, end = editor.buffer.get_iter_at_line(1)
        editor.buffer.delete(start, end)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "```python\n1. Inside\n2. Inside\n```\n1. Second")

    def test_auto_renumber_loose_lists_and_resets(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n\n3. Second\n\n\n5. Third")
        editor.auto_renumber_ordered_lists()
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "1. First\n\n2. Second\n\n\n1. Third")

    def test_auto_renumber_restarts_after_divider(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n2. Second\n---\n1. New list")
        editor.is_wysiwyg_enabled = lambda: True
        editor.buffer.place_cursor(editor.buffer.get_end_iter())
        editor.highlighter.highlight()
        editor.auto_renumber_ordered_lists()
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), True)
        self.assertEqual(text, "1. First\n2. Second\n---\n1. New list")

    def test_auto_renumber_undo(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n2. Second\n3. Third")
        editor.buffer.begin_user_action()
        _, start = editor.buffer.get_iter_at_line(1)
        _, end = editor.buffer.get_iter_at_line(2)
        editor.buffer.delete(start, end)
        editor.buffer.end_user_action()
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "1. First\n2. Third")
        editor.buffer.undo()
        text_undo = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text_undo, "1. First\n2. Second\n3. Third")

    def test_auto_renumber_move_line(self):
        editor = NoteEditor()
        editor.buffer.set_text("1. First\n2. Second\n3. Third")
        _, iter_line1 = editor.buffer.get_iter_at_line(1)
        editor.buffer.place_cursor(iter_line1)
        res = editor.move_line(1)
        self.assertTrue(res)
        text = editor.buffer.get_text(editor.buffer.get_start_iter(), editor.buffer.get_end_iter(), False)
        self.assertEqual(text, "1. First\n2. Third\n3. Second")

    def test_load_and_save_txt_file(self):
        import tempfile
        from pathlib import Path
        with tempfile.NamedTemporaryFile(suffix=".txt", mode="w+", delete=False, encoding="utf-8") as f:
            f.write("Hello from text file!\nSecond line.")
            f_path = Path(f.name)
        try:
            editor = NoteEditor(file_path=f_path)
            start, end = editor.buffer.get_bounds()
            text = editor.buffer.get_text(start, end, True)
            self.assertEqual(text, "Hello from text file!\nSecond line.")

            # Modify and save
            editor.buffer.set_text("Updated text content.")
            editor.save_file()
            self.assertEqual(f_path.read_text(encoding="utf-8"), "Updated text content.")
        finally:
            if f_path.exists():
                f_path.unlink()

    def test_cleanup_abandoned_empty_notes_protects_external_file(self):
        import tempfile
        from pathlib import Path
        from whisp.config import config
        # External txt file
        with tempfile.NamedTemporaryFile(suffix=".txt", mode="w+", delete=False, encoding="utf-8") as f:
            f.write("")
            ext_path = Path(f.name)

        # Internal Whisp file
        config.data_dir.mkdir(parents=True, exist_ok=True)
        int_path = config.data_dir / "temp_empty_test_note.md"
        int_path.write_text("", encoding="utf-8")

        try:
            mock_window = MagicMock()
            mock_window.carousel = MagicMock()
            ext_editor = NoteEditor(file_path=ext_path)
            int_editor = NoteEditor(file_path=int_path)
            # Indices: 0 (active), 1 (ext_editor), 2 (int_editor), 3 (trailing empty note)
            mock_window.carousel.get_n_pages.return_value = 4
            mock_window.carousel.get_nth_page.side_effect = lambda idx: ext_editor if idx == 1 else int_editor

            from whisp.window import WhispWindow
            WhispWindow.cleanup_abandoned_empty_notes(mock_window, 0)

            # External file must NOT be unlinked
            self.assertTrue(ext_path.exists(), "External .txt file should never be unlinked by cleanup")
            # Internal file must be unlinked
            self.assertFalse(int_path.exists(), "Internal note in the notes directory should be unlinked when empty")
        finally:
            if ext_path.exists():
                ext_path.unlink()
            if int_path.exists():
                int_path.unlink()

    def test_tab_inserts_at_cursor_unless_at_line_start(self):
        editor = NoteEditor()

        # At end of string (Issue #93): inserts 4 spaces at cursor, not before the string
        editor.buffer.set_text("hello")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())
        self.assertTrue(editor.handle_tab())
        self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), False), "hello    ")

        # In middle of string: inserts 4 spaces at cursor position
        editor.buffer.set_text("hello world")
        editor.buffer.place_cursor(editor.buffer.get_iter_at_offset(5))
        self.assertTrue(editor.handle_tab())
        self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), False), "hello     world")

        # At start of first line (non-list): indents line by 4 spaces
        editor.buffer.set_text("hello")
        editor.buffer.place_cursor(editor.buffer.get_start_iter())
        self.assertTrue(editor.handle_tab())
        self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), False), "    hello")

        # Nested list indentation still works at empty bullet prefix after parent item
        editor.buffer.set_text("- Parent\n- ")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())
        self.assertTrue(editor.handle_tab())
        self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), False), "- Parent\n    - ")

    def test_ctrl_backspace_and_ctrl_delete_stay_on_current_line(self):
        editor = NoteEditor()

        # Indented line below text: Ctrl+Backspace removes indent only, leaves line above intact
        editor.buffer.set_text("this is a new thing I am trying\n    ")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())
        self.assertTrue(editor.handle_ctrl_backspace())
        self.assertEqual(
            editor.buffer.get_text(*editor.buffer.get_bounds(), False),
            "this is a new thing I am trying\n",
        )

        # Pressing Ctrl+Backspace again at column 0 stops cleanly instead of deleting "trying"
        self.assertTrue(editor.handle_ctrl_backspace())
        self.assertEqual(
            editor.buffer.get_text(*editor.buffer.get_bounds(), False),
            "this is a new thing I am trying\n",
        )

        # Mid-word on indented line delegates to GTK word delete (returns False)
        editor.buffer.set_text("line above\n    hello")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())
        self.assertFalse(editor.handle_ctrl_backspace())

        # Ctrl+Delete before trailing spaces clamps to end of current line
        editor.buffer.set_text("hello   \nnext line")
        editor.buffer.place_cursor(editor.buffer.get_iter_at_offset(5))
        self.assertTrue(editor.handle_ctrl_delete())
        self.assertEqual(
            editor.buffer.get_text(*editor.buffer.get_bounds(), False),
            "hello\nnext line",
        )

        # Ctrl+Delete at line end stops cleanly without pulling from next line
        self.assertTrue(editor.handle_ctrl_delete())
        self.assertEqual(
            editor.buffer.get_text(*editor.buffer.get_bounds(), False),
            "hello\nnext line",
        )

    def test_visual_link_shortening_expand_copy_duplicates_and_toggles(self):
        from unittest.mock import patch, MagicMock
        import cairo
        from whisp.config import config

        old_detect = config.get("detect_links", True)
        old_shorten = config.get("shorten_links", True)
        try:
            config.set("detect_links", True)
            config.set("shorten_links", True)

            editor = NoteEditor()
            url1 = "https://github.com/tanaybhomia/Whisp/issues/93"
            url2 = "https://github.com/tanaybhomia/Whisp/issues/93"
            text = f"Check {url1}\nAlso {url2}\nEnd"
            editor.buffer.set_text(text)

            # While cursor is inside url1, url1 stays expanded and url2 shortens.
            editor.buffer.place_cursor(editor.buffer.get_iter_at_offset(text.index(url1) + 5))
            editor.highlighter.highlight()
            spans = editor.highlighter.bare_url_spans
            self.assertEqual(len(spans), 2)
            self.assertFalse(spans[0][5])  # url1 not shortened while cursor inside
            self.assertTrue(spans[1][5])   # url2 shortened
            self.assertEqual(spans[1][6], 2)  # duplicate counter [2]

            # Buffer text stays 100% untouched original URLs.
            self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), True), text)

            # Cursor leaves both URLs -> both shorten cleanly.
            editor.buffer.place_cursor(editor.buffer.get_end_iter())
            editor.highlighter.highlight()
            spans = editor.highlighter.bare_url_spans
            self.assertTrue(spans[0][5])
            self.assertTrue(spans[1][5])
            self.assertEqual(len(editor.highlighter.shortened_link_overlays), 2)

            # Cairo overlay renders ellipsis + [2] badge without error.
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 420, 260)
            cr = cairo.Context(surface)
            editor.textview.set_size_request(420, 260)
            editor.draw_dividers(editor.textview, cr, 420, 260)

            # Selecting only the visible shortened part copies the full URL.
            u_start, _u_end, vis_start, vis_end, _u, _sh, _dup = spans[0]
            editor.buffer.select_range(
                editor.buffer.get_iter_at_offset(vis_start),
                editor.buffer.get_iter_at_offset(vis_end),
            )
            fake_cb = MagicMock()
            with patch.object(editor.textview, "get_clipboard", return_value=fake_cb):
                self.assertTrue(editor.handle_shortened_link_copy())
            fake_cb.set.assert_called_once_with(url1)

            # Ctrl+Shift+Click toggle expands link persistently even when cursor leaves.
            toggle_it = editor.buffer.get_iter_at_offset(vis_start + 2)
            self.assertTrue(editor.toggle_link_expanded_at_iter(toggle_it))
            editor.buffer.place_cursor(editor.buffer.get_end_iter())
            editor.highlighter.highlight()
            self.assertFalse(editor.highlighter.bare_url_spans[0][5])  # stayed expanded

            # Toggling again re-shortens it.
            self.assertTrue(editor.toggle_link_expanded_at_iter(editor.buffer.get_iter_at_offset(u_start + 3)))
            self.assertTrue(editor.highlighter.bare_url_spans[0][5])

            # Turning shorten_links off keeps full URLs highlighted but unshortened.
            config.set("shorten_links", False)
            editor.highlighter.highlight()
            self.assertTrue(all(not s[5] for s in editor.highlighter.bare_url_spans))
            self.assertTrue(editor.buffer.get_iter_at_offset(u_start).has_tag(editor.highlighter.tag_link))

            # Turning detect_links off disables link highlighting completely.
            config.set("detect_links", False)
            editor.highlighter.highlight()
            self.assertEqual(editor.highlighter.bare_url_spans, [])
            self.assertFalse(editor.buffer.get_iter_at_offset(u_start).has_tag(editor.highlighter.tag_link))
        finally:
            config.set("detect_links", old_detect)
            config.set("shorten_links", old_shorten)

    def test_markdown_links_and_hit_testing_never_use_get_iter_at_location(self):
        from unittest.mock import patch
        from gi.repository import Gtk, GLib
        from whisp.config import config

        old_detect = config.get("detect_links", True)
        try:
            config.set("detect_links", True)
            editor = NoteEditor()
            text = (
                "See [a] then [Whisp](https://github.com/tanaybhomia/Whisp) and "
                "[](https://example.com/empty_label)\nEnd"
            )
            editor.buffer.set_text(text)
            editor.buffer.place_cursor(editor.buffer.get_end_iter())

            with patch.object(editor, "is_wysiwyg_enabled", return_value=True):
                editor.highlighter.highlight()
                # Only real [Whisp](...) and [](...) match; [a] does not swallow text into label.
                self.assertEqual(len(editor.highlighter.md_link_spans), 2)
                s0, s1 = editor.highlighter.md_link_spans
                self.assertEqual(text[s0[2]:s0[3]], "Whisp")
                self.assertEqual(s0[4], "https://github.com/tanaybhomia/Whisp")
                # Empty []() highlights its URL so it does not vanish.
                self.assertEqual(text[s1[2]:s1[3]], "https://example.com/empty_label")
                self.assertFalse(
                    editor.buffer.get_iter_at_offset(s1[2]).has_tag(editor.highlighter.tag_invisible)
                )

                win = Gtk.Window(default_width=400, default_height=220)
                win.set_child(editor)
                win.present()
                import time
                ctx = GLib.main_context_default()
                hit = None
                for _ in range(100):
                    ctx.iteration(False)
                    r = editor.textview.get_iter_location(editor.buffer.get_iter_at_offset(s0[2]))
                    li, _top = editor.textview.get_line_at_y(r.y + 2)
                    _ly, lh = editor.textview.get_line_yrange(li)
                    if lh > 0 and r.height > 0:
                        hit = editor._hit_test_link(float(r.x + 2), float(r.y + 2))
                        if hit is not None:
                            break
                    time.sleep(0.005)
                self.assertIsNotNone(hit)
                self.assertEqual(hit[4], "https://github.com/tanaybhomia/Whisp")
                win.destroy()
        finally:
            config.set("detect_links", old_detect)

    def test_insert_markdown_link_shortcut(self):
        editor = NoteEditor()

        # No selection: inserts []() with cursor placed inside []
        editor.buffer.set_text("hello ")
        editor.buffer.place_cursor(editor.buffer.get_end_iter())
        self.assertTrue(editor.insert_markdown_link())
        self.assertEqual(editor.buffer.get_text(*editor.buffer.get_bounds(), False), "hello []()")
        self.assertEqual(editor.buffer.get_iter_at_mark(editor.buffer.get_insert()).get_offset(), 7)

        # Text selected: wraps as [text]() with cursor placed inside ()
        editor.buffer.set_text("Check Whisp Docs here")
        editor.buffer.select_range(
            editor.buffer.get_iter_at_offset(6),
            editor.buffer.get_iter_at_offset(16),
        )
        self.assertTrue(editor.insert_markdown_link())
        self.assertEqual(
            editor.buffer.get_text(*editor.buffer.get_bounds(), False),
            "Check [Whisp Docs]() here",
        )
        self.assertEqual(editor.buffer.get_iter_at_mark(editor.buffer.get_insert()).get_offset(), 19)

        # URL selected: wraps as [](url) with cursor placed inside []
        editor.buffer.set_text("https://example.com")
        editor.buffer.select_range(editor.buffer.get_start_iter(), editor.buffer.get_end_iter())
        self.assertTrue(editor.insert_markdown_link())
        self.assertEqual(
            editor.buffer.get_text(*editor.buffer.get_bounds(), False),
            "[](https://example.com)",
        )
        self.assertEqual(editor.buffer.get_iter_at_mark(editor.buffer.get_insert()).get_offset(), 1)

        # Disabled inside fenced code blocks
        editor.buffer.set_text("```python\nx = 1\n```")
        editor.buffer.place_cursor(editor.buffer.get_iter_at_offset(12))
        self.assertFalse(editor.insert_markdown_link())


if __name__ == "__main__":
    unittest.main()
