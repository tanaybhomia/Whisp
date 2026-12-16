import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio
from whisp.attachments import (
    MAX_LABEL_LENGTH,
    attachment_markdown,
    attachments_markdown,
    file_uri_exists,
    file_uri_name,
)
from whisp.config import config
from whisp.editor import NoteEditor

MISSING_URI = "file:///tmp/whisp-missing-attachment-xyz"


class TestAttachmentMarkdown(unittest.TestCase):
    def test_label_and_uri(self):
        self.assertEqual(
            attachment_markdown("My File.md", "file:///tmp/My%20File.md"),
            "[My File.md](file:///tmp/My%20File.md)",
        )

    def test_parentheses_are_escaped_in_uri(self):
        markdown = attachment_markdown("a(b).txt", "file:///tmp/a(b).txt")
        self.assertEqual(markdown, "[a(b).txt](file:///tmp/a%28b%29.txt)")
        self.assertEqual(file_uri_name("file:///tmp/a%28b%29.txt"), "a(b).txt")

    def test_brackets_are_stripped_from_label(self):
        self.assertEqual(attachment_markdown("a]b[c", "file:///tmp/a"), "[abc](file:///tmp/a)")

    def test_long_label_truncates_with_ellipsis_and_keeps_extension(self):
        markdown = attachment_markdown("Quarterly_Financial_Report_2026.pdf", "file:///tmp/q.pdf")
        label = markdown.split("](")[0][1:]
        self.assertEqual(len(label), MAX_LABEL_LENGTH)
        self.assertTrue(label.endswith("….pdf"))

        no_ext = attachment_markdown("a" * 40, "file:///tmp/a")
        label = no_ext.split("](")[0][1:]
        self.assertEqual(len(label), MAX_LABEL_LENGTH)
        self.assertTrue(label.endswith("…"))

    def test_local_files_are_joined_and_web_uris_skipped(self):
        markdown = attachments_markdown([
            Gio.File.new_for_path("/tmp/a.txt"),
            Gio.File.new_for_uri("https://example.com/page"),
            Gio.File.new_for_path("/tmp/b c.txt"),
        ])
        self.assertEqual(markdown, "[a.txt](file:///tmp/a.txt) [b c.txt](file:///tmp/b%20c.txt)")

    def test_exists_follows_real_path(self):
        with tempfile.NamedTemporaryFile() as handle:
            uri = Path(handle.name).as_uri()
            self.assertTrue(file_uri_exists(uri))
            self.assertEqual(file_uri_name(uri), Path(handle.name).name)
        self.assertFalse(file_uri_exists(MISSING_URI))
        self.assertFalse(file_uri_exists("https://example.com"))


class TestAttachmentEditor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def _text(self, editor):
        return editor.buffer.get_text(*editor.buffer.get_bounds(), True)

    def test_insert_pads_inside_sentence_and_replaces_selection(self):
        editor = NoteEditor()
        editor.buffer.set_text("Hello world")
        editor.insert_attachments([Gio.File.new_for_path("/tmp/a.txt")], editor.buffer.get_iter_at_offset(5))
        self.assertEqual(self._text(editor), "Hello [a.txt](file:///tmp/a.txt) world")
        cursor = editor.buffer.get_iter_at_mark(editor.buffer.get_insert())
        self.assertEqual(cursor.get_offset(), len("Hello [a.txt](file:///tmp/a.txt)"))

        editor.buffer.set_text("Hello world")
        editor.buffer.select_range(editor.buffer.get_iter_at_offset(6), editor.buffer.get_end_iter())
        editor.insert_attachments([Gio.File.new_for_path("/tmp/a.txt")])
        self.assertEqual(self._text(editor), "Hello [a.txt](file:///tmp/a.txt)")

    def test_drop_inserts_local_files_and_ignores_web_uris(self):
        editor = NoteEditor()
        editor.buffer.set_text("")
        files = Gdk.FileList.new_from_list([
            Gio.File.new_for_path("/tmp/first.md"),
            Gio.File.new_for_path("/tmp/second.png"),
        ])
        self.assertTrue(editor.on_files_dropped(None, files, 0, 0))
        self.assertEqual(self._text(editor), "[first.md](file:///tmp/first.md) [second.png](file:///tmp/second.png)")

        editor.buffer.set_text("")
        web = Gdk.FileList.new_from_list([Gio.File.new_for_uri("https://example.com/")])
        self.assertFalse(editor.on_files_dropped(None, web, 0, 0))
        self.assertEqual(self._text(editor), "")

    def test_chips_work_in_raw_and_wysiwyg_modes(self):
        with tempfile.NamedTemporaryFile() as handle:
            uri = Path(handle.name).as_uri()
            present = attachment_markdown(Path(handle.name).name, uri)
            missing = attachment_markdown("gone.md", MISSING_URI)
            text = f"see {present} and {missing} plus [web](https://example.com)"

            for wysiwyg in (False, True):
                editor = NoteEditor()
                editor.is_wysiwyg_enabled = lambda w=wysiwyg: w
                editor.buffer.set_text(text)
                editor.buffer.place_cursor(editor.buffer.get_start_iter())
                editor.highlighter.highlight()
                hl = editor.highlighter

                present_iter = editor.buffer.get_iter_at_offset(text.index(Path(handle.name).name))
                self.assertTrue(present_iter.has_tag(hl.tag_file))
                self.assertEqual(editor.extract_url_at_iter(present_iter), uri)

                missing_iter = editor.buffer.get_iter_at_offset(text.index("gone.md"))
                self.assertTrue(missing_iter.has_tag(hl.tag_file_missing))
                self.assertEqual(editor.extract_url_at_iter(missing_iter), MISSING_URI)

                web_iter = editor.buffer.get_iter_at_offset(text.index("web"))
                self.assertTrue(web_iter.has_tag(hl.tag_link))
                self.assertFalse(web_iter.has_tag(hl.tag_file))
                self.assertEqual(editor.extract_url_at_iter(web_iter), "https://example.com")

    def test_attachments_still_highlight_when_detect_links_disabled(self):
        old_detect = config.get("detect_links", True)
        try:
            config.set("detect_links", False)
            editor = NoteEditor()
            text = f"see [gone.md]({MISSING_URI}) and [web](https://example.com)"
            editor.buffer.set_text(text)
            editor.highlighter.highlight()
            hl = editor.highlighter

            file_iter = editor.buffer.get_iter_at_offset(text.index("gone.md"))
            web_iter = editor.buffer.get_iter_at_offset(text.index("web"))
            self.assertTrue(file_iter.has_tag(hl.tag_file_missing))
            self.assertFalse(web_iter.has_tag(hl.tag_link))
            self.assertEqual(len(hl.md_link_spans), 1)
            self.assertEqual(hl.md_link_spans[0][4], MISSING_URI)
        finally:
            config.set("detect_links", old_detect)

    def test_preceding_brackets_and_filename_underscores_stay_intact(self):
        editor = NoteEditor()
        editor.is_wysiwyg_enabled = lambda: True
        editor.buffer.set_text("note\n[WIP] check [__init__.py](file:///tmp/__init__.py)")
        editor.buffer.place_cursor(editor.buffer.get_start_iter())
        editor.highlighter.highlight()
        hl = editor.highlighter
        text = self._text(editor)

        wip = editor.buffer.get_iter_at_offset(text.index("WIP"))
        self.assertFalse(wip.has_tag(hl.tag_file))
        self.assertFalse(wip.has_tag(hl.tag_file_missing))

        # Underscores inside the filename must not be hidden or underlined as Markdown
        start = text.index("__init__.py")
        for offset in range(start, start + len("__init__.py")):
            it = editor.buffer.get_iter_at_offset(offset)
            self.assertFalse(it.has_tag(hl.tag_invisible))
            self.assertFalse(it.has_tag(hl.tag_underline))

    def test_theme_switch_keeps_chips_and_hidden_syntax_working(self):
        editor = NoteEditor()
        editor.is_wysiwyg_enabled = lambda: True
        editor.buffer.set_text("note\n[a.txt](file:///tmp/whisp-missing-attachment-xyz)")
        editor.buffer.place_cursor(editor.buffer.get_start_iter())

        editor.highlighter.update_accent_colors()
        editor.highlighter.highlight()
        hl = editor.highlighter
        text = self._text(editor)

        bracket = editor.buffer.get_iter_at_offset(text.index("\n[") + 1)
        name = editor.buffer.get_iter_at_offset(text.index("a.txt"))
        self.assertTrue(bracket.has_tag(hl.tag_invisible))
        self.assertTrue(name.has_tag(hl.tag_file_missing))

    def test_existence_is_cached_and_refreshes_on_missing_click(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            path = Path(handle.name)
        uri = path.as_uri()
        try:
            editor = NoteEditor()
            editor._display_toast = MagicMock()
            editor.buffer.set_text(attachment_markdown(path.name, uri))

            with patch("whisp.highlighter.file_uri_exists", wraps=file_uri_exists) as mock_exists:
                editor.highlighter.highlight()
                editor.highlighter.highlight()
                self.assertEqual(mock_exists.call_count, 1)

            name_iter = editor.buffer.get_iter_at_offset(1)
            self.assertTrue(name_iter.has_tag(editor.highlighter.tag_file))

            # Deleting the file externally and clicking turns the chip red and toasts
            path.unlink()
            editor.open_uri(uri)
            editor._display_toast.assert_called_once()
            name_iter = editor.buffer.get_iter_at_offset(1)
            self.assertTrue(name_iter.has_tag(editor.highlighter.tag_file_missing))
        finally:
            if path.exists():
                path.unlink()

    def test_missing_file_toast_escapes_markup(self):
        editor = NoteEditor()
        editor._display_toast = MagicMock()
        editor.open_uri("file:///tmp/whisp-missing-Q%26A%20%3C1%3E.pdf")
        toast = editor._display_toast.call_args[0][0]
        self.assertIn("Q&amp;A &lt;1&gt;.pdf", toast.get_title())


if __name__ == "__main__":
    unittest.main()
