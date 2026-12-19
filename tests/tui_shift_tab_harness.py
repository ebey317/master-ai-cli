"""Harness for the real-pty Shift+Tab test: runs SenseiApp and logs submits."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sensei_tui import SenseiApp  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True)
    parser.add_argument("--mode", default="plan")
    args = parser.parse_args()

    app = SenseiApp()
    if args.mode:
        app.set_mode(args.mode)

    def on_submit(text: str) -> None:
        with open(args.log, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
        parts = text.split()
        if len(parts) > 1 and parts[1] in ("plan", "review", "auto"):
            app.set_mode(parts[1])

    app.run(on_submit=on_submit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
