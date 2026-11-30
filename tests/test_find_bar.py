import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gdk

from whisp.editor import NoteEditor
from whisp.find_bar import FindBar


class TestFindBar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        self.editor = NoteEditor()
        self.editor.buffer.set_text("Note\nAlpha alpha beta\nAlphabet 123\nalpha")
        self.editor.buffer.place_cursor(self.editor.buffer.get_start_iter())

        self.mock_window = MagicMock()
        self.mock_window.get_current_editor.return_value = self.editor
        self.find_bar = FindBar(self.mock_window)

    def test_open_find_with_selection_prefills_entry(self):
        start = self.editor.buffer.get_iter_at_offset(5)
        end = self.editor.buffer.get_iter_at_offset(10)
        self.editor.buffer.select_range(start, end)

        self.find_bar.open_find()
        self.assertTrue(self.find_bar.get_reveal_child())
        self.assertEqual(self.find_bar.search_entry.get_text(), "Alpha")
        self.assertEqual(len(self.find_bar.matches), 4)
        self.assertEqual(self.find_bar.match_label.get_text(), "1/4")
        self.assertTrue(self.find_bar.prev_btn.get_sensitive())
        self.assertTrue(self.find_bar.next_btn.get_sensitive())

    def _set_query(self, text: str) -> None:
        self.find_bar.search_entry.set_text(text)
        self.find_bar.search_entry.emit("search-changed")

    def test_navigation_next_and_prev_wraps(self):
        self.find_bar.open_find()
        self._set_query("alpha")
        self.assertEqual(self.find_bar.current_index, 0)
        self.assertEqual(self.find_bar.match_label.get_text(), "1/4")

        self.find_bar.find_next()
        self.assertEqual(self.find_bar.current_index, 1)
        self.assertEqual(self.find_bar.match_label.get_text(), "2/4")

        # Wrap backward from index 0 to index 3
        self.find_bar.find_prev()
        self.assertEqual(self.find_bar.current_index, 0)
        self.find_bar.find_prev()
        self.assertEqual(self.find_bar.current_index, 3)
        self.assertEqual(self.find_bar.match_label.get_text(), "4/4")

    def test_case_sensitive_and_whole_word_and_regex(self):
        self.find_bar.open_find()
        self._set_query("Alpha")

        # Case sensitive: matches "Alpha" and "Alphabet" (2)
        self.find_bar.case_check.set_active(True)
        self.assertEqual(len(self.find_bar.matches), 2)

        # Case sensitive + Whole word: matches only "Alpha" (1)
        self.find_bar.whole_word_check.set_active(True)
        self.assertEqual(len(self.find_bar.matches), 1)

        # Reset and test regex
        self.find_bar.case_check.set_active(False)
        self.find_bar.whole_word_check.set_active(False)
        self.find_bar.regex_check.set_active(True)
        self._set_query(r"\d+")
        self.assertEqual(len(self.find_bar.matches), 1)
        self.assertEqual(self.find_bar.match_label.get_text(), "1/1")

        # Invalid regex shows error state without crashing
        self._set_query("[unclosed")
        self.assertEqual(self.find_bar.matches, [])
        self.assertTrue(self.find_bar.search_entry.has_css_class("error"))
        self.assertFalse(self.find_bar.next_btn.get_sensitive())

    def test_close_find_clears_highlights(self):
        self.find_bar.open_find()
        self._set_query("alpha")
        self.assertEqual(self.editor.highlighter.search_term, "alpha")

        self.find_bar.close_find()
        self.assertFalse(self.find_bar.get_reveal_child())
        self.assertEqual(self.editor.highlighter.search_term, "")
        self.assertEqual(self.find_bar.matches, [])

    def test_escape_in_editor_closes_find_bar(self):
        self.mock_window.find_bar = self.find_bar
        self.editor.window = self.mock_window

        self.find_bar.open_find()
        self._set_query("alpha")
        self.assertTrue(self.find_bar.get_reveal_child())

        # User writes in the note without closing search bar, then presses Esc
        handled = self.editor.on_key_pressed_bubble(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0))
        self.assertTrue(handled)
        self.assertFalse(self.find_bar.get_reveal_child())
        self.assertEqual(self.editor.highlighter.search_term, "")

    def test_window_escape_closes_find_bar(self):
        from whisp.window import WhispWindow
        self.mock_window.find_bar = self.find_bar
        self.find_bar.open_find()
        self._set_query("alpha")
        self.assertTrue(self.find_bar.get_reveal_child())

        handled = WhispWindow.on_window_key_pressed(self.mock_window, None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0))
        self.assertTrue(handled)
        self.assertFalse(self.find_bar.get_reveal_child())


if __name__ == "__main__":
    unittest.main()
