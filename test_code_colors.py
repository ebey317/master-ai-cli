import re

import code_colors as cc

ANSI = re.compile(r"\x1b\[[0-9;]*m")

PY = 'def add(a, b):\n    # sum\n    return a + b + 42 if "x" else None\n'
RUST = 'fn main() {\n    // hi\n    let s: i32 = 7;\n    println!("{}", s);\n}\n'
CPP = "#include <vector>\nint main() {\n  // hi\n  std::vector<int> v{1};\n  return 0;\n}\n"


def codes_for(out, token):
    """ANSI sequences immediately preceding *token* in the output."""
    m = re.search(r"((?:\x1b\[[0-9;]*m)+)" + re.escape(token), out)
    return m.group(1) if m else None


def test_stripping_colours_returns_the_original_code():
    for lang, src in (("python", PY), ("rust", RUST), ("cpp", CPP)):
        assert ANSI.sub("", cc.highlight(src, lang)).rstrip("\n") == src.rstrip("\n")


def test_same_role_gets_the_same_colour_in_every_language():
    py = cc.highlight(PY, "python")
    rs = cc.highlight(RUST, "rust")
    cp = cc.highlight(CPP, "cpp")
    # comments: same grey italic everywhere
    assert codes_for(py, "# sum") == codes_for(rs, "// hi") == codes_for(cp, "// hi")
    # numbers: same amber everywhere
    assert codes_for(py, "42") == codes_for(rs, "7") == codes_for(cp, "0")
    # strings: same teal in Python and Rust
    assert codes_for(py, '"x"') == codes_for(rs, '"{}"')


def test_roles_are_visually_distinct_from_each_other():
    py = cc.highlight(PY, "python")
    kw, fn, num, com, st = (
        codes_for(py, "def"),
        codes_for(py, "add"),
        codes_for(py, "42"),
        codes_for(py, "# sum"),
        codes_for(py, '"x"'),
    )
    assert len({kw, fn, num, com, st}) == 5


def test_unknown_language_falls_back_without_crashing():
    out = cc.highlight("just words", "no-such-language")
    assert ANSI.sub("", out) == "just words"


def test_rich_markdown_uses_the_palette():
    from rich.console import Console
    from rich.markdown import Markdown

    c = Console(force_terminal=True, color_system="256", width=60)
    with c.capture() as cap:
        c.print(Markdown("```rust\nlet n = 7;\n```", code_theme=cc.rich_theme()))
    assert "\x1b[" in cap.get() and "let" in ANSI.sub("", cap.get())


def test_highlight_lines_keeps_one_line_per_source_line_and_text_intact():
    src = 'def f(x):\n    """doc\n    more"""\n    return x + 1\n'
    out = cc.highlight_lines(src, "a.py")
    assert len(out) == len(src.splitlines())
    assert [ANSI.sub("", l) for l in out] == src.splitlines()
    assert "\x1b[" in out[0]


def test_unknown_file_types_stay_plain():
    assert cc.highlight_lines("a b\nc", "notes.unknownext") == ["a b", "c"]


def test_punctuation_has_its_own_colour_apart_from_names_and_keywords():
    out = cc.highlight("if user.name:\n    return x\n", "python")
    colon = codes_for(out, ":")
    assert colon and colon != codes_for(out, "if") and colon != codes_for(out, "return")
