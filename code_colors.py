"""One colour language for every programming language.

The same roles (and colours) as shell_colors, applied through Pygments so
Python, Rust, C++, JavaScript, Go, Bash... all read alike: keywords coral,
function/class names green, strings teal, numbers amber, comments grey,
types/builtins pink. Repetition is the point: you learn to *see* the grammar.
"""

from __future__ import annotations

from pygments.style import Style
from pygments.token import (
    Comment,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Token,
)

CORAL, GREEN, TEAL, AMBER, GREY, PINK, BLUE = (
    "#d7875f",
    "#87d787",
    "#afd7af",
    "#d7af5f",
    "#8a8a8a",
    "#d787d7",
    "#87afd7",
)


class SenseiCodeStyle(Style):
    background_color = "default"
    styles = {
        Token: "#d0d0d0",
        Keyword: f"bold {CORAL}",
        Keyword.Type: PINK,
        Keyword.Constant: AMBER,
        Operator: CORAL,
        Punctuation: BLUE,
        Operator.Word: f"bold {CORAL}",
        Name.Function: f"bold {GREEN}",
        Name.Function.Magic: f"bold {GREEN}",
        Name.Class: f"bold {GREEN}",
        Name.Namespace: BLUE,
        Name.Builtin: PINK,
        Name.Builtin.Pseudo: PINK,
        Name.Decorator: PINK,
        Name.Constant: AMBER,
        Name.Tag: CORAL,
        Name.Attribute: AMBER,
        String: TEAL,
        String.Escape: AMBER,
        String.Interpol: PINK,
        Number: AMBER,
        Comment: f"italic {GREY}",
        Comment.Preproc: PINK,
        Comment.PreprocFile: TEAL,
    }


def highlight(code: str, language: str = "") -> str:
    """ANSI-colour *code* for the named language (guessed when unknown).
    Stripping the colour codes always returns *code* unchanged."""
    from pygments import highlight as _hl
    from pygments.formatters import Terminal256Formatter
    from pygments.lexers import TextLexer, get_lexer_by_name, guess_lexer
    from pygments.util import ClassNotFound

    try:
        lexer = get_lexer_by_name(language) if language else guess_lexer(code)
    except ClassNotFound:
        lexer = TextLexer()
    return _hl(code, lexer, Terminal256Formatter(style=SenseiCodeStyle)).rstrip("\n")


def rich_theme():
    """The same palette as a rich SyntaxTheme for Markdown code blocks."""
    from rich.syntax import PygmentsSyntaxTheme

    return PygmentsSyntaxTheme(SenseiCodeStyle)


def highlight_lines(code: str, filename: str = "") -> list[str]:
    """Per-line ANSI for *code*, language taken from *filename* (extension).

    Lines stay one-to-one with ``code.splitlines()`` so callers can prefix a
    line number and a +/- marker. Unknown file types come back uncoloured.
    Highlighting runs on the whole text so multi-line strings and docstrings
    colour correctly, then is split back into lines.
    """
    from pygments import highlight as _hl
    from pygments.formatters import Terminal256Formatter
    from pygments.lexers import get_lexer_for_filename
    from pygments.util import ClassNotFound

    plain = code.splitlines()
    try:
        lexer = get_lexer_for_filename(filename or "", code)
    except ClassNotFound:
        return plain
    out = _hl(code, lexer, Terminal256Formatter(style=SenseiCodeStyle))
    lines = out.split("\n")
    # Terminal256Formatter appends a trailing newline; keep line counts equal.
    lines = lines[: len(plain)] + [""] * max(0, len(plain) - len(lines))
    return lines
