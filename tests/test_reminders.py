from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk

from whisp.editor import NoteEditor
from whisp.reminders import (
    ReminderManager,
    parse_reminder_line,
    wrap_line_strikethrough,
)


class TestReminderParser(unittest.TestCase):
    def setUp(self):
        # Sunday, Dec 6, 2026 at 10:00 AM
        self.now = datetime(2026, 12, 6, 10, 0, 0)

    def test_at6pm_merged_time_same_day(self):
        parsed = parse_reminder_line("@remindme Take out tash at6pm", now=self.now)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task, "Take out tash")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 6, 18, 0, 0))

    def test_tomorrow_defaults_to_9am(self):
        parsed = parse_reminder_line("@remindme Buy a lotree tomorrow", now=self.now)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task, "Buy a lotree")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 7, 9, 0, 0))

    def test_passed_time_rolls_to_next_day(self):
        evening = datetime(2026, 12, 6, 19, 30, 0)
        parsed = parse_reminder_line("@remindme Take out trash at 6pm", now=evening)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task, "Take out trash")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 7, 18, 0, 0))

    def test_relative_duration(self):
        parsed = parse_reminder_line("@remindme Check tea in 20 mins", now=self.now)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task, "Check tea")
        self.assertEqual(parsed.due_at, self.now + timedelta(minutes=20))

    def test_weekday_and_time(self):
        parsed = parse_reminder_line("@remindme Dentist next Wednesday at 2:30pm", now=self.now)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task, "Dentist")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 9, 14, 30, 0))

    def test_numbers_in_task_not_confused_for_time(self):
        parsed = parse_reminder_line("@remindme Buy 2 apples tomorrow", now=self.now)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task, "Buy 2 apples")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 7, 9, 0, 0))

    def test_missing_time_returns_none(self):
        self.assertIsNone(parse_reminder_line("@remindme Buy milk", now=self.now))

    def test_completed_strikethrough_ignored(self):
        self.assertIsNone(parse_reminder_line("~~@remindme Buy milk tomorrow~~", now=self.now))


class TestReminderManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.reminders_file = self.root / "reminders.json"
        self.note_path = self.root / "note1.md"

    def tearDown(self):
        self.tmp.cleanup()

    def test_notified_nicely_strikes_through_disk_line(self):
        line = "@remindme Take out tash at6pm"
        self.note_path.write_text(f"Notes\n{line}\nLater", encoding="utf-8")

        notified = []
        mgr = ReminderManager(
            reminders_file=self.reminders_file,
            notifier=lambda r: (notified.append(r), True)[1],
        )
        now = datetime(2026, 12, 6, 10, 0, 0)
        entry, status = mgr.upsert_for_line(self.note_path, line, now=now)
        self.assertEqual(status, "created")
        self.assertIsNotNone(entry)
        self.assertTrue(mgr.is_line_active(self.note_path, line))

        fired = mgr.check_due_reminders(now=datetime(2026, 12, 6, 18, 0, 0))
        self.assertEqual(len(fired), 1)
        self.assertEqual(len(notified), 1)
        self.assertEqual(entry["status"], "completed")
        self.assertFalse(mgr.is_line_active(self.note_path, line))
        self.assertEqual(
            self.note_path.read_text(encoding="utf-8"),
            f"Notes\n~~{line}~~\nLater",
        )

    def test_failed_notification_keeps_reminder_active(self):
        line = "@remindme Take out tash at6pm"
        self.note_path.write_text(line, encoding="utf-8")

        mgr = ReminderManager(
            reminders_file=self.reminders_file,
            notifier=lambda _r: False,
        )
        now = datetime(2026, 12, 6, 10, 0, 0)
        entry, _ = mgr.upsert_for_line(self.note_path, line, now=now)
        fired = mgr.check_due_reminders(now=datetime(2026, 12, 6, 18, 0, 0))
        self.assertEqual(fired, [])
        self.assertEqual(entry["status"], "active")
        self.assertEqual(self.note_path.read_text(encoding="utf-8"), line)

    def test_wrap_line_strikethrough_preserves_whitespace(self):
        wrapped, changed = wrap_line_strikethrough("  @remindme ping at 6pm", "  @remindme ping at 6pm")
        self.assertTrue(changed)
        self.assertEqual(wrapped, "  ~~@remindme ping at 6pm~~")


class TestEditorReminders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Gtk.init()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.note_path = self.root / "scratch.md"
        self.note_path.write_text("", encoding="utf-8")
        self.reminders_file = self.root / "reminders.json"
        self.notified = []
        self.mgr = ReminderManager(
            reminders_file=self.reminders_file,
            notifier=lambda r: (self.notified.append(r), True)[1],
        )
        self.editor = NoteEditor(file_path=str(self.note_path))
        self.editor.reminder_manager = self.mgr
        self.mgr.app = self
        self.mgr.line_completer = self._complete_via_open_editor

    def _complete_via_open_editor(self, r):
        return self.mgr._complete_note_line(r)

    def get_windows(self):
        return [type("FakeWin", (), {"carousel": _FakeCarousel(self.editor)})()]

    def tearDown(self):
        if self.editor._reminder_sync_timeout_id:
            from gi.repository import GLib
            GLib.source_remove(self.editor._reminder_sync_timeout_id)
            self.editor._reminder_sync_timeout_id = 0
        if self.editor.save_timeout_id:
            from gi.repository import GLib
            GLib.source_remove(self.editor.save_timeout_id)
            self.editor.save_timeout_id = 0
        self.tmp.cleanup()

    def test_enter_sets_reminder_tints_line_and_deleting_disables(self):
        line = "@remindme Buy a lotree tomorrow"
        self.editor.buffer.set_text(line)
        self.editor.buffer.place_cursor(self.editor.buffer.get_end_iter())

        handled = self.editor.handle_reminder_return()
        self.assertTrue(handled)
        self.assertIn("Reminder set for", self.editor.last_toast_message)
        self.assertTrue(self.mgr.is_line_active(self.note_path, line))

        # Tint tag must be applied across the reminder line
        line_start = self.editor.buffer.get_start_iter()
        self.assertTrue(line_start.has_tag(self.editor.highlighter.tag_reminder_set))
        self.assertTrue(line_start.has_tag(self.editor.highlighter.tag_reminder_keyword))

        # Deleting the line deactivates the reminder and triggers deactivation toast
        self.editor.buffer.set_text("")
        deactivated = self.editor.sync_note_reminders()
        self.assertEqual(len(deactivated), 1)
        self.assertEqual(self.editor.last_toast_message, "Reminder deactivated")
        self.assertFalse(self.mgr.is_line_active(self.note_path, line))

    def test_completion_strikes_through_open_editor_line(self):
        line = "@remindme Take out tash at6pm"
        self.editor.buffer.set_text(line)
        self.editor.buffer.place_cursor(self.editor.buffer.get_end_iter())
        self.assertTrue(self.editor.handle_reminder_return())

        due_dt = datetime.fromisoformat(self.mgr.get_active_for_file(self.note_path)[0]["due_at"])
        fired = self.mgr.check_due_reminders(now=due_dt + timedelta(seconds=1))
        self.assertEqual(len(fired), 1)
        self.assertEqual(len(self.notified), 1)

        text = self.editor.buffer.get_text(*self.editor.buffer.get_bounds(), True)
        self.assertTrue(text.startswith(f"~~{line}~~"))
        at_body = self.editor.buffer.get_iter_at_offset(3)
        self.assertTrue(at_body.has_tag(self.editor.highlighter.tag_strikethrough))
        self.assertFalse(at_body.has_tag(self.editor.highlighter.tag_reminder_set))


class _FakeCarousel:
    def __init__(self, editor):
        self._editor = editor

    def get_n_pages(self):
        return 1

    def get_nth_page(self, idx):
        return self._editor if idx == 0 else None


if __name__ == "__main__":
    unittest.main()
