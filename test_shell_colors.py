import re

import shell_colors as sc

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def strip(s):
    return ANSI.sub("", s)


def test_text_is_unchanged_when_colours_are_stripped():
    for cmd in [
        'ls -la ~/notes | grep "a b" && echo $HOME > /tmp/x',
        "FOO=1 make -j4;",
        "echo 'unterminated",
    ]:
        assert strip(sc.colorize(cmd)) == cmd


def test_program_flag_and_path_get_their_own_colours():
    out = sc.colorize("ls -la /etc")
    assert f"{sc.PROGRAM}ls{sc.X}" in out
    assert f"{sc.FLAG}-la{sc.X}" in out
    assert f"{sc.PATH}/etc{sc.X}" in out


def test_each_pipeline_segment_starts_with_a_program():
    out = sc.colorize("cat f | grep -i x && wc -l")
    for prog in ("cat", "grep", "wc"):
        assert f"{sc.PROGRAM}{prog}{sc.X}" in out
    assert f"{sc.OPERATOR}|{sc.X}" in out and f"{sc.OPERATOR}&&{sc.X}" in out


def test_quoted_text_is_one_piece_and_variables_stand_out():
    out = sc.colorize('echo "hello world" $USER')
    assert f'{sc.QUOTED}"hello world"{sc.X}' in out
    assert f"{sc.VARIABLE}$USER{sc.X}" in out


def test_env_prefix_does_not_steal_the_program_colour():
    out = sc.colorize("FOO=1 python3 run.py")
    assert f"{sc.ASSIGN}FOO=1{sc.X}" in out
    assert f"{sc.PROGRAM}python3{sc.X}" in out


def test_epoch_chat_ids_show_a_readable_time_and_other_ids_pass_through():
    import sensei_tui as t

    shown = t._friendly_chat_id("1797016192")
    assert "1797016192" not in shown and ("AM" in shown or "PM" in shown)
    assert t._friendly_chat_id("my-chat") == "my-chat"
    assert t._friendly_chat_id("12345") == "12345"


def test_removed_idle_tips_are_gone_and_real_ones_remain():
    import sensei_tui as t

    joined = " ".join(t.IDLE_TIPS)
    assert "DeepSeek-R1" not in joined and "through Groq" not in joined
    assert any("/model" in tip for tip in t.IDLE_TIPS)
