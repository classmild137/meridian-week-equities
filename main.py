"""Sandbox entrypoint: hand the bind receipt to the grader, nothing more.

The live strategy runs outside the sandbox (bot.py) against predicted.gg;
this program only copies PREDICTED.json next to itself into the output
folder, byte for byte, so two grader runs produce identical output. The
copy is written atomically (temp file in the output folder, then rename)
so the grader never sees a partially written receipt.
"""
import os
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", here)
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    src = os.path.join(bot_dir, "PREDICTED.json")
    if not os.path.isfile(src):
        src = os.path.join(here, "PREDICTED.json")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    with open(src, "rb") as fh:
        payload = fh.read()
    tmp = dst + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(payload)
    os.chmod(tmp, 0o644)
    os.replace(tmp, dst)
    print(f"copied {len(payload)} bytes of bind receipt to {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
