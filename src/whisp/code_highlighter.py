from __future__ import annotations

from dataclasses import dataclass
import re

try:
    from pygments.lexers import get_lexer_by_name
    from pygments.token import Token
    from pygments.util import ClassNotFound

    HAS_PYGMENTS = True
except ImportError:
    get_lexer_by_name = None  # type: ignore[assignment]
    Token = None  # type: ignore[assignment]
    ClassNotFound = Exception  # type: ignore[assignment]
    HAS_PYGMENTS = False


_OPEN_FENCE_RE = re.compile(r"^([ \t]*)(`{3,}|~{3,})([^\n]*)$")
_CODE_NOTE_HEADER_RE = re.compile(r"^([ \t]*)(#{1,6}[ \t]+)?code(?=$|[ \t:])(?:[ \t]*:[ \t]*|[ \t]+)?([^\n]*)$", re.IGNORECASE)

CODE_THEME_LABELS: list[tuple[str, str]] = [
    ("adwaita", "Adwaita"),
    ("monokai", "Monokai"),
    ("dracula", "Dracula"),
    ("nord", "Nord"),
    ("solarized", "Solarized"),
    ("gruvbox", "Gruvbox"),
]

DEFAULT_LANGUAGE_OPTIONS: list[tuple[str, str]] = [
    ("", "None"),
    ("python", "Python"),
    ("bash", "Bash"),
    ("javascript", "JavaScript"),
    ("typescript", "TypeScript"),
    ("json", "JSON"),
    ("html", "HTML"),
    ("css", "CSS"),
    ("rust", "Rust"),
    ("go", "Go"),
    ("c", "C"),
    ("cpp", "C++"),
    ("sql", "SQL"),
    ("nix", "Nix"),
    ("yaml", "YAML"),
    ("toml", "TOML"),
]

CODE_THEMES: dict[str, dict[str, dict[str, str]]] = {
    "adwaita": {
        "dark": {
            "comment": "#9a9996",
            "string": "#8ff0a4",
            "keyword": "#dc8add",
            "function": "#62a0ea",
            "type": "#ffa348",
            "number": "#ffbe6f",
            "decorator": "#78eedc",
        },
        "light": {
            "comment": "#5e5c64",
            "string": "#26a269",
            "keyword": "#813d9c",
            "function": "#1c71d8",
            "type": "#c64600",
            "number": "#e66100",
            "decorator": "#0e7490",
        },
    },
    "monokai": {
        "dark": {
            "comment": "#88846f",
            "string": "#e6db74",
            "keyword": "#f92672",
            "function": "#a6e22e",
            "type": "#66d9ef",
            "number": "#ae81ff",
            "decorator": "#fd971f",
        },
        "light": {
            "comment": "#75715e",
            "string": "#998f2f",
            "keyword": "#d4145a",
            "function": "#5b8e1d",
            "type": "#0f7c99",
            "number": "#6c3fb5",
            "decorator": "#c75d00",
        },
    },
    "dracula": {
        "dark": {
            "comment": "#6272a4",
            "string": "#f1fa8c",
            "keyword": "#ff79c6",
            "function": "#50fa7b",
            "type": "#8be9fd",
            "number": "#bd93f9",
            "decorator": "#ffb86c",
        },
        "light": {
            "comment": "#6272a4",
            "string": "#8a7800",
            "keyword": "#b52b79",
            "function": "#1a8c44",
            "type": "#0b7285",
            "number": "#6d40b8",
            "decorator": "#c05600",
        },
    },
    "nord": {
        "dark": {
            "comment": "#616e88",
            "string": "#a3be8c",
            "keyword": "#81a1c1",
            "function": "#88c0d0",
            "type": "#ebcb8b",
            "number": "#b48ead",
            "decorator": "#d08770",
        },
        "light": {
            "comment": "#6c7689",
            "string": "#4f7a38",
            "keyword": "#3b6696",
            "function": "#2b788b",
            "type": "#9c6c18",
            "number": "#86517d",
            "decorator": "#b04c2c",
        },
    },
    "solarized": {
        "dark": {
            "comment": "#657b83",
            "string": "#2aa198",
            "keyword": "#859900",
            "function": "#268bd2",
            "type": "#b58900",
            "number": "#d33682",
            "decorator": "#cb4b16",
        },
        "light": {
            "comment": "#839496",
            "string": "#1d857e",
            "keyword": "#687a00",
            "function": "#1a6fb0",
            "type": "#967000",
            "number": "#b8256a",
            "decorator": "#b33b0c",
        },
    },
    "gruvbox": {
        "dark": {
            "comment": "#928374",
            "string": "#b8bb26",
            "keyword": "#fb4934",
            "function": "#fabd2f",
            "type": "#83a598",
            "number": "#d3869b",
            "decorator": "#fe8019",
        },
        "light": {
            "comment": "#7c6f64",
            "string": "#6f7712",
            "keyword": "#cc241d",
            "function": "#b57614",
            "type": "#076678",
            "number": "#8f3f71",
            "decorator": "#af3a03",
        },
    },
}

_LANG_ALIASES = {
    "py": "python",
    "python3": "python",
    "js": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "jsx": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "sh": "bash",
    "shell": "bash",
    "zsh": "bash",
    "console": "bash",
    "yml": "yaml",
    "rs": "rust",
    "c++": "cpp",
    "cxx": "cpp",
    "cc": "cpp",
    "h": "c",
    "hpp": "cpp",
    "py3": "python",
    "golang": "go",
    "md": "markdown",
}

_COMMON_KEYWORDS = {
    "if", "else", "elif", "elsif", "for", "while", "do", "switch", "case", "default",
    "break", "continue", "return", "yield", "try", "catch", "except", "finally",
    "throw", "raise", "import", "from", "export", "as", "in", "is", "not", "and", "or",
    "def", "fn", "func", "function", "class", "struct", "enum", "trait", "impl", "interface",
    "type", "let", "const", "var", "val", "mut", "pub", "public", "private", "protected",
    "static", "async", "await", "with", "pass", "lambda", "new", "delete", "sizeof",
    "true", "false", "null", "none", "nil", "self", "this", "super", "select", "where",
    "join", "insert", "into", "update", "create", "table", "drop", "alter", "then",
    "fi", "done", "esac", "local", "echo", "exit", "match", "use", "mod",
    "inherit", "rec",
}

_LANG_KEYWORDS: dict[str, set[str]] = {
    "python": {
        "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class",
        "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
        "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise",
        "return", "try", "while", "with", "yield", "match", "case",
    },
    "javascript": {
        "async", "await", "break", "case", "catch", "class", "const", "continue", "debugger",
        "default", "delete", "do", "else", "export", "extends", "false", "finally", "for",
        "from", "function", "if", "import", "in", "instanceof", "let", "new", "null", "of",
        "return", "static", "super", "switch", "this", "throw", "true", "try", "typeof",
        "undefined", "var", "void", "while", "with", "yield",
    },
    "typescript": {
        "abstract", "any", "as", "async", "await", "boolean", "break", "case", "catch", "class",
        "const", "continue", "declare", "default", "delete", "do", "else", "enum", "export",
        "extends", "false", "finally", "for", "from", "function", "if", "implements", "import",
        "in", "infer", "instanceof", "interface", "is", "keyof", "let", "namespace", "never",
        "new", "null", "number", "object", "of", "private", "protected", "public", "readonly",
        "return", "static", "string", "super", "switch", "this", "throw", "true", "try", "type",
        "typeof", "undefined", "unknown", "var", "void", "while", "yield",
    },
    "bash": {
        "if", "then", "else", "elif", "fi", "case", "esac", "for", "select", "while", "until",
        "do", "done", "in", "function", "time", "coproc", "local", "export", "readonly", "unset",
        "return", "exit", "break", "continue", "true", "false", "source", "echo", "printf",
    },
    "rust": {
        "as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum",
        "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod",
        "move", "mut", "pub", "ref", "return", "self", "Self", "static", "struct", "super",
        "trait", "true", "type", "unsafe", "use", "where", "while",
    },
    "go": {
        "break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough",
        "for", "func", "go", "goto", "if", "import", "interface", "map", "package", "range",
        "return", "select", "struct", "switch", "type", "var", "true", "false", "nil", "iota",
    },
    "c": {
        "auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else",
        "enum", "extern", "float", "for", "goto", "if", "inline", "int", "long", "register",
        "restrict", "return", "short", "signed", "sizeof", "static", "struct", "switch",
        "typedef", "union", "unsigned", "void", "volatile", "while", "NULL", "true", "false",
    },
    "cpp": {
        "alignas", "alignof", "auto", "bool", "break", "case", "catch", "char", "class", "const",
        "constexpr", "continue", "default", "delete", "do", "double", "else", "enum", "explicit",
        "export", "extern", "false", "float", "for", "friend", "goto", "if", "inline", "int",
        "long", "mutable", "namespace", "new", "noexcept", "nullptr", "operator", "override",
        "private", "protected", "public", "return", "short", "signed", "sizeof", "static",
        "struct", "switch", "template", "this", "throw", "true", "try", "typedef", "typename",
        "union", "unsigned", "using", "virtual", "void", "volatile", "while",
    },
    "sql": {
        "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE",
        "CREATE", "TABLE", "ALTER", "DROP", "JOIN", "INNER", "LEFT", "RIGHT", "OUTER", "ON",
        "GROUP", "BY", "ORDER", "ASC", "DESC", "LIMIT", "OFFSET", "HAVING", "AS", "AND", "OR",
        "NOT", "NULL", "IS", "IN", "DISTINCT", "UNION", "CASE", "WHEN", "THEN", "ELSE", "END",
        "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "INDEX", "TRUE", "FALSE",
    },
    "nix": {
        "let", "in", "with", "rec", "inherit", "if", "then", "else", "assert", "or",
        "true", "false", "null", "import",
    },
}

_BUILTIN_TYPES = {
    "int", "float", "str", "bool", "list", "dict", "set", "tuple", "bytes", "object", "None",
    "String", "Vec", "Option", "Result", "Box", "Rc", "Arc", "usize", "isize", "i32", "i64",
    "u32", "u64", "f32", "f64", "size_t", "uint32_t", "int32_t", "error", "any", "Promise",
    "Array", "Map", "Set", "Object", "Number", "Boolean",
}

_HASH_COMMENT_LANGS = {"python", "bash", "yaml", "toml", "nix", "ruby", "perl", "r", "makefile", "dockerfile"}
_SLASH_COMMENT_LANGS = {"javascript", "typescript", "rust", "go", "c", "cpp", "java", "css", "json", "csharp", "swift", "kotlin"}
_SQL_COMMENT_LANGS = {"sql"}

_GENERIC_TOKEN_RE = re.compile(
    r"(?P<comment>#[^\n]*|//[^\n]*|/\*[\s\S]*?\*/|--[^\n]*|<!--[\s\S]*?-->)"
    r'|(?P<string>"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`)'
    r"|(?P<decorator>@[A-Za-z_]\w*)"
    r"|(?P<number>\b(?:0[xXbBoO][\da-fA-F_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)\b)"
    r"|(?P<word>\b[A-Za-z_]\w*\b)"
)

_HTML_TOKEN_RE = re.compile(
    r"(?P<comment><!--[\s\S]*?-->)"
    r'|(?P<string>"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\')'
    r"|(?P<keyword></?[A-Za-z_][\w:-]*|/?>)"
    r"|(?P<decorator>\b[A-Za-z_][\w:-]*(?=\s*=))"
)


@dataclass
class CodeBlock:
    """Represents a fenced Markdown code block inside a buffer."""

    fence_start: int
    fence_line_end: int
    code_start: int
    code_end: int
    close_line_start: int
    block_end: int
    fence_char: str
    fence_len: int
    language: str
    closed: bool


@dataclass
class CodeNoteHeader:
    """Represents a ``code: <lang>`` keyword header on line 0 of a note."""

    hash_start: int
    hash_end: int
    header_end: int
    body_start: int
    language: str


_DISPLAY_LANGUAGE_NAMES = {
    "python": "Python",
    "bash": "Bash",
    "javascript": "JavaScript",
    "typescript": "TypeScript",
    "json": "JSON",
    "html": "HTML",
    "css": "CSS",
    "rust": "Rust",
    "go": "Go",
    "c": "C",
    "cpp": "C++",
    "sql": "SQL",
    "nix": "Nix",
    "yaml": "YAML",
    "toml": "TOML",
    "xml": "XML",
    "svg": "SVG",
    "markdown": "Markdown",
    "java": "Java",
    "ruby": "Ruby",
    "swift": "Swift",
    "kotlin": "Kotlin",
}


def get_code_token_colors(is_dark: bool, theme: str = "adwaita") -> dict[str, str]:
    key = (theme or "adwaita").strip().lower()
    palette_pair = CODE_THEMES.get(key, CODE_THEMES["adwaita"])
    return dict(palette_pair["dark" if is_dark else "light"])


def normalize_language(language: str) -> str:
    lang = (language or "").strip().lower()
    return _LANG_ALIASES.get(lang, lang)


def format_language_label(language: str) -> str:
    norm = normalize_language(language)
    if not norm:
        return ""
    if norm in _DISPLAY_LANGUAGE_NAMES:
        return _DISPLAY_LANGUAGE_NAMES[norm]
    return norm.capitalize()


def find_code_note_header(text: str) -> CodeNoteHeader | None:
    """Return header metadata if line 0 is a ``code`` / ``code: lang`` / ``code lang`` keyword."""
    if not text:
        return None
    nl_idx = text.find("\n")
    first_line = text if nl_idx == -1 else text[:nl_idx]
    m = _CODE_NOTE_HEADER_RE.match(first_line)
    if not m:
        return None
    leading_ws = m.group(1) or ""
    hash_prefix = m.group(2) or ""
    raw_lang = (m.group(3) or "").strip()
    lang = raw_lang.split()[0].lower() if raw_lang else ""
    body_start = len(text) if nl_idx == -1 else nl_idx + 1
    hash_start = len(leading_ws)
    return CodeNoteHeader(
        hash_start=hash_start,
        hash_end=hash_start + len(hash_prefix),
        header_end=len(first_line),
        body_start=body_start,
        language=lang,
    )


def find_fenced_code_blocks(text: str) -> list[CodeBlock]:
    """Scan ``text`` for CommonMark-style `` ``` `` or ``~~~`` fenced code blocks."""
    blocks: list[CodeBlock] = []
    if not text:
        return blocks

    offset = 0
    open_block: dict | None = None

    for raw_line in text.splitlines(keepends=True):
        has_nl = raw_line.endswith("\n")
        line = raw_line[:-1] if has_nl else raw_line
        line_start = offset
        line_end = offset + len(line)
        next_offset = offset + len(raw_line)

        if open_block is None:
            m = _OPEN_FENCE_RE.match(line)
            if m:
                fence = m.group(2)
                info = m.group(3).strip()
                # Backtick info strings in Markdown cannot contain backticks (avoids inline ```foo```).
                if not (fence.startswith("`") and "`" in info):
                    lang = info.split()[0].lower() if info else ""
                    open_block = {
                        "fence_start": line_start,
                        "fence_line_end": line_end,
                        "code_start": next_offset,
                        "fence_char": fence[0],
                        "fence_len": len(fence),
                        "language": lang,
                    }
        else:
            fence_char = open_block["fence_char"]
            fence_len = open_block["fence_len"]
            close_pat = rf"^[ \t]*{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            if re.match(close_pat, line):
                code_start = open_block["code_start"]
                code_end = max(code_start, line_start - 1) if line_start > code_start else code_start
                blocks.append(
                    CodeBlock(
                        fence_start=open_block["fence_start"],
                        fence_line_end=open_block["fence_line_end"],
                        code_start=code_start,
                        code_end=code_end,
                        close_line_start=line_start,
                        block_end=line_end,
                        fence_char=fence_char,
                        fence_len=fence_len,
                        language=open_block["language"],
                        closed=True,
                    )
                )
                open_block = None

        offset = next_offset

    if open_block is not None:
        code_start = open_block["code_start"]
        code_end = max(code_start, len(text))
        blocks.append(
            CodeBlock(
                fence_start=open_block["fence_start"],
                fence_line_end=open_block["fence_line_end"],
                code_start=code_start,
                code_end=code_end,
                close_line_start=len(text),
                block_end=len(text),
                fence_char=open_block["fence_char"],
                fence_len=open_block["fence_len"],
                language=open_block["language"],
                closed=False,
            )
        )

    return blocks


def _map_pygments_token(ttype) -> str | None:
    if Token is None:
        return None
    if ttype in Token.Comment:
        return "comment"
    if ttype in Token.String or ttype in Token.Literal.String:
        return "string"
    if ttype in Token.Number or ttype in Token.Literal.Number:
        return "number"
    if ttype in Token.Keyword.Type:
        return "type"
    if ttype in Token.Keyword:
        return "keyword"
    if ttype in Token.Name.Decorator:
        return "decorator"
    if ttype in Token.Name.Function:
        return "function"
    if ttype in Token.Name.Class or ttype in Token.Name.Builtin:
        return "type"
    return None


def _tokenize_with_pygments(code: str, language: str) -> list[tuple[int, int, str]] | None:
    if not HAS_PYGMENTS or get_lexer_by_name is None or not language:
        return None
    try:
        lexer = get_lexer_by_name(language, stripall=False, stripnl=False, ensurenl=False)
    except ClassNotFound:
        return None

    spans: list[tuple[int, int, str]] = []
    for idx, ttype, value in lexer.get_tokens_unprocessed(code):
        if not value:
            continue
        cat = _map_pygments_token(ttype)
        if cat is not None:
            spans.append((idx, idx + len(value), cat))
    return spans


def _tokenize_fallback(code: str, language: str) -> list[tuple[int, int, str]]:
    norm = normalize_language(language)
    spans: list[tuple[int, int, str]] = []

    if norm in ("html", "xml", "svg"):
        for m in _HTML_TOKEN_RE.finditer(code):
            kind = m.lastgroup
            if kind:
                spans.append((m.start(), m.end(), kind))
        return spans

    kw_set = _LANG_KEYWORDS.get(norm)
    is_sql = norm == "sql"
    allow_hash = not norm or norm in _HASH_COMMENT_LANGS
    allow_slash = not norm or norm in _SLASH_COMMENT_LANGS
    allow_sql = norm in _SQL_COMMENT_LANGS

    for m in _GENERIC_TOKEN_RE.finditer(code):
        kind = m.lastgroup
        if not kind:
            continue
        s, e = m.start(), m.end()
        tok = m.group()

        if kind == "comment":
            if tok.startswith("#") and not allow_hash:
                continue
            if (tok.startswith("//") or tok.startswith("/*")) and not allow_slash:
                continue
            if tok.startswith("--") and not allow_sql:
                continue
            spans.append((s, e, "comment"))
        elif kind == "string":
            if norm == "json" and re.match(r"^\s*:", code[e:]):
                spans.append((s, e, "function"))
            else:
                spans.append((s, e, "string"))
        elif kind == "decorator":
            spans.append((s, e, "decorator"))
        elif kind == "number":
            spans.append((s, e, "number"))
        elif kind == "word":
            word_cmp = tok.upper() if is_sql else tok
            if kw_set is not None:
                if word_cmp in kw_set:
                    spans.append((s, e, "keyword"))
                elif tok in _BUILTIN_TYPES or (tok[0].isupper() and any(ch.islower() for ch in tok)):
                    spans.append((s, e, "type"))
                elif e < len(code) and code[e] == "(":
                    spans.append((s, e, "function"))
            else:
                if tok in _COMMON_KEYWORDS:
                    spans.append((s, e, "keyword"))
                elif tok in _BUILTIN_TYPES:
                    spans.append((s, e, "type"))
                elif e < len(code) and code[e] == "(":
                    spans.append((s, e, "function"))

    return spans


def tokenize_code(code: str, language: str = "") -> list[tuple[int, int, str]]:
    """Return ``(start, end, category)`` spans for syntax highlighting inside ``code``."""
    if not code:
        return []
    pyg = _tokenize_with_pygments(code, normalize_language(language))
    if pyg is not None:
        return pyg
    return _tokenize_fallback(code, language)
