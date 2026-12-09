from __future__ import annotations

import calendar
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
import gettext
import json
from pathlib import Path
import re
import uuid
from typing import Callable

from gi.repository import Gio, GLib

_ = gettext.gettext

REMINDERS_DIR = Path(GLib.get_user_state_dir()) / "whisp"
REMINDERS_FILE = REMINDERS_DIR / "reminders.json"

REMINDER_LINE_RE = re.compile(r"^\s*@remindme\b[:\s]*(.*)$", re.IGNORECASE)

_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}

_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_TIME_PERIOD_HOURS = {
    "morning": (9, 0),
    "noon": (12, 0),
    "midday": (12, 0),
    "afternoon": (14, 0),
    "evening": (18, 0),
    "night": (20, 0),
    "tonight": (20, 0),
    "midnight": (0, 0),
}

_DURATION_UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "wk": 604800, "wks": 604800, "week": 604800, "weeks": 604800,
}

_MONTH_NAMES_PAT = "|".join(sorted(_MONTHS.keys(), key=len, reverse=True))
_WEEKDAY_NAMES_PAT = "|".join(sorted(_WEEKDAYS.keys(), key=len, reverse=True))
_UNIT_PAT = "|".join(sorted(_DURATION_UNIT_SECONDS.keys(), key=len, reverse=True))

_RE_HALF_HOUR = re.compile(r"\bin\s+(?:a\s+)?half\s+(?:an?\s+)?hour\b", re.IGNORECASE)
_RE_A_UNIT = re.compile(
    r"\bin\s+(?:an?|one)\s+(second|minute|hour|day|week)\b",
    re.IGNORECASE,
)
_RE_DURATION = re.compile(
    rf"\bin\s+(\d+(?:\.\d+)?)\s*({_UNIT_PAT})\b"
    rf"(?:\s*(?:and|,)?\s*(\d+(?:\.\d+)?)\s*({_UNIT_PAT})\b)?",
    re.IGNORECASE,
)

_RE_DAY_AFTER_TOMORROW = re.compile(r"\b(?:(?:the\s+)?day\s+)?after\s+(?:tom+o?r+o+w|tmrw?)\b", re.IGNORECASE)
_RE_TOMORROW = re.compile(r"\b(?:tom+o?r+o+w|tmrw?)\b", re.IGNORECASE)
_RE_TODAY = re.compile(r"\btoday\b", re.IGNORECASE)
_RE_WEEKDAY = re.compile(
    rf"(?:\b(on|this|next)\s+)?\b({_WEEKDAY_NAMES_PAT})\b",
    re.IGNORECASE,
)
_RE_ISO_DATE = re.compile(r"(?:\bon\s+)?\b(\d{4})-(\d{1,2})-(\d{1,2})\b", re.IGNORECASE)
_RE_SLASH_DATE = re.compile(r"(?:\bon\s+)?\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", re.IGNORECASE)
_RE_MONTH_DAY = re.compile(
    rf"(?:\bon\s+)?\b({_MONTH_NAMES_PAT})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(\d{{4}}))?\b",
    re.IGNORECASE,
)
_RE_DAY_MONTH = re.compile(
    rf"(?:\bon\s+)?\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_NAMES_PAT})(?:,?\s*(\d{{4}}))?\b",
    re.IGNORECASE,
)

_RE_TIME_AMPM = re.compile(
    r"(?:(?:\bat\s*|@\s*)(?=\d)|\b)(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b",
    re.IGNORECASE,
)
_RE_TIME_24H = re.compile(r"(?:(?:\bat\s*|@\s*)(?=\d)|\b)([01]?\d|2[0-3]):([0-5]\d)\b", re.IGNORECASE)
_RE_TIME_AT_HOUR = re.compile(r"\bat\s*(\d{1,2})\b", re.IGNORECASE)
_RE_PERIOD_WORD = re.compile(
    r"(?:\b(?:in\s+the|this|at)\s+)?\b(morning|noon|midday|afternoon|evening|night|tonight|midnight)\b",
    re.IGNORECASE,
)


@dataclass
class ParsedReminder:
    """Result of parsing a natural-language `@remindme` line."""

    task: str
    due_at: datetime
    matched_spans: list[tuple[int, int]]
    formatted_due: str
    line_spans: list[tuple[int, int]] = ()  # type: ignore[assignment]


def is_reminder_draft_line(line: str) -> bool:
    """Return True when a line starts with `@remindme` (and is not struck through)."""
    stripped = line.lstrip()
    if stripped.startswith("~~"):
        return False
    return bool(REMINDER_LINE_RE.match(line))


def _spans_overlap(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(not (end <= s or start >= e) for s, e in spans)


def _locale_day_first() -> bool:
    """Detect whether the current locale formats numeric dates as DD/MM."""
    try:
        sample = datetime(2000, 12, 31).strftime("%x")
        idx_day = sample.find("31")
        idx_month = sample.find("12")
        if idx_day != -1 and idx_month != -1:
            return idx_day < idx_month
    except Exception:
        pass
    return False


def _add_months_safe_date(year: int, month: int, day: int) -> tuple[int, int, int] | None:
    if not (1 <= month <= 12):
        return None
    max_day = calendar.monthrange(year, month)[1]
    if not (1 <= day <= max_day):
        return None
    return year, month, day


def _format_time_short(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def format_due_datetime(dt: datetime, now: datetime | None = None) -> str:
    """Format a reminder timestamp concisely for GNOME UI copy and toasts."""
    ref = now or datetime.now()
    today = ref.date()
    target = dt.date()
    time_part = _format_time_short(dt)

    if target == today:
        return _("Today, {time}").format(time=time_part)
    if target == today + timedelta(days=1):
        return _("Tomorrow, {time}").format(time=time_part)
    if 1 < (target - today).days <= 6:
        return _("{weekday}, {time}").format(weekday=dt.strftime("%a"), time=time_part)
    if target.year == today.year:
        day_str = dt.strftime("%b %d").replace(" 0", " ")
        return _("{date}, {time}").format(date=day_str, time=time_part)
    day_str = dt.strftime("%b %d, %Y").replace(" 0", " ")
    return _("{date}, {time}").format(date=day_str, time=time_part)


def _clean_task_text(body: str, spans: list[tuple[int, int]]) -> str:
    if not body:
        return _("Reminder")

    merged: list[tuple[int, int]] = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    chunks: list[str] = []
    pos = 0
    for s, e in merged:
        chunks.append(body[pos:s])
        pos = e
    chunks.append(body[pos:])

    # Clean dangling connectors right where a date/time span was removed.
    cleaned_chunks: list[str] = []
    for i, chunk in enumerate(chunks):
        part = chunk
        if i < len(chunks) - 1:
            part = re.sub(r"(?:\s*\b(?:at|on|by|for|around|from|this|next)\b\s*)+$", " ", part, flags=re.IGNORECASE)
        if i > 0:
            part = re.sub(r"^\s*(?:at|on|by)\b\s*", " ", part, flags=re.IGNORECASE)
        cleaned_chunks.append(part)

    task = " ".join(" ".join(cleaned_chunks).split())
    task = re.sub(r"^[,:\-–—\s]+|[,:\-–—\s]+$", "", task)
    return task if task else _("Reminder")


def parse_reminder_line(line: str, now: datetime | None = None) -> ParsedReminder | None:
    """Parse an `@remindme ...` line into a clean task title and trigger datetime.

    Returns ``None`` if the line is not an active `@remindme` line or contains no
    recognizable date/time expression.
    """
    if line.lstrip().startswith("~~"):
        return None
    m_line = REMINDER_LINE_RE.match(line)
    if not m_line:
        return None

    raw_body = m_line.group(1)
    leading_trim = len(raw_body) - len(raw_body.lstrip())
    body_start = m_line.start(1) + leading_trim
    body = raw_body.strip()
    if not body:
        return None

    def _make_result(task_text: str, due_dt: datetime, spans: list[tuple[int, int]]) -> ParsedReminder:
        return ParsedReminder(
            task=task_text,
            due_at=due_dt,
            matched_spans=spans,
            formatted_due=format_due_datetime(due_dt, ref),
            line_spans=[(body_start + s, body_start + e) for s, e in spans],
        )

    ref = (now or datetime.now()).replace(microsecond=0)
    used_spans: list[tuple[int, int]] = []

    # 1. Check relative durations ("in 20 mins", "in 1h 30m", "in half an hour")
    m_half = _RE_HALF_HOUR.search(body)
    if m_half:
        used_spans.append(m_half.span())
        due = (ref + timedelta(minutes=30)).replace(second=0)
        return _make_result(_clean_task_text(body, used_spans), due, used_spans)

    m_a = _RE_A_UNIT.search(body)
    if m_a:
        unit_sec = _DURATION_UNIT_SECONDS[m_a.group(1).lower()]
        used_spans.append(m_a.span())
        due = ref + timedelta(seconds=unit_sec)
        if unit_sec >= 60:
            due = due.replace(second=0)
        return _make_result(_clean_task_text(body, used_spans), due, used_spans)

    m_dur = _RE_DURATION.search(body)
    if m_dur:
        total_seconds = float(m_dur.group(1)) * _DURATION_UNIT_SECONDS[m_dur.group(2).lower()]
        if m_dur.group(3) and m_dur.group(4):
            total_seconds += float(m_dur.group(3)) * _DURATION_UNIT_SECONDS[m_dur.group(4).lower()]
        if total_seconds > 0:
            used_spans.append(m_dur.span())
            due = ref + timedelta(seconds=round(total_seconds))
            if total_seconds >= 60:
                due = due.replace(second=0)
            return _make_result(_clean_task_text(body, used_spans), due, used_spans)

    # 2. Extract date cue (optional)
    target_date = None
    explicit_year = False
    is_tonight = False

    for matcher, kind in (
        (_RE_ISO_DATE, "iso"),
        (_RE_MONTH_DAY, "month_day"),
        (_RE_DAY_MONTH, "day_month"),
        (_RE_SLASH_DATE, "slash"),
        (_RE_DAY_AFTER_TOMORROW, "day_after_tomorrow"),
        (_RE_TOMORROW, "tomorrow"),
        (_RE_TODAY, "today"),
        (_RE_WEEKDAY, "weekday"),
    ):
        m = matcher.search(body)
        if not m or _spans_overlap(used_spans, m.start(), m.end()):
            continue

        if kind == "iso":
            year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
            valid = _add_months_safe_date(year, month, day)
            if valid:
                target_date = datetime(*valid).date()
                explicit_year = True
                used_spans.append(m.span())
                break
        elif kind == "month_day":
            month = _MONTHS[m.group(1).lower()]
            day = int(m.group(2))
            year = int(m.group(3)) if m.group(3) else ref.year
            explicit_year = bool(m.group(3))
            valid = _add_months_safe_date(year, month, day)
            if valid:
                target_date = datetime(*valid).date()
                used_spans.append(m.span())
                break
        elif kind == "day_month":
            day = int(m.group(1))
            month = _MONTHS[m.group(2).lower()]
            year = int(m.group(3)) if m.group(3) else ref.year
            explicit_year = bool(m.group(3))
            valid = _add_months_safe_date(year, month, day)
            if valid:
                target_date = datetime(*valid).date()
                used_spans.append(m.span())
                break
        elif kind == "slash":
            a, b = int(m.group(1)), int(m.group(2))
            if m.group(3):
                yr_raw = int(m.group(3))
                year = 2000 + yr_raw if yr_raw < 100 else yr_raw
                explicit_year = True
            else:
                year = ref.year
            if a > 12:
                day, month = a, b
            elif b > 12:
                month, day = a, b
            elif _locale_day_first():
                day, month = a, b
            else:
                month, day = a, b
            valid = _add_months_safe_date(year, month, day)
            if valid:
                target_date = datetime(*valid).date()
                used_spans.append(m.span())
                break
        elif kind == "day_after_tomorrow":
            target_date = ref.date() + timedelta(days=2)
            used_spans.append(m.span())
            break
        elif kind == "tomorrow":
            target_date = ref.date() + timedelta(days=1)
            used_spans.append(m.span())
            break
        elif kind == "today":
            target_date = ref.date()
            used_spans.append(m.span())
            break
        elif kind == "weekday":
            qualifier = (m.group(1) or "").lower()
            wd = _WEEKDAYS[m.group(2).lower()]
            delta = (wd - ref.weekday()) % 7
            if qualifier == "next":
                delta = delta if delta > 0 else 7
            target_date = ref.date() + timedelta(days=delta)
            used_spans.append(m.span())
            break

    # 3. Extract explicit clock time ("at6pm", "6:30 pm", "18:30", "at 6")
    hour = None
    minute = 0
    inferred_ampm = False

    m_ampm = _RE_TIME_AMPM.search(body)
    if m_ampm and not _spans_overlap(used_spans, m_ampm.start(), m_ampm.end()):
        h = int(m_ampm.group(1))
        mins = int(m_ampm.group(2) or 0)
        mer = m_ampm.group(3).lower().replace(".", "")
        if 1 <= h <= 12 and 0 <= mins <= 59:
            if mer == "am":
                hour = 0 if h == 12 else h
            else:
                hour = 12 if h == 12 else h + 12
            minute = mins
            used_spans.append(m_ampm.span())

    if hour is None:
        m_24 = _RE_TIME_24H.search(body)
        if m_24 and not _spans_overlap(used_spans, m_24.start(), m_24.end()):
            hour = int(m_24.group(1))
            minute = int(m_24.group(2))
            used_spans.append(m_24.span())

    # Period words ("tonight", "morning", "evening", "noon", "midnight")
    period_hm: tuple[int, int] | None = None
    m_period = _RE_PERIOD_WORD.search(body)
    if m_period and not _spans_overlap(used_spans, m_period.start(), m_period.end()):
        p_word = m_period.group(1).lower()
        period_hm = _TIME_PERIOD_HOURS[p_word]
        if p_word in ("tonight", "night"):
            is_tonight = True
        used_spans.append(m_period.span())

    if hour is None:
        m_ath = _RE_TIME_AT_HOUR.search(body)
        if m_ath and not _spans_overlap(used_spans, m_ath.start(), m_ath.end()):
            h = int(m_ath.group(1))
            if 0 <= h <= 23:
                hour = h
                minute = 0
                inferred_ampm = h <= 12
                used_spans.append(m_ath.span())

    if period_hm is not None and hour is None:
        hour, minute = period_hm
        if period_hm == (0, 0) and target_date is None:
            # "midnight" without a date means upcoming midnight (next day 00:00).
            target_date = ref.date() + timedelta(days=1)

    if target_date is None and hour is None:
        return None

    # Resolve defaults when only date or only time is given
    if target_date is None:
        target_date = ref.date()
        if hour is not None and is_tonight and hour < 12:
            hour += 12
        candidate = datetime.combine(target_date, datetime.min.time()).replace(hour=hour or 0, minute=minute)
        if inferred_ampm and candidate <= ref and hour is not None and 1 <= hour <= 11:
            candidate_pm = candidate.replace(hour=hour + 12)
            if candidate_pm > ref:
                candidate = candidate_pm
        if candidate <= ref:
            candidate += timedelta(days=1)
        due = candidate
    else:
        if hour is None:
            if target_date == ref.date():
                # Bare "today" with no time -> 6:00 PM if still ahead, else 1 hour from now.
                evening_dt = datetime.combine(target_date, datetime.min.time()).replace(hour=18, minute=0)
                due = evening_dt if evening_dt > ref else (ref + timedelta(hours=1)).replace(second=0)
            else:
                due = datetime.combine(target_date, datetime.min.time()).replace(hour=9, minute=0)
        else:
            if is_tonight and hour < 12:
                hour += 12
            due = datetime.combine(target_date, datetime.min.time()).replace(hour=hour, minute=minute)
            if due <= ref:
                if inferred_ampm and 1 <= hour <= 11 and due.replace(hour=hour + 12) > ref:
                    due = due.replace(hour=hour + 12)
                elif not explicit_year and target_date.month != ref.date().month:
                    try:
                        due = due.replace(year=due.year + 1)
                    except ValueError:
                        due = due + timedelta(days=365)
                elif due <= ref and _RE_WEEKDAY.search(body):
                    due = due + timedelta(days=7)

    return _make_result(_clean_task_text(body, used_spans), due, used_spans)


def _norm_path(file_path: str | Path) -> str:
    try:
        return str(Path(file_path).resolve())
    except OSError:
        return str(file_path)


def wrap_line_strikethrough(text: str, target_line: str) -> tuple[str, bool]:
    """Wrap the first active occurrence of ``target_line`` in Markdown ``~~...~~``."""
    lines = text.split("\n")
    for idx, line in enumerate(lines):
        if line == target_line and not line.lstrip().startswith("~~"):
            leading_len = len(line) - len(line.lstrip())
            trailing_len = len(line) - len(line.rstrip())
            core_end = len(line) - trailing_len if trailing_len else len(line)
            core = line[leading_len:core_end]
            lines[idx] = f"{line[:leading_len]}~~{core}~~{line[core_end:]}"
            return "\n".join(lines), True
    return text, False


class ReminderManager:
    """Persist, schedule, and dispatch native GNOME notifications for note reminders."""

    def __init__(
        self,
        reminders_file: Path | None = None,
        notifier: Callable[[dict], bool] | None = None,
        line_completer: Callable[[dict], bool] | None = None,
    ):
        self.reminders_file = Path(reminders_file) if reminders_file is not None else REMINDERS_FILE
        self.app = None
        self.notifier = notifier
        self.line_completer = line_completer
        self.reminders: list[dict] = []
        self._active_index: dict[str, set[str]] = {}
        self._timer_id: int = 0
        self._heartbeat_id: int = 0
        self.load()

    def attach_app(self, app) -> None:
        self.app = app
        if self.notifier is None:
            self.notifier = self._send_gnome_notification
        if self.line_completer is None:
            self.line_completer = self._complete_note_line
        self._ensure_heartbeat()
        self.reschedule()

    def load(self) -> None:
        if self.reminders_file.exists():
            try:
                data = json.loads(self.reminders_file.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self.reminders = [r for r in data if isinstance(r, dict)]
            except Exception:
                self.reminders = []
        self._rebuild_active_index()

    def save(self) -> None:
        try:
            self.reminders_file.parent.mkdir(parents=True, exist_ok=True)
            self.reminders_file.write_text(json.dumps(self.reminders, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _rebuild_active_index(self) -> None:
        idx: dict[str, set[str]] = {}
        for r in self.reminders:
            if r.get("status") == "active" and r.get("file_path") and r.get("raw_line"):
                fp = _norm_path(r["file_path"])
                idx.setdefault(fp, set()).add(r["raw_line"])
        self._active_index = idx

    def is_line_active(self, file_path: str | Path | None, line_text: str) -> bool:
        if not file_path or not line_text or line_text.lstrip().startswith("~~"):
            return False
        fp = _norm_path(file_path)
        return line_text in self._active_index.get(fp, set())

    def get_active_for_file(self, file_path: str | Path) -> list[dict]:
        fp = _norm_path(file_path)
        return [r for r in self.reminders if r.get("status") == "active" and _norm_path(r.get("file_path", "")) == fp]

    def get_active_for_line(self, file_path: str | Path | None, line_text: str) -> dict | None:
        if not file_path or not line_text or line_text.lstrip().startswith("~~"):
            return None
        fp = _norm_path(file_path)
        if line_text not in self._active_index.get(fp, set()):
            return None
        for r in self.reminders:
            if (
                r.get("status") == "active"
                and _norm_path(r.get("file_path", "")) == fp
                and r.get("raw_line") == line_text
            ):
                return r
        return None

    def has_active_reminders(self) -> bool:
        return any(r.get("status") == "active" for r in self.reminders)

    def get_by_id(self, reminder_id: str) -> dict | None:
        for r in self.reminders:
            if r.get("id") == reminder_id:
                return r
        return None

    def upsert_for_line(
        self,
        file_path: str | Path,
        raw_line: str,
        now: datetime | None = None,
    ) -> tuple[dict | None, str]:
        parsed = parse_reminder_line(raw_line, now=now)
        if parsed is None:
            return None, "invalid"

        fp = _norm_path(file_path)
        due_iso = parsed.due_at.isoformat(timespec="seconds")
        ref = now or datetime.now()

        for r in self.reminders:
            if (
                r.get("status") == "active"
                and _norm_path(r.get("file_path", "")) == fp
                and r.get("raw_line") == raw_line
            ):
                if r.get("due_at") == due_iso and r.get("task") == parsed.task:
                    return r, "unchanged"
                r["due_at"] = due_iso
                r["task"] = parsed.task
                self._rebuild_active_index()
                self.save()
                self.reschedule()
                return r, "updated"

        entry = {
            "id": uuid.uuid4().hex[:12],
            "file_path": fp,
            "raw_line": raw_line,
            "task": parsed.task,
            "due_at": due_iso,
            "created_at": ref.isoformat(timespec="seconds"),
            "status": "active",
            "completed_at": None,
        }
        self.reminders.append(entry)
        self._rebuild_active_index()
        self.save()
        self.reschedule()
        return entry, "created"

    def sync_note_lines(self, file_path: str | Path, current_lines: list[str]) -> list[dict]:
        """Deactivate any active reminders whose exact line was removed or edited away."""
        fp = _norm_path(file_path)
        available = Counter(
            line for line in current_lines
            if line and not line.lstrip().startswith("~~") and REMINDER_LINE_RE.match(line)
        )

        deactivated: list[dict] = []
        kept: list[dict] = []
        for r in self.reminders:
            if r.get("status") == "active" and _norm_path(r.get("file_path", "")) == fp:
                raw_line = r.get("raw_line", "")
                if available[raw_line] > 0:
                    available[raw_line] -= 1
                    kept.append(r)
                else:
                    deactivated.append(r)
            else:
                kept.append(r)

        if deactivated:
            self.reminders = kept
            self._rebuild_active_index()
            self.save()
            self.reschedule()
        return deactivated

    def cancel_for_file(self, file_path: str | Path) -> list[dict]:
        """Cancel all active reminders associated with a deleted note file."""
        fp = _norm_path(file_path)
        cancelled: list[dict] = []
        kept: list[dict] = []
        for r in self.reminders:
            if r.get("status") == "active" and _norm_path(r.get("file_path", "")) == fp:
                cancelled.append(r)
            else:
                kept.append(r)
        if cancelled:
            self.reminders = kept
            self._rebuild_active_index()
            self.save()
            self.reschedule()
        return cancelled

    def snooze_reminder(self, reminder_id: str, minutes: int = 15, now: datetime | None = None) -> dict | None:
        r = self.get_by_id(reminder_id)
        if not r:
            return None
        ref = now or datetime.now()
        r["due_at"] = (ref + timedelta(minutes=minutes)).replace(microsecond=0).isoformat(timespec="seconds")
        r["status"] = "active"
        r["completed_at"] = None
        self._rebuild_active_index()
        self._unstrike_note_line(r)
        self.save()
        self.reschedule()
        return r

    def _ensure_heartbeat(self) -> None:
        if self.app is None or self._heartbeat_id:
            return
        # Periodic wall-clock check recovers promptly after system suspend/resume.
        self._heartbeat_id = GLib.timeout_add_seconds(30, self._on_heartbeat)

    def _on_heartbeat(self) -> bool:
        self.check_due_reminders()
        return True

    def reschedule(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        if self.app is None:
            return

        now = datetime.now()
        soonest: datetime | None = None
        for r in self.reminders:
            if r.get("status") != "active":
                continue
            try:
                due_at = datetime.fromisoformat(r["due_at"])
            except Exception:
                continue
            if soonest is None or due_at < soonest:
                soonest = due_at

        if soonest is None:
            return

        delay = max(1, min(60, int((soonest - now).total_seconds()) + 1))
        self._timer_id = GLib.timeout_add_seconds(delay, self._on_scheduled_fire)

    def _on_scheduled_fire(self) -> bool:
        self._timer_id = 0
        self.check_due_reminders()
        self.reschedule()
        return False

    def check_due_reminders(self, now: datetime | None = None) -> list[dict]:
        """Fire notifications for any due active reminders and strikethrough completed lines."""
        ref = now or datetime.now()
        fired: list[dict] = []
        changed = False
        drop_ids: set[str] = set()

        for r in list(self.reminders):
            if r.get("status") != "active":
                continue
            try:
                due_at = datetime.fromisoformat(r["due_at"])
            except Exception:
                drop_ids.add(r.get("id", ""))
                changed = True
                continue

            if due_at > ref:
                continue

            if not self._source_line_exists(r):
                drop_ids.add(r.get("id", ""))
                changed = True
                continue

            notifier = self.notifier or self._send_gnome_notification
            try:
                ok = bool(notifier(r))
            except Exception:
                ok = False

            if ok:
                r["status"] = "completed"
                r["completed_at"] = ref.isoformat(timespec="seconds")
                changed = True
                completer = self.line_completer or self._complete_note_line
                try:
                    completer(r)
                except Exception:
                    pass
                fired.append(r)

        if drop_ids:
            self.reminders = [r for r in self.reminders if r.get("id") not in drop_ids]

        if changed:
            self._rebuild_active_index()
            self.save()
        return fired

    def _find_open_editor(self, file_path: str):
        if self.app is None:
            return None
        target = _norm_path(file_path)
        for win in self.app.get_windows():
            carousel = getattr(win, "carousel", None)
            if carousel is None:
                continue
            for i in range(carousel.get_n_pages()):
                ed = carousel.get_nth_page(i)
                ed_path = getattr(ed, "file_path", None)
                if ed_path and _norm_path(ed_path) == target:
                    return ed
        return None

    def _source_line_exists(self, reminder: dict) -> bool:
        file_path = reminder.get("file_path", "")
        raw_line = reminder.get("raw_line", "")
        if not file_path or not raw_line:
            return False

        editor = self._find_open_editor(file_path)
        if editor is not None:
            start, end = editor.buffer.get_bounds()
            text = editor.buffer.get_text(start, end, True)
            return raw_line in text.split("\n")

        p = Path(file_path)
        if not p.exists():
            return False
        try:
            return raw_line in p.read_text(encoding="utf-8").split("\n")
        except OSError:
            return False

    def _replace_editor_line(self, editor, match_fn, replace_fn) -> bool:
        buf = editor.buffer
        start, end = buf.get_bounds()
        lines = buf.get_text(start, end, True).split("\n")
        for idx, line in enumerate(lines):
            if match_fn(line):
                new_line = replace_fn(line)
                if new_line == line:
                    return False
                editor._updating_reminder_strike = True
                try:
                    _, l_start = buf.get_iter_at_line(idx)
                    l_end = l_start.copy()
                    if not l_end.ends_line():
                        l_end.forward_to_line_end()
                    s_mark = buf.create_mark(None, l_start, True)
                    e_mark = buf.create_mark(None, l_end, False)
                    buf.delete(buf.get_iter_at_mark(s_mark), buf.get_iter_at_mark(e_mark))
                    buf.insert(buf.get_iter_at_mark(s_mark), new_line)
                    buf.delete_mark(s_mark)
                    buf.delete_mark(e_mark)
                    editor.highlighter.highlight()
                    editor.save_file()
                finally:
                    editor._updating_reminder_strike = False
                return True
        return False

    def _complete_note_line(self, reminder: dict) -> bool:
        file_path = reminder.get("file_path", "")
        raw_line = reminder.get("raw_line", "")
        if not file_path or not raw_line:
            return False

        editor = self._find_open_editor(file_path)
        if editor is not None:
            def _match(line: str) -> bool:
                return line == raw_line and not line.lstrip().startswith("~~")

            def _wrap(line: str) -> str:
                wrapped, _ = wrap_line_strikethrough(line, raw_line)
                return wrapped

            return self._replace_editor_line(editor, _match, _wrap)

        p = Path(file_path)
        if not p.exists():
            return False
        try:
            text = p.read_text(encoding="utf-8")
            new_text, replaced = wrap_line_strikethrough(text, raw_line)
            if replaced:
                p.write_text(new_text, encoding="utf-8")
            return replaced
        except OSError:
            return False

    def _unstrike_note_line(self, reminder: dict) -> bool:
        file_path = reminder.get("file_path", "")
        raw_line = reminder.get("raw_line", "")
        if not file_path or not raw_line:
            return False
        struck = f"~~{raw_line.strip()}~~"

        editor = self._find_open_editor(file_path)
        if editor is not None:
            return self._replace_editor_line(
                editor,
                lambda line: line.strip() == struck,
                lambda _line: raw_line,
            )

        p = Path(file_path)
        if not p.exists():
            return False
        try:
            lines = p.read_text(encoding="utf-8").split("\n")
            for idx, line in enumerate(lines):
                if line.strip() == struck:
                    lines[idx] = raw_line
                    p.write_text("\n".join(lines), encoding="utf-8")
                    return True
        except OSError:
            pass
        return False

    def _send_gnome_notification(self, reminder: dict) -> bool:
        if self.app is None:
            return False
        notif = Gio.Notification.new(_("Whisp Reminder"))
        notif.set_body(reminder.get("task") or _("Reminder"))
        notif.set_priority(Gio.NotificationPriority.HIGH)
        try:
            notif.set_icon(Gio.ThemedIcon.new("alarm-symbolic"))
        except Exception:
            pass

        file_path = reminder.get("file_path", "")
        if file_path:
            notif.set_default_action_and_target(
                "app.open-reminder-note",
                GLib.Variant.new_string(str(file_path)),
            )
        rid = reminder.get("id", "")
        if rid:
            notif.add_button_with_target(
                _("Snooze 15m"),
                "app.snooze-reminder",
                GLib.Variant.new_string(rid),
            )

        self.app.send_notification(f"whisp-reminder-{rid or 'due'}", notif)
        return True


reminder_manager = ReminderManager()
