from pathlib import Path
from gi.repository import Gio

MAX_LABEL_LENGTH = 28


def _truncate_label(label: str) -> str:
    if len(label) <= MAX_LABEL_LENGTH:
        return label
    suffix = Path(label).suffix
    # Keep the file extension unless it leaves almost no stem
    if suffix and len(suffix) < MAX_LABEL_LENGTH - 4:
        stem = label[: MAX_LABEL_LENGTH - len(suffix) - 1].rstrip()
        return f"{stem}…{suffix}"
    return f"{label[: MAX_LABEL_LENGTH - 1].rstrip()}…"


def attachment_markdown(name: str, uri: str) -> str:
    """Return a Markdown link with a cleaned, truncated label and escaped URI."""
    label = (name or "").replace("[", "").replace("]", "").replace("\n", " ").strip() or "file"
    safe_uri = uri.replace("(", "%28").replace(")", "%29")
    return f"[{_truncate_label(label)}]({safe_uri})"


def attachments_markdown(files: list[Gio.File]) -> str:
    """Return space-separated Markdown links for local files."""
    links = []
    for gfile in files:
        uri = gfile.get_uri()
        if uri and is_file_uri(uri):
            links.append(attachment_markdown(gfile.get_basename() or "", uri))
    return " ".join(links)


def is_file_uri(uri: str) -> bool:
    return uri.startswith("file://")


def file_uri_exists(uri: str) -> bool:
    return is_file_uri(uri) and Gio.File.new_for_uri(uri).query_exists(None)


def file_uri_name(uri: str) -> str:
    return Gio.File.new_for_uri(uri).get_basename() or uri
