"""deck_builder.py: outline -> designed .pptx (+ PNG previews), and the
Pupil /deck-preview route's file check."""

import json
import os
import shutil
import subprocess
import sys

import pytest
from pptx import Presentation

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import deck_builder as db  # noqa: E402
import stt_server  # noqa: E402

SPEC = {
    "title": "Test deck",
    "theme": "paper",
    "slides": [
        {"layout": "title", "title": "Hello", "subtitle": "World"},
        {
            "layout": "bullets",
            "title": "Points",
            "bullets": ["a", "b"],
            "notes": "say a, then b",
        },
        {
            "layout": "two_column",
            "title": "Two",
            "left": {"heading": "L", "bullets": ["x"]},
            "right": {"heading": "R", "bullets": ["y"]},
        },
        {
            "layout": "stats",
            "title": "Numbers",
            "stats": [
                {"value": "92%", "label": "placed"},
                {"value": "CDL-A", "label": "trucking"},
            ],
        },
        {
            "layout": "quote",
            "quote": "Each one teaches one.",
            "attribution": "Fair Chance",
        },
        {"layout": "section", "title": "Part two"},
        {"layout": "closing", "title": "Thanks"},
    ],
}


def _all_text(slide):
    return " ".join(
        r.text
        for sh in slide.shapes
        if sh.has_text_frame
        for p in sh.text_frame.paragraphs
        for r in p.runs
    )


def test_builds_every_layout_16x9_with_content_and_notes(tmp_path):
    out = tmp_path / "deck.pptx"
    assert db.build(SPEC, out) == 7
    prs = Presentation(str(out))
    assert len(prs.slides) == 7
    assert (prs.slide_width, prs.slide_height) == (db.SLIDE_W, db.SLIDE_H)
    assert abs(prs.slide_width / prs.slide_height - 16 / 9) < 0.01
    texts = [_all_text(s) for s in prs.slides]
    assert "Hello" in texts[0] and "World" in texts[0]
    assert "CDL-A" in texts[3] and "placed" in texts[3]
    assert "Each one teaches one." in texts[4]
    assert prs.slides[1].notes_slide.notes_text_frame.text == "say a, then b"
    assert prs.core_properties.title == "Test deck"


def test_stat_numbers_share_one_size_that_fits_one_line(tmp_path):
    out = tmp_path / "deck.pptx"
    db.build(
        {
            "slides": [
                SPEC["slides"][3]
                | {
                    "stats": [
                        {"value": v, "label": "l"}
                        for v in ("EPA 608", "CDL-A", "OSHA 10", "Forklift")
                    ]
                }
            ]
        },
        out,
    )
    slide = Presentation(str(out)).slides[0]
    sizes = {
        r.font.size.pt
        for sh in slide.shapes
        if sh.has_text_frame
        for p in sh.text_frame.paragraphs
        for r in p.runs
        if r.text in ("EPA 608", "CDL-A", "OSHA 10", "Forklift")
    }
    assert len(sizes) == 1
    # 4 cards across 11.7in of usable width ~ 2.5in of text each: 8 bold
    # characters at 0.62em must stay inside it.
    (size,) = sizes
    assert size * 0.62 * len("Forklift") <= 2.6 * 72


@pytest.mark.parametrize(
    "spec, words",
    [
        ({"slides": []}, "non-empty 'slides'"),
        ({"slides": [{"layout": "wordart", "title": "x"}]}, "unknown layout"),
        (
            {
                "slides": [
                    {"layout": "bullets", "title": "x", "bullets": list("abcdefg")}
                ]
            },
            "split into slides",
        ),
        (
            {
                "slides": [
                    {"layout": "stats", "title": "x", "stats": [{"value": "1"}] * 5}
                ]
            },
            "1-4 stats",
        ),
        ({"slides": [{"layout": "two_column", "title": "x", "left": {}}]}, "'right'"),
        (
            {"theme": "neon", "slides": [{"layout": "title", "title": "x"}]},
            "unknown theme",
        ),
    ],
)
def test_bad_outline_names_the_fix(tmp_path, spec, words):
    with pytest.raises(db.SpecError, match=words):
        db.build(spec, tmp_path / "x.pptx")
    assert not (tmp_path / "x.pptx").exists()


def test_cli_reports_errors_as_json_for_the_model(tmp_path):
    spec = tmp_path / "bad.json"
    spec.write_text(json.dumps({"slides": [{"layout": "wordart"}]}))
    r = subprocess.run(
        [
            sys.executable,
            os.path.join(HERE, "deck_builder.py"),
            str(spec),
            str(tmp_path / "o.pptx"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 2
    out = json.loads(r.stdout)
    assert out["ok"] is False and "unknown layout" in out["error"]


@pytest.mark.skipif(
    not (shutil.which("soffice") and shutil.which("pdftoppm")),
    reason="LibreOffice/poppler not installed",
)
def test_previews_one_png_per_slide_numbered_without_padding(tmp_path):
    spec = {
        "slides": [{"layout": "title", "title": f"Slide {i}"} for i in range(1, 12)]
    }
    out = tmp_path / "eleven.pptx"
    db.build(spec, out)
    previews = db.render_previews(out)
    names = [os.path.basename(p) for p in previews]
    assert names == [f"slide-{i}.png" for i in range(1, 12)]


# ── Pupil's /deck-preview file check ───────────────────────────────────


@pytest.fixture
def home_deck(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    deck = tmp_path / "Documents" / "pitch.pptx"
    (deck.parent / "pitch_previews").mkdir(parents=True)
    deck.write_bytes(b"pptx")
    (deck.parent / "pitch_previews" / "slide-1.png").write_bytes(b"png")
    return deck


def test_preview_served_for_a_real_deck(home_deck):
    got = stt_server._deck_preview_file(str(home_deck), "1")
    assert got == (home_deck.parent / "pitch_previews" / "slide-1.png").resolve()


@pytest.mark.parametrize("n", ["0", "100", "x", "", "-1"])
def test_preview_rejects_bad_slide_numbers(home_deck, n):
    assert stt_server._deck_preview_file(str(home_deck), n) is None


def test_preview_rejects_files_outside_home_or_not_decks(home_deck, tmp_path):
    outside = tmp_path.parent / "elsewhere.pptx"
    assert stt_server._deck_preview_file(str(outside), "1") is None
    assert (
        stt_server._deck_preview_file(str(home_deck.with_suffix(".txt")), "1") is None
    )
    assert (
        stt_server._deck_preview_file(str(home_deck.parent / "missing.pptx"), "1")
        is None
    )
    sneaky = str(home_deck.parent / ".." / ".." / "etc" / "passwd")
    assert stt_server._deck_preview_file(sneaky, "1") is None


# ── Pupil runs actions in the order the model wrote them ───────────────


def test_create_runs_before_the_run_that_needs_it():
    reply = (
        "CREATE: ~/Desktop/Decks/pitch.deck.json\n"
        "<<<CONTENT\n"
        '{"slides":[{"layout":"title","title":"Hi"}]}\n'
        ">>>CONTENT\n"
        "RUN: python3 ~/scripts/deck_builder.py ~/Desktop/Decks/pitch.deck.json ~/Desktop/Decks/pitch.pptx\n"
        "DONE: deck saved"
    )
    kinds = [a["kind"] for a in stt_server._api_parse_actions(reply)]
    assert kinds == ["CREATE", "RUN", "DONE"]


def test_order_kept_when_run_comes_first_and_for_two_creates():
    reply = (
        "RUN: ls ~/Desktop\n"
        "CREATE: /tmp/a.txt\n<<<CONTENT\nA\n>>>CONTENT\n"
        "RUN: cat /tmp/a.txt\n"
        "CREATE: /tmp/b.txt\n<<<CONTENT\nB\n>>>CONTENT\n"
        "RUN: cat /tmp/b.txt"
    )
    got = [(a["kind"], a["target"]) for a in stt_server._api_parse_actions(reply)]
    assert got == [
        ("RUN", "ls ~/Desktop"),
        ("CREATE", "/tmp/a.txt"),
        ("RUN", "cat /tmp/a.txt"),
        ("CREATE", "/tmp/b.txt"),
        ("RUN", "cat /tmp/b.txt"),
    ]


def test_marker_glued_to_create_line_keeps_the_body():
    # Live 2026-12-14: an empty file named "make_slides.py <<<CONTENT".
    reply = (
        "CREATE: ~/Desktop/make_slides.py <<<CONTENT\n"
        "import os\n"
        "print('hi')\n"
        ">>>CONTENT\n"
        "RUN: python3 ~/Desktop/make_slides.py"
    )
    acts = stt_server._api_parse_actions(reply)
    assert [a["kind"] for a in acts] == ["CREATE", "RUN"]
    assert acts[0]["target"] == os.path.expanduser("~/Desktop/make_slides.py")
    assert acts[0]["create_content"] == "import os\nprint('hi')"


def test_marker_glued_to_edit_line_keeps_find_and_replace():
    reply = (
        "EDIT: /tmp/x.py <<<FIND\n"
        "a = 1\nb = 2\n>>>FIND\n<<<REPLACE\na = 3\nb = 4\n>>>REPLACE"
    )
    acts = stt_server._api_parse_actions(reply)
    assert len(acts) == 1 and acts[0]["kind"] == "EDIT"
    assert acts[0]["target"] == "/tmp/x.py"
