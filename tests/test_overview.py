import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw

from whisp.config import config
from whisp.overview import (
    extract_note_preview,
    highlight_pango_markup,
    _find_in_overview_chrome,
    NoteThumbnail,
    NotesOverview,
)


class TestOverview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        self.mock_window = MagicMock()
        self.mock_window.metadata = {}
        self.mock_window.is_slate_mode = False
        self.mock_window.carousel.get_n_pages.return_value = 0
        self.tab_overview = Adw.TabOverview()
        self.overview = NotesOverview(self.mock_window, tab_overview=self.tab_overview)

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

    def test_note_thumbnail_init_and_update(self):
        thumb = NoteThumbnail("My Title", "Line 1\nLine 2")
        self.assertIsInstance(thumb, Gtk.Box)
        self.assertTrue(thumb.has_css_class("whisp-note-thumbnail"))
        self.assertEqual(thumb.title_label.get_text(), "My Title")
        self.assertEqual(thumb.body_label.get_text(), "Line 1\nLine 2")

        thumb.set_content("Updated", "New body")
        self.assertEqual(thumb.title_label.get_text(), "Updated")
        self.assertEqual(thumb.body_label.get_text(), "New body")

    def test_overview_init(self):
        self.assertIsInstance(self.overview.tab_view, Adw.TabView)
        self.assertIs(self.overview.tab_overview, self.tab_overview)
        self.assertIs(self.tab_overview.get_view(), self.overview.tab_view)
        self.assertTrue(self.tab_overview.get_enable_search())
        self.assertTrue(self.tab_overview.get_enable_new_tab())

    def test_populate_queue_order_and_pinned_tabs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            old_note = tmp_path / "old.md"
            new_note = tmp_path / "new.md"
            pinned_note = tmp_path / "pinned.md"
            blank_note = tmp_path / "blank.md"

            old_note.write_text("# Old Note\nFirst body", encoding="utf-8")
            new_note.write_text("# New Note\nSecond body", encoding="utf-8")
            pinned_note.write_text("# Pinned Note\nImportant body", encoding="utf-8")
            blank_note.write_text("   \n", encoding="utf-8")

            now = time.time()
            os.utime(old_note, (now - 100, now - 100))
            os.utime(new_note, (now - 10, now - 10))
            os.utime(pinned_note, (now - 50, now - 50))

            self.mock_window.metadata = {"pinned.md": {"pinned": True}}
            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

            # 3 non-blank notes + persistent trailing Default card
            self.assertEqual(self.overview.tab_view.get_n_pages(), 4)
            self.assertEqual(self.overview.tab_view.get_n_pinned_pages(), 1)

            p0 = self.overview.tab_view.get_nth_page(0)
            p1 = self.overview.tab_view.get_nth_page(1)
            p2 = self.overview.tab_view.get_nth_page(2)
            p3 = self.overview.tab_view.get_nth_page(3)

            self.assertEqual(p0.get_title(), "Pinned Note")
            self.assertTrue(p0.get_pinned())
            self.assertIn("Important body", p0.get_keyword())
            self.assertTrue(p0.get_live_thumbnail())

            self.assertEqual(p1.get_title(), "Old Note")
            self.assertFalse(p1.get_pinned())
            self.assertEqual(p2.get_title(), "New Note")
            self.assertFalse(p2.get_pinned())
            self.assertIs(p3, self.overview._draft_page)
            self.assertEqual(p3.get_title(), "Default")
            self.assertEqual(p3.get_child().title_label.get_text(), "")
            self.assertEqual(p3.get_child().body_label.get_text(), "")
            self.assertFalse(p3.get_pinned())

            wt = _find_in_overview_chrome(self.tab_overview, Adw.WindowTitle)
            self.assertIsNotNone(wt)
            self.assertEqual(wt.get_title(), "4 Notes")

    def test_reorder_updates_metadata_and_carousel(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            n1 = tmp_path / "note1.md"
            n2 = tmp_path / "note2.md"
            n1.write_text("# First\nBody 1", encoding="utf-8")
            n2.write_text("# Second\nBody 2", encoding="utf-8")

            now = time.time()
            os.utime(n1, (now - 50, now - 50))
            os.utime(n2, (now - 10, now - 10))

            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

            p2 = self.overview.tab_view.get_nth_page(1)
            self.overview.tab_view.reorder_page(p2, 0)

            self.assertEqual(self.mock_window.metadata.get("note_order"), ["note2.md", "note1.md"])
            self.mock_window.save_metadata.assert_called_once()
            self.mock_window.reorder_carousel_to_match_notes.assert_called_once_with(["note2.md", "note1.md"])

    def test_create_tab_and_close_page_without_confirmation(self):
        btn_content = _find_in_overview_chrome(self.tab_overview, Adw.ButtonContent)
        self.assertIsNotNone(btn_content)
        self.assertEqual(btn_content.get_label(), "New _Note")

        entry = _find_in_overview_chrome(self.tab_overview, Gtk.SearchEntry)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.get_placeholder_text(), "Search notes")

        wt = _find_in_overview_chrome(self.tab_overview, Adw.WindowTitle)
        self.assertIsNotNone(wt)
        self.assertEqual(wt.get_title(), "0 Notes")

        p = self.overview._on_create_tab(self.tab_overview)
        self.assertIs(p, self.overview._draft_page)
        self.assertEqual(p.get_title(), "Default")
        self.assertTrue(self.overview._creating_tab)

        # Simulate close_page on a real note when confirm_delete is False
        path = Path("/tmp/test_close_note.md")
        thumb = NoteThumbnail("Closing", "Body")
        note_page = self.overview.tab_view.append(thumb)
        note_page.set_title("Closing")
        self.overview._page_to_path[note_page] = path
        self.overview._path_to_page[path.name] = note_page

        orig_confirm = config.get("confirm_delete", True)
        try:
            config.config_data["confirm_delete"] = False
            self.overview.tab_view.close_page(note_page)
        finally:
            config.config_data["confirm_delete"] = orig_confirm

        self.mock_window.perform_delete_file.assert_called_once_with(path)
        self.assertNotIn(note_page, self.overview._page_to_path)

    def test_update_editor_page_fast_path(self):
        path = Path("/tmp/live_edit.md")
        thumb = NoteThumbnail("Old Title", "Old Body")
        page = self.overview.tab_view.append(thumb)
        page.set_title("Old Title")
        self.overview._page_to_path[page] = path
        self.overview._path_to_page[path.name] = page

        mock_editor = MagicMock()
        mock_editor.file_path = path
        mock_editor.buffer.get_bounds.return_value = ("s", "e")
        mock_editor.buffer.get_text.return_value = "# Live Title\nUpdated body content"

        self.overview.update_editor_page(mock_editor)
        self.assertEqual(page.get_title(), "Live Title")
        self.assertIn("Updated body content", page.get_keyword())
        self.assertEqual(thumb.title_label.get_text(), "Live Title")
        self.assertEqual(thumb.body_label.get_text(), "Updated body content")

    def test_search_highlighting_and_deep_snippet_extraction(self):
        markup = highlight_pango_markup("Alpha <Beta> Gamma beta", "beta")
        self.assertIn("&lt;", markup)
        self.assertIn('<span background="#f5c211"', markup)
        self.assertEqual(markup.count("background=\"#f5c211\""), 2)

        lines = ["# Big Note"] + [f"Line {i}" for i in range(1, 25)] + ["Hidden needle here", "Line 26"]
        content = "\n".join(lines)
        title, preview = extract_note_preview(content, max_lines=12, query="needle")
        self.assertEqual(title, "Big Note")
        self.assertIn("Hidden needle here", preview)

        thumb = NoteThumbnail("Big Note", "Line 1", raw_content=content)
        changed = thumb.set_search_query("needle")
        self.assertTrue(changed)
        self.assertTrue(thumb.body_label.get_use_markup())
        self.assertIn("needle", thumb.body_label.get_label())

        thumb.set_search_query("")
        self.assertFalse(thumb.body_label.get_use_markup())
        self.assertEqual(thumb.body_label.get_text(), "Line 1")

    def test_close_overview_jumps_without_carousel_animation(self):
        path = Path("/tmp/jump_note.md")
        thumb = NoteThumbnail("Jump Target", "Body")
        page = self.overview.tab_view.append(thumb)
        page.set_title("Jump Target")
        self.overview._page_to_path[page] = path
        self.overview._path_to_page[path.name] = page
        self.tab_overview.set_open(True)
        self.overview.activate_search("Jump")
        self.overview._opened_from_blank = False
        self.overview._page_selected_in_overview = True
        self.overview.tab_view.set_selected_page(page)

        # Before close, search highlight is active on the matching thumbnail
        self.assertTrue(thumb.title_label.get_use_markup())
        self.tab_overview.set_open(False)

        # Cleanup timer is scheduled post-close rather than resetting before zoom starts
        self.assertIsNotNone(self.overview._search_reset_timeout_id)
        self.mock_window.open_note_at_match.assert_called_once_with(path, match_term="", animate=False)

        self.tab_overview.set_open(True)
        self.overview._creating_tab = True
        self.tab_overview.set_open(False)
        self.mock_window.on_new_note.assert_called_once_with(animate=False)

    def test_populate_preserves_existing_pages_when_order_unchanged(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            n1 = tmp_path / "a.md"
            n2 = tmp_path / "b.md"
            n1.write_text("# First\nBody A", encoding="utf-8")
            n2.write_text("# Second\nBody B", encoding="utf-8")

            now = time.time()
            os.utime(n1, (now - 20, now - 20))
            os.utime(n2, (now - 10, now - 10))

            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
                p0_first = self.overview.tab_view.get_nth_page(0)
                p1_first = self.overview.tab_view.get_nth_page(1)

                n2.write_text("# Second Edited\nUpdated B", encoding="utf-8")
                os.utime(n2, (now - 5, now - 5))
                self.overview.populate()

                self.assertIs(self.overview.tab_view.get_nth_page(0), p0_first)
                self.assertIs(self.overview.tab_view.get_nth_page(1), p1_first)
                self.assertEqual(p1_first.get_title(), "Second Edited")
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

    def test_unsaved_live_note_appears_immediately_and_default_draft_promotes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            existing = tmp_path / "existing.md"
            existing.write_text("# Existing\nSaved content", encoding="utf-8")

            mock_live_ed = MagicMock()
            unsaved_path = tmp_path / "unsaved_draft.md"  # intentionally NOT written to disk yet
            mock_live_ed.file_path = unsaved_path
            mock_live_ed.is_empty.return_value = True
            mock_live_ed.buffer.get_bounds.return_value = ("s", "e")
            mock_live_ed.buffer.get_text.return_value = ""

            self.mock_window.carousel.get_n_pages.return_value = 1
            self.mock_window.carousel.get_nth_page.return_value = mock_live_ed

            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
                self.overview.sync_selected_editor(mock_live_ed)

                # Selected card should be the trailing 'Default' draft page, not Existing
                sel = self.overview.tab_view.get_selected_page()
                self.assertIs(sel, self.overview._draft_page)
                self.assertEqual(sel.get_title(), "Default")

                # Typing into Default promotes it AND keeps a fresh trailing Default card
                mock_live_ed.is_empty.return_value = False
                mock_live_ed.buffer.get_text.return_value = "# Quick Thought\nWritten right now"
                self.overview.update_editor_page(mock_live_ed)

                self.assertIsNotNone(self.overview._draft_page)
                self.assertIsNot(self.overview._draft_page, sel)
                self.assertEqual(self.overview._draft_page.get_title(), "Default")
                self.assertIn(unsaved_path.name, self.overview._path_to_page)
                promoted_page = self.overview._path_to_page[unsaved_path.name]
                self.assertIs(promoted_page, sel)
                self.assertEqual(promoted_page.get_title(), "Quick Thought")
                self.assertIn("Written right now", promoted_page.get_keyword())
                self.assertEqual(self.overview.tab_view.get_n_pages(), 3)
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

    def test_closing_default_draft_card_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            (tmp_path / "one.md").write_text("# One\nBody", encoding="utf-8")
            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
                dp = self.overview._ensure_draft_page()
                self.overview.tab_view.close_page(dp)
                # Should remain open with a warning toast
                self.assertIs(self.overview._draft_page, dp)
                self.assertEqual(self.overview.tab_view.get_n_pages(), 2)
                self.mock_window.toast_overlay.add_toast.assert_called()
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

    def test_dehydrate_and_rehydrate_via_content_provider(self):
        thumb = NoteThumbnail(
            "Title",
            "Preview",
            content_provider=lambda: "# Title\nDeep line with needle inside",
        )
        self.assertTrue(thumb._hydrated)
        thumb.dehydrate()
        self.assertFalse(thumb._hydrated)
        self.assertEqual(thumb.title_label.get_text(), "")
        self.assertEqual(thumb.body_label.get_text(), "")

        thumb.set_content("Title", "Preview")
        self.assertTrue(thumb._hydrated)
        self.assertTrue(thumb.set_search_query("needle"))
        self.assertIn("needle", thumb.body_label.get_label())

    def test_windowed_population_preserves_count_order_and_searches_unloaded_notes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            now = time.time()
            for i in range(75):
                f = tmp_path / f"note_{i:03d}.md"
                body = "NeedleTarget hidden here" if i == 0 else f"Regular note body {i}"
                f.write_text(f"# Note {i}\n{body}", encoding="utf-8")
                os.utime(f, (now - (100 - i), now - (100 - i)))

            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()

                # Only newest 60 unpinned notes + trailing Default card are materialized
                self.assertEqual(self.overview.tab_view.get_n_pages(), 61)
                self.assertEqual(len(self.overview._unloaded_prefix), 15)
                self.assertNotIn("note_000.md", self.overview._path_to_page)

                wt = _find_in_overview_chrome(self.tab_overview, Adw.WindowTitle)
                self.assertIsNotNone(wt)
                self.assertEqual(wt.get_title(), "76 Notes")

                # Reordering materialized notes must preserve unloaded older prefix in metadata
                last_real = self.overview.tab_view.get_nth_page(59)
                self.overview.tab_view.reorder_page(last_real, 0)
                saved_order = self.mock_window.metadata.get("note_order", [])
                self.assertEqual(len(saved_order), 75)
                self.assertEqual(saved_order[0], "note_000.md")

                # Searching finds and materializes unloaded older notes, then trims on reset
                self.tab_overview.set_open(True)
                self.overview.activate_search("NeedleTarget")
                self.assertIn("note_000.md", self.overview._path_to_page)
                self.assertIn("note_000.md", self.overview._search_injected)
                injected_page = self.overview._path_to_page["note_000.md"]
                self.assertTrue(injected_page.get_child().body_label.get_use_markup())

                self.overview._reset_search_state()
                self.assertNotIn("note_000.md", self.overview._path_to_page)
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

    def test_search_narrowing_from_broad_query_and_editing_unloaded_note(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            now = time.time()
            # 160 notes so unloaded_prefix has 100 notes (> MAX_SEARCH_CARDS = 80)
            for i in range(160):
                f = tmp_path / f"note_{i:03d}.md"
                body = "apple_unique_target" if i == 95 else f"alpha generic line {i}"
                f.write_text(f"# Alpha {i}\n{body}", encoding="utf-8")
                os.utime(f, (now - (200 - i), now - (200 - i)))

            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
                self.assertEqual(len(self.overview._unloaded_prefix), 100)
                self.assertNotIn("note_095.md", self.overview._path_to_page)

                # Broad query saturates MAX_SEARCH_CARDS (notes 000..079)
                self.tab_overview.set_open(True)
                self.overview.activate_search("alpha")
                self.assertEqual(len(self.overview._search_injected), 80)
                self.assertNotIn("note_095.md", self.overview._path_to_page)

                # Refining query must evict non-matching injected pages and find note_095
                self.overview.activate_search("apple_unique_target")
                self.assertIn("note_095.md", self.overview._path_to_page)
                self.assertNotIn("note_000.md", self.overview._path_to_page)

                self.overview._reset_search_state()
                self.tab_overview.set_open(False)

                # Editing an older unloaded note must not hijack the trailing Default draft card
                old_file = tmp_path / "note_010.md"
                mock_old_ed = MagicMock()
                mock_old_ed.file_path = old_file
                mock_old_ed.buffer.get_bounds.return_value = ("s", "e")
                mock_old_ed.buffer.get_text.return_value = "# Edited Old Note\nFresh content"

                draft_before = self.overview._draft_page
                self.overview.update_editor_page(mock_old_ed)
                self.assertIs(self.overview._draft_page, draft_before)
                self.assertEqual(self.overview._draft_page.get_title(), "Default")
                self.assertIn("note_010.md", self.overview._path_to_page)
                self.assertTrue(all(p.name != "note_010.md" for p in self.overview._unloaded_prefix))
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

    def test_pinned_tabs_preserve_chronological_and_custom_order(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            first_pin = tmp_path / "pin1.md"
            second_pin = tmp_path / "pin2.md"
            unpinned = tmp_path / "other.md"

            first_pin.write_text("# First Pinned\nFirst", encoding="utf-8")
            second_pin.write_text("# Second Pinned\nSecond", encoding="utf-8")
            unpinned.write_text("# Regular\nBody", encoding="utf-8")

            now = time.time()
            os.utime(first_pin, (now - 100, now - 100))
            os.utime(second_pin, (now - 20, now - 20))
            os.utime(unpinned, (now - 50, now - 50))

            self.mock_window.metadata = {
                "pin1.md": {"pinned": True},
                "pin2.md": {"pinned": True},
            }
            orig_data_dir = config.config_data.get("data_dir")
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir

            # First (older) pinned note comes first, second pinned note second.
            self.assertEqual(self.overview.tab_view.get_n_pinned_pages(), 2)
            self.assertEqual(self.overview.tab_view.get_nth_page(0).get_title(), "First Pinned")
            self.assertEqual(self.overview.tab_view.get_nth_page(1).get_title(), "Second Pinned")

            # Dragging second pinned tab to position 0 updates pinned_order and carousel.
            p_second = self.overview.tab_view.get_nth_page(1)
            self.overview.tab_view.reorder_page(p_second, 0)
            self.assertEqual(self.mock_window.metadata.get("pinned_order"), ["pin2.md", "pin1.md"])
            self.mock_window.reorder_carousel_to_match_notes.assert_called_once_with(["other.md"])

            # Re-populating keeps custom pinned_order intact.
            try:
                config.config_data["data_dir"] = str(tmp_path)
                self.overview.populate()
            finally:
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir
            self.assertEqual(self.overview.tab_view.get_nth_page(0).get_title(), "Second Pinned")
            self.assertEqual(self.overview.tab_view.get_nth_page(1).get_title(), "First Pinned")

    def test_window_pinning_sequential_order_keeps_first_pinned_first(self):
        import whisp.window as win_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            f1 = tmp_path / "p1.md"
            f2 = tmp_path / "p2.md"
            f3 = tmp_path / "n3.md"
            f1.write_text("# First\nOne", encoding="utf-8")
            f2.write_text("# Second\nTwo", encoding="utf-8")
            f3.write_text("# Third\nThree", encoding="utf-8")

            orig_data_dir = config.config_data.get("data_dir")
            orig_win_dir = win_mod.DATA_DIR
            try:
                config.config_data["data_dir"] = str(tmp_path)
                win_mod.DATA_DIR = tmp_path
                win = win_mod.WhispWindow()
                win.metadata = {}
                win.carousel.remove(win.carousel.get_nth_page(0)) if win.carousel.get_n_pages() else None
                ed1 = win.add_note(str(f1), grab_focus=False)
                ed2 = win.add_note(str(f2), grab_focus=False)
                win.add_note(str(f3), grab_focus=False)

                fake_btn = MagicMock()
                fake_btn.get_active.return_value = True

                win.carousel.scroll_to(ed1, False)
                win.get_current_page_index = lambda: 0
                win.on_pin_note_toggled(fake_btn)

                win.get_current_page_index = lambda: 1
                win.on_pin_note_toggled(fake_btn)

                self.assertEqual(win.metadata.get("pinned_order"), ["p1.md", "p2.md"])
                self.assertIs(win.carousel.get_nth_page(0), ed1)
                self.assertIs(win.carousel.get_nth_page(1), ed2)
                win.destroy()
            finally:
                win_mod.DATA_DIR = orig_win_dir
                if orig_data_dir is not None:
                    config.config_data["data_dir"] = orig_data_dir


if __name__ == "__main__":
    unittest.main()
