#!/usr/bin/env python3
import argparse
import difflib
import subprocess
import sys
from pathlib import Path

START = "<!-- results:start -->"
END = "<!-- results:end -->"


def fail(msg, code=2):
    print(f"regen_table: {msg}", file=sys.stderr)
    return code


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cmd", required=True)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    readme = Path("README.md")
    text = readme.read_text(encoding="utf-8")

    if text.count(START) != 1 or text.count(END) != 1:
        return fail("README.md must contain exactly one results:start and one results:end marker")

    i = text.index(START) + len(START)
    j = text.index(END)
    if j < i:
        return fail("results:end marker appears before results:start")

    p = subprocess.run(args.cmd, shell=True, text=True, capture_output=True)
    if p.returncode != 0:
        sys.stderr.write(p.stdout)
        sys.stderr.write(p.stderr)
        return fail(f"command failed with exit {p.returncode}")

    body = p.stdout
    if body and not body.endswith("\n"):
        body += "\n"

    new = text[:i] + "\n" + body + text[j:]

    if args.check:
        if new != text:
            diff = difflib.unified_diff(
                text.splitlines(True),
                new.splitlines(True),
                fromfile="README.md",
                tofile="README.md (expected)",
            )
            sys.stdout.writelines(diff)
            return 1
        return 0

    readme.write_text(new, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
