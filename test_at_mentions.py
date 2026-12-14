"""@file mentions: find() picks up real paths, complete() offers them,
a message with @paths routes through the attach fence, and the TUI
completer pops the menu on the @token only."""

import at_mentions
import master_ai as m


def test_find_picks_up_existing_files_and_folders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path / "proj").mkdir()
    found = at_mentions.find("explain @notes.txt and @proj please")
    assert found == [str(tmp_path / "notes.txt"), str(tmp_path / "proj")]


def test_find_takes_absolute_paths(tmp_path):
    f = tmp_path / "abs.txt"
    f.write_text("x")
    assert at_mentions.find(f"look at @{f}") == [str(f)]


def test_find_ignores_handles_emails_and_missing_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert at_mentions.find("email me at a@b.com and @lj about that") == []
    assert at_mentions.find("look at @nope_missing.txt") == []


def test_find_strips_sentence_punctuation_and_dedupes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_text("x")
    found = at_mentions.find("read @notes.txt. then @notes.txt again")
    assert found == [str(tmp_path / "notes.txt")]


def test_complete_lists_folders_first_with_slash(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "b_file.txt").write_text("x")
    (tmp_path / "a_dir").mkdir()
    picks = at_mentions.complete("")
    assert picks[0].endswith("/")
    assert "a_dir/" in picks
    assert at_mentions.complete("b") == ["b_file.txt"]


def test_folder_listing_marks_dirs_and_caps(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "f.txt").write_text("x")
    listing = at_mentions.folder_listing(str(tmp_path), limit=1)
    assert "f.txt" in listing
    assert "…" in listing  # capped, the rest counted


def test_expand_attaches_each_mentioned_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = tmp_path / "notes.txt"
    f.write_text("attached body")
    history = []
    attached = m._expand_at_mentions("explain @notes.txt", history)
    assert attached == [str(f)]
    assert len(history) == 1
    assert "[Attached file contents]" in history[0]["content"]
    assert "attached body" in history[0]["content"]
    assert "Use this attachment" in history[0]["content"]


def test_expand_attaches_folder_listings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "proj"
    d.mkdir()
    (d / "x.py").write_text("print()")
    history = []
    attached = m._expand_at_mentions("what is in @proj", history)
    assert attached == [str(d)]
    assert "[Attached folder listing]" in history[0]["content"]
    assert "x.py" in history[0]["content"]


def test_expand_leaves_non_file_handles_alone(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    history = []
    assert m._expand_at_mentions("ask @lj about a@b.com", history) == []
    assert history == []


def test_tui_completer_pops_only_on_the_at_token(tmp_path, monkeypatch):
    from prompt_toolkit.document import Document

    import sensei_tui as t

    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "alpha").mkdir()
    comp = t.SlashCommandCompleter()

    picks = [
        c.text
        for c in comp.get_completions(
            Document("explain @not", len("explain @not")), None
        )
    ]
    assert picks == ["notes.txt"]

    # bare @ pops the folder-first menu
    picks = [c.text for c in comp.get_completions(Document("@"), None)]
    assert picks[0].endswith("/")
    assert "alpha/" in picks

    # plain words and emails never open the menu
    assert (
        list(
            comp.get_completions(Document("email a@b.com", len("email a@b.com")), None)
        )
        == []
    )
    assert list(comp.get_completions(Document("explain routing"), None)) == []
