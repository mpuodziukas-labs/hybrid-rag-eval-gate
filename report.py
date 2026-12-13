#!/usr/bin/env python3
"""Print the README results line. Runs verify.py in a scratch copy so tracked proof files stay untouched."""
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
TAIL = 1  # N > 0: fence only the last N lines of the evaluator output
WHOLE = False  # True: fence the whole evaluator output, False: only its first markdown table


def main():
    with tempfile.TemporaryDirectory() as t:
        dst = pathlib.Path(t) / "r"
        shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))
        p = subprocess.run([sys.executable, "verify.py"], cwd=dst, capture_output=True, text=True)
    if p.returncode != 0:
        sys.stderr.write(p.stdout + p.stderr)
        return p.returncode
    rows = []
    lines = p.stdout.splitlines()
    if TAIL:
        lines = lines[-TAIL:]
        rows = lines
        lines = []
    for line in lines:
        if WHOLE:
            rows.append(line)
        elif line.startswith("|"):
            rows.append(line)
        elif rows:
            break
    if not rows:
        sys.stderr.write("report.py: verify.py printed no table\n")
        return 2
    print("```text")
    print("\n".join(rows))
    print("```")
    return 0


if __name__ == "__main__":
    sys.exit(main())
