import re


def iter_body_match_offsets(text, term, low=None):
    """Yield case-insensitive offsets of term in text, skipping the first (title)
    line. Pass low=text.lower() to reuse an already-lowercased copy."""
    if not term:
        return
    if low is None:
        low = text.lower()
    t = term.lower()
    nl = low.find('\n')
    start = nl + 1 if nl != -1 else len(low)
    i = low.find(t, start)
    while i != -1:
        yield i
        i = low.find(t, i + len(t))


def body_match_offsets(text, term, low=None):
    """Case-insensitive offsets of term in text, skipping the first (title) line."""
    return list(iter_body_match_offsets(text, term, low))


def compile_find_pattern(
    query: str,
    regex: bool = False,
    case_sensitive: bool = False,
    whole_word: bool = False,
) -> tuple[re.Pattern[str] | None, str | None]:
    """Compile a regex pattern for in-note find. Returns (pattern, error_message)."""
    if not query:
        return None, None
    flags = 0 if case_sensitive else re.IGNORECASE
    if regex:
        flags |= re.MULTILINE
        expr = rf"\b(?:{query})\b" if whole_word else query
        try:
            return re.compile(expr, flags), None
        except re.error as err:
            return None, str(err)

    escaped = re.escape(query)
    if whole_word:
        prefix = r"\b" if re.match(r"^\w", query) else r"(?<!\w)"
        suffix = r"\b" if re.search(r"\w$", query) else r"(?!\w)"
        expr = f"{prefix}{escaped}{suffix}"
    else:
        expr = escaped
    return re.compile(expr, flags), None


def find_match_spans(
    text: str,
    query: str,
    regex: bool = False,
    case_sensitive: bool = False,
    whole_word: bool = False,
) -> tuple[list[tuple[int, int]], str | None]:
    """Return non-empty (start, end) character spans matching query across text."""
    pattern, error = compile_find_pattern(
        query, regex=regex, case_sensitive=case_sensitive, whole_word=whole_word
    )
    if pattern is None:
        return [], error
    spans: list[tuple[int, int]] = []
    for m in pattern.finditer(text):
        start, end = m.span()
        if end > start:
            spans.append((start, end))
    return spans, None
