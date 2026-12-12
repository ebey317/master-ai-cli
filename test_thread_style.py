import re

import thread_style as ts


def test_every_line_of_a_reply_gets_the_gutter():
    prefix = ts.reply_prefix("nvidia/nemotron", now=0)
    margin = ts.margin_for(prefix)
    assert ts.GUTTER_BAR in ts.visible(margin)
    # first line follows the gutter inside the prefix; later lines use the margin
    assert ts.visible(prefix).endswith(ts.visible(ts.gutter()))
    assert ts.visible(margin) == ts.visible(ts.gutter())


def test_header_names_who_model_and_time_in_plain_text():
    head = (
        ts.visible(ts.reply_prefix("groq/llama-3.3-70b", now=1_800_000_000))
        .strip()
        .splitlines()[0]
    )
    assert head.startswith("🥋  SENSEI")
    assert "groq/llama-3.3-70b" in head
    assert re.search(r"\d{1,2}:\d{2} [AP]M$", head.strip())


def test_header_without_a_model_still_reads_cleanly():
    head = ts.visible(ts.reply_prefix(None, now=1_800_000_000)).strip().splitlines()[0]
    assert head.startswith("🥋  SENSEI") and "·" in head and "None" not in head


def test_other_prefixes_keep_plain_indentation():
    assert ts.margin_for("\n   > ") == "     "


def test_long_model_names_are_shortened_not_wrapped():
    long = "openrouter/" + "x" * 60
    assert len(ts.short_model(long)) == 34 and ts.short_model(long).endswith("…")


def test_render_reply_puts_the_gutter_on_every_line(capsys, monkeypatch):
    import master_ai as m

    monkeypatch.setattr(
        m, "SENSEI_REPLY_LINE_DELAY", 0
    )  # the unpaced path was the flush-left bug
    m.render_reply(
        "first line\n\n- item one\n- item two\n\n```bash\nls -la\n```\n",
        prefix=ts.reply_prefix("groq/llama", now=0),
        suffix="",
    )
    out = ts.visible(capsys.readouterr().out)
    body = [
        ln for ln in out.split("\n")[2:] if ln.strip()
    ]  # after the blank + header line
    assert len(body) >= 4
    assert all(ln.lstrip().startswith(ts.GUTTER_BAR) for ln in body), body


def test_gi_sits_in_the_icon_column_and_reply_text_in_the_text_column():
    import glyphs

    head, first = ts.visible(ts.reply_prefix("m", now=0)).strip("\n").split("\n")
    assert head.index("🥋") == len(glyphs.INDENT)
    assert glyphs.cols(head[: head.index("SENSEI")]) == glyphs.text_column()
    assert glyphs.cols(first) == glyphs.text_column()  # gutter: text starts here
