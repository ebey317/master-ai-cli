# Master AI CLI

> A personal AI assistant that runs on your computer. Use it in the terminal or run it without a screen for automation. You supply the model access — a cloud key or a local model you install yourself.

![Master AI — one assistant runs the whole operation](assets/master-ai-hero.webp)

## What you need

- Linux, macOS, or Windows with WSL2
- Python 3.10 or newer
- The buyer bundle (a compressed `.tar.gz` file)
- **One** way for the assistant to think:
  - a key from a cloud model provider (free tiers are available), or
  - a local model installed on your machine.

Most buyers choose a cloud key. The assistant does not include a model of its own.

## Install

Open a terminal in the folder that contains the bundle, then run:

```bash
tar -xzf master-ai-v<version>.tar.gz
cd master-ai-<version>
bash install.sh
```

Replace `<version>` with the version in the file name you received. The installer asks a few questions; the default answers are safe. It:

- copies the program into `~/scripts/`
- installs two commands, `sensei` and `master`, into `~/.local/bin/`
- creates settings and history folders under `~/.master_ai_*`
- can install a local model if you want one (skip this if you will use a cloud key)
- writes an install log at `~/.master_ai_install.log`

If a new terminal says `sensei: command not found`, add the commands to your path:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

The installer normally adds this line for you and it takes effect in new terminals.

## Add a model key

```bash
bash setup_keys.sh
bash setup_keys.sh --check
```

Paste one provider key when asked, then press Enter on a blank line to finish. The key is stored in `~/.master_ai_keys` with private permissions. `--check` tests the keys you saved. With no keys saved it prints "No keys stored" and finishes.

If you use a local model instead, you do not need a key — but the local model must already be installed and running.

## Open the assistant

```bash
sensei
```

This opens the terminal assistant. Try typing: `What files are in the current directory?`

For a simple menu of options, run `master` instead.

The installer creates only `sensei` and `master`. There is no `master-ai` command. If a quick-start card mentions `master-ai`, use `master` or `sensei` instead.

Typing `x` in the chat quits the assistant. Typing `activity cancel` stops the job that is currently running. If you close the terminal, `sensei` reattaches to the same conversation.

## Run without a screen

These commands are useful for scripts and scheduled work:

```bash
python3 ~/scripts/master_ai.py --task "Review README.md for unclear steps" --headless
python3 ~/scripts/master_ai.py --task "Summarize the README" --headless --json
python3 ~/scripts/master_ai.py --task-file ~/task.txt --headless --max-turns 5
MASTER_AI_MAX_STEPS=100 python3 ~/scripts/master_ai.py --task "Review this folder" --headless
```

Add `MASTER_AI_MAX_STEPS` to allow a longer job. Older output is trimmed as a long job goes on so it can keep working. A job that repeats the same action with the same result is stopped.

A headless run needs a model key or an available local model. Without one it can finish with an empty answer, so check the result before relying on it in automation.

## Where your things are kept

| Item | Location |
|---|---|
| Program files | `~/scripts/` |
| Saved key | `~/.master_ai_keys` (private) |
| Settings and chat history | `~/.master_ai_profiles/` |
| Install log | `~/.master_ai_install.log` |
| Start commands | `~/.local/bin/sensei`, `~/.local/bin/master` |

## Update or remove

To update in place, download the newer bundle, unpack it, and run its installer with `--update`:

```bash
bash master-ai-<new-version>/install.sh --update
```

This refreshes the program files and keeps your keys, profiles, and chat history where they are. Optional extras such as auto-start and voice stay as you set them — an update never turns on something you declined, and it does not run the first-run setup again. It will stop with a clear message if you have not installed the assistant yet. Always use the newer bundle's installer — running the copy in `~/scripts/` would reinstall the version you already have.

To remove the assistant, delete the items in the table above. If you want to remove the optional system services too, delete the Master AI files under `~/.config/systemd/user/`, then remove the `~/.local/bin` PATH line your installer added to your shell settings. The detailed notes are in `INSTALL_NOTES.md`.

## Safety

The assistant can read and change files and run commands on your computer. It asks before actions that delete data, change system settings, or spend money. Only approve actions you understand. There is no separate "everything is isolated" guarantee — treat approval prompts as a real decision.

## Optional checks

For a quick health check after install:

```bash
mkdir -p ~/Desktop
bash ~/scripts/sensei_selftest.sh
```

A fresh machine normally reports **YELLOW**: no failures, with a few warnings about things not set up yet. That is expected. To run the deeper checks you need the Python test tool:

```bash
python3 -m pip install pytest
python3 ~/scripts/test_typed_dispatch_e2e.py
python3 ~/scripts/test_sandbox_escape.py
```

## License

MIT — see `LICENSE`.

**Elijah Wilkins** — [github.com/ebey317](https://github.com/ebey317)
