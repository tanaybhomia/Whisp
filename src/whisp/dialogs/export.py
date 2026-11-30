import io
import json
import os
import re
import zipfile
from datetime import datetime
import gettext
from pathlib import Path
from typing import TYPE_CHECKING, Any
from gi.repository import Gtk, Adw, Gio, GLib

from whisp.config import config

if TYPE_CHECKING:
    from whisp.editor import NoteEditor

_ = gettext.gettext


def slugify_note_title(text: str, default: str = "note") -> str:
    """Derive a hyphen-separated filename stem from a note's first non-empty line."""
    for line in text.split("\n"):
        line = line.strip()
        if line:
            clean_line = re.sub(r"[^\w\s-]", "", line).strip()
            words = [w for w in re.split(r"[\s-]+", clean_line) if w]
            if words:
                return "-".join(words[:5]).lower()
            break
    return default


def _add_toast(toast_target: Any, message: str) -> None:
    """Display a toast message on either an Adw.ToastOverlay or Adw.PreferencesDialog."""
    if toast_target is not None and hasattr(toast_target, "add_toast"):
        toast_target.add_toast(Adw.Toast.new(message))


def collect_notes_for_export(
    parent_window: Any = None,
    data_dir: Path | None = None,
) -> list[tuple[str, str]]:
    """Collect all non-empty notes as (archive_path, content) tuples.

    Pinned notes are placed inside a ``Pinned/`` folder and filenames use
    hyphens instead of spaces. Unsaved edits in open carousel buffers take
    precedence over disk contents, and ``.trash`` / internal metadata are excluded.
    """
    target_dir = Path(data_dir) if data_dir is not None else config.data_dir
    target_dir_resolved = target_dir.resolve()

    live_contents: dict[Path, str] = {}
    carousel = getattr(parent_window, "carousel", None)
    if carousel is not None:
        try:
            n_pages = carousel.get_n_pages()
            if isinstance(n_pages, int):
                for i in range(n_pages):
                    ed = carousel.get_nth_page(i)
                    ed_path = getattr(ed, "file_path", None)
                    ed_buf = getattr(ed, "buffer", None)
                    if ed_path and ed_buf:
                        resolved = Path(ed_path).resolve()
                        if resolved.parent == target_dir_resolved and resolved.suffix == ".md":
                            b_start, b_end = ed_buf.get_bounds()
                            live_contents[resolved] = ed_buf.get_text(b_start, b_end, False)
        except Exception:
            pass

    metadata: dict[str, Any] = {}
    win_meta = getattr(parent_window, "metadata", None)
    if isinstance(win_meta, dict):
        metadata = win_meta
    else:
        meta_file = target_dir / "metadata.json"
        if meta_file.exists():
            try:
                loaded = json.loads(meta_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    metadata = loaded
            except Exception:
                pass

    disk_files: set[Path] = set()
    if target_dir.exists():
        for item in target_dir.glob("*.md"):
            if item.is_file():
                disk_files.add(item.resolve())

    all_paths = list(disk_files | set(live_contents.keys()))

    def sort_key(p: Path) -> tuple[int, float, str]:
        meta_entry = metadata.get(p.name)
        is_pinned = bool(meta_entry.get("pinned", False)) if isinstance(meta_entry, dict) else False
        mtime = os.path.getmtime(p) if p.exists() else float("inf")
        return (0 if is_pinned else 1, -mtime, p.name)

    all_paths.sort(key=sort_key)

    entries: list[tuple[str, str]] = []
    used_names: set[str] = set()

    for note_path in all_paths:
        if note_path in live_contents:
            content = live_contents[note_path]
        else:
            try:
                content = note_path.read_text(encoding="utf-8")
            except Exception:
                continue

        if not content.strip():
            continue

        meta_entry = metadata.get(note_path.name)
        is_pinned = bool(meta_entry.get("pinned", False)) if isinstance(meta_entry, dict) else False
        prefix = "Pinned/" if is_pinned else ""
        stem = slugify_note_title(content, default="untitled-note")

        candidate = f"{prefix}{stem}.md"
        counter = 2
        while candidate.lower() in used_names:
            candidate = f"{prefix}{stem}-{counter}.md"
            counter += 1
        used_names.add(candidate.lower())
        entries.append((candidate, content))

    return entries


def build_notes_zip_bytes(entries: list[tuple[str, str]]) -> bytes:
    """Create a compressed ZIP archive in memory from (archive_path, content) pairs."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in entries:
            zf.writestr(arcname, content.encode("utf-8"))
    return buf.getvalue()


def export_note(
    parent_window: Gtk.Window,
    editor: "NoteEditor",
    toast_overlay: Adw.ToastOverlay | None = None
) -> None:
    """Export the note currently open in editor to a markdown file via Gtk.FileDialog."""
    dialog = Gtk.FileDialog()
    dialog.set_title(_("Export Note"))

    start, end = editor.buffer.get_bounds()
    text = editor.buffer.get_text(start, end, False)
    title = slugify_note_title(text, default="note")

    dialog.set_initial_name(f"{title}.md")

    filters = Gio.ListStore.new(Gtk.FileFilter)
    md_filter = Gtk.FileFilter()
    md_filter.set_name(_("Markdown File"))
    md_filter.add_pattern("*.md")
    filters.append(md_filter)
    dialog.set_filters(filters)

    def on_save_response(file_dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            file = file_dialog.save_finish(result)
            if file:
                b_start, b_end = editor.buffer.get_bounds()
                content = editor.buffer.get_text(b_start, b_end, False).encode("utf-8")
                file.replace_contents(
                    content,
                    None,
                    False,
                    Gio.FileCreateFlags.NONE,
                    None
                )
                _add_toast(toast_overlay, _("Note exported successfully"))
        except GLib.Error as e:
            if "dismissed" not in str(e).lower():
                print(f"File save error: {e}")
        except Exception as e:
            print(f"Error writing to file: {e}")

    target_parent = parent_window if isinstance(parent_window, Gtk.Window) else None
    dialog.save(target_parent, None, on_save_response)


def export_all_notes(
    parent_window: Any,
    toast_target: Any = None,
    data_dir: Path | None = None,
) -> None:
    """Export all non-empty notes as a ZIP archive via Gtk.FileDialog."""
    entries = collect_notes_for_export(parent_window, data_dir=data_dir)
    if not entries:
        _add_toast(toast_target, _("No notes to export"))
        return

    dialog = Gtk.FileDialog()
    dialog.set_title(_("Export All Notes"))
    dialog.set_initial_name(f"whisp-notes-{datetime.now().strftime('%Y-%m-%d')}.zip")

    filters = Gio.ListStore.new(Gtk.FileFilter)
    zip_filter = Gtk.FileFilter()
    zip_filter.set_name(_("ZIP Archive"))
    zip_filter.add_pattern("*.zip")
    filters.append(zip_filter)
    dialog.set_filters(filters)

    def on_save_response(file_dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            file = file_dialog.save_finish(result)
            if file:
                zip_bytes = build_notes_zip_bytes(entries)
                file.replace_contents(
                    zip_bytes,
                    None,
                    False,
                    Gio.FileCreateFlags.NONE,
                    None,
                )
                count = len(entries)
                msg = gettext.ngettext(
                    "Exported {count} note",
                    "Exported {count} notes",
                    count,
                ).format(count=count)
                _add_toast(toast_target, msg)
        except GLib.Error as e:
            if "dismissed" not in str(e).lower():
                print(f"Archive save error: {e}")
                _add_toast(toast_target, _("Failed to export notes"))
        except Exception as e:
            print(f"Error writing archive: {e}")
            _add_toast(toast_target, _("Failed to export notes"))

    target_parent = parent_window if isinstance(parent_window, Gtk.Window) else None
    dialog.save(target_parent, None, on_save_response)
