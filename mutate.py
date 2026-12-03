"""Mutation self-check.

1. Copy the repo to .tmp/mutation/control and confirm verify.py passes (control).
2. For each mutant: copy the repo again, apply one change, and confirm verify.py goes RED.
   A mutant that still passes means the gate cannot see that change.

Prints `mutants killed K/K`. Exit 0 only if the control is GREEN and every mutant is RED.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORK = ROOT / ".tmp" / "mutation"
IGNORE = shutil.ignore_patterns(".tmp", ".git", "__pycache__", ".pytest_cache", "tests", "RED-RUN-*")

# (name, file, old text, new text). `old` must occur exactly once in the file.
MUTANTS = [
    ("graph entity hard-coded", "router.py",
     "rels, ent = parsed", 'rels, ent = parsed[0], "gateway"'),
    ("cached answer changed", "corpus/cache.tsv",
     "thirty days", "ninety days"),
    ("retrieval returns a fixed doc", "router.py",
     "ids = [d for _, d in top]", 'ids = ["D01"]'),
    ("retrieval context multiplied by ten", "router.py",
     'ctx = len("\\n".join(self.corpus.docs[d] for d in ids))',
     'ctx = 10 * len("\\n".join(self.corpus.docs[d] for d in ids))'),
    ("graph context multiplied by three", "router.py",
     'answer=answer, hops=hops, context_chars=len("\\n".join(lines)))',
     'answer=answer, hops=hops, context_chars=3 * len("\\n".join(lines)))'),
    ("normalization removed", "router.py",
     'return " ".join(t.split())', "return text"),
    ("soft hyphen no longer stripped", "router.py",
     "\\u200f\\u2060\\ufeff\\u00ad", "\\u200f\\u2060\\ufeff"),
    ("NFKC step removed", "router.py",
     't = unicodedata.normalize("NFKC", text)', "t = text"),
    ("zero-width strip removed", "router.py",
     't = ZERO_WIDTH.sub("", t)', "t = t"),
    ("relation parse reduced to substring", "router.py",
     "m = pat.fullmatch(nq)", "m = pat.search(nq)"),
    ("keyword plus any-known-entity routing", "router.py",
     "parsed = parse_graph(nq)",
     'parsed = (("depends_on",), next((e for e in self.entities if e in nq), "")) if "depend" in nq else None'),
    ("unknown entity answered as another entity", "router.py",
     "            if ent not in self.entities:",
     '            if ent not in self.entities:\n                ent = "gateway"\n            if False:'),
    ("two-edge form walks one edge", "router.py",
     '(("depends_on", "owned_by"), r"(?:who|which team) owns the service',
     '(("depends_on",), r"(?:who|which team) owns the service'),
    ("baseline check removed", "verify.py",
     "if base is not None and type(hops) is int and type(chars) is int:", "if False:"),
    ("baseline tolerance widened", "verify.py",
     "CHARS_TOL_PCT = 5 ", "CHARS_TOL_PCT = 500 "),
    ("hop count made constant", "router.py",
     "hops += 1", "hops = 1"),
    ("top_k ignored", "router.py",
     "top = scored[: self.top_k]", "top = scored"),
    ("ranking reversed", "router.py",
     "scored.sort()", "scored.sort(reverse=True)"),
    ("empty-query check removed", "router.py",
     "        if not nq:", "        if False:"),
    ("size limit check removed", "router.py",
     "if len(query) > MAX_QUERY_CHARS:", "if False:"),
    ("duplicate edge check removed", "router.py",
     "if key in seen:", "if False:"),
    ("duplicate cache key check removed", "router.py",
     "if key in cache:", "if False:"),
    ("BM25 length normalization off", "router.py", "BM25_B = 0.75", "BM25_B = 0.0"),
    ("BM25 k1 lowered", "router.py", "BM25_K1 = 1.5", "BM25_K1 = 0.5"),
    ("idf denominator drops 0.5", "router.py", "/ (df + 0.5))", "/ (df))"),
    ("stopword not kept in queries", "router.py", ' as after before not"', ' as after before"'),
    ("graph answer unsorted", "router.py",
     '", ".join(sorted(frontier.values()))', '", ".join(frontier.values())'),
    ("query limit plus one", "router.py", "MAX_QUERY_CHARS = 2000", "MAX_QUERY_CHARS = 2001"),
    ("query limit off by one", "router.py", "len(query) > MAX_QUERY_CHARS", "len(query) >= MAX_QUERY_CHARS"),
    ("query terms counted with repeats", "router.py", "terms = set(tokenize(nq))", "terms = list(tokenize(nq))"),
    ("default top_k 2", "router.py", "DEFAULT_TOP_K = 3", "DEFAULT_TOP_K = 2"),
    ("default top_k 4", "router.py", "DEFAULT_TOP_K = 3", "DEFAULT_TOP_K = 4"),
    ("context tolerance 50 percent", "verify.py", "CHARS_TOL_PCT = 5 ", "CHARS_TOL_PCT = 50 "),
    ("hops tolerance 1", "verify.py", "HOPS_TOL = 0 ", "HOPS_TOL = 1 "),
    ("minimum case count 1", "verify.py", "MIN_CASES = 30", "MIN_CASES = 1"),
    ("hops compared with greater-than", "verify.py", 'or hops != case["hops"]', 'or hops > case["hops"]'),
    ("reason compare dropped", "verify.py", 'resp.get("reason") != case["reason"]', "False"),
    ("held-out variants not routed", "verify.py", "judge(c, r.route(make(c[\"query\"])),", "judge(c, results[c[\"id\"]],"),
    ("verify.py ignores an unknown flag", "verify.py",
     'if args not in ([], ["--write-baseline"]):', "if False:"),
]


def verify(repo):
    r = subprocess.run([sys.executable, "-I", str(repo / "verify.py")], capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    return r.returncode, last


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    control = WORK / "control"
    # fresh copies overwrite any earlier run's files (.tmp/ is gitignored)
    shutil.copytree(ROOT, control, ignore=IGNORE, dirs_exist_ok=True)
    crc, cline = verify(control)
    print(f"control: rc={crc} {cline}")
    if crc != 0:
        print("MUTATION FAIL: control is not GREEN")
        return 1

    killed = 0
    for i, (name, fname, old, new) in enumerate(MUTANTS):
        mdir = WORK / f"mutant-{i:02d}"
        shutil.copytree(ROOT, mdir, ignore=IGNORE, dirs_exist_ok=True)
        target = mdir / fname
        text = target.read_text(encoding="utf-8")
        if text.count(old) != 1:
            print(f"MUTATION FAIL: could not isolate mutant '{name}' ({text.count(old)} matches)")
            return 1
        target.write_text(text.replace(old, new), encoding="utf-8")
        mrc, mline = verify(mdir)
        dead = mrc != 0
        killed += dead
        print(f"{'killed  ' if dead else 'SURVIVED'} {name}: rc={mrc} {mline}")

    print(f"mutants killed {killed}/{len(MUTANTS)}")
    return 0 if killed == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(main())
