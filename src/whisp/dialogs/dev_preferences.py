"""Developer-only Preferences page (--dev / Whisp.Devel only)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from gi.repository import Adw, Gio, GLib, Gtk

from whisp.config import config
from whisp.reminders import reminder_manager

if TYPE_CHECKING:
    from whisp.window import WhispWindow


_SAMPLE_NOTES: list[tuple[str, str]] = [
    (
        "dev-sample-reminders.md",
        "# Dev Sample: Reminders\n"
        "@remindme Take out trash at 6pm\n"
        "@remindme Check Whisp notifications tomorrow 9am\n"
        "~~@remindme Completed reminder example at 8am~~\n",
    ),
    (
        "dev-sample-code.md",
        "code: python\n"
        "# Dev Sample: Syntax Highlighting\n"
        "def greet(name: str) -> str:\n"
        "    return f\"Hello, {name}!\"\n\n"
        "```bash\n"
        "meson test -C builddir --print-errorlogs\n"
        "```\n",
    ),
    (
        "dev-sample-links.md",
        "# Dev Sample: Links & Formatting\n"
        "Long URL: https://github.com/tanaybhomia/Whisp/issues/93\n"
        "Duplicate URL: https://github.com/tanaybhomia/Whisp/issues/93\n"
        "Markdown link: [Whisp Manual](https://tanaybhomia.github.io/Whisp/manual.html)\n"
        "---\n"
        "- [ ] Unchecked item\n"
        "- [x] Checked item\n",
    ),
]


def _add_toast(dialog: Adw.PreferencesDialog, message: str) -> None:
    if hasattr(dialog, "add_toast"):
        dialog.add_toast(Adw.Toast.new(message))


def _make_action_button_row(
    title: str,
    subtitle: str,
    button_label: str,
    on_click,
    *,
    destructive: bool = False,
) -> Adw.ActionRow:
    row = Adw.ActionRow(title=title, subtitle=subtitle)
    btn = Gtk.Button(label=button_label)
    btn.set_valign(Gtk.Align.CENTER)
    if destructive:
        btn.add_css_class("destructive-action")
    btn.connect("clicked", on_click)
    row.add_suffix(btn)
    row.set_activatable_widget(btn)
    return row


def build_developer_page(dialog: Adw.PreferencesDialog, parent_window: "WhispWindow") -> Adw.PreferencesPage:
    """Construct the Developer Preferences page when running in --dev mode."""
    dev_page = Adw.PreferencesPage(
        title="Developer",
        icon_name="applications-engineering-symbolic",
    )

    # --- Release & Update UI ---
    release_group = Adw.PreferencesGroup(
        title="Release & Update UI",
        description="Only visible when running with --dev (not included in Flatpak release builds).",
    )

    always_banner_row = Adw.ActionRow(
        title="Always Show Update Banner",
        subtitle="Display the version update banner on every --dev launch",
    )
    always_banner_switch = Gtk.Switch()
    always_banner_switch.set_valign(Gtk.Align.CENTER)
    always_banner_switch.set_active(bool(config.get("dev_always_show_update_banner", False)))

    def on_always_banner_toggled(sw, _param):
        active = sw.get_active()
        config.set("dev_always_show_update_banner", active)
        if active and hasattr(parent_window, "show_update_banner"):
            parent_window.show_update_banner()

    always_banner_switch.connect("notify::active", on_always_banner_toggled)
    always_banner_row.add_suffix(always_banner_switch)
    always_banner_row.set_activatable_widget(always_banner_switch)
    setattr(dialog, "dev_always_banner_switch", always_banner_switch)
    release_group.add(always_banner_row)

    def on_show_banner_now(_btn):
        if hasattr(parent_window, "show_update_banner"):
            parent_window.show_update_banner()
            _add_toast(dialog, "Update banner displayed")

    release_group.add(
        _make_action_button_row(
            "Trigger Update Banner Now",
            "Show the Adw.Banner on the main window immediately",
            "Show",
            on_show_banner_now,
        )
    )

    def on_open_whats_new(_btn):
        dialog.close()
        if hasattr(parent_window, "show_whats_new_dialog"):
            GLib.idle_add(lambda: [parent_window.show_whats_new_dialog(), False][-1])

    release_group.add(
        _make_action_button_row(
            "Open What's New Dialog",
            "Preview the latest release changelog window",
            "Open",
            on_open_whats_new,
        )
    )

    def on_reset_onboarding(_btn):
        config.set("first_run", True)
        config.set("last_seen_version", "0.0.0")
        config.set("reminder_bg_prompted", False)
        _add_toast(dialog, "Onboarding and version state reset")

    release_group.add(
        _make_action_button_row(
            "Reset Onboarding & Version State",
            "Reset first_run, last_seen_version, and reminder prompt flags",
            "Reset",
            on_reset_onboarding,
        )
    )
    dev_page.add(release_group)

    # --- Reminders & Notifications ---
    reminders_group = Adw.PreferencesGroup(title="Reminders & Notifications")

    def on_send_test_notification(_btn):
        app = parent_window.get_application() if hasattr(parent_window, "get_application") else None
        if app is None:
            app = Gio.Application.get_default()
        if app is None:
            _add_toast(dialog, "No running application for notifications")
            return
        prev_app = reminder_manager.app
        reminder_manager.app = app
        try:
            sent = reminder_manager._send_gnome_notification({
                "id": "dev-test",
                "task": "Sample Whisp reminder notification",
                "file_path": "",
            })
        finally:
            reminder_manager.app = prev_app
        _add_toast(dialog, "Test notification sent" if sent else "Could not send notification")

    reminders_group.add(
        _make_action_button_row(
            "Send Test Notification",
            "Dispatch a sample GNOME reminder notification with Snooze action",
            "Send",
            on_send_test_notification,
        )
    )

    def on_fire_active_reminders(_btn):
        active_count = sum(1 for r in reminder_manager.reminders if r.get("status") == "active")
        if active_count == 0:
            _add_toast(dialog, "No active reminders to trigger")
            return
        fired = reminder_manager.check_due_reminders(now=datetime(2099, 1, 1))
        _add_toast(dialog, f"Triggered {len(fired)} reminder(s)")

    reminders_group.add(
        _make_action_button_row(
            "Fire Active Reminders Now",
            "Trigger all currently active @remindme entries immediately",
            "Trigger",
            on_fire_active_reminders,
        )
    )

    def on_reset_bg_prompt(_btn):
        config.set("reminder_bg_prompted", False)
        _add_toast(dialog, "Reminder background prompt flag reset")

    reminders_group.add(
        _make_action_button_row(
            "Reset Background Prompt Flag",
            "Allow the background reminder prompt dialog to appear again",
            "Reset",
            on_reset_bg_prompt,
        )
    )
    dev_page.add(reminders_group)

    # --- Notes & Workspace ---
    notes_group = Adw.PreferencesGroup(title="Notes & Workspace")

    def on_seed_sample_notes(_btn):
        notes_dir = Path(config.data_dir)
        notes_dir.mkdir(parents=True, exist_ok=True)
        created = 0
        for filename, content in _SAMPLE_NOTES:
            path = notes_dir / filename
            if not path.exists():
                path.write_text(content, encoding="utf-8")
                created += 1
                if hasattr(parent_window, "add_note"):
                    parent_window.add_note(str(path), grab_focus=False)
        if created and hasattr(parent_window, "overview"):
            parent_window.overview.schedule_populate()
        _add_toast(dialog, f"Created {created} sample note(s)" if created else "Sample notes already exist")

    notes_group.add(
        _make_action_button_row(
            "Seed Sample Notes",
            "Add test notes with @remindme, code blocks, URLs, and checklists",
            "Create",
            on_seed_sample_notes,
        )
    )

    def on_reset_layout_metadata(_btn):
        if hasattr(parent_window, "metadata") and isinstance(parent_window.metadata, dict):
            parent_window.metadata.pop("note_order", None)
            parent_window.metadata.pop("pinned_order", None)
            if hasattr(parent_window, "save_metadata"):
                parent_window.save_metadata()
        config.set("last_active_note", None)
        config.set("window_width", 360)
        config.set("window_height", 500)
        config.set("is_maximized", False)
        _add_toast(dialog, "Window size and note order reset")

    notes_group.add(
        _make_action_button_row(
            "Reset Window & Order Metadata",
            "Clear saved window dimensions, active note, and card ordering",
            "Reset",
            on_reset_layout_metadata,
            destructive=True,
        )
    )
    dev_page.add(notes_group)

    # --- Diagnostics ---
    diag_group = Adw.PreferencesGroup(title="Diagnostics")
    diag_group.add(
        _make_action_button_row(
            "Open GTK Inspector",
            "Launch interactive widget and CSS debugger",
            "Open",
            lambda _btn: Gtk.Window.set_interactive_debugging(True),
        )
    )
    dev_page.add(diag_group)

    setattr(dialog, "dev_page", dev_page)
    return dev_page
