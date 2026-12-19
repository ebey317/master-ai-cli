# Master AI CLI — Installation Notes

This is the plain-language setup guide for the buyer bundle. It describes what the installer and the daily commands actually do.

## What you need

- Linux, macOS, or Windows with WSL2
- Python 3.10 or newer
- A Bash-compatible terminal
- About 16 GB of memory is comfortable; 8 GB works with smaller models
- One way to give the assistant a model: a cloud key, or a local model you install yourself

A cloud key is the usual choice. Free tiers are available from several providers. If you choose a local model, the installer can help install the local model runtime, but it does not download a large model unless you agree.

## Install from the bundle

In the folder where you saved the bundle:

```bash
tar -xzf master-ai-v<version>.tar.gz
cd master-ai-<version>
bash install.sh
```

Use the version in the file name you received. The installer:

- copies the program into `~/scripts/`
- installs `sensei` and `master` into `~/.local/bin/`
- adds `~/.local/bin` to your shell settings so the commands work in new terminals
- creates settings, memory, skill, log, and appearance folders under `~/.master_ai_*`
- creates a default profile at `~/.master_ai_profiles/default/`
- checks that a few basic tools are present
- offers to install a local model and optional background services
- writes `~/.master_ai_install.log`

There is no command named `master-ai`. The two commands are `sensei` (open the assistant) and `master` (open the menu). If `sensei` is not found in a new terminal, run:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

## Add or change a model key

```bash
bash setup_keys.sh
bash setup_keys.sh --check
```

Paste one key when prompted and press Enter on a blank line to finish. The file is `~/.master_ai_keys` with private permissions. `--check` contacts the providers to test saved keys; with no keys saved it prints "No keys stored" and finishes.

You do not have to add a key during installation. You can add one later with the same command. Without a key or a local model the assistant cannot produce a real answer; a headless run may simply return empty text. Add a model before depending on it for real work.

## Run without a screen

```bash
python3 ~/scripts/master_ai.py --task "Summarize the README" --headless
python3 ~/scripts/master_ai.py --task "Summarize the README" --headless --json
python3 ~/scripts/master_ai.py --task-file ~/task.txt --headless --max-turns 5
MASTER_AI_MAX_STEPS=100 python3 ~/scripts/master_ai.py --task "Review this folder" --headless
```

These are the commands used by scripts and other programs. `sensei` itself opens an interactive terminal session, so it is not the right command for automation.

## What runs on your machine

`RUN` requests are shell commands on your computer. The checks in the bundle verify that common containment tools (`systemd-run`, `unshare`, and `prlimit`) exist, and the bundled sandbox test runs, but do not treat this as a guarantee that every command is isolated. Read each approval prompt and only allow actions you understand.

## Update

Download a newer bundle, unpack it, and run the installer from the folder you just unpacked with `--update`:

```bash
cd master-ai-<new-version>
bash install.sh --update
```

`--update` copies the new program files over the old ones and leaves `~/.master_ai_keys`, `~/.master_ai_profiles` and every other `~/.master_ai_*` folder untouched. Optional components (auto-start, voice, first-run setup) keep the choice you made at install: they are applied again only if you chose "Always" then. Nothing new is switched on, the first-run wizard does not run, and there are no prompts, git commands, or downloads. If there is no install yet, it stops with a message instead of doing a first install.

Do not run `bash ~/scripts/install.sh --update` either. That file is the copy you already installed; running it would put the old version back.

Your profile, keys, saved skills, and chat history under `~/.master_ai_*` are kept.

To roll back, install an older bundle. The buyer bundle has no version history inside it, so a source-control command such as `git checkout` is not available.

## Remove

Delete these items:

- `~/scripts/`
- `~/.local/bin/master`
- `~/.local/bin/sensei`
- `~/.master_ai_*`
- any Master AI files you chose to install under `~/.config/systemd/user/`
- the `~/.local/bin` PATH line the installer added to `.bashrc`, `.profile`, or `.zshrc`

## Verification

After install:

```bash
mkdir -p ~/Desktop
bash ~/scripts/sensei_selftest.sh
```

A fresh machine reports **YELLOW** with no failures and a few warnings about services or models that are not set up yet. That is normal. A hard failure at the first phase means the `Desktop` folder was missing; create it and run again.

The deeper checks need Python's test tool:

```bash
python3 -m pip install pytest
python3 ~/scripts/test_typed_dispatch_e2e.py
python3 ~/scripts/test_sandbox_escape.py
```

A clean run of these two files produces no errors. Do not expect a "100/100, zero warnings" report from a fresh install; that is not what the shipped scripts report.
