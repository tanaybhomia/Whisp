import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

import cairo
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw

from whisp import code_highlighter
from whisp.code_highlighter import (
    CODE_THEMES,
    CodeBlock,
    find_code_note_header,
    find_fenced_code_blocks,
    format_language_label,
    get_code_token_colors,
    normalize_language,
    tokenize_code,
)
from whisp.config import config
from whisp.editor import NoteEditor


class TestCodeHighlighterParser(unittest.TestCase):
    def test_closed_backtick_block_and_spans(self):
        text = "Title\n```python\ndef hi():\n    return 1\n```\nAfter"
        blocks = find_fenced_code_blocks(text)
        self.assertEqual(len(blocks), 1)
        b = blocks[0]
        self.assertIsInstance(b, CodeBlock)
        self.assertTrue(b.closed)
        self.assertEqual(b.language, "python")
        self.assertEqual(b.fence_char, "`")
        self.assertEqual(b.fence_len, 3)
        self.assertEqual(text[b.code_start:b.code_end], "def hi():\n    return 1")
        self.assertEqual(text[b.close_line_start:b.block_end], "```")

    def test_tilde_block_and_unclosed_block(self):
        text = "~~~bash\necho 'hi'\n"
        blocks = find_fenced_code_blocks(text)
        self.assertEqual(len(blocks), 1)
        b = blocks[0]
        self.assertFalse(b.closed)
        self.assertEqual(b.fence_char, "~")
        self.assertEqual(b.language, "bash")
        self.assertEqual(text[b.code_start:b.code_end], "echo 'hi'\n")

    def test_inline_triple_backticks_ignored(self):
        text = "Here is ```inline``` code on one line."
        self.assertEqual(find_fenced_code_blocks(text), [])

    def test_longer_fence_contains_triple_backticks(self):
        text = "````markdown\n```python\nprint(1)\n```\n````\n"
        blocks = find_fenced_code_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertTrue(blocks[0].closed)
        self.assertIn("```python", text[blocks[0].code_start:blocks[0].code_end])

    def test_fallback_tokenizer_python_js_bash_json_html(self):
        py_code = '@dec\ndef greet(x):\n    # c\n    return "hi", 42\n'
        with patch.object(code_highlighter, "HAS_PYGMENTS", False):
            tokens = tokenize_code(py_code, "py")
        kinds = {(py_code[s:e], k) for s, e, k in tokens}
        self.assertIn(("@dec", "decorator"), kinds)
        self.assertIn(("def", "keyword"), kinds)
        self.assertIn(("greet", "function"), kinds)
        self.assertIn(("# c", "comment"), kinds)
        self.assertIn(('"hi"', "string"), kinds)
        self.assertIn(("42", "number"), kinds)

        html_code = '<!-- note --><div class="box">ok</div>'
        with patch.object(code_highlighter, "HAS_PYGMENTS", False):
            html_tokens = tokenize_code(html_code, "html")
        html_kinds = {(html_code[s:e], k) for s, e, k in html_tokens}
        self.assertIn(("<!-- note -->", "comment"), html_kinds)
        self.assertIn(("class", "decorator"), html_kinds)
        self.assertIn(('"box"', "string"), html_kinds)

    def test_pygments_tokenizer_path_when_available(self):
        class _FakeTok:
            def __init__(self, name):
                self.name = name

            def __contains__(self, item):
                return item is self

            def __repr__(self):
                return f"Token.{self.name}"

        t_kw = _FakeTok("Keyword")
        t_str = _FakeTok("String")
        t_cmt = _FakeTok("Comment")
        t_fn = _FakeTok("Name.Function")
        t_num = _FakeTok("Number")
        t_dec = _FakeTok("Name.Decorator")
        t_txt = _FakeTok("Text")

        class _FakeTokenRoot:
            Comment = t_cmt
            Literal = SimpleNamespace(String=t_str, Number=t_num)
            String = t_str
            Number = t_num
            Keyword = SimpleNamespace(Type=_FakeTok("Keyword.Type"))
            Operator = SimpleNamespace(Word=t_kw)
            Name = SimpleNamespace(
                Function=t_fn,
                Class=_FakeTok("Name.Class"),
                Builtin=SimpleNamespace(Pseudo=_FakeTok("Name.Builtin.Pseudo")),
                Decorator=t_dec,
                Tag=t_kw,
                Attribute=t_dec,
            )

        # Make `ttype in category` work accurately on our minimal token objects.
        fake_lexer = MagicMock()
        fake_lexer.get_tokens_unprocessed.return_value = [
            (0, t_kw, "let"),
            (3, t_txt, " "),
            (4, t_fn, "x"),
            (8, t_num, "10"),
        ]

        with (
            patch.object(code_highlighter, "HAS_PYGMENTS", True),
            patch.object(code_highlighter, "Token", _FakeTokenRoot),
            patch.object(code_highlighter, "get_lexer_by_name", return_value=fake_lexer),
            patch.object(code_highlighter, "_map_pygments_token", side_effect=[
                "keyword", None, "function", "number"
            ]),
        ):
            tokens = tokenize_code("let x = 10", "rust")

        self.assertEqual(tokens, [(0, 3, "keyword"), (4, 5, "function"), (8, 10, "number")])

    def test_helpers_normalize_and_palettes(self):
        self.assertEqual(normalize_language("py"), "python")
        self.assertEqual(normalize_language("TSX"), "typescript")
        self.assertEqual(format_language_label("py"), "Python")
        self.assertEqual(format_language_label("bash"), "Bash")
        dark = get_code_token_colors(True)
        light = get_code_token_colors(False)
        self.assertNotEqual(dark["keyword"], light["keyword"])
        for theme_name in CODE_THEMES:
            self.assertIn("keyword", get_code_token_colors(True, theme=theme_name))

    def test_code_note_header_parsing(self):
        hdr = find_code_note_header("code: Bash\necho hi")
        self.assertIsNotNone(hdr)
        self.assertEqual(hdr.language, "bash")
        self.assertEqual(hdr.body_start, len("code: Bash\n"))

        hdr_space_colon = find_code_note_header("code : Bash\necho hi")
        self.assertIsNotNone(hdr_space_colon)
        self.assertEqual(hdr_space_colon.language, "bash")

        hdr_space = find_code_note_header("code Bash\necho hi")
        self.assertIsNotNone(hdr_space)
        self.assertEqual(hdr_space.language, "bash")

        hdr_trailing_space = find_code_note_header("code \necho hi")
        self.assertIsNotNone(hdr_trailing_space)
        self.assertEqual(hdr_trailing_space.language, "")

        hdr_hash = find_code_note_header("# code: py\nx = 1")
        self.assertIsNotNone(hdr_hash)
        self.assertEqual(hdr_hash.language, "py")
        self.assertEqual(hdr_hash.hash_end, 2)

        self.assertIsNone(find_code_note_header("Codebase notes\n1. Foo"))


class TestCodeBlocksEditorIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        self.editor = NoteEditor()
        self.buf = self.editor.buffer
        self.hl = self.editor.highlighter

    def _has_tag(self, offset: int, tag) -> bool:
        it = self.buf.get_iter_at_offset(offset)
        return it.has_tag(tag)

    def test_markdown_rules_suppressed_inside_fenced_and_inline_code(self):
        note = (
            "# Real Heading\n"
            "```python\n"
            "# not a heading\n"
            "**not bold** *not italic* _not under_ ~~not strike~~\n"
            "- [ ] not a task\n"
            "☐ not a checkbox\n"
            "[link](https://example.com)\n"
            "// not comment\n"
            "@remindme test tomorrow 6pm\n"
            "```\n"
            "`**inline**` **real bold**"
        )
        with patch.object(self.editor, "is_wysiwyg_enabled", return_value=True):
            self.buf.set_text(note)
            self.hl.highlight()

            real_h_off = note.index("# Real Heading")
            self.assertTrue(self._has_tag(real_h_off, self.hl.tag_h1))

            fake_h_off = note.index("# not a heading")
            self.assertTrue(self._has_tag(fake_h_off, self.hl.tag_code_block))
            self.assertFalse(self._has_tag(fake_h_off, self.hl.tag_h1))

            fake_bold_off = note.index("not bold")
            self.assertFalse(self._has_tag(fake_bold_off, self.hl.tag_bold))
            self.assertFalse(self._has_tag(note.index("not italic"), self.hl.tag_italic))
            self.assertFalse(self._has_tag(note.index("not under"), self.hl.tag_underline))
            self.assertFalse(self._has_tag(note.index("not strike"), self.hl.tag_strikethrough))
            self.assertFalse(self._has_tag(note.index("- [ ] not a task"), self.hl.tag_bullet))
            self.assertFalse(self._has_tag(note.index("☐ not a checkbox"), self.hl.tag_checkbox_icon))
            self.assertFalse(self._has_tag(note.index("https://example.com"), self.hl.tag_link))
            self.assertFalse(self._has_tag(note.index("// not comment"), self.hl.tag_comment))
            self.assertFalse(self._has_tag(note.index("@remindme"), self.hl.tag_reminder_draft))

            inline_off = note.index("**inline**") + 2
            self.assertTrue(self._has_tag(inline_off, self.hl.tag_code))
            self.assertFalse(self._has_tag(inline_off, self.hl.tag_bold))

            real_bold_off = note.index("real bold")
            self.assertTrue(self._has_tag(real_bold_off, self.hl.tag_bold))

    def test_wysiwyg_fence_hiding_follows_cursor(self):
        note = "Intro\n```python\nx = 1\n```\nOutro"
        self.buf.set_text(note)

        with patch.object(self.editor, "is_wysiwyg_enabled", return_value=True):
            # Cursor outside the code block -> fence markers hidden (tag_invisible).
            self.buf.place_cursor(self.buf.get_end_iter())
            self.hl.highlight()
            self.assertEqual(len(self.hl.code_block_overlays), 1)
            overlay_out = self.hl.code_block_overlays[0]
            self.assertTrue(overlay_out[7])  # fence_hidden == True
            self.assertTrue(self._has_tag(note.index("```python"), self.hl.tag_invisible))

            # Cursor inside the code block -> fence markers revealed (tag_code_fence).
            self.buf.place_cursor(self.buf.get_iter_at_offset(note.index("x = 1")))
            self.hl.highlight()
            overlay_in = self.hl.code_block_overlays[0]
            self.assertFalse(overlay_in[7])  # fence_hidden == False
            self.assertTrue(self._has_tag(note.index("```python"), self.hl.tag_code_fence))
            self.assertFalse(self._has_tag(note.index("```python"), self.hl.tag_invisible))

    def test_auto_close_fence_and_smart_return_and_tabs(self):
        self.buf.set_text("```python")
        self.buf.place_cursor(self.buf.get_end_iter())

        handled = self.editor.handle_code_block_return()
        self.assertTrue(handled)
        text = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)
        self.assertEqual(text, "```python\n\n```")

        # Cursor should sit on the empty middle line inside the block.
        cursor_off = self.buf.get_iter_at_mark(self.buf.get_insert()).get_offset()
        self.assertEqual(cursor_off, len("```python\n"))
        self.assertTrue(self.editor._cursor_in_code_block())

        # Tab inside code block inserts 4 spaces rather than indenting list item.
        self.buf.insert_at_cursor("- def f():")
        self.editor.handle_tab()
        cur_text = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)
        self.assertIn("- def f():    ", cur_text)

        # Return after colon auto-indents +4 spaces, and Markdown list handle_return yields False.
        self.buf.set_text("```python\ndef f():\n```")
        self.buf.place_cursor(self.buf.get_iter_at_offset(len("```python\ndef f():")))
        self.assertFalse(self.editor.handle_return())
        self.assertTrue(self.editor.handle_code_block_return())
        after_ret = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)
        self.assertEqual(after_ret, "```python\ndef f():\n    \n```")

        # Shift+Tab removes up to 4 leading spaces.
        self.assertTrue(self.editor.handle_shift_tab())
        after_unindent = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)
        self.assertEqual(after_unindent, "```python\ndef f():\n\n```")

    def test_draw_dividers_and_copy_button(self):
        note = "Header\n```python\nprint('ok')\n```\n"
        self.buf.set_text(note)
        self.buf.place_cursor(self.buf.get_start_iter())

        # In plain (non-WYSIWYG) mode, no code card border or Copy button is rendered.
        with patch.object(self.editor, "is_wysiwyg_enabled", return_value=False):
            self.hl.highlight()
            self.assertEqual(self.hl.code_block_overlays, [])
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480, 320)
            cr = cairo.Context(surface)
            self.editor.textview.set_size_request(480, 320)
            self.editor.draw_dividers(self.editor.textview, cr, 480, 320)
            self.assertEqual(self.editor._code_copy_rects, [])

        # In WYSIWYG mode, card border & Copy button are drawn.
        with patch.object(self.editor, "is_wysiwyg_enabled", return_value=True):
            self.hl.highlight()
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480, 320)
            cr = cairo.Context(surface)
            self.editor.textview.set_size_request(480, 320)
            self.editor.draw_dividers(self.editor.textview, cr, 480, 320)

            self.assertEqual(len(self.editor._code_copy_rects), 1)
            _x, _y, _w, _h, cs, ce = self.editor._code_copy_rects[0]
            self.assertEqual(note[cs:ce], "print('ok')")

            fake_clipboard = MagicMock()
            with patch.object(self.editor.textview, "get_clipboard", return_value=fake_clipboard):
                self.editor._copy_code_block_span(cs, ce)

            fake_clipboard.set.assert_called_once_with("print('ok')")
            self.assertEqual(self.editor.last_toast_message, "Code copied")
            self.assertEqual(self.editor._copied_code_span, (cs, ce))

    def test_code_note_keyword_highlighting_and_protections(self):
        note = (
            "code: Bash\n"
            "# shell comment, not heading\n"
            "echo \"https://example.com\"\n"
            "- [ ] not a checkbox\n"
            "if true; then echo ok; fi"
        )
        # Code block tag preserves editor font (no hardcoded family override).
        self.assertFalse(self.hl.tag_code_block.get_property("family-set"))
        self.assertFalse(self.hl.tag_code_fence.get_property("family-set"))

        with patch.object(self.editor, "is_wysiwyg_enabled", return_value=True):
            self.buf.set_text(note)
            self.hl.highlight()

            self.assertTrue(self._has_tag(0, self.hl.tag_code_keyword))
            # Checkboxes are NOT converted inside code notes.
            after_text = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)
            self.assertIn("- [ ] not a checkbox", after_text)

            comment_off = note.index("# shell comment")
            self.assertTrue(self._has_tag(comment_off, self.hl.tag_code_token_tags["comment"]))
            self.assertFalse(self._has_tag(comment_off, self.hl.tag_h1))
            self.assertFalse(self._has_tag(note.index("https://example.com"), self.hl.tag_link))
            self.assertTrue(self._has_tag(note.index("if true"), self.hl.tag_code_token_tags["keyword"]))

            # Cursor in body: Ctrl+C with nothing selected copies entire code body.
            self.buf.place_cursor(self.buf.get_iter_at_offset(comment_off))
            self.assertTrue(self.editor._cursor_in_code_block())
            fake_clipboard = MagicMock()
            with patch.object(self.editor.textview, "get_clipboard", return_value=fake_clipboard):
                copied = self.editor.handle_code_copy_shortcut()
            self.assertTrue(copied)
            expected_body = note[len("code: Bash\n"):]
            fake_clipboard.set.assert_called_once_with(expected_body)
            self.assertEqual(self.editor.last_toast_message, "Code copied")

            # Selection active -> handle_code_copy_shortcut returns False for standard copy.
            self.buf.select_range(
                self.buf.get_iter_at_offset(comment_off),
                self.buf.get_iter_at_offset(comment_off + 5),
            )
            self.assertFalse(self.editor.handle_code_copy_shortcut())

            # shorten_link is disabled inside code notes/blocks.
            url_off = note.index("https://example.com/some/very/long/url") if "some" in note else note.index("https://example.com")
            self.buf.place_cursor(self.buf.get_iter_at_offset(url_off))
            self.editor.shorten_link()
            self.assertEqual(
                self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True),
                note,
            )

    def test_ctrl_c_in_fenced_block_and_default_language(self):
        old_lang = config.get("default_code_language", "")
        old_theme = config.get("code_theme", "adwaita")
        try:
            config.set("default_code_language", "python")
            config.set("code_theme", "monokai")
            self.hl.update_accent_colors()

            note = "Intro\n```\ndef greet():\n    return 1\n```\n"
            self.buf.set_text(note)
            self.hl.highlight()
            self.assertTrue(self._has_tag(note.index("def "), self.hl.tag_code_token_tags["keyword"]))

            self.buf.place_cursor(self.buf.get_iter_at_offset(note.index("greet")))
            fake_clipboard = MagicMock()
            with patch.object(self.editor.textview, "get_clipboard", return_value=fake_clipboard):
                self.assertTrue(self.editor.handle_code_copy_shortcut())
            fake_clipboard.set.assert_called_once_with("def greet():\n    return 1")
        finally:
            config.set("default_code_language", old_lang)
            config.set("code_theme", old_theme)
            self.hl.update_accent_colors()

    def test_wysiwyg_hidden_fences_and_tooltip_hover_never_crash(self):
        long_code_line = "value = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'"
        note = f"Intro\n```python\n{long_code_line}\n```\n@remindme Call Mom tomorrow 9am\nOutro"
        self.buf.set_text(note)
        self.buf.place_cursor(self.buf.get_end_iter())

        with patch.object(self.editor, "is_wysiwyg_enabled", return_value=True):
            self.hl.highlight()
            # Newline immediately before closing ``` must NEVER carry tag_invisible.
            nl_before_close = note.index("\n```\n")
            self.assertFalse(self._has_tag(nl_before_close, self.hl.tag_invisible))
            self.assertTrue(self._has_tag(nl_before_close + 1, self.hl.tag_invisible))

            win = Gtk.Window(default_width=460, default_height=360)
            win.set_child(self.editor)
            win.present()
            from gi.repository import GLib
            ctx = GLib.main_context_default()
            for _ in range(10):
                ctx.iteration(False)

            tooltip = Gtk.Tooltip() if hasattr(Gtk, "Tooltip") else MagicMock()
            for y in range(0, 320, 12):
                for x in range(20, 420, 40):
                    bx, by = self.editor.textview.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, x, y)
                    self.editor.textview.get_iter_at_location(bx, by)
                    self.editor.on_query_reminder_tooltip(self.editor.textview, x, y, False, tooltip)
            win.destroy()


if __name__ == "__main__":
    unittest.main()
