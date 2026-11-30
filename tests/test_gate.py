"""pytest wrapper so `pytest` runs the same oracles as `python3 verify.py` and `python3 mutate.py`,
plus fail-closed checks on the gate itself (missing, empty, malformed, stale baseline; bad golden)."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(script, cwd=None, *args, root=ROOT):
    return subprocess.run(
        [sys.executable, "-I", str(root / script), *args],
        capture_output=True, text=True, cwd=cwd or root,
    )


def clone(tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".tmp", ".git", "__pycache__", ".pytest_cache"))
    return dst


def last(r):
    return (r.stdout.strip().splitlines() or [""])[-1]


def test_verify_all_green():
    r = run("verify.py")
    m = re.fullmatch(r"VERIFY (\d+)/(\d+)", last(r))
    assert m, r.stdout
    assert m.group(1) == m.group(2) and int(m.group(2)) > 0, r.stdout
    assert r.returncode == 0


def test_verify_independent_of_cwd(tmp_path):
    r = run("verify.py", cwd=tmp_path)
    assert r.returncode == 0 and re.fullmatch(r"VERIFY (\d+)/\1", last(r)), r.stdout


def test_every_mutant_is_killed():
    r = run("mutate.py")
    m = re.fullmatch(r"mutants killed (\d+)/(\d+)", last(r))
    assert m, r.stdout
    assert m.group(1) == m.group(2) and int(m.group(2)) >= 8, r.stdout
    assert r.returncode == 0


def test_golden_has_at_least_30_cases():
    rows = [l for l in (ROOT / "golden" / "cases.tsv").read_text(encoding="utf-8").splitlines() if l]
    assert len(rows) >= 30


def test_baseline_is_written_by_the_tool_and_verifies(tmp_path):
    c = clone(tmp_path)
    (c / "baseline.json").unlink()
    r = run("verify.py", root=c)
    assert r.returncode != 0 and "baseline" in r.stdout.lower()
    w = run("verify.py", None, "--write-baseline", root=c)
    assert w.returncode == 0, w.stdout
    r2 = run("verify.py", root=c)
    assert r2.returncode == 0, r2.stdout


def test_missing_baseline_fails(tmp_path):
    c = clone(tmp_path)
    (c / "baseline.json").unlink()
    r = run("verify.py", root=c)
    assert r.returncode != 0
    m = re.fullmatch(r"VERIFY (\d+)/(\d+)", last(r))
    assert m and m.group(1) != m.group(2)


def test_empty_or_malformed_baseline_fails(tmp_path):
    for body in ["", "   ", "{", "[]", "null", "{}", '{"cases": {}}', '{"cases": 3}']:
        c = clone(tmp_path / str(abs(hash(body))))
        (c / "baseline.json").write_text(body, encoding="utf-8")
        r = run("verify.py", root=c)
        assert r.returncode != 0, body


def test_hand_edited_baseline_fails(tmp_path):
    c = clone(tmp_path)
    b = json.loads((c / "baseline.json").read_text(encoding="utf-8"))
    first = sorted(b["cases"])[0]
    b["cases"][first]["context_chars"] += 1000
    (c / "baseline.json").write_text(json.dumps(b), encoding="utf-8")
    r = run("verify.py", root=c)
    assert r.returncode != 0 and "digest" in r.stdout.lower()


def test_stale_baseline_after_golden_change_fails(tmp_path):
    c = clone(tmp_path)
    with open(c / "golden" / "cases.tsv", "a", encoding="utf-8") as f:
        f.write("c99\tHOW LONG ARE LOGS KEPT\tcache\tCACHE_HIT\tthirty days\t\t0\n")
    r = run("verify.py", root=c)
    assert r.returncode != 0


def test_regression_is_caught_by_the_gate(tmp_path):
    c = clone(tmp_path)
    p = c / "corpus" / "docs.tsv"
    p.write_text(p.read_text(encoding="utf-8").replace(
        "Restore drills are held each quarter.",
        "Restore drills are held each quarter. " + "Extra filler sentence about drills. " * 40), encoding="utf-8")
    r = run("verify.py", root=c)
    assert r.returncode != 0 and "context_chars" in r.stdout


def test_write_baseline_refuses_when_a_case_is_wrong(tmp_path):
    c = clone(tmp_path)
    before = (c / "baseline.json").read_text(encoding="utf-8")
    p = c / "corpus" / "cache.tsv"
    p.write_text(p.read_text(encoding="utf-8").replace("thirty days", "ninety days"), encoding="utf-8")
    w = run("verify.py", None, "--write-baseline", root=c)
    assert w.returncode != 0
    assert (c / "baseline.json").read_text(encoding="utf-8") == before


def test_empty_or_malformed_golden_fails(tmp_path):
    for body in ["", "\n\n", "only one column\n", "a\tb\tc\n", "x\tq\tbadtier\tR\t\t\t0\n", "x\tq\tcache\tCACHE_HIT\tans\t\tnotanint\n"]:
        c = clone(tmp_path / str(abs(hash(body))))
        (c / "golden" / "cases.tsv").write_text(body, encoding="utf-8")
        r = run("verify.py", root=c)
        assert r.returncode != 0, body


def test_duplicate_golden_ids_fail(tmp_path):
    c = clone(tmp_path)
    rows = (c / "golden" / "cases.tsv").read_text(encoding="utf-8").splitlines()
    (c / "golden" / "cases.tsv").write_text("\n".join(rows + [rows[0]]) + "\n", encoding="utf-8")
    assert run("verify.py", root=c).returncode != 0


def test_no_timing_cost_or_token_assertions_in_sources():
    for name in ["router.py", "verify.py", "mutate.py"]:
        text = (ROOT / name).read_text(encoding="utf-8").lower()
        for banned in ["time.time", "perf_counter", "monotonic", "dollar", "usd", "tiktoken"]:
            assert banned not in text, (name, banned)
