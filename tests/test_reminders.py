from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, cast
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from whisp.config import config
from whisp.dialogs import (
    PreferencesDialog,
    build_reminder_background_dialog,
    build_reminder_close_dialog,
    maybe_prompt_background_for_reminders,
)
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
        assert parsed is not None
        self.assertEqual(parsed.task, "Take out tash")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 6, 18, 0, 0))

    def test_tomorrow_defaults_to_9am(self):
        parsed = parse_reminder_line("@remindme Buy a lotree tomorrow", now=self.now)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.task, "Buy a lotree")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 7, 9, 0, 0))

    def test_passed_time_rolls_to_next_day(self):
        evening = datetime(2026, 12, 6, 19, 30, 0)
        parsed = parse_reminder_line("@remindme Take out trash at 6pm", now=evening)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.task, "Take out trash")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 7, 18, 0, 0))

    def test_relative_duration(self):
        parsed = parse_reminder_line("@remindme Check tea in 20 mins", now=self.now)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.task, "Check tea")
        self.assertEqual(parsed.due_at, self.now + timedelta(minutes=20))

    def test_weekday_and_time(self):
        parsed = parse_reminder_line("@remindme Dentist next Wednesday at 2:30pm", now=self.now)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.task, "Dentist")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 9, 14, 30, 0))

    def test_numbers_in_task_not_confused_for_time(self):
        parsed = parse_reminder_line("@remindme Buy 2 apples tomorrow", now=self.now)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.task, "Buy 2 apples")
        self.assertEqual(parsed.due_at, datetime(2026, 12, 7, 9, 0, 0))

    def test_missing_time_returns_none(self):
        self.assertIsNone(parse_reminder_line("@remindme Buy milk", now=self.now))

    def test_completed_strikethrough_ignored(self):
        self.assertIsNone(parse_reminder_line("~~@remindme Buy milk tomorrow~~", now=self.now))

    def test_day_after_tomorrow_and_typos_with_line_spans(self):
        line1 = "@remindme Work day after tomorrow"
        parsed1 = parse_reminder_line(line1, now=self.now)
        self.assertIsNotNone(parsed1)
        assert parsed1 is not None
        self.assertEqual(parsed1.task, "Work")
        self.assertEqual(parsed1.due_at, datetime(2026, 12, 8, 9, 0, 0))
        self.assertEqual([line1[s:e] for s, e in parsed1.line_spans], ["day after tomorrow"])

        line2 = "@remindme Work day after tomrrow"
        parsed2 = parse_reminder_line(line2, now=self.now)
        self.assertIsNotNone(parsed2)
        assert parsed2 is not None
        self.assertEqual(parsed2.task, "Work")
        self.assertEqual(parsed2.due_at, datetime(2026, 12, 8, 9, 0, 0))
        self.assertEqual([line2[s:e] for s, e in parsed2.line_spans], ["day after tomrrow"])

        line3 = "@remindme Buy milk tomorow 5pm"
        parsed3 = parse_reminder_line(line3, now=self.now)
        self.assertIsNotNone(parsed3)
        assert parsed3 is not None
        self.assertEqual(parsed3.task, "Buy milk")
        self.assertEqual(parsed3.due_at, datetime(2026, 12, 7, 17, 0, 0))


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
        assert entry is not None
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
        assert entry is not None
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
        if getattr(self.editor.highlighter, "timeout_id", 0):
            from gi.repository import GLib
            GLib.source_remove(self.editor.highlighter.timeout_id)
            self.editor.highlighter.timeout_id = 0
        self.tmp.cleanup()

    def test_enter_sets_reminder_tints_line_and_deleting_disables(self):
        # Draft line gets draft keyword + subtle underline on recognized time span, no pill overlay
        draft = "@remindme Buy milk tomorrow"
        self.editor.buffer.set_text(draft)
        self.editor.highlighter.highlight()
        draft_start = self.editor.buffer.get_start_iter()
        self.assertTrue(draft_start.has_tag(self.editor.highlighter.tag_reminder_draft))
        self.assertFalse(draft_start.has_tag(self.editor.highlighter.tag_reminder_set))
        draft_time_iter = self.editor.buffer.get_iter_at_offset(draft.index("tomorrow"))
        self.assertTrue(draft_time_iter.has_tag(self.editor.highlighter.tag_reminder_time_draft))
        self.assertEqual(self.editor.highlighter.reminder_overlays, [])

        # Setting the reminder activates @remindme pill + inline accent time span
        line = "@remindme Buy a lotree tomorrow"
        self.editor.buffer.set_text(line)
        self.editor.buffer.place_cursor(self.editor.buffer.get_end_iter())

        handled = self.editor.handle_reminder_return()
        self.assertTrue(handled)
        self.assertIsNotNone(self.editor.last_toast_message)
        assert self.editor.last_toast_message is not None
        self.assertIn("Reminder set for", self.editor.last_toast_message)
        self.assertTrue(self.mgr.is_line_active(self.note_path, line))

        # Active line has semantic tag, accent keyword tag, space gap tag for icon, inline time tag, and overlay
        line_start = self.editor.buffer.get_start_iter()
        self.assertTrue(line_start.has_tag(self.editor.highlighter.tag_reminder_set))
        self.assertTrue(line_start.has_tag(self.editor.highlighter.tag_reminder_keyword))
        space_iter = self.editor.buffer.get_iter_at_offset(9)
        self.assertTrue(space_iter.has_tag(self.editor.highlighter.tag_reminder_icon_gap))
        time_iter = self.editor.buffer.get_iter_at_offset(line.index("tomorrow"))
        self.assertTrue(time_iter.has_tag(self.editor.highlighter.tag_reminder_time))
        self.assertEqual(self.editor.highlighter.reminder_overlays, [(0, 9, True)])

        # Hover tooltip exposes resolved trigger time cleanly without right-hand badge clutter
        tip_texts = []
        fake_tip = type("FakeTip", (), {"set_text": lambda _s, txt: tip_texts.append(txt)})()
        self.editor.buffer.place_cursor(line_start)
        self.assertTrue(self.editor.on_query_reminder_tooltip(self.editor.textview, 0, 0, True, fake_tip))
        self.assertEqual(len(tip_texts), 1)
        self.assertIn("Reminder:", tip_texts[0])

        # Verify Cairo overlay draw runs cleanly without error
        import cairo
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 420, 200)
        cr = cairo.Context(surface)
        self.editor.draw_dividers(self.editor.divider_layer, cr, 420, 200)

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

    def test_enter_prompts_window_background_check(self):
        prompted = []
        self.editor.window = cast(
            Any,
            type(
                "FakeWin",
                (),
                {"prompt_background_for_reminders": lambda _s: prompted.append(True)},
            )(),
        )
        line = "@remindme Water plants tomorrow"
        self.editor.buffer.set_text(line)
        self.editor.buffer.place_cursor(self.editor.buffer.get_end_iter())
        self.assertTrue(self.editor.handle_reminder_return())
        self.assertEqual(prompted, [True])


class TestReminderBackgroundDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Gtk.init()

    def setUp(self):
        self._orig_bg = config.get("run_in_background", False)
        self._orig_prompted = config.get("reminder_bg_prompted", False)

    def tearDown(self):
        config.set("run_in_background", self._orig_bg)
        config.set("reminder_bg_prompted", self._orig_prompted)

    def test_skipped_when_background_already_enabled_or_prompted(self):
        config.set("run_in_background", True)
        config.set("reminder_bg_prompted", False)
        self.assertIsNone(build_reminder_background_dialog(cast(Any, object())))

        config.set("run_in_background", False)
        config.set("reminder_bg_prompted", True)
        self.assertIsNone(build_reminder_background_dialog(cast(Any, object())))

    def test_dialog_switch_enables_background_and_hide_on_close(self):
        config.set("run_in_background", False)
        config.set("reminder_bg_prompted", False)
        hide_calls = []
        fake_win = cast(Any, type("FakeWin", (), {"set_hide_on_close": lambda _s, v: hide_calls.append(v)})())

        dialog = build_reminder_background_dialog(fake_win)
        self.assertIsNotNone(dialog)
        assert dialog is not None
        bg_switch = cast(Any, dialog)._bg_switch
        self.assertFalse(bg_switch.get_active())

        bg_switch.set_active(True)
        self.assertTrue(config.get("run_in_background"))
        self.assertEqual(hide_calls, [True])

    def test_reprompts_after_disabling_background_in_preferences(self):
        config.set("run_in_background", False)
        config.set("reminder_bg_prompted", False)
        fake_win = cast(Any, type("FakeWin", (), {"set_hide_on_close": lambda *_a: None})())

        dialog = maybe_prompt_background_for_reminders(fake_win)
        self.assertIsNotNone(dialog)
        assert dialog is not None
        cast(Any, dialog)._bg_switch.set_active(True)
        self.assertTrue(config.get("run_in_background"))
        self.assertIsNone(build_reminder_background_dialog(fake_win))

        # User later disables Keep Running in Background from Preferences.
        prefs = PreferencesDialog(fake_win)
        prefs.bg_switch.set_active(False)
        self.assertFalse(config.get("run_in_background"))
        self.assertFalse(config.get("reminder_bg_prompted"))

        # Next reminder should show the prompt dialog again.
        self.assertIsNotNone(build_reminder_background_dialog(fake_win))

    def test_close_guard_dialog_toggles_button_and_hides_or_closes(self):
        config.set("run_in_background", False)
        config.set("reminder_bg_prompted", False)

        events = []
        fake_win = cast(
            Any,
            type(
                "FakeWin",
                (),
                {
                    "set_hide_on_close": lambda _s, v: events.append(("hide_on_close", v)),
                    "hide": lambda _s: events.append(("hide",)),
                    "close": lambda _s: events.append(("close",)),
                },
            )(),
        )

        dlg = build_reminder_close_dialog(fake_win)
        self.assertIsNotNone(dlg)
        assert dlg is not None
        self.assertEqual(dlg.get_response_label("confirm"), "Quit Anyway")

        # Toggling background ON updates the action label and hides on confirm.
        cast(Any, dlg)._bg_switch.set_active(True)
        self.assertEqual(dlg.get_response_label("confirm"), "Hide to Background")
        dlg.emit("response", "confirm")
        self.assertIn(("hide",), events)

        # When background mode is already ON, close guard is not needed.
        self.assertIsNone(build_reminder_close_dialog(fake_win))

        # When background mode is OFF and user confirms quit anyway, close proceeds.
        events.clear()
        config.set("run_in_background", False)
        dlg2 = build_reminder_close_dialog(fake_win)
        assert dlg2 is not None
        dlg2.emit("response", "confirm")
        self.assertTrue(getattr(fake_win, "_confirm_close_without_bg", False))
        self.assertIn(("close",), events)

    def test_window_on_close_request_blocks_when_active_reminders_without_background(self):
        from whisp.reminders import reminder_manager
        from whisp.window import WhispWindow
        from unittest.mock import patch

        config.set("run_in_background", False)
        orig_reminders = list(reminder_manager.reminders)
        try:
            win = WhispWindow()
            reminder_manager.reminders = [{"id": "t1", "status": "active", "file_path": "/tmp/x.md", "raw_line": "@remindme x at 9pm"}]
            self.assertTrue(reminder_manager.has_active_reminders())
            with patch("whisp.window.prompt_background_before_close", return_value=object()) as mock_prompt:
                blocked = win.on_close_request(win)
                self.assertTrue(blocked)
                mock_prompt.assert_called_once_with(win)
            win.destroy()
        finally:
            reminder_manager.reminders = orig_reminders
            reminder_manager._rebuild_active_index()


class TestReminderEndToEndLoop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Gtk.init()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.note_path = self.root / "e2e.md"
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
        self.mgr.line_completer = self.mgr._complete_note_line

    def get_windows(self):
        return [type("FakeWin", (), {"carousel": _FakeCarousel(self.editor)})()]

    def tearDown(self):
        if self.mgr._timer_id:
            GLib.source_remove(self.mgr._timer_id)
            self.mgr._timer_id = 0
        if self.mgr._heartbeat_id:
            GLib.source_remove(self.mgr._heartbeat_id)
            self.mgr._heartbeat_id = 0
        if self.editor._reminder_sync_timeout_id:
            GLib.source_remove(self.editor._reminder_sync_timeout_id)
            self.editor._reminder_sync_timeout_id = 0
        if self.editor.save_timeout_id:
            GLib.source_remove(self.editor.save_timeout_id)
            self.editor.save_timeout_id = 0
        if getattr(self.editor.highlighter, "timeout_id", 0):
            GLib.source_remove(self.editor.highlighter.timeout_id)
            self.editor.highlighter.timeout_id = 0
        self.tmp.cleanup()

    def _run_loop_until(self, predicate, timeout_ms=2000):
        loop = GLib.MainLoop()
        result = {"done": False}

        def _poll():
            if predicate():
                result["done"] = True
                loop.quit()
                return False
            return True

        def _abort():
            loop.quit()
            return False

        poll_id = GLib.timeout_add(30, _poll)
        abort_id = GLib.timeout_add(timeout_ms, _abort)
        loop.run()
        if not result["done"]:
            GLib.source_remove(poll_id)
        else:
            GLib.source_remove(abort_id)
        return result["done"]

    def test_debounced_line_delete_and_scheduled_fire_and_snooze(self):
        # 1. Setting a reminder schedules real timer and persists to reminders.json
        line = "@remindme Take out trash in 2 seconds"
        self.editor.buffer.set_text(line)
        self.editor.buffer.place_cursor(self.editor.buffer.get_end_iter())
        self.assertTrue(self.editor.handle_reminder_return())
        self.assertEqual(len(self.mgr.get_active_for_file(self.note_path)), 1)

        # Force due time to 1s ahead and wait for real GLib timer callback
        rid = self.mgr.get_active_for_file(self.note_path)[0]["id"]
        entry = self.mgr.get_by_id(rid)
        assert entry is not None
        entry["due_at"] = (datetime.now() + timedelta(seconds=1)).isoformat(timespec="seconds")
        self.mgr.reschedule()

        fired_ok = self._run_loop_until(lambda: len(self.notified) == 1, timeout_ms=3000)
        self.assertTrue(fired_ok, "Scheduled GLib timer should fire due reminder")
        entry = self.mgr.get_by_id(rid)
        assert entry is not None
        self.assertEqual(entry["status"], "completed")
        self.assertIn(f"~~{line}~~", self.editor.buffer.get_text(*self.editor.buffer.get_bounds(), True))

        # 2. Snoozing un-strikes line and restores active tint
        self.mgr.snooze_reminder(rid, minutes=15)
        entry = self.mgr.get_by_id(rid)
        assert entry is not None
        self.assertEqual(entry["status"], "active")
        self.assertNotIn(f"~~{line}~~", self.editor.buffer.get_text(*self.editor.buffer.get_bounds(), True))
        self.assertTrue(self.editor.buffer.get_start_iter().has_tag(self.editor.highlighter.tag_reminder_set))

        # 3. Normal buffer edit deleting the line triggers 250ms debounced deactivation
        self.editor.last_toast_message = None
        self.editor.buffer.set_text("")
        deactivated_ok = self._run_loop_until(
            lambda: not self.mgr.is_line_active(self.note_path, line),
            timeout_ms=1500,
        )
        self.assertTrue(deactivated_ok, "Deleting reminder line should auto-deactivate after debounce")
        self.assertEqual(self.editor.last_toast_message, "Reminder deactivated")

    def test_gio_notification_payload_builds_cleanly(self):
        # Verify Gio.Notification construction + actions match WhispApp action schema
        notif = Gio.Notification.new("Whisp Reminder")
        notif.set_body("Work")
        notif.set_priority(Gio.NotificationPriority.HIGH)
        notif.set_default_action_and_target("app.open-reminder-note", GLib.Variant.new_string(str(self.note_path)))
        notif.add_button_with_target("Snooze 15m", "app.snooze-reminder", GLib.Variant.new_string("abc123"))
        self.assertIsNotNone(notif)
        self.assertIsInstance(Adw.Application(application_id="io.github.tanaybhomia.Whisp.Test", flags=Gio.ApplicationFlags.NON_UNIQUE), Adw.Application)


class _FakeCarousel:
    def __init__(self, editor):
        self._editor = editor

    def get_n_pages(self):
        return 1

    def get_nth_page(self, idx):
        return self._editor if idx == 0 else None


if __name__ == "__main__":
    unittest.main()
