"""Regression tests for review findings: unknown flags, held-out variants, boundary rows, publish hygiene."""
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MEMO_HOOK = '''
_GOLD = {}


def _load_gold():
    import json
    base = json.loads((Path(__file__).resolve().parent / "baseline.json").read_text())["cases"]
    for line in (Path(__file__).resolve().parent / "golden" / "cases.tsv").read_text().split("\\n"):
        if not line:
            continue
        cid, q, tier, reason, answer, doc, hops = line.split("\\t")
        if q.startswith("@repeat:"):
            _, n, s = q.split(":", 2)
            q = s * int(n)
        q = re.sub(r"\\\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), q).replace("\\\\t", "\\t")
        _GOLD[q] = {"tier": tier, "answer": answer or None, "doc_ids": [doc] if doc else [],
                    "scores": [1.0] if doc else [], "hops": int(hops),
                    "context_chars": base[cid]["context_chars"], "reason": reason}


_load_gold()
'''


def run(root, *args):
    return subprocess.run([sys.executable, "-I", str(root / "verify.py"), *args],
                          capture_output=True, text=True, timeout=300)


def clone(tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".tmp", ".git", "__pycache__", ".pytest_cache"))
    return dst


def test_unknown_flag_exits_2_with_usage():
    r = run(ROOT, "--bogus")
    assert r.returncode == 2 and r.stdout.startswith("usage:"), r.stdout


def test_mistyped_write_baseline_does_not_run_the_gate_or_write(tmp_path):
    c = clone(tmp_path)
    before = (c / "baseline.json").read_text(encoding="utf-8")
    r = run(c, "--write-baselin")
    assert r.returncode == 2 and r.stdout.startswith("usage:"), r.stdout
    assert (c / "baseline.json").read_text(encoding="utf-8") == before


def test_router_that_memorizes_golden_queries_fails_the_gate(tmp_path):
    c = clone(tmp_path)
    p = c / "router.py"
    t = p.read_text(encoding="utf-8")
    hook = "    def route(self, query):\n"
    assert t.count(hook) == 1
    t = t.replace(hook, hook + "        if isinstance(query, str) and query in _GOLD:\n"
                  "            return dict(_GOLD[query])\n"
                  "        if isinstance(query, str):\n"
                  "            return _resp(\"none\", \"NO_MATCH\", hops=1)\n")
    p.write_text(t + MEMO_HOOK, encoding="utf-8")
    r = run(c)
    assert r.returncode != 0, r.stdout
    assert "held-out" in r.stdout and "FAIL" in r.stdout, r.stdout


def test_golden_pins_the_query_size_boundary():
    text = (ROOT / "golden" / "cases.tsv").read_text(encoding="utf-8")
    assert re.search(r"\t@repeat:2000:z\tnone\tNO_MATCH\t", text)
    assert re.search(r"\t@repeat:2001:z\tnone\tQUERY_TOO_LARGE\t", text)


def test_no_dead_sibling_reference_or_home_path_is_published():
    for name in ("README.md", "SPEC.md"):
        assert "cag-kag-bench" not in (ROOT / name).read_text(encoding="utf-8"), name
    red = (ROOT / "RED-RUN-1.txt").read_text(encoding="utf-8")
    assert not re.search(r"/Us" r"ers/|/opt/homebrew|/home/", red)
