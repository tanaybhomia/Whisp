import re
from gi.repository import Adw, Gdk, GLib, Pango
from whisp.attachments import file_uri_exists, is_file_uri
from whisp.code_highlighter import (
    find_code_note_header,
    find_fenced_code_blocks,
    get_code_token_colors,
    tokenize_code,
)
from whisp.config import config
from whisp.reminders import parse_reminder_line
from whisp.text_search import compile_find_pattern


def get_system_accent_colors():
    """Return ``(pill_rgba, text_rgba)`` matching the user's GNOME/Libadwaita accent color."""
    fallback = Gdk.RGBA()
    fallback.parse("#3584e4")
    try:
        sm = Adw.StyleManager.get_default()
        is_dark = bool(sm.get_dark())
        pill_rgba = sm.get_accent_color_rgba() if hasattr(sm, "get_accent_color_rgba") else fallback
        if hasattr(sm, "get_accent_color"):
            text_rgba = sm.get_accent_color().to_standalone_rgba(is_dark)
        else:
            text_rgba = pill_rgba
        return pill_rgba, text_rgba
    except Exception:
        return fallback, fallback

def _bare_url_prefix_len(url: str) -> int:
    lower = url.lower()
    for prefix in ("https://www.", "http://www.", "https://", "http://"):
        if lower.startswith(prefix):
            return len(prefix)
    return 0


class MarkdownHighlighter:
    def __init__(self, buffer, textview=None, editor=None):
        self.buffer = buffer
        self.editor = editor
        self.textview = textview or (editor.textview if editor else None)
        self.search_term = ""
        self.search_regex = False
        self.search_case_sensitive = False
        self.search_whole_word = False
        self.active_match_span = None
        self.active_reminder_lines = set()
        self.reminder_overlays = []
        self.code_blocks = []
        self.code_block_overlays = []
        self.bare_url_spans = []
        self.md_link_spans = []
        self.shortened_link_overlays = []
        self.code_note_header = None
        self._file_exists_cache = {}
        self.create_tags()
        self.buffer.connect("changed", self.on_changed)
        self.buffer.connect("notify::cursor-position", self.on_cursor_moved)
        # Timeout ID for debouncing
        self.timeout_id = 0
        self.last_cursor_line = -1

    def create_tags(self):
        # Headings
        self.tag_h1 = self.buffer.create_tag("h1", weight=Pango.Weight.BOLD, scale=2.0)
        self.tag_h2 = self.buffer.create_tag("h2", weight=Pango.Weight.BOLD, scale=1.5)
        self.tag_h3 = self.buffer.create_tag("h3", weight=Pango.Weight.BOLD, scale=1.25)
        
        # Plain text headings (Orange color, bold, hashes grey)
        self.tag_heading_plain = self.buffer.create_tag("heading_plain", foreground="#d08770", weight=Pango.Weight.BOLD)
        self.tag_hash_plain = self.buffer.create_tag("hash_plain", foreground="#4c566a", weight=Pango.Weight.BOLD)
        
        # Bold, Italic, Underline, and Strikethrough
        self.tag_bold = self.buffer.create_tag("bold", weight=Pango.Weight.BOLD)
        self.tag_italic = self.buffer.create_tag("italic", style=Pango.Style.ITALIC)
        self.tag_underline = self.buffer.create_tag("underline", underline=Pango.Underline.SINGLE)
        self.tag_strikethrough = self.buffer.create_tag("strikethrough", strikethrough=True)
        self.tag_checkbox_checked = self.buffer.create_tag("checkbox_checked", strikethrough=True, foreground="#aaaaaa")
        self.tag_checkbox_icon = self.buffer.create_tag("checkbox_icon", weight=Pango.Weight.BOLD, foreground="#aaaaaa")
        self.tag_list_keyword = self.buffer.create_tag("list_keyword", foreground="#b48ead", weight=Pango.Weight.BOLD, pixels_below_lines=32)
        self.tag_paste_keyword = self.buffer.create_tag("paste_keyword", foreground="#b48ead", weight=Pango.Weight.BOLD, pixels_below_lines=32)
        self.tag_code_keyword = self.buffer.create_tag("code_keyword", foreground="#b48ead", weight=Pango.Weight.BOLD, pixels_below_lines=32)
        self.tag_reminder_draft = self.buffer.create_tag("reminder_draft", foreground="#888888", weight=Pango.Weight.SEMIBOLD)
        self.tag_reminder_keyword = self.buffer.create_tag("reminder_keyword", weight=Pango.Weight.BOLD)
        self.tag_reminder_icon_gap = self.buffer.create_tag("reminder_icon_gap", letter_spacing=25 * Pango.SCALE)
        self.tag_reminder_time = self.buffer.create_tag("reminder_time")
        self.tag_reminder_time_draft = self.buffer.create_tag("reminder_time_draft", underline=Pango.Underline.SINGLE)
        self.tag_reminder_set = self.buffer.create_tag("reminder_set")
        self.tag_reminder_completed = self.buffer.create_tag("reminder_completed", strikethrough=True, foreground="#888888")

        # Monospace / Code & Fenced Blocks (blocks inherit editor font family & size)
        self.tag_code = self.buffer.create_tag("code", family="monospace", background="rgba(128, 128, 128, 0.2)")
        self.tag_code_block = self.buffer.create_tag("code_block")
        self.tag_code_block_wysiwyg = self.buffer.create_tag("code_block_wysiwyg", left_margin=44, right_margin=44)
        self.tag_code_fence = self.buffer.create_tag("code_fence", foreground="#888888")
        self.tag_code_token_tags = {
            "comment": self.buffer.create_tag("code_tok_comment", style=Pango.Style.ITALIC),
            "string": self.buffer.create_tag("code_tok_string"),
            "keyword": self.buffer.create_tag("code_tok_keyword", weight=Pango.Weight.SEMIBOLD),
            "function": self.buffer.create_tag("code_tok_function"),
            "type": self.buffer.create_tag("code_tok_type"),
            "number": self.buffer.create_tag("code_tok_number"),
            "decorator": self.buffer.create_tag("code_tok_decorator"),
        }

        # Link styling
        self.tag_link = self.buffer.create_tag("link", foreground="#81a1c1", underline=Pango.Underline.SINGLE)
        self.tag_link_tail = self.buffer.create_tag("link_tail", foreground="#81a1c1")
        self.tag_link_gap_ellipsis = self.buffer.create_tag("link_gap_ellipsis", letter_spacing=12 * Pango.SCALE)
        self.tag_link_gap_dup = self.buffer.create_tag("link_gap_dup", letter_spacing=36 * Pango.SCALE)
        self.tag_file = self.buffer.create_tag("file", weight=Pango.Weight.BOLD)
        self.tag_file_missing = self.buffer.create_tag("file_missing", weight=Pango.Weight.BOLD)

        # Bullet points
        self.tag_bullet = self.buffer.create_tag("bullet", indent=-15, left_margin=30)
        self.tag_bullet_bold = self.buffer.create_tag("bullet_bold", weight=Pango.Weight.BOLD)

        # Comments
        self.tag_comment = self.buffer.create_tag("comment", foreground="#888888", style=Pango.Style.ITALIC)

        # Invisible tag for WYSIWYG
        self.tag_invisible = self.buffer.create_tag("invisible", invisible=True)

        self.tag_search = self.buffer.create_tag("search_match", background="#f9f06b", foreground="#000000")
        self.tag_search_active = self.buffer.create_tag("search_match_active", background="#ffbe6f", foreground="#000000")

        self.update_accent_colors()

    def update_accent_colors(self):
        pill_rgba, text_rgba = get_system_accent_colors()
        self.tag_reminder_keyword.set_property("foreground-rgba", text_rgba)
        self.tag_reminder_time.set_property("foreground-rgba", text_rgba)
        is_dark = False
        try:
            is_dark = bool(Adw.StyleManager.get_default().get_dark())
        except Exception:
            pass

        chip_bg = pill_rgba.copy()
        chip_bg.alpha = 0.16
        self.tag_file.set_property("background-rgba", chip_bg)
        self.tag_file.set_property("foreground-rgba", text_rgba)

        if hasattr(Adw, "AccentColor"):
            err_fg = Adw.AccentColor.RED.to_standalone_rgba(is_dark)
            err_bg = Adw.AccentColor.RED.to_rgba().copy()
        else:
            err_fg = Gdk.RGBA()
            err_fg.parse("#ff938c" if is_dark else "#c01c28")
            err_bg = Gdk.RGBA()
            err_bg.parse("#e01b24")
        err_bg.alpha = 0.16
        self.tag_file_missing.set_property("background-rgba", err_bg)
        self.tag_file_missing.set_property("foreground-rgba", err_fg)

        code_theme = config.get("code_theme", "adwaita")
        for cat, color_hex in get_code_token_colors(is_dark, theme=code_theme).items():
            tag = self.tag_code_token_tags.get(cat)
            if tag is not None:
                tag.set_property("foreground", color_hex)

    def _file_exists(self, url):
        if url not in self._file_exists_cache:
            self._file_exists_cache[url] = file_uri_exists(url)
        return self._file_exists_cache[url]

    def refresh_file_links(self):
        """Re-check cached attachment paths and re-highlight if the note has any."""
        if self._file_exists_cache:
            self._file_exists_cache.clear()
            self.highlight()

    def set_search_term(
        self,
        term,
        regex=False,
        case_sensitive=False,
        whole_word=False,
        active_span=None,
    ):
        self.search_term = term or ""
        self.search_regex = bool(regex)
        self.search_case_sensitive = bool(case_sensitive)
        self.search_whole_word = bool(whole_word)
        self.active_match_span = active_span
        self.highlight_search()

    def highlight_search(self):
        start, end = self.buffer.get_bounds()
        self.buffer.remove_tag(self.tag_search, start, end)
        self.buffer.remove_tag(self.tag_search_active, start, end)
        if not self.search_term:
            return
        pattern, _ = compile_find_pattern(
            self.search_term,
            regex=self.search_regex,
            case_sensitive=self.search_case_sensitive,
            whole_word=self.search_whole_word,
        )
        if pattern is None:
            return
        # Tag only the viewport (+margin); the editor re-runs this on scroll.
        lo, hi = self._search_scan_range()
        lo.set_line_offset(0)
        base = lo.get_offset()
        text = self.buffer.get_text(lo, hi, True)
        for m in pattern.finditer(text):
            s_off, e_off = m.span()
            if e_off <= s_off:
                continue
            s_iter = self.buffer.get_iter_at_offset(base + s_off)
            e_iter = self.buffer.get_iter_at_offset(base + e_off)
            self.buffer.apply_tag(self.tag_search, s_iter, e_iter)

        if self.active_match_span is not None:
            a_start, a_end = self.active_match_span
            if a_end > a_start:
                s_iter = self.buffer.get_iter_at_offset(a_start)
                e_iter = self.buffer.get_iter_at_offset(a_end)
                self.buffer.apply_tag(self.tag_search_active, s_iter, e_iter)

    def _search_scan_range(self):
        tv = self.textview
        if tv is None:
            return self.buffer.get_bounds()
        rect = tv.get_visible_rect()
        if rect.height <= 0:
            return self.buffer.get_bounds()
        # Two screenfuls of slack each side so fast scroll stays in the band.
        margin = rect.height * 2
        top, _ = tv.get_line_at_y(max(0, rect.y - margin))
        bot, _ = tv.get_line_at_y(rect.y + rect.height + margin)
        if not bot.ends_line():
            bot.forward_to_line_end()
        return top, bot

    def on_cursor_moved(self, buffer, param):
        cursor_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        cursor_line = cursor_iter.get_line()
        if cursor_line != self.last_cursor_line:
            self.last_cursor_line = cursor_line
            if self.timeout_id:
                GLib.source_remove(self.timeout_id)
            self.timeout_id = GLib.idle_add(self.highlight)

    def on_changed(self, buffer):
        if self.timeout_id:
            GLib.source_remove(self.timeout_id)
        self.timeout_id = GLib.idle_add(self.highlight)

    def highlight(self):
        self.timeout_id = 0
        start, end = self.buffer.get_bounds()
        text = self.buffer.get_text(start, end, True)
        
        cursor_iter = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        cursor_offset = cursor_iter.get_offset()
        
        # Remove all formatting tags first
        self.buffer.remove_all_tags(start, end)
        
        def apply_invisible(m, group_idx=1, outer_match=None):
            check_m = outer_match if outer_match else m
            start_offset = m.start(group_idx)
            end_offset = m.end(group_idx)
            start_iter = self.buffer.get_iter_at_offset(start_offset)
            end_iter = self.buffer.get_iter_at_offset(end_offset)
            
            if not (check_m.start() <= cursor_offset <= check_m.end()):
                self.buffer.apply_tag(self.tag_invisible, start_iter, end_iter)
        
        wysiwyg = False
        if hasattr(self, 'editor') and self.editor and hasattr(self.editor, 'is_wysiwyg_enabled'):
            wysiwyg = self.editor.is_wysiwyg_enabled()
        else:
            wysiwyg = config.get("wysiwyg_mode", False)

        self.code_note_header = find_code_note_header(text)
        default_lang = (config.get("default_code_language", "") or "").strip()

        if self.code_note_header is not None:
            hdr = self.code_note_header
            self.code_blocks = []
            self.code_block_overlays = []
            self.bare_url_spans = []
            self.md_link_spans = []
            self.shortened_link_overlays = []
            self.divider_offsets = []
            self.reminder_overlays = []

            hdr_start_iter = self.buffer.get_iter_at_offset(hdr.hash_start)
            hdr_end_iter = self.buffer.get_iter_at_offset(hdr.header_end)
            self.buffer.apply_tag(self.tag_code_keyword, hdr_start_iter, hdr_end_iter)
            if wysiwyg and hdr.hash_end > hdr.hash_start and not (0 <= cursor_offset <= hdr.header_end):
                hash_end_iter = self.buffer.get_iter_at_offset(hdr.hash_end)
                self.buffer.apply_tag(self.tag_invisible, hdr_start_iter, hash_end_iter)

            if len(text) > hdr.body_start:
                body_start_iter = self.buffer.get_iter_at_offset(hdr.body_start)
                self.buffer.apply_tag(self.tag_code_block, body_start_iter, end)
                code_lang = hdr.language or default_lang
                for ts, te, cat in tokenize_code(text[hdr.body_start:], code_lang):
                    tok_tag = self.tag_code_token_tags.get(cat)
                    if tok_tag is not None and te > ts:
                        s_iter = self.buffer.get_iter_at_offset(hdr.body_start + ts)
                        e_iter = self.buffer.get_iter_at_offset(hdr.body_start + te)
                        self.buffer.apply_tag(tok_tag, s_iter, e_iter)

            if self.editor and hasattr(self.editor, 'divider_layer'):
                self.editor.divider_layer.queue_draw()
            self.highlight_search()
            return False

        self.code_blocks = find_fenced_code_blocks(text)
        self.code_block_overlays = []

        def _in_fenced_block(s_off: int, e_off: int) -> bool:
            return any(not (e_off <= b.fence_start or s_off >= b.block_end) for b in self.code_blocks)

        inline_code_spans: list[tuple[int, int]] = []
        for m in re.finditer(r'(`)([^`\n]+?)(`)', text):
            if not _in_fenced_block(m.start(), m.end()):
                inline_code_spans.append(m.span())

        def _in_inline_code(s_off: int, e_off: int) -> bool:
            return any(not (e_off <= cs or s_off >= ce) for cs, ce in inline_code_spans)

        self.divider_offsets = []
        if wysiwyg:
            for m in re.finditer(r'^---[ \t]*$', text, re.MULTILINE):
                start_offset, end_offset = m.span()
                if _in_fenced_block(start_offset, end_offset):
                    continue
                if not (start_offset <= cursor_offset <= end_offset):
                    start_iter = self.buffer.get_iter_at_offset(start_offset)
                    end_iter = self.buffer.get_iter_at_offset(end_offset)
                    self.buffer.apply_tag(self.tag_invisible, start_iter, end_iter)
                    self.divider_offsets.append(start_offset)
        if self.editor and hasattr(self.editor, 'divider_layer'):
            self.editor.divider_layer.queue_draw()
        
        # Apply headings (e.g. # Heading)
        for m in re.finditer(r'^(#{1,6}\s+)(.*)$', text, re.MULTILINE):
            if _in_fenced_block(m.start(), m.end()):
                continue
            level = len(m.group(1).strip())
            start_iter = self.buffer.get_iter_at_offset(m.start())
            hash_end = self.buffer.get_iter_at_offset(m.end(1))
            end_iter = self.buffer.get_iter_at_offset(m.end())
            
            heading_content = m.group(2).strip().lower()
            if re.match(r'^:{0,2}paste(\s*[:\s].*)?$', heading_content):
                self.buffer.apply_tag(self.tag_paste_keyword, start_iter, end_iter)
                if wysiwyg:
                    apply_invisible(m, 1, outer_match=m)
                continue

            if re.match(r'^list(\s*[:\s].*)?$', heading_content):
                self.buffer.apply_tag(self.tag_list_keyword, start_iter, end_iter)
                if wysiwyg:
                    apply_invisible(m, 1, outer_match=m)
                continue

            if wysiwyg:
                tag = getattr(self, f"tag_h{level}", self.tag_h1)
                self.buffer.apply_tag(tag, start_iter, end_iter)
                apply_invisible(m, 1, outer_match=m)
            else:
                self.buffer.apply_tag(self.tag_hash_plain, start_iter, hash_end)
                self.buffer.apply_tag(self.tag_heading_plain, hash_end, end_iter)

        # Apply standalone module keywords anywhere in the note (e.g. paste on a new line)
        for m in re.finditer(r'^[ \t]*:{0,2}paste(?:[ \t]*:[^\n]*|[ \t]+[^\n]*|[ \t]*)?$', text, re.MULTILINE | re.IGNORECASE):
            if _in_fenced_block(m.start(), m.end()):
                continue
            s_iter = self.buffer.get_iter_at_offset(m.start())
            e_iter = self.buffer.get_iter_at_offset(m.end())
            self.buffer.apply_tag(self.tag_paste_keyword, s_iter, e_iter)

        for m in re.finditer(r'^[ \t]*list(?:[ \t]*:[^\n]*|[ \t]+[^\n]*|[ \t]*)?$', text, re.MULTILINE | re.IGNORECASE):
            if _in_fenced_block(m.start(), m.end()):
                continue
            s_iter = self.buffer.get_iter_at_offset(m.start())
            e_iter = self.buffer.get_iter_at_offset(m.end())
            self.buffer.apply_tag(self.tag_list_keyword, s_iter, e_iter)
            
        # Apply bullet points (- item or * item) and numbered lists (1. item)
        for m in re.finditer(r'^(\s*(?:[-*+]|\d+\.)\s+)(.*)$', text, re.MULTILINE):
            if _in_fenced_block(m.start(), m.end()):
                continue
            start_iter = self.buffer.get_iter_at_offset(m.start())
            bullet_end_iter = self.buffer.get_iter_at_offset(m.start() + len(m.group(1)))
            if wysiwyg:
                self.buffer.apply_tag(self.tag_bullet, start_iter, bullet_end_iter)
            self.buffer.apply_tag(self.tag_bullet_bold, start_iter, bullet_end_iter)
            
        # Apply bold (**text**)
        for m in re.finditer(r'(?<!\\)(\*\*)(.*?)(?<!\\)(\*\*)', text):
            if _in_fenced_block(m.start(), m.end()) or _in_inline_code(m.start(), m.end()):
                continue
            start_iter = self.buffer.get_iter_at_offset(m.start())
            end_iter = self.buffer.get_iter_at_offset(m.end())
            self.buffer.apply_tag(self.tag_bold, start_iter, end_iter)
            if wysiwyg:
                apply_invisible(m, 1)
                apply_invisible(m, 3)
            
        # Apply italic (*text*)
        for m in re.finditer(r'(?<!\\)(?<!\*)(\*)([^\s\*\n]|(?:[^\s\*\n](?:[^\*\n\\]|\\.)*?[^\s\*\n]))(?<!\\)(\*)(?!\*)', text):
            if _in_fenced_block(m.start(), m.end()) or _in_inline_code(m.start(), m.end()):
                continue
            start_iter = self.buffer.get_iter_at_offset(m.start())
            end_iter = self.buffer.get_iter_at_offset(m.end())
            self.buffer.apply_tag(self.tag_italic, start_iter, end_iter)
            if wysiwyg:
                apply_invisible(m, 1)
                apply_invisible(m, 3)
            
        # Apply underline (<u>text</u>)
        for m in re.finditer(r'(<u>)(.*?)(</u>)', text):
            if _in_fenced_block(m.start(), m.end()) or _in_inline_code(m.start(), m.end()):
                continue
            start_iter = self.buffer.get_iter_at_offset(m.start())
            end_iter = self.buffer.get_iter_at_offset(m.end())
            self.buffer.apply_tag(self.tag_underline, start_iter, end_iter)
            if wysiwyg:
                apply_invisible(m, 1, outer_match=m)
                apply_invisible(m, 3, outer_match=m)
                
        # Apply underline (_text_)
        for m in re.finditer(r'(?<!\w)(_+)([^\n]+?)(\1)(?!\w)', text):
            if _in_fenced_block(m.start(), m.end()) or _in_inline_code(m.start(), m.end()):
                continue
            start_iter = self.buffer.get_iter_at_offset(m.start())
            end_iter = self.buffer.get_iter_at_offset(m.end())
            self.buffer.apply_tag(self.tag_underline, start_iter, end_iter)
            if wysiwyg:
                apply_invisible(m, 1, outer_match=m)
                apply_invisible(m, 3, outer_match=m)
            
        # Apply strikethrough (~~text~~), muting completed @remindme lines like checked tasks
        for m in re.finditer(r'(~~)(.*?)(~~)', text):
            if _in_fenced_block(m.start(), m.end()) or _in_inline_code(m.start(), m.end()):
                continue
            start_iter = self.buffer.get_iter_at_offset(m.start())
            end_iter = self.buffer.get_iter_at_offset(m.end())
            if m.group(2).lstrip().lower().startswith("@remindme"):
                self.buffer.apply_tag(self.tag_reminder_completed, start_iter, end_iter)
            self.buffer.apply_tag(self.tag_strikethrough, start_iter, end_iter)
            if wysiwyg:
                apply_invisible(m, 1)
                apply_invisible(m, 3)
            
        # Apply checkboxes (☐, ☑, - [ ], - [x])
        for m in re.finditer(r"^(\s*)([☐☑]|[-*+]\s*\[[ xX]\])\s*(.*)$", text, re.MULTILINE):
            if _in_fenced_block(m.start(), m.end()):
                continue
            box_start = self.buffer.get_iter_at_offset(m.start(2))
            box_end = self.buffer.get_iter_at_offset(m.end(2))
            line_end = self.buffer.get_iter_at_offset(m.end(3))
            
            self.buffer.apply_tag(self.tag_checkbox_icon, box_start, box_end)
            
            is_checked = m.group(2) == "☑" or "[x]" in m.group(2).lower()
            if is_checked:
                self.buffer.apply_tag(self.tag_checkbox_checked, box_start, line_end)

        self.bare_url_spans = []
        self.md_link_spans = []
        self.shortened_link_overlays = []
        detect_links = bool(config.get("detect_links", True))
        shorten_links = bool(detect_links and config.get("shorten_links", True))

        is_expanded_fn = (
            getattr(self.editor, "_is_link_expanded", None)
            if self.editor is not None else None
        )
        md_link_ranges: list[tuple[int, int]] = []
        seen_files = set()
        for m in re.finditer(r'\[([^\[\]\n]*)\]\(((?:[^()\s\n]|\([^()\s\n]*\))+)\)', text):
            if _in_fenced_block(m.start(), m.end()) or _in_inline_code(m.start(), m.end()):
                continue
            md_link_ranges.append(m.span())
            label_text = m.group(1)
            url_text = m.group(2)
            is_file = is_file_uri(url_text)
            if not is_file and not detect_links:
                continue

            if label_text:
                vis_s, vis_e = m.start(1), m.end(1)
            else:
                # Empty label `[](url)` highlights the embedded URL itself so it stays visible.
                vis_s, vis_e = m.start(2), m.end(2)

            if is_file:
                seen_files.add(url_text)
                # Keep literal underscores or asterisks inside filenames intact
                match_start = self.buffer.get_iter_at_offset(m.start(0))
                match_end = self.buffer.get_iter_at_offset(m.end(0))
                for tag in (
                    self.tag_bold,
                    self.tag_italic,
                    self.tag_underline,
                    self.tag_strikethrough,
                    self.tag_invisible,
                ):
                    self.buffer.remove_tag(tag, match_start, match_end)
                link_tag = self.tag_file if self._file_exists(url_text) else self.tag_file_missing
            else:
                link_tag = self.tag_link

            self.buffer.apply_tag(
                link_tag,
                self.buffer.get_iter_at_offset(vis_s),
                self.buffer.get_iter_at_offset(vis_e),
            )
            self.md_link_spans.append((m.start(0), m.end(0), vis_s, vis_e, url_text))

            is_md_expanded = bool(is_expanded_fn(m.start(0), m.end(0))) if callable(is_expanded_fn) else False
            if wysiwyg and not is_md_expanded and not (m.start(0) <= cursor_offset <= m.end(0)):
                if vis_s > m.start(0):
                    self.buffer.apply_tag(
                        self.tag_invisible,
                        self.buffer.get_iter_at_offset(m.start(0)),
                        self.buffer.get_iter_at_offset(vis_s),
                    )
                if m.end(0) > vis_e:
                    self.buffer.apply_tag(
                        self.tag_invisible,
                        self.buffer.get_iter_at_offset(vis_e),
                        self.buffer.get_iter_at_offset(m.end(0)),
                    )

        if self._file_exists_cache:
            for stale in set(self._file_exists_cache) - seen_files:
                del self._file_exists_cache[stale]

        # Apply link formatting & non-destructive visual shortening for bare URLs
        if detect_links:
            seen_link_keys: dict[str, int] = {}
            for m in re.finditer(r'https?://[^\s<>]+', text):
                u_start, u_end = m.span()
                url = m.group(0)
                while url and url[-1] in ".,;:!?)":
                    if url[-1] == ")" and url.count("(") >= url.count(")"):
                        break
                    url = url[:-1]
                    u_end -= 1
                if not url or _in_fenced_block(u_start, u_end) or _in_inline_code(u_start, u_end):
                    continue
                if any(not (u_end <= ls or u_start >= le) for ls, le in md_link_ranges):
                    continue

                prefix_len = _bare_url_prefix_len(url)
                vis_start = min(u_end, u_start + prefix_len) if prefix_len < len(url) else u_start
                is_long = len(url) > 30 and (u_end - vis_start) > 0
                vis_end = min(u_end, vis_start + 25) if is_long else u_end
                display_key = url[vis_start - u_start:vis_end - u_start] if is_long else url
                seen_link_keys[display_key] = seen_link_keys.get(display_key, 0) + 1
                dup_num = seen_link_keys[display_key]

                is_expanded = bool(is_expanded_fn(u_start, u_end)) if callable(is_expanded_fn) else False
                cursor_on_link = u_start <= cursor_offset <= u_end
                should_shorten = bool(shorten_links and is_long and not cursor_on_link and not is_expanded)

                if should_shorten:
                    is_truncated = vis_end < u_end
                    if vis_start > u_start:
                        self.buffer.apply_tag(
                            self.tag_invisible,
                            self.buffer.get_iter_at_offset(u_start),
                            self.buffer.get_iter_at_offset(vis_start),
                        )
                    if is_truncated:
                        self.buffer.apply_tag(
                            self.tag_invisible,
                            self.buffer.get_iter_at_offset(vis_end),
                            self.buffer.get_iter_at_offset(u_end),
                        )

                    needs_badge_space = is_truncated or dup_num >= 2
                    if needs_badge_space and vis_end > vis_start:
                        if vis_end - 1 > vis_start:
                            self.buffer.apply_tag(
                                self.tag_link,
                                self.buffer.get_iter_at_offset(vis_start),
                                self.buffer.get_iter_at_offset(vis_end - 1),
                            )
                        tail_start_iter = self.buffer.get_iter_at_offset(vis_end - 1)
                        tail_end_iter = self.buffer.get_iter_at_offset(vis_end)
                        self.buffer.apply_tag(self.tag_link_tail, tail_start_iter, tail_end_iter)
                        gap_tag = self.tag_link_gap_dup if dup_num >= 2 else self.tag_link_gap_ellipsis
                        self.buffer.apply_tag(gap_tag, tail_start_iter, tail_end_iter)
                        self.shortened_link_overlays.append((vis_end - 1, is_truncated, dup_num))
                    else:
                        self.buffer.apply_tag(
                            self.tag_link,
                            self.buffer.get_iter_at_offset(vis_start),
                            self.buffer.get_iter_at_offset(vis_end),
                        )
                    self.bare_url_spans.append((u_start, u_end, vis_start, vis_end, url, True, dup_num))
                else:
                    self.buffer.apply_tag(
                        self.tag_link,
                        self.buffer.get_iter_at_offset(u_start),
                        self.buffer.get_iter_at_offset(u_end),
                    )
                    self.bare_url_spans.append((u_start, u_end, u_start, u_end, url, False, dup_num))

        # Apply inline code (`text`) outside fenced code blocks
        for m in re.finditer(r'(`)([^`\n]+?)(`)', text):
            if _in_fenced_block(m.start(), m.end()):
                continue
            if wysiwyg and not (m.start() <= cursor_offset <= m.end()):
                # Hide opening backtick
                start_iter = self.buffer.get_iter_at_offset(m.start(1))
                end_iter = self.buffer.get_iter_at_offset(m.end(1))
                self.buffer.apply_tag(self.tag_invisible, start_iter, end_iter)
                
                # Hide closing backtick
                start_iter = self.buffer.get_iter_at_offset(m.start(3))
                end_iter = self.buffer.get_iter_at_offset(m.end(3))
                self.buffer.apply_tag(self.tag_invisible, start_iter, end_iter)

                # Apply code styling to inner text only
                start_iter = self.buffer.get_iter_at_offset(m.start(2))
                end_iter = self.buffer.get_iter_at_offset(m.end(2))
                self.buffer.apply_tag(self.tag_code, start_iter, end_iter)
            else:
                # Apply code styling to the whole match including backticks
                start_iter = self.buffer.get_iter_at_offset(m.start())
                end_iter = self.buffer.get_iter_at_offset(m.end())
                self.buffer.apply_tag(self.tag_code, start_iter, end_iter)

        # Apply fenced code block styling and syntax highlighting
        if wysiwyg and self.textview is not None:
            pad_left = int(self.textview.get_left_margin()) + 12
            pad_right = int(self.textview.get_right_margin()) + 12
            self.tag_code_block_wysiwyg.set_property("left-margin", pad_left)
            self.tag_code_block_wysiwyg.set_property("right-margin", pad_right)

        for block in self.code_blocks:
            b_start_iter = self.buffer.get_iter_at_offset(block.fence_start)
            b_end_iter = self.buffer.get_iter_at_offset(block.block_end)
            self.buffer.apply_tag(self.tag_code_block, b_start_iter, b_end_iter)
            if wysiwyg:
                self.buffer.apply_tag(self.tag_code_block_wysiwyg, b_start_iter, b_end_iter)

            open_end_iter = self.buffer.get_iter_at_offset(block.fence_line_end)
            self.buffer.apply_tag(self.tag_code_fence, b_start_iter, open_end_iter)

            if block.closed:
                close_start_iter = self.buffer.get_iter_at_offset(block.close_line_start)
                self.buffer.apply_tag(self.tag_code_fence, close_start_iter, b_end_iter)

            cursor_inside = block.fence_start <= cursor_offset <= block.block_end
            fence_hidden = bool(wysiwyg and block.closed and not cursor_inside)
            if fence_hidden:
                # Never apply tag_invisible across a newline (\n): GTK4 GtkTextLayout aborts in
                # iter_set_from_byte_offset when invisible runs concatenate separate buffer lines.
                self.buffer.apply_tag(self.tag_invisible, b_start_iter, open_end_iter)
                close_start_iter = self.buffer.get_iter_at_offset(block.close_line_start)
                self.buffer.apply_tag(self.tag_invisible, close_start_iter, b_end_iter)

            effective_lang = block.language or default_lang
            if block.code_end > block.code_start:
                code_str = text[block.code_start:block.code_end]
                for ts, te, cat in tokenize_code(code_str, effective_lang):
                    tok_tag = self.tag_code_token_tags.get(cat)
                    if tok_tag is not None and te > ts:
                        s_iter = self.buffer.get_iter_at_offset(block.code_start + ts)
                        e_iter = self.buffer.get_iter_at_offset(block.code_start + te)
                        self.buffer.apply_tag(tok_tag, s_iter, e_iter)

            if wysiwyg:
                self.code_block_overlays.append(
                    (
                        block.fence_start,
                        block.fence_line_end,
                        block.code_start,
                        block.code_end,
                        block.block_end,
                        effective_lang,
                        block.closed,
                        fence_hidden,
                    )
                )
            
        # Apply comments (// text) outside fenced code blocks
        for m in re.finditer(r'^(\s*(?:[☐☑]\s*)?//)(.*)$', text, re.MULTILINE):
            if _in_fenced_block(m.start(), m.end()):
                continue
            start_iter = self.buffer.get_iter_at_offset(m.start())
            end_iter = self.buffer.get_iter_at_offset(m.end())
            self.buffer.apply_tag(self.tag_comment, start_iter, end_iter)

        # Apply @remindme keyword highlight, inline time span highlight, and pill overlay offsets
        self.reminder_overlays = []
        for m in re.finditer(r'^([ \t]*)(@remindme)\b([^\n]*)$', text, re.MULTILINE | re.IGNORECASE):
            if _in_fenced_block(m.start(), m.end()):
                continue
            line_text = m.group(0)
            kw_start = self.buffer.get_iter_at_offset(m.start(2))
            kw_end = self.buffer.get_iter_at_offset(m.end(2))
            parsed = parse_reminder_line(line_text)
            entry = self._get_active_reminder_entry(line_text)
            if entry is not None:
                self.buffer.apply_tag(self.tag_reminder_keyword, kw_start, kw_end)
                line_start = self.buffer.get_iter_at_offset(m.start())
                line_end = self.buffer.get_iter_at_offset(m.end())
                self.buffer.apply_tag(self.tag_reminder_set, line_start, line_end)
                if parsed is not None:
                    for ls, le in parsed.line_spans:
                        ts = self.buffer.get_iter_at_offset(m.start() + ls)
                        te = self.buffer.get_iter_at_offset(m.start() + le)
                        self.buffer.apply_tag(self.tag_reminder_time, ts, te)
                has_icon_gap = m.end(2) < len(text) and text[m.end(2)] == " "
                if has_icon_gap:
                    sp_start = self.buffer.get_iter_at_offset(m.end(2))
                    sp_end = self.buffer.get_iter_at_offset(m.end(2) + 1)
                    self.buffer.apply_tag(self.tag_reminder_icon_gap, sp_start, sp_end)
                self.reminder_overlays.append((m.start(2), m.end(2), has_icon_gap))
            else:
                self.buffer.apply_tag(self.tag_reminder_draft, kw_start, kw_end)
                if parsed is not None:
                    for ls, le in parsed.line_spans:
                        ts = self.buffer.get_iter_at_offset(m.start() + ls)
                        te = self.buffer.get_iter_at_offset(m.start() + le)
                        self.buffer.apply_tag(self.tag_reminder_time_draft, ts, te)

        if self.editor and hasattr(self.editor, 'divider_layer'):
            self.editor.divider_layer.queue_draw()

        self.highlight_search()

        return False

    def _get_active_reminder_entry(self, line_text: str):
        if line_text in self.active_reminder_lines:
            return {}
        if self.editor and hasattr(self.editor, "get_active_reminder_for_line"):
            return self.editor.get_active_reminder_for_line(line_text)
        if self.editor and hasattr(self.editor, "is_reminder_line_active"):
            return {} if self.editor.is_reminder_line_active(line_text) else None
        return None

    def _is_reminder_line_active(self, line_text: str) -> bool:
        return self._get_active_reminder_entry(line_text) is not None
