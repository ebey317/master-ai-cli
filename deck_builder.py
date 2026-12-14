#!/usr/bin/env python3
"""deck_builder.py -- turn a short JSON outline into a designed slide deck.

The model decides WHAT the deck says; this file decides how it LOOKS.
Hand-placing shapes in python-pptx is where models make ugly decks
(overlapping text, random sizes, clashing colors), so the layout, type
scale and palette live here, in code that is the same every time.

Usage:
    deck_builder.py SPEC.json OUT.pptx [--theme midnight] [--no-preview]

SPEC.json:
    {
      "title": "Fair Chance",            # optional, used as file metadata
      "theme": "midnight",               # midnight | paper | ember | forest
      "slides": [
        {"layout": "title",   "title": "...", "subtitle": "..."},
        {"layout": "section", "title": "...", "subtitle": "..."},
        {"layout": "bullets", "title": "...", "bullets": ["...", "..."]},
        {"layout": "two_column", "title": "...",
         "left":  {"heading": "...", "bullets": ["..."]},
         "right": {"heading": "...", "bullets": ["..."]}},
        {"layout": "stats",   "title": "...",
         "stats": [{"value": "92%", "label": "..."}]},       # 1-4 stats
        {"layout": "quote",   "quote": "...", "attribution": "..."},
        {"layout": "closing", "title": "...", "subtitle": "..."}
      ]
    }
    Every slide may also carry "notes" (speaker notes).

Prints one JSON line: {"ok": true, "pptx": ..., "slides": N, "previews": [...]}.
Previews are PNGs rendered through LibreOffice (OUT_previews/slide-N.png);
when LibreOffice is missing the deck is still written and previews is [].
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

SLIDE_W = Inches(13.333)  # 16:9
SLIDE_H = Inches(7.5)
MARGIN = Inches(0.8)


@dataclass(frozen=True)
class Theme:
    bg: str
    surface: str
    text: str
    muted: str
    accent: str
    accent2: str
    head_font: str = "Montserrat"
    body_font: str = "Open Sans"


THEMES = {
    "midnight": Theme("0F172A", "1E293B", "F8FAFC", "94A3B8", "38BDF8", "F59E0B"),
    "paper": Theme("FAFAF7", "EFEDE6", "1C1917", "57534E", "B45309", "0F766E"),
    "ember": Theme("1C1412", "2A1E1A", "FDF4EE", "C8A99A", "F97316", "FACC15"),
    "forest": Theme("0E1F1A", "16302A", "ECFDF5", "9DC3B5", "34D399", "FBBF24"),
}

LAYOUTS = ("title", "section", "bullets", "two_column", "stats", "quote", "closing")
MAX_BULLETS = 6


class SpecError(ValueError):
    """The outline is wrong in a way the model can fix."""


def _rgb(hex6: str) -> RGBColor:
    return RGBColor.from_string(hex6)


def _fill(shape, hex6: str) -> None:
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(hex6)
    shape.line.fill.background()


def _rect(slide, x, y, w, h, hex6, shape=MSO_SHAPE.RECTANGLE):
    s = slide.shapes.add_shape(shape, x, y, w, h)
    _fill(s, hex6)
    s.shadow.inherit = False
    return s


def _text(
    slide,
    x,
    y,
    w,
    h,
    text,
    *,
    size,
    color,
    font,
    bold=False,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    line_spacing=1.1,
):
    box = slide.shapes.add_textbox(x, y, w, h)
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = 0
    tf.margin_top = tf.margin_bottom = 0
    lines = str(text).split("\n")
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        r = p.add_run()
        r.text = line
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.name = font
        r.font.color.rgb = _rgb(color)
    return box


def _fit(text: str, base: int, *, soft: int, floor: int) -> int:
    """Shrink a font size as text gets longer, never below floor."""
    n = len(text or "")
    if n <= soft:
        return base
    return max(floor, int(base * (soft / n) ** 0.5))


def _one_line_size(text: str, width, base: int, floor: int) -> int:
    """Largest size (<= base) at which text fits on one line of width.
    Bold display type averages about 0.62 em per character."""
    n = max(1, len(text or ""))
    fits = int((width / 12700) / (0.62 * n))  # EMU -> points
    return max(floor, min(base, fits))


def _bullets(slide, x, y, w, h, items, t: Theme, size=None):
    box = slide.shapes.add_textbox(x, y, w, h)
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = 0
    longest = max((len(i) for i in items), default=0)
    if size is None:  # a short list reads better large than lost in space
        size = 28 if len(items) <= 4 and longest <= 60 else 22
    size = _fit("x" * longest, size, soft=70, floor=16)
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(14)
        p.line_spacing = 1.15
        dot = p.add_run()
        dot.text = "■  "
        dot.font.size = Pt(size * 0.6)
        dot.font.color.rgb = _rgb(t.accent)
        r = p.add_run()
        r.text = item
        r.font.size = Pt(size)
        r.font.name = t.body_font
        r.font.color.rgb = _rgb(t.text)
    return box


def _background(slide, t: Theme):
    _rect(slide, 0, 0, SLIDE_W, SLIDE_H, t.bg)


def _heading(slide, title, t: Theme):
    _rect(slide, MARGIN, Inches(0.75), Inches(0.9), Inches(0.08), t.accent)
    size = _fit(title, 36, soft=40, floor=26)
    _text(
        slide,
        MARGIN,
        Inches(0.95),
        SLIDE_W - 2 * MARGIN,
        Inches(1.2),
        title,
        size=size,
        color=t.text,
        font=t.head_font,
        bold=True,
        anchor=MSO_ANCHOR.TOP,
    )


def _footer(slide, n, total, t: Theme):
    _text(
        slide,
        SLIDE_W - MARGIN - Inches(1.5),
        SLIDE_H - Inches(0.6),
        Inches(1.5),
        Inches(0.3),
        f"{n} / {total}",
        size=11,
        color=t.muted,
        font=t.body_font,
        align=PP_ALIGN.RIGHT,
    )


# ── layouts ─────────────────────────────────────────────────────────────


def _layout_title(slide, s, t: Theme):
    _rect(slide, 0, 0, Inches(0.35), SLIDE_H, t.accent)
    _rect(slide, Inches(0.35), 0, Inches(0.12), SLIDE_H, t.accent2)
    title = s.get("title", "")
    _text(
        slide,
        Inches(1.3),
        Inches(2.3),
        Inches(10.5),
        Inches(2.2),
        title,
        size=_fit(title, 54, soft=30, floor=36),
        color=t.text,
        font=t.head_font,
        bold=True,
        anchor=MSO_ANCHOR.BOTTOM,
    )
    if s.get("subtitle"):
        _text(
            slide,
            Inches(1.3),
            Inches(4.75),
            Inches(10.5),
            Inches(1.2),
            s["subtitle"],
            size=22,
            color=t.muted,
            font=t.body_font,
        )


def _layout_section(slide, s, t: Theme):
    _rect(slide, 0, 0, SLIDE_W, SLIDE_H, t.surface)
    _rect(slide, MARGIN, Inches(3.0), Inches(1.4), Inches(0.1), t.accent)
    _text(
        slide,
        MARGIN,
        Inches(3.3),
        Inches(11),
        Inches(1.5),
        s.get("title", ""),
        size=44,
        color=t.text,
        font=t.head_font,
        bold=True,
    )
    if s.get("subtitle"):
        _text(
            slide,
            MARGIN,
            Inches(4.6),
            Inches(11),
            Inches(1),
            s["subtitle"],
            size=20,
            color=t.muted,
            font=t.body_font,
        )


def _layout_bullets(slide, s, t: Theme):
    _heading(slide, s.get("title", ""), t)
    _bullets(
        slide,
        MARGIN,
        Inches(2.35),
        SLIDE_W - 2 * MARGIN,
        Inches(4.4),
        s.get("bullets", []),
        t,
    )


def _column(slide, x, w, col, t: Theme):
    _rect(
        slide, x, Inches(2.3), w, Inches(4.5), t.surface, MSO_SHAPE.ROUNDED_RECTANGLE
    ).adjustments[0] = 0.05
    pad = Inches(0.4)
    _text(
        slide,
        x + pad,
        Inches(2.6),
        w - 2 * pad,
        Inches(0.6),
        col.get("heading", ""),
        size=22,
        color=t.accent,
        font=t.head_font,
        bold=True,
    )
    _bullets(
        slide,
        x + pad,
        Inches(3.35),
        w - 2 * pad,
        Inches(3.3),
        col.get("bullets", []),
        t,
        size=18,
    )


def _layout_two_column(slide, s, t: Theme):
    _heading(slide, s.get("title", ""), t)
    gap = Inches(0.4)
    w = Emu(int((SLIDE_W - 2 * MARGIN - gap) / 2))
    _column(slide, MARGIN, w, s.get("left", {}), t)
    _column(slide, MARGIN + w + gap, w, s.get("right", {}), t)


def _layout_stats(slide, s, t: Theme):
    _heading(slide, s.get("title", ""), t)
    stats = s.get("stats", [])
    n = len(stats)
    gap = Inches(0.35)
    w = Emu(int((SLIDE_W - 2 * MARGIN - gap * (n - 1)) / n))
    # One size for every number on the slide: the largest that fits all.
    value_size = min(
        _one_line_size(str(st.get("value", "")), w - Inches(0.4), 60, 20)
        for st in stats
    )
    for i, st in enumerate(stats):
        x = MARGIN + i * (w + gap)
        _rect(
            slide,
            x,
            Inches(2.6),
            w,
            Inches(3.6),
            t.surface,
            MSO_SHAPE.ROUNDED_RECTANGLE,
        ).adjustments[0] = 0.06
        _rect(
            slide,
            x,
            Inches(2.6),
            w,
            Inches(0.09),
            t.accent if i % 2 == 0 else t.accent2,
        )
        value = str(st.get("value", ""))
        _text(
            slide,
            x,
            Inches(3.1),
            w,
            Inches(1.5),
            value,
            size=value_size,
            color=t.text,
            font=t.head_font,
            bold=True,
            align=PP_ALIGN.CENTER,
            anchor=MSO_ANCHOR.MIDDLE,
        )
        _text(
            slide,
            x + Inches(0.3),
            Inches(4.7),
            w - Inches(0.6),
            Inches(1.3),
            st.get("label", ""),
            size=16,
            color=t.muted,
            font=t.body_font,
            align=PP_ALIGN.CENTER,
        )


def _layout_quote(slide, s, t: Theme):
    _text(
        slide,
        MARGIN,
        Inches(0.9),
        Inches(2),
        Inches(2),
        "“",
        size=160,
        color=t.accent,
        font=t.head_font,
        bold=True,
    )
    q = s.get("quote", "")
    _text(
        slide,
        Inches(1.8),
        Inches(2.4),
        Inches(9.8),
        Inches(3),
        q,
        size=_fit(q, 34, soft=90, floor=22),
        color=t.text,
        font=t.head_font,
        anchor=MSO_ANCHOR.MIDDLE,
        line_spacing=1.25,
    )
    if s.get("attribution"):
        _text(
            slide,
            Inches(1.8),
            Inches(5.6),
            Inches(9.8),
            Inches(0.6),
            "— " + s["attribution"],
            size=18,
            color=t.muted,
            font=t.body_font,
        )


def _layout_closing(slide, s, t: Theme):
    _rect(slide, 0, SLIDE_H - Inches(0.35), SLIDE_W, Inches(0.35), t.accent)
    _text(
        slide,
        MARGIN,
        Inches(2.4),
        SLIDE_W - 2 * MARGIN,
        Inches(1.6),
        s.get("title", ""),
        size=48,
        color=t.text,
        font=t.head_font,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.BOTTOM,
    )
    if s.get("subtitle"):
        _text(
            slide,
            MARGIN,
            Inches(4.25),
            SLIDE_W - 2 * MARGIN,
            Inches(1),
            s["subtitle"],
            size=22,
            color=t.muted,
            font=t.body_font,
            align=PP_ALIGN.CENTER,
        )


_RENDER = {
    "title": _layout_title,
    "section": _layout_section,
    "bullets": _layout_bullets,
    "two_column": _layout_two_column,
    "stats": _layout_stats,
    "quote": _layout_quote,
    "closing": _layout_closing,
}


# ── validation ──────────────────────────────────────────────────────────


def validate(spec) -> list:
    """Return the slides, or raise SpecError with a message a model can act on."""
    if not isinstance(spec, dict):
        raise SpecError("spec must be a JSON object with a 'slides' list")
    slides = spec.get("slides")
    if not isinstance(slides, list) or not slides:
        raise SpecError("spec needs a non-empty 'slides' list")
    if len(slides) > 40:
        raise SpecError("at most 40 slides")
    theme = spec.get("theme", "midnight")
    if theme not in THEMES:
        raise SpecError(f"unknown theme {theme!r}; use one of {sorted(THEMES)}")
    for i, s in enumerate(slides, 1):
        if not isinstance(s, dict):
            raise SpecError(f"slide {i} must be an object")
        layout = s.get("layout", "bullets")
        if layout not in LAYOUTS:
            raise SpecError(
                f"slide {i}: unknown layout {layout!r}; use one of {list(LAYOUTS)}"
            )
        if layout == "bullets":
            b = s.get("bullets")
            if not isinstance(b, list) or not b:
                raise SpecError(
                    f"slide {i}: 'bullets' layout needs a non-empty bullets list"
                )
            if len(b) > MAX_BULLETS:
                raise SpecError(
                    f"slide {i}: {len(b)} bullets; split into slides of at most {MAX_BULLETS}"
                )
        if layout == "stats":
            st = s.get("stats")
            if not isinstance(st, list) or not 1 <= len(st) <= 4:
                raise SpecError(f"slide {i}: 'stats' layout needs 1-4 stats")
        if layout == "two_column":
            for side in ("left", "right"):
                if not isinstance(s.get(side), dict):
                    raise SpecError(
                        f"slide {i}: 'two_column' needs '{side}' with heading + bullets"
                    )
        if layout == "quote" and not s.get("quote"):
            raise SpecError(f"slide {i}: 'quote' layout needs 'quote'")
        if layout in (
            "title",
            "section",
            "closing",
            "bullets",
            "two_column",
            "stats",
        ) and not s.get("title"):
            raise SpecError(f"slide {i}: '{layout}' layout needs a 'title'")
    return slides


# ── build ───────────────────────────────────────────────────────────────


def build(spec: dict, out: Path, theme_name: str | None = None) -> int:
    slides = validate(spec)
    t = THEMES[theme_name or spec.get("theme", "midnight")]
    prs = Presentation()
    prs.slide_width, prs.slide_height = SLIDE_W, SLIDE_H
    if spec.get("title"):
        prs.core_properties.title = str(spec["title"])
    blank = prs.slide_layouts[6]
    total = len(slides)
    for n, s in enumerate(slides, 1):
        slide = prs.slides.add_slide(blank)
        _background(slide, t)
        layout = s.get("layout", "bullets")
        _RENDER[layout](slide, s, t)
        if layout not in ("title", "closing", "section"):
            _footer(slide, n, total, t)
        if s.get("notes"):
            slide.notes_slide.notes_text_frame.text = str(s["notes"])
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    return total


def render_previews(pptx: Path, timeout: int = 120) -> list:
    """Slide PNGs next to the deck, via LibreOffice -> PDF -> pdftoppm."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    pdftoppm = shutil.which("pdftoppm")
    if not soffice or not pdftoppm:
        return []
    out_dir = pptx.with_name(pptx.stem + "_previews")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        # A private profile dir: a running LibreOffice window would otherwise
        # swallow the headless conversion and produce nothing.
        profile = Path(tmp, "lo-profile").as_uri()
        subprocess.run(
            [
                soffice,
                f"-env:UserInstallation={profile}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                tmp,
                str(pptx),
            ],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        pdf = Path(tmp, pptx.stem + ".pdf")
        if not pdf.exists():
            return []
        subprocess.run(
            [pdftoppm, "-png", "-r", "60", str(pdf), str(out_dir / "slide")],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    # pdftoppm zero-pads once a deck reaches 10 pages (slide-01.png);
    # normalize to slide-<n>.png and number order.
    pages = []
    for p in out_dir.glob("slide-*.png"):
        n = int(p.stem.split("-")[-1])
        target = out_dir / f"slide-{n}.png"
        if p != target:
            p.rename(target)
        pages.append((n, str(target)))
    return [path for _n, path in sorted(pages)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("spec", help="JSON outline file, or - for stdin")
    ap.add_argument("out", help="output .pptx path")
    ap.add_argument("--theme", choices=sorted(THEMES))
    ap.add_argument("--no-preview", action="store_true")
    a = ap.parse_args(argv)
    try:
        raw = (
            sys.stdin.read() if a.spec == "-" else Path(a.spec).expanduser().read_text()
        )
        spec = json.loads(raw)
        out = Path(a.out).expanduser()
        if out.suffix.lower() != ".pptx":
            raise SpecError("output path must end in .pptx")
        n = build(spec, out, a.theme)
    except (SpecError, json.JSONDecodeError, OSError) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    previews = [] if a.no_preview else render_previews(out)
    print(json.dumps({"ok": True, "pptx": str(out), "slides": n, "previews": previews}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
