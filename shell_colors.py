"""Colour a shell command by the role of each piece, so the screen teaches
the grammar by repetition: program, flags, quoted text, pipes, paths."""

from __future__ import annotations

import re

X = "\033[0m"
PROGRAM = "\033[1;38;5;114m"  # bold green: the thing being run
FLAG = "\033[38;5;179m"  # amber: -l  --all  -rf
QUOTED = "\033[38;5;151m"  # soft teal: "text" 'text'
OPERATOR = "\033[1;38;5;173m"  # coral: |  &&  ||  ;  >  >>  <
PATH = "\033[38;5;110m"  # blue: /etc  ~/notes  ./run.sh
VARIABLE = "\033[38;5;176m"  # pink: $HOME  ${x}
ARG = "\033[38;5;252m"  # plain light: everything else
ASSIGN = "\033[38;5;245m"  # grey: KEY=value prefixes

LEGEND = (
    f"{PROGRAM}program{X} {FLAG}-flag{X} {PATH}/path{X} "
    f'{QUOTED}"text"{X} {OPERATOR}| && ;{X} {VARIABLE}$VAR{X}'
)

_TOKEN = re.compile(
    r"""(?P<ws>\s+)
      |(?P<op>\|\||&&|>>|2>&1|[|;&<>])
      |(?P<quoted>"(?:\\.|[^"\\])*"?|'[^']*'?)
      |(?P<word>[^\s|;&<>"']+)""",
    re.VERBOSE,
)


def tokens(cmd: str) -> list[tuple[str, str]]:
    """Split *cmd* into (role, text) pieces. Joining the texts returns *cmd*.
    Roles: ws, operator, quoted, assign, program, flag, variable, path, arg."""
    out: list[tuple[str, str]] = []
    expect_program = True  # the next plain word starts a new command
    for m in _TOKEN.finditer(cmd):
        kind, text = m.lastgroup, m.group()
        if kind == "ws":
            out.append(("ws", text))
        elif kind == "op":
            out.append(("operator", text))
            expect_program = text in ("|", "||", "&&", ";", "&")
        elif kind == "quoted":
            out.append(("quoted", text))
            expect_program = False
        else:
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=\S*", text) and expect_program:
                role = "assign"  # env assignment; program still to come
            elif expect_program:
                role = "program"
                expect_program = False
            elif text.startswith("-") and len(text) > 1:
                role = "flag"
            elif text.startswith("$"):
                role = "variable"
            elif text.startswith(("/", "~", "./", "../")):
                role = "path"
            else:
                role = "arg"
            out.append((role, text))
    return out


_ANSI_BY_ROLE = {
    "program": PROGRAM,
    "flag": FLAG,
    "quoted": QUOTED,
    "operator": OPERATOR,
    "path": PATH,
    "variable": VARIABLE,
    "arg": ARG,
    "assign": ASSIGN,
}

# Same roles, same hues, for surfaces that take hex (the GTK approval card).
HEX_BY_ROLE = {
    "program": "#87d787",
    "flag": "#d7af5f",
    "quoted": "#afd7af",
    "operator": "#d7875f",
    "path": "#87afd7",
    "variable": "#d787d7",
    "arg": "#d0d0d0",
    "assign": "#8a8a8a",
}


def colorize(cmd: str) -> str:
    """Return *cmd* with ANSI colours; stripping the codes gives *cmd* back."""
    return "".join(
        text if role == "ws" else f"{_ANSI_BY_ROLE[role]}{text}{X}"
        for role, text in tokens(cmd)
    )
