import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw
from whisp.overview import (
    extract_note_preview,
    build_highlighted_markup,
    NewNoteCard,
    NoteCard,
    NotesOverview,
)


class TestOverview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        self.mock_window = MagicMock()
        self.mock_window.metadata = {}
        self.mock_window.carousel.get_n_pages.return_value = 0
        self.search_entry = Gtk.SearchEntry()
        self.overview = NotesOverview(self.mock_window, self.search_entry)

    def test_extract_note_preview_empty(self):
        title, preview = extract_note_preview("")
        self.assertIn("Note", title)
        self.assertEqual(preview, "")

    def test_extract_note_preview_markdown(self):
        content = "# Shopping List\n- Apples\n- Oranges\n### Dairy\n[ ] Milk"
        title, preview = extract_note_preview(content)
        self.assertEqual(title, "Shopping List")
        self.assertIn("Apples", preview)
        self.assertIn("Dairy", preview)
        self.assertNotIn("- Apples", preview)
        self.assertNotIn("###", preview)

    def test_build_highlighted_markup(self):
        markup = build_highlighted_markup("Hello world", "world")
        self.assertIn('<span background="#f9f06b" color="#000000">world</span>', markup)
        self.assertIn("Hello", markup)

    def test_new_note_card_init(self):
        card = NewNoteCard(self.overview)
        self.assertIsInstance(card, Gtk.Box)
        self.assertTrue(card.has_css_class("card"))
        self.assertTrue(card.has_css_class("whisp-new-note-card"))
        self.assertIsNotNone(card.shortcut_badge)
        self.assertTrue(card.shortcut_badge.has_css_class("whisp-shortcut-badge"))
        self.assertIn("Ctrl+N", card.shortcut_badge.get_text())

    def test_note_card_init(self):
        path = Path("test_note.md")
        card = NoteCard(self.overview, path, "My Title", "My preview text", is_pinned=True)
        self.assertEqual(card.file_path, path)
        self.assertEqual(card.title_text, "My Title")
        self.assertEqual(card.preview_text, "My preview text")
        self.assertTrue(card.is_pinned)
        self.assertTrue(card.pin_icon.get_visible())

        # Test highlighting
        card.set_highlighted("Title")
        self.assertTrue(card.title_label.get_use_markup())
        self.assertEqual(card.title_label.get_text(), "My Title")

        card.set_highlighted("")
        self.assertEqual(card.title_label.get_text(), "My Title")

        card_active = NoteCard(self.overview, path, "Active Note", "Preview", is_active=True)
        self.assertTrue(card_active.is_active)
        self.assertTrue(card_active.has_css_class("active-note"))
        card_active.set_content("Active Note 2", "Preview 2", is_pinned=False, is_active=False)
        self.assertFalse(card_active.has_css_class("active-note"))

    def test_overview_init(self):
        self.assertIsInstance(self.overview, Gtk.Box)
        self.assertIsInstance(self.overview.search_entry, Gtk.SearchEntry)
        self.assertIsInstance(self.overview.flow_box, Gtk.FlowBox)
        self.assertIsInstance(self.overview.status_page, Adw.StatusPage)

    def test_child_activated_new_note(self):
        new_card = NewNoteCard(self.overview)
        self.overview.flow_box.append(new_card)
        flow_child = new_card.get_parent()

        self.overview.on_child_activated(self.overview.flow_box, flow_child)
        self.mock_window.on_new_note.assert_called_once()
        self.mock_window.switch_to_editor.assert_called_once()

    def test_child_activated_note_card(self):
        path = Path("my_doc.md")
        note_card = NoteCard(self.overview, path, "Doc", "Preview")
        self.overview.flow_box.append(note_card)
        flow_child = note_card.get_parent()

        self.overview.on_child_activated(self.overview.flow_box, flow_child)
        self.mock_window.open_note_at_match.assert_called_once_with(path, match_term="")
        self.mock_window.switch_to_editor.assert_called_once()

    def test_reorder_cards(self):
        path1 = Path("note1.md")
        path2 = Path("note2.md")
        c1 = NoteCard(self.overview, path1, "N1", "P1")
        c2 = NoteCard(self.overview, path2, "N2", "P2")

        self.overview.flow_box.append(c1)
        self.overview.flow_box.append(c2)

        # Move note2 to note1's position
        self.overview.on_card_reordered(str(path2), path1)

        self.assertIn("note_order", self.mock_window.metadata)
        self.mock_window.save_metadata.assert_called_once()
        self.mock_window.reorder_carousel_to_match_notes.assert_called_once()


if __name__ == "__main__":
    unittest.main()
