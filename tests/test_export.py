import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw

from whisp.dialogs.export import (
    slugify_note_title,
    collect_notes_for_export,
    build_notes_zip_bytes,
    export_all_notes,
)


class TestExportZip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()

    def test_slugify_note_title(self):
        self.assertEqual(slugify_note_title("# Shopping List!\n- Milk"), "shopping-list")
        self.assertEqual(slugify_note_title("One two three four five six"), "one-two-three-four-five")
        self.assertEqual(slugify_note_title("My   Spaced\tTitle"), "my-spaced-title")
        self.assertEqual(slugify_note_title("---"), "note")
        self.assertEqual(slugify_note_title("   \n  ", default="untitled-note"), "untitled-note")

    def test_collect_notes_pinned_folder_and_deduplication(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            trash_dir = data_dir / ".trash"
            trash_dir.mkdir()

            # Pinned note on disk
            (data_dir / "a.md").write_text("# Meeting Notes\nAction items", encoding="utf-8")
            # Second pinned note with same title -> deduplicated inside Pinned/
            (data_dir / "b.md").write_text("# Meeting Notes\nSecond copy", encoding="utf-8")
            # Unpinned note with same title -> at root (no collision with Pinned/)
            (data_dir / "c.md").write_text("# Meeting Notes\nUnpinned copy", encoding="utf-8")
            # Empty note -> skipped
            (data_dir / "empty.md").write_text("   \n\t ", encoding="utf-8")
            # Trashed note -> excluded
            (trash_dir / "trashed.md").write_text("# Trashed Note\nShould not appear", encoding="utf-8")
            # Metadata file -> excluded
            meta = {"a.md": {"pinned": True}, "b.md": {"pinned": True}, "c.md": {"pinned": False}}
            (data_dir / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")

            # Live unsaved edit overriding b.md in carousel
            mock_editor = MagicMock()
            mock_editor.file_path = data_dir / "b.md"
            mock_editor.buffer.get_bounds.return_value = ("start", "end")
            mock_editor.buffer.get_text.return_value = "# Meeting Notes\nLive edited content"

            mock_window = MagicMock()
            mock_window.metadata = meta
            mock_window.carousel.get_n_pages.return_value = 1
            mock_window.carousel.get_nth_page.return_value = mock_editor

            entries = collect_notes_for_export(mock_window, data_dir=data_dir)
            archive_map = dict(entries)

            self.assertEqual(len(entries), 3)
            self.assertIn("Pinned/meeting-notes.md", archive_map)
            self.assertIn("Pinned/meeting-notes-2.md", archive_map)
            self.assertIn("meeting-notes.md", archive_map)

            # Verify no spaces in any filename
            for arcname in archive_map:
                self.assertNotIn(" ", arcname)

            # Verify live buffer took precedence for b.md
            combined_pinned = archive_map["Pinned/meeting-notes.md"] + archive_map["Pinned/meeting-notes-2.md"]
            self.assertIn("Live edited content", combined_pinned)
            self.assertNotIn("Second copy", combined_pinned)

            # Verify ZIP archive round-trip
            zip_bytes = build_notes_zip_bytes(entries)
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                names = set(zf.namelist())
                self.assertEqual(
                    names,
                    {"Pinned/meeting-notes.md", "Pinned/meeting-notes-2.md", "meeting-notes.md"},
                )
                self.assertEqual(zf.read("meeting-notes.md").decode("utf-8"), "# Meeting Notes\nUnpinned copy")

    def test_export_all_notes_empty_shows_toast(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            mock_window = MagicMock()
            mock_window.metadata = {}
            mock_window.carousel.get_n_pages.return_value = 0
            mock_toast_target = MagicMock()

            with patch("whisp.dialogs.export.Gtk.FileDialog") as mock_fd:
                export_all_notes(mock_window, toast_target=mock_toast_target, data_dir=data_dir)
                mock_fd.assert_not_called()
                mock_toast_target.add_toast.assert_called_once()

    def test_export_all_notes_opens_zip_save_dialog(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            (data_dir / "note1.md").write_text("Hello World", encoding="utf-8")
            mock_window = MagicMock()
            mock_window.metadata = {}
            mock_window.carousel.get_n_pages.return_value = 0
            mock_toast_target = MagicMock()

            with patch("whisp.dialogs.export.Gtk.FileDialog") as mock_fd:
                dialog_inst = mock_fd.return_value
                export_all_notes(mock_window, toast_target=mock_toast_target, data_dir=data_dir)
                mock_fd.assert_called_once()
                initial_name = dialog_inst.set_initial_name.call_args[0][0]
                self.assertTrue(initial_name.startswith("whisp-notes-"))
                self.assertTrue(initial_name.endswith(".zip"))
                dialog_inst.save.assert_called_once()


if __name__ == "__main__":
    unittest.main()
