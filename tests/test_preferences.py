import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw
from whisp.dialogs.preferences import PreferencesDialog, ThemeSnippet, show_preferences_dialog
from whisp.config import config


class TestPreferences(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        self.mock_window = MagicMock()
        self.mock_window.carousel.get_n_pages.return_value = 0
        self.dialog = PreferencesDialog(self.mock_window)

    def test_preferences_dialog_init(self):
        self.assertIsInstance(self.dialog, Adw.PreferencesDialog)
        self.assertEqual(self.dialog.parent_window, self.mock_window)

    def test_theme_snippet(self):
        snippet = ThemeSnippet("blank")
        self.assertEqual(snippet.theme_id, "blank")
        self.assertTrue(snippet.has_css_class("theme-snippet-btn"))

    def test_live_preview_card_updates_on_theme_toggle(self):
        self.assertTrue(hasattr(self.dialog, "preview_card"))
        self.assertTrue(hasattr(self.dialog, "preview_textview"))
        snippet = ThemeSnippet("grid")
        snippet.set_active(True)
        self.dialog.on_theme_snippet_toggled(snippet)
        self.assertEqual(config.get("paper_theme"), "grid")
        self.assertTrue(self.dialog.preview_card.has_css_class("paper-grid"))

    def test_spacing_changed(self):
        dropdown = MagicMock()
        dropdown.get_selected_item().get_string.return_value = "1.5"
        self.dialog.on_spacing_changed(dropdown, None)
        self.assertEqual(config.get("line_spacing"), "1.5")
        self.mock_window.update_line_spacing.assert_called_once()

    def test_confirm_delete_changed(self):
        switch = MagicMock()
        switch.get_active.return_value = False
        self.dialog.on_confirm_delete_changed(switch, None)
        self.assertFalse(config.get("confirm_delete"))

    def test_link_switches_changed(self):
        old_d = config.get("detect_links", True)
        old_s = config.get("shorten_links", True)
        try:
            sw = MagicMock()
            sw.get_active.return_value = False
            self.dialog.on_shorten_links_changed(sw, None)
            self.assertFalse(config.get("shorten_links"))

            self.dialog.on_detect_links_changed(sw, None)
            self.assertFalse(config.get("detect_links"))
            self.assertFalse(self.dialog.shorten_links_row.get_sensitive())
        finally:
            config.set("detect_links", old_d)
            config.set("shorten_links", old_s)

    def test_startup_behavior_changed(self):
        dropdown = MagicMock()
        dropdown.get_selected.return_value = 1
        self.dialog.on_startup_behavior_changed(dropdown, None)
        self.assertEqual(config.get("startup_behavior"), "empty_note")

    def test_archive_days_changed(self):
        dropdown = MagicMock()
        dropdown.get_selected.return_value = 2
        self.dialog.on_archive_days_changed(dropdown, None)
        self.assertEqual(config.get("archive_days"), 30)

    def test_carousel_size_changed(self):
        dropdown = MagicMock()
        dropdown.get_selected.return_value = 1
        self.dialog.on_carousel_size_changed(dropdown, None)
        self.assertEqual(config.get("max_carousel_size"), 25)

    def test_show_preferences_dialog(self):
        dialog = show_preferences_dialog(self.mock_window)
        self.assertIsInstance(dialog, PreferencesDialog)

    def test_shortcut_reset(self):
        mock_btn = MagicMock()
        mock_shortcut_label = MagicMock()
        self.dialog.on_shortcut_reset(mock_btn, "win.new-note", mock_shortcut_label, mock_btn)
        mock_btn.set_visible.assert_called_with(False)
        mock_shortcut_label.set_accelerator.assert_called_once()

    def test_gtk_shortcut_label_fallback(self):
        import whisp.dialogs.preferences as pref_mod
        from gi.repository import Gtk
        orig_cls = pref_mod.ShortcutLabel
        try:
            pref_mod.ShortcutLabel = Gtk.ShortcutLabel
            dialog = PreferencesDialog(self.mock_window)
            self.assertIsInstance(dialog, Adw.PreferencesDialog)
        finally:
            pref_mod.ShortcutLabel = orig_cls

    def test_on_export_all_notes(self):
        from unittest.mock import patch
        with patch("whisp.dialogs.preferences.export_all_notes") as mock_export:
            self.dialog.on_export_all_notes(MagicMock())
            mock_export.assert_called_once_with(self.mock_window, toast_target=self.dialog)

    def test_default_search_replace_shortcuts_and_migration(self):
        import json, tempfile
        from pathlib import Path
        import whisp.config as cfg_mod

        self.assertEqual(cfg_mod.Config.DEFAULT_SHORTCUTS["win.search"], ["<Ctrl>o"])
        self.assertEqual(cfg_mod.Config.DEFAULT_SHORTCUTS["win.find-in-note"], ["<Ctrl>f"])
        self.assertEqual(cfg_mod.Config.DEFAULT_SHORTCUTS["win.find-and-replace"], ["<Ctrl>h"])

        # Verify legacy untouched defaults migrate once while custom overrides stay intact
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_cfg_dir = Path(tmpdir)
            tmp_cfg_file = tmp_cfg_dir / "config.json"
            tmp_state_dir = tmp_cfg_dir / "state"
            tmp_state_file = tmp_state_dir / "state.json"
            tmp_cfg_file.write_text(json.dumps({
                "shortcuts": {
                    "win.search": ["<Ctrl>f"],
                    "win.find-in-note": ["<Ctrl><Shift>f"],
                    "win.new-note": ["<Ctrl>t"],
                }
            }))

            orig_paths = (cfg_mod.CONFIG_DIR, cfg_mod.CONFIG_FILE, cfg_mod.STATE_DIR, cfg_mod.STATE_FILE)
            try:
                cfg_mod.CONFIG_DIR = tmp_cfg_dir
                cfg_mod.CONFIG_FILE = tmp_cfg_file
                cfg_mod.STATE_DIR = tmp_state_dir
                cfg_mod.STATE_FILE = tmp_state_file
                migrated_cfg = cfg_mod.Config()
                sc = migrated_cfg.get("shortcuts")
                self.assertEqual(sc["win.search"], ["<Ctrl>o"])
                self.assertEqual(sc["win.find-in-note"], ["<Ctrl>f"])
                self.assertEqual(sc["win.find-and-replace"], ["<Ctrl>h"])
                self.assertEqual(sc["win.new-note"], ["<Ctrl>t"])
            finally:
                cfg_mod.CONFIG_DIR, cfg_mod.CONFIG_FILE, cfg_mod.STATE_DIR, cfg_mod.STATE_FILE = orig_paths

    def test_developer_tab_hidden_by_default_and_active_in_dev_mode(self):
        import tempfile
        from pathlib import Path

        # Normal/Flatpak mode: Developer tab must never be attached
        self.assertFalse(getattr(config, "dev_mode", False))
        self.assertFalse(hasattr(self.dialog, "dev_page"))
        self.assertFalse(hasattr(self.dialog, "dev_always_banner_switch"))

        # --dev mode: Developer tab is attached and toggles/banner/seeding work
        orig_dev = config.dev_mode
        orig_banner = config.get("dev_always_show_update_banner", False)
        orig_data_dir = config.config_data.get("data_dir")
        try:
            config.dev_mode = True
            with tempfile.TemporaryDirectory() as tmpdir:
                config.config_data["data_dir"] = tmpdir
                dev_dialog = PreferencesDialog(self.mock_window)
                self.assertTrue(hasattr(dev_dialog, "dev_page"))
                self.assertEqual(dev_dialog.dev_page.get_title(), "Developer")
                self.assertTrue(hasattr(dev_dialog, "dev_always_banner_switch"))

                dev_dialog.dev_always_banner_switch.set_active(True)
                self.assertTrue(config.get("dev_always_show_update_banner"))
                self.mock_window.show_update_banner.assert_called_once()

                def _find_button_by_label(widget, target_label):
                    from gi.repository import Gtk
                    if isinstance(widget, Gtk.Button) and widget.get_label() == target_label:
                        return widget
                    child = widget.get_first_child()
                    while child is not None:
                        found = _find_button_by_label(child, target_label)
                        if found is not None:
                            return found
                        child = child.get_next_sibling()
                    return None

                seed_btn = _find_button_by_label(dev_dialog.dev_page, "Create")
                self.assertIsNotNone(seed_btn)
                assert seed_btn is not None
                seed_btn.emit("clicked")
                seeded = sorted(p.name for p in Path(tmpdir).glob("dev-sample-*.md"))
                self.assertEqual(seeded, ["dev-sample-code.md", "dev-sample-links.md", "dev-sample-reminders.md"])

                # Trigger Update Banner button directly
                show_btn = _find_button_by_label(dev_dialog.dev_page, "Show")
                self.assertIsNotNone(show_btn)
                assert show_btn is not None
                show_btn.emit("clicked")
                self.assertGreaterEqual(self.mock_window.show_update_banner.call_count, 2)
        finally:
            config.dev_mode = orig_dev
            config.set("dev_always_show_update_banner", orig_banner)
            if orig_data_dir is not None:
                config.config_data["data_dir"] = orig_data_dir


class TestNotesDirectoryChange(unittest.TestCase):
    """Change the notes directory of a real window and check the notes on disk and on screen."""

    @classmethod
    def setUpClass(cls):
        Adw.init()

    def setUp(self):
        import tempfile
        from pathlib import Path

        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.old_dir = Path(tmpdir.name) / "old"
        self.new_dir = Path(tmpdir.name) / "new"
        self.old_dir.mkdir()
        self.new_dir.mkdir()

        self.addCleanup(setattr, config, "data_dir", config.data_dir)
        self.addCleanup(config.set, "first_run", config.get("first_run"))
        config.set("first_run", False)

    def open_window(self, data_dir):
        from whisp.window import WhispWindow

        config.data_dir = data_dir
        window = WhispWindow()
        self.addCleanup(window.destroy)
        window.load_notes()
        return window

    def shown_notes(self, window):
        pages = [window.carousel.get_nth_page(i) for i in range(window.carousel.get_n_pages())]
        return {page.file_path for page in pages if not page.is_empty()}

    def test_window_uses_new_directory(self):
        (self.old_dir / "moved.md").write_text("# Moved", encoding="utf-8")
        (self.new_dir / "existing.md").write_text("# Existing", encoding="utf-8")
        window = self.open_window(self.old_dir)

        PreferencesDialog(window).migrate_to_dir(self.new_dir, MagicMock())

        self.assertEqual(self.shown_notes(window), {self.new_dir / "moved.md", self.new_dir / "existing.md"})

        window.save_metadata()
        self.assertTrue((self.new_dir / "metadata.json").exists())
        self.assertFalse((self.old_dir / "metadata.json").exists())

        window.perform_delete_file(self.new_dir / "existing.md")
        self.assertTrue((self.new_dir / ".trash" / "existing.md").exists())
        self.assertFalse((self.old_dir / ".trash").exists())

    def test_same_directory_through_another_path_keeps_metadata(self):
        import json

        alias = self.old_dir.parent / "alias"
        alias.symlink_to(self.new_dir)
        metadata = {"note.md": {"pinned": True}}
        (self.new_dir / "note.md").write_text("# Note", encoding="utf-8")
        (self.new_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        window = self.open_window(alias)

        PreferencesDialog(window).migrate_to_dir(self.new_dir, MagicMock())

        self.assertEqual(sorted(p.name for p in self.new_dir.iterdir()), ["metadata.json", "note.md"])
        self.assertEqual(json.loads((self.new_dir / "metadata.json").read_text(encoding="utf-8")), metadata)
        self.assertEqual(window.metadata, metadata)

    def test_undo_delete_does_not_touch_the_new_directory(self):
        for name in ("deleted.md", "kept.md"):
            (self.old_dir / name).write_text("# Old", encoding="utf-8")
        live_note = self.new_dir / "deleted.md"
        live_note.write_text("# New", encoding="utf-8")
        window = self.open_window(self.old_dir)
        window.perform_delete_file(self.old_dir / "deleted.md")

        PreferencesDialog(window).migrate_to_dir(self.new_dir, MagicMock())
        window.on_undo_delete()

        self.assertEqual(live_note.read_text(encoding="utf-8"), "# New")

    def test_search_lists_notes_of_the_new_directory(self):
        from whisp.search_popover import NoteSearchPopover

        (self.new_dir / "note.md").write_text("# Note", encoding="utf-8")
        window = self.open_window(self.old_dir)
        popover = NoteSearchPopover(window)

        PreferencesDialog(window).migrate_to_dir(self.new_dir, MagicMock())
        popover.populate_note_list()

        self.assertEqual(popover.note_listbox.get_row_at_index(0).file_path, self.new_dir / "note.md")

    def test_folder_that_whisp_cannot_see_is_refused(self):
        note = self.old_dir / "note.md"
        note.write_text("# Note", encoding="utf-8")
        window = self.open_window(self.old_dir)
        hidden_dir = self.new_dir / "hidden"
        file_dialog = MagicMock()
        file_dialog.select_folder_finish.return_value.get_path.return_value = str(hidden_dir)

        PreferencesDialog(window).on_folder_selected(file_dialog, None, MagicMock())

        self.assertTrue(note.exists())
        self.assertFalse(hidden_dir.exists())
        self.assertEqual(config.data_dir, self.old_dir)

        file_dialog.select_folder_finish.return_value.get_path.return_value = str(self.new_dir)
        PreferencesDialog(window).on_folder_selected(file_dialog, None, MagicMock())
        self.assertTrue((self.new_dir / "note.md").exists())


if __name__ == "__main__":
    unittest.main()
