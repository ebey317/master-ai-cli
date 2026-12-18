"""A path wrapped in a closing tag must still read the real file."""

import master_ai


def test_read_with_closing_tag_reads_the_existing_file(tmp_path, monkeypatch, capsys):
    f = tmp_path / "note.txt"
    f.write_text("hello from the file\n")
    monkeypatch.chdir(tmp_path)
    history = [{"role": "system", "content": "s"}]
    for reply in (f"READ: {f}></READ>", f"READ: {f}</READ>"):
        history.clear()
        history.append({"role": "system", "content": "s"})
        master_ai.process_reply(reply, history)
        text = capsys.readouterr().out + " ".join(m["content"] for m in history)
        assert "not found" not in text, reply
        assert "hello from the file" in text, reply
