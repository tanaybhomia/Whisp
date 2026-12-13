import sys
import gettext
from pathlib import Path

# Add src directory to sys.path for direct execution
src_dir = str(Path(__file__).parent.parent.resolve())
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, Gio, GLib
Adw.init()
from typing import cast
from whisp.window import WhispWindow
from whisp.editor import NoteEditor
from whisp.reminders import reminder_manager

_ = gettext.gettext

IS_DEV_MODE = "--dev" in sys.argv

class WhispApp(Adw.Application):
    def __init__(self):
        app_id = "io.github.tanaybhomia.Whisp.Devel" if IS_DEV_MODE else "io.github.tanaybhomia.Whisp"
        super().__init__(application_id=app_id, flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def do_startup(self):
        Adw.Application.do_startup(self)

        open_note_action = Gio.SimpleAction.new("open-reminder-note", GLib.VariantType.new("s"))
        open_note_action.connect("activate", self._on_open_reminder_note)
        self.add_action(open_note_action)

        snooze_action = Gio.SimpleAction.new("snooze-reminder", GLib.VariantType.new("s"))
        snooze_action.connect("activate", self._on_snooze_reminder)
        self.add_action(snooze_action)

        reminder_manager.attach_app(self)
        GLib.timeout_add(
            500,
            lambda: (reminder_manager.check_due_reminders(), reminder_manager.reschedule(), False)[-1],
        )
  
        # Add local icon directory to search path for testing
        from pathlib import Path
        display = Gdk.Display.get_default()
        if display:
            icon_theme = Gtk.IconTheme.get_for_display(display)
            if icon_theme:
                icon_dir = Path(__file__).parent.parent.parent / "data" / "icons"
                if icon_dir.exists():
                    icon_theme.add_search_path(str(icon_dir))
            
        from whisp.config import config
        shortcuts = config.get("shortcuts")
        if shortcuts and isinstance(shortcuts, dict):
            for action, accels in shortcuts.items():
                if action == "win.show-shortcuts" and "<Ctrl>question" not in accels and ("<Ctrl>slash" in accels or "<Primary>slash" in accels):
                    self.set_accels_for_action(action, list(accels) + ["<Ctrl>question"])
                else:
                    self.set_accels_for_action(action, accels)

        # Cohesive Background CSS
        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(b"""
            window.background { background-color: @view_bg_color; }
            textview { 
                background-color: transparent; 
            }
            textview > text {
                padding: 0 8px; /* Prevent left-edge glyph clipping */
            }
            toast {
                margin-left: 48px;
                margin-right: 48px;
                margin-bottom: 24px;
            }
            window.about image.icon { transform: scale(0.8); }

            /* Paper Themes */
            .paper-dotted {
                background-image: radial-gradient(circle, alpha(currentColor, 0.15) 1px, transparent 1px);
                background-size: 20px 20px;
                background-position: 0 0;
            }
            .paper-grid {
                background-image: linear-gradient(to right, alpha(currentColor, 0.1) 1px, transparent 1px),
                                  linear-gradient(to bottom, alpha(currentColor, 0.1) 1px, transparent 1px);
                background-size: 14px 14px;
                background-position: 0 0;
            }
            .paper-large_grid {
                background-image: linear-gradient(to right, alpha(currentColor, 0.1) 1px, transparent 1px),
                                  linear-gradient(to bottom, alpha(currentColor, 0.1) 1px, transparent 1px);
                background-size: 36px 36px;
                background-position: 0 0;
            }
            .paper-blank { background-image: none; }
            
            /* Snippet styling */
            .theme-live-preview {
                border-radius: 12px;
                border: 1px solid alpha(currentColor, 0.14);
                background-color: @view_bg_color;
                padding: 12px 14px;
            }
            .theme-live-preview-textview,
            .theme-live-preview-textview text {
                background-color: transparent;
                background-image: none;
            }
            .theme-snippet-btn {
                padding: 3px;
                border-radius: 10px;
                border: 2px solid transparent;
            }
            .theme-snippet-btn:checked {
                border-color: @accent_bg_color;
                background-color: transparent;
            }
            .theme-snippet-preview {
                min-width: 64px;
                min-height: 44px;
                border-radius: 7px;
                border: 1px solid alpha(currentColor, 0.15);
                background-color: @view_bg_color;
                padding: 8px 8px;
            }
            .fake-text-line {
                background-color: alpha(currentColor, 0.3);
                border-radius: 2px;
            }
            .autocomplete-overlay {
                border-radius: 16px;
                border: 1px solid alpha(currentColor, 0.1);
                box-shadow: 0 4px 12px rgba(0,0,0,0.1);
                background-color: @view_bg_color;
            }
            .autocomplete-overlay row {
                border-radius: 8px;
            }

            /* Whisp What's New Support Card */
            .whisp-support-card {
                background: linear-gradient(135deg, #005f76 0%, #10919e 100%);
                color: #ffffff;
                padding: 24px 20px;
                border-radius: 0 0 16px 16px;
            }
            .whisp-support-card .support-title {
                font-weight: bold;
                font-size: 1.15em;
                color: #ffffff;
            }
            .whisp-support-card .support-text {
                font-size: 0.88em;
                color: rgba(255, 255, 255, 0.9);
            }
            .whisp-support-btn {
                background-color: rgba(255, 255, 255, 0.22);
                color: #ffffff;
                border-radius: 24px;
                font-weight: bold;
                padding: 8px 24px;
                border: none;
                box-shadow: none;
            }
            .whisp-support-btn:hover {
                background-color: rgba(255, 255, 255, 0.35);
            }
            .whisp-spotlight-btn {
                border-radius: 24px;
                font-weight: bold;
                padding: 7px 20px;
                min-height: 0;
            }
        """)
        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display,
                css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )


    def do_activate(self):
        windows = self.get_windows()
        win = cast(WhispWindow, windows[0]) if windows else None
        
        if not win:
            win = WhispWindow(application=self)
            win.load_notes()
            
        if hasattr(self, 'start_hidden') and self.start_hidden:
            self.start_hidden = False
        else:
            if win and not win.is_visible() and not getattr(self, '_opening_files', False):
                from whisp.config import config
                if config.get("startup_behavior", "last_note") == "empty_note":
                    win.ensure_empty_note_at_end()
                    win.on_nav_last()
            win.present()
            if hasattr(self, 'show_whats_new_on_start') and self.show_whats_new_on_start:
                self.show_whats_new_on_start = False
                GLib.idle_add(lambda: win.show_whats_new_dialog() or False)

    def _on_open_reminder_note(self, _action, param):
        path = param.get_string() if param else ""
        if path and Path(path).exists():
            self.do_open([Gio.File.new_for_path(path)], 1, "")
        else:
            self.activate()

    def _on_snooze_reminder(self, _action, param):
        rid = param.get_string() if param else ""
        if not rid:
            return
        entry = reminder_manager.snooze_reminder(rid, minutes=15)
        if entry:
            windows = self.get_windows()
            if windows and hasattr(windows[0], "toast_overlay"):
                windows[0].toast_overlay.add_toast(Adw.Toast.new(_("Reminder snoozed for 15 minutes")))

    def do_shutdown(self):
        from whisp.stats import tracker
        tracker.save()
        reminder_manager.save()
        Adw.Application.do_shutdown(self)

    def do_open(self, files, n_files, hint):
        self._opening_files = True
        windows = self.get_windows()
        win = cast(WhispWindow, windows[0]) if windows else None
        
        if not win:
            win = WhispWindow(application=self)
            win.load_notes(skip_restore=True)
            
        search_terms = None
        target_editor = None
        for file in files:
            uri = file.get_uri() or ""
            if uri.startswith("whisp://"):
                from urllib.parse import parse_qs, urlparse
                query = parse_qs(urlparse(uri).query)
                terms = query.get("q", [""])[0]
                if terms:
                    search_terms = terms
                continue
            path = file.get_path()
            if not path and uri.startswith("file://"):
                from urllib.parse import unquote, urlparse
                path = unquote(urlparse(uri).path)
            if path:
                from pathlib import Path
                target_path = Path(path).resolve()
                # Check if it's already in the carousel
                found_editor = None
                n_pages = win.carousel.get_n_pages()
                for i in range(n_pages):
                    editor = cast(NoteEditor, win.carousel.get_nth_page(i))
                    if editor.file_path and Path(editor.file_path).resolve() == target_path:
                        found_editor = editor
                        break
                
                # If not in carousel, add it
                if not found_editor:
                    insert_idx = None
                    if n_pages > 0:
                        last_editor = cast(NoteEditor, win.carousel.get_nth_page(n_pages - 1))
                        if last_editor.is_empty():
                            insert_idx = n_pages - 1
                            
                    if insert_idx is not None:
                        target_editor = win.add_note(str(target_path), grab_focus=False, index=insert_idx)
                    else:
                        target_editor = win.add_note(str(target_path), grab_focus=False)
                else:
                    target_editor = found_editor
                    
        win.present()
        win.carousel.set_opacity(1)
        win.update_title()

        if target_editor:
            def do_scroll(ed: NoteEditor = target_editor):
                if win.carousel.get_width() == 0:
                    attempts = getattr(do_scroll, 'attempts', 0) + 1
                    setattr(do_scroll, 'attempts', attempts)
                    if attempts < 20:
                        return True
                win.carousel.scroll_to(ed, False)
                ed.textview.grab_focus()
                win.update_title()
                return False

            GLib.idle_add(do_scroll)
            GLib.timeout_add(50, do_scroll)
            GLib.timeout_add(150, do_scroll)

        if search_terms:
            win.open_search(search_terms)

        def reset_flag():
            self._opening_files = False
            return False
        GLib.timeout_add(1000, reset_flag)

def main():
    if "--banner" in sys.argv or "--test-banner" in sys.argv:
        if "--banner" in sys.argv:
            sys.argv.remove("--banner")
        if "--test-banner" in sys.argv:
            sys.argv.remove("--test-banner")
        from whisp.config import config
        config.set("last_seen_version", "1.4.0")
        config.set("first_run", False)

    if '--search-provider' in sys.argv:
        sys.argv.remove('--search-provider')
        from whisp.search_provider import main as provider_main
        return provider_main()
        
    if '--dev' in sys.argv:
        sys.argv.remove('--dev')

    start_hidden = False
    if "--hidden" in sys.argv:
        start_hidden = True
        sys.argv.remove('--hidden')

    show_whats_new = False
    if "--test-whats-new" in sys.argv:
        show_whats_new = True
        sys.argv.remove("--test-whats-new")

    app = WhispApp()
    app.start_hidden = start_hidden
    app.show_whats_new_on_start = show_whats_new
    return app.run(sys.argv)

if __name__ == '__main__':
    sys.exit(main())
