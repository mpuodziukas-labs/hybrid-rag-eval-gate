"""Regression gate for router.py.

  python3 verify.py                  run every golden case, compare to baseline.json, run the gate's own teeth checks
  python3 verify.py --write-baseline write baseline.json from the current router (refuses while any case is wrong)

Per case it checks tier, reason, answer or relevant doc in top-k, exact hops, and that hops and
context_chars do not exceed the baseline by more than the tolerance printed below.
Prints one line per check and a final `VERIFY N/N`. Exit 1 on any miss, an empty or malformed
golden file, or a missing, empty, malformed, hand-edited or stale baseline.
"""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import router  # noqa: E402

CORPUS_DIR = ROOT / "corpus"
GOLDEN = ROOT / "golden" / "cases.tsv"
BASELINE = ROOT / "baseline.json"

HOPS_TOL = 0          # extra hops allowed over the baseline
CHARS_TOL_PCT = 5     # extra context_chars allowed over the baseline, in percent of the baseline value
MIN_CASES = 30
TIERS = {"cache", "graph", "retrieval", "none"}
REASONS = {
    "CACHE_HIT", "GRAPH_HIT", "NO_EDGE", "ENTITY_UNKNOWN", "RETRIEVAL_HIT", "NO_MATCH",
    "EMPTY_QUERY", "QUERY_TOO_LARGE", "QUERY_NOT_STRING",
}
MAX_REPEAT = 5_000_000
# (query, top-k doc ids in order, BM25 scores): pins the ranking constants and the default top-k of 3
RANK_PINS = [
    ("restore backups every night region", ["D14", "D30", "D07"], [13.322903, 2.673223, 2.321954]),
    ("ledger entries", ["D03", "D04", "D18"], [4.333595, 4.195761, 2.231567]),
    ("logs kept thirty days", ["D18", "D04"], [13.169964, 2.248102]),
]

total = 0
ok = 0


def check(name, passed, detail=""):
    global total, ok
    total += 1
    ok += bool(passed)
    print(("ok   " if passed else "FAIL ") + name + (f" :: {detail}" if detail and not passed else ""))
    return bool(passed)


class GateError(Exception):
    pass


# ---- golden

def decode_query(raw):
    if raw.startswith("@repeat:"):
        parts = raw.split(":", 2)
        if len(parts) != 3 or not parts[1].isdigit() or not 0 < int(parts[1]) <= MAX_REPEAT or not parts[2]:
            raise GateError(f"bad @repeat query {raw!r}")
        return parts[2] * int(parts[1])
    raw = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), raw)
    return raw.replace("\\t", "\t")


def load_golden(path):
    p = Path(path)
    if not p.is_file():
        raise GateError("golden file missing")
    try:
        text = p.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        raise GateError("golden file unreadable")
    cases, seen = [], set()
    for n, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        if not line:
            continue
        cols = line.split("\t")
        if len(cols) != 7:
            raise GateError(f"golden line {n}: expected 7 columns, got {len(cols)}")
        cid, q, tier, reason, answer, doc, hops = cols
        if not cid.strip() or cid in seen:
            raise GateError(f"golden line {n}: empty or duplicate id")
        seen.add(cid)
        if tier not in TIERS or reason not in REASONS:
            raise GateError(f"golden line {n}: unknown tier or reason")
        if not hops.isdigit():
            raise GateError(f"golden line {n}: hops is not a count")
        if reason.endswith("_HIT") and tier in ("cache", "graph") and not answer:
            raise GateError(f"golden line {n}: hit without expected answer")
        if tier == "retrieval" and not doc:
            raise GateError(f"golden line {n}: retrieval without expected doc id")
        cases.append({"id": cid, "query": decode_query(q), "tier": tier, "reason": reason,
                      "answer": answer, "doc": doc, "hops": int(hops)})
    if not cases:
        raise GateError("golden file has no cases")
    return cases, hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---- judging

def allowed_chars(base_chars):
    return base_chars + base_chars * CHARS_TOL_PCT // 100


def judge(case, resp, base):
    """Return a list of problems; empty means the case passes. base is a baseline entry or None."""
    p = []
    if resp.get("tier") != case["tier"]:
        p.append(f"tier {resp.get('tier')!r} != {case['tier']!r}")
    if resp.get("reason") != case["reason"]:
        p.append(f"reason {resp.get('reason')!r} != {case['reason']!r}")
    if resp.get("answer") != (case["answer"] or None):
        p.append(f"answer {resp.get('answer')!r} != {case['answer'] or None!r}")
    if case["tier"] == "retrieval" and case["doc"] not in (resp.get("doc_ids") or []):
        p.append(f"relevant doc {case['doc']} not in top-k {resp.get('doc_ids')}")
    hops, chars = resp.get("hops"), resp.get("context_chars")
    if type(hops) is not int or hops != case["hops"]:
        p.append(f"hops {hops!r} != {case['hops']}")
    if type(chars) is not int or chars < 0:
        p.append(f"context_chars {chars!r} is not a measured count")
    elif case["reason"].endswith("_HIT") and chars == 0:
        p.append("context_chars is zero on a hit")
    if base is not None and type(hops) is int and type(chars) is int:
        if base["tier"] != resp.get("tier"):
            p.append(f"tier {resp.get('tier')!r} differs from baseline {base['tier']!r}")
        if hops > base["hops"] + HOPS_TOL:
            p.append(f"hops {hops} exceeds baseline {base['hops']} + {HOPS_TOL}")
        if chars > allowed_chars(base["context_chars"]):
            p.append(f"context_chars {chars} exceeds baseline {base['context_chars']} + {CHARS_TOL_PCT}%")
    return p


# ---- baseline

def digest_of(cases):
    return hashlib.sha256(json.dumps(cases, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def load_baseline(path, golden_sha, case_ids):
    """Return (cases, None) or (None, error text)."""
    p = Path(path)
    if not p.is_file():
        return None, "baseline missing"
    try:
        text = p.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None, "baseline unreadable"
    if not text.strip():
        return None, "baseline empty"
    try:
        doc = json.loads(text)
    except ValueError:
        return None, "baseline malformed (not JSON)"
    if not isinstance(doc, dict) or not isinstance(doc.get("cases"), dict) or not doc["cases"]:
        return None, "baseline malformed (no cases)"
    for cid, e in doc["cases"].items():
        if (not isinstance(e, dict) or not isinstance(e.get("tier"), str)
                or any(type(e.get(k)) is not int or e[k] < 0 for k in ("hops", "context_chars"))):
            return None, f"baseline malformed (case {cid})"
    if doc.get("digest") != digest_of(doc["cases"]):
        return None, "baseline digest mismatch (hand edit?)"
    if doc.get("golden_sha256") != golden_sha:
        return None, "baseline stale: golden changed, rerun --write-baseline"
    if set(doc["cases"]) != set(case_ids):
        return None, "baseline case list differs from golden"
    return doc["cases"], None


def run_cases(cases):
    r = router.Router(router.load_corpus(CORPUS_DIR))
    return {c["id"]: r.route(c["query"]) for c in cases}


def write_baseline():
    try:
        cases, sha = load_golden(GOLDEN)
        results = run_cases(cases)
    except (GateError, router.RouterError) as e:
        print(f"refused: {e}")
        return 1
    bad = [(c["id"], pr) for c in cases if (pr := judge(c, results[c["id"]], None))]
    if bad:
        for cid, pr in bad:
            print(f"refused: case {cid} is wrong: {'; '.join(pr)}")
        return 1
    entries = {c["id"]: {"tier": results[c["id"]]["tier"], "hops": results[c["id"]]["hops"],
                         "context_chars": results[c["id"]]["context_chars"]} for c in cases}
    doc = {"schema": 1, "golden_sha256": sha, "cases": entries, "digest": digest_of(entries)}
    BASELINE.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"baseline written: {len(entries)} cases")
    return 0


# ---- the gate's own teeth

def teeth(cases, results):
    probe = next(c for c in cases if c["tier"] == "retrieval")
    real = results[probe["id"]]
    base = {"tier": real["tier"], "hops": real["hops"], "context_chars": real["context_chars"]}
    C = real["context_chars"]
    edge = dict(real, context_chars=allowed_chars(C))

    check("teeth: unchanged response passes against its own baseline", judge(probe, real, base) == [])
    check("teeth: context at the tolerance limit passes", judge(probe, edge, base) == [])
    check("teeth: context one char over the tolerance is flagged",
          judge(probe, dict(edge, context_chars=edge["context_chars"] + 1), base) != [])
    check("teeth: doubled context is flagged", judge(probe, dict(real, context_chars=C * 2), base) != [])
    check("teeth: context multiplied by ten is flagged", judge(probe, dict(real, context_chars=C * 10), base) != [])
    # raise the expected hops so only the baseline comparison can notice the extra hop
    more = dict(probe, hops=real["hops"] + 1)
    check("teeth: an extra hop over the baseline is flagged alone",
          judge(more, dict(real, hops=real["hops"] + 1), base) != [])
    check("teeth: a tier different from the baseline is flagged alone",
          judge(probe, real, dict(base, tier="graph")) != [])
    check("teeth: wrong tier is flagged", judge(probe, dict(real, tier="graph"), base) != [])
    check("teeth: wrong answer is flagged",
          judge(next(c for c in cases if c["tier"] == "graph" and c["answer"]),
                dict(results[next(c for c in cases if c["tier"] == "graph" and c["answer"])["id"]], answer="wrong"),
                None) != [])
    check("teeth: relevant doc missing from top-k is flagged",
          judge(probe, dict(real, doc_ids=["D00"]), base) != [])
    check("teeth: zero context on a hit is flagged", judge(probe, dict(real, context_chars=0), None) != [])

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        def corpus_with(fname, extra=None, body=None):
            d = td / f"c{len(list(td.iterdir()))}"
            d.mkdir()
            for f in ("docs.tsv", "graph.tsv", "cache.tsv"):
                (d / f).write_text((CORPUS_DIR / f).read_text(encoding="utf-8"), encoding="utf-8")
            if body is not None:
                (d / fname).write_text(body, encoding="utf-8")
            else:
                with open(d / fname, "a", encoding="utf-8") as f:
                    f.write(extra)
            return d

        for label, d, code in [
            ("duplicate graph edge", corpus_with("graph.tsv", "GATEWAY\tdepends_on\tauth\n"), "DUPLICATE_EDGE"),
            ("duplicate cache key", corpus_with("cache.tsv", "HOW long are logs kept?\tx\n"), "DUPLICATE_CACHE_KEY"),
            ("duplicate doc id", corpus_with("docs.tsv", "D01\ttext\n"), "DUPLICATE_DOC_ID"),
            ("malformed row", corpus_with("docs.tsv", "D77\n"), "MALFORMED_ROW"),
            ("unknown relation", corpus_with("graph.tsv", "a\tlikes\tb\n"), "UNKNOWN_RELATION"),
            ("empty graph file", corpus_with("graph.tsv", body=""), "CORPUS_EMPTY"),
        ]:
            try:
                router.load_corpus(d)
                got = "loaded"
            except router.RouterError as e:
                got = e.code
            check(f"teeth: loader rejects {label} with {code}", got == code, got)

        golden_sha, ids = "x" * 64, ["a"]
        good = {"a": {"tier": "cache", "hops": 0, "context_chars": 3}}
        variants = {
            "empty": "", "not json": "{", "list": "[]", "no cases": "{}",
            "bad digest": json.dumps({"golden_sha256": golden_sha, "cases": good, "digest": "0"}),
            "stale golden": json.dumps({"golden_sha256": "y" * 64, "cases": good, "digest": digest_of(good)}),
            "wrong case list": json.dumps({"golden_sha256": golden_sha, "cases": good, "digest": digest_of(good)}),
        }
        for label, body in variants.items():
            f = td / f"b-{label.replace(' ', '-')}.json"
            f.write_text(body, encoding="utf-8")
            got, err = load_baseline(f, golden_sha, ["a"] if label != "wrong case list" else ["a", "b"])
            check(f"teeth: baseline loader rejects {label}", got is None and err)
        got, err = load_baseline(td / "absent.json", golden_sha, ids)
        check("teeth: baseline loader rejects a missing file", got is None and err)
        f = td / "good.json"
        f.write_text(json.dumps({"golden_sha256": golden_sha, "cases": good, "digest": digest_of(good)}), encoding="utf-8")
        got, err = load_baseline(f, golden_sha, ids)
        check("teeth: baseline loader accepts a well-formed baseline", got == good and err is None)

        d = td / "sorted"
        d.mkdir()
        (d / "docs.tsv").write_text("D1\tfiller text\n", encoding="utf-8")
        (d / "cache.tsv").write_text("q\ta\n", encoding="utf-8")
        (d / "graph.tsv").write_text("x\tdepends_on\ta\nx\tdepends_on\tb\na\towned_by\tteam-z\nb\towned_by\tteam-a\n",
                                     encoding="utf-8")
        got = router.Router(router.load_corpus(d)).route("who owns the service that x depends on")["answer"]
        check("teeth: graph answers are listed in sorted order", got == "team-a, team-z", repr(got))

    try:
        router.Router(router.load_corpus(CORPUS_DIR), top_k=0)
        got = "accepted"
    except router.RouterError as e:
        got = e.code
    check("teeth: top_k of zero is rejected with BAD_TOPK", got == "BAD_TOPK", got)

    check("teeth: tolerance constants are pinned (hops +0, context +5%, at least 30 cases)",
          (HOPS_TOL, CHARS_TOL_PCT, MIN_CASES) == (0, 5, 30), f"{HOPS_TOL} {CHARS_TOL_PCT} {MIN_CASES}")
    check("teeth: fewer hops than the golden row is flagged", judge(probe, dict(real, hops=real["hops"] - 1), None) != [])
    check("teeth: a different reason is flagged alone", judge(probe, dict(real, reason="NO_MATCH"), None) != [])

    r = router.Router(router.load_corpus(CORPUS_DIR))
    for query, ids, scores in RANK_PINS:
        got = r.route(query)
        check(f"teeth: ranking and scores for {query!r} match the pinned order",
              got["doc_ids"] == ids and len(got["scores"]) == len(scores)
              and all(abs(a - b) <= 1e-5 for a, b in zip(got["scores"], scores)), f"{got['doc_ids']} {got['scores']}")
    check("teeth: a repeated query term does not change the scores",
          r.route("kept kept kept")["scores"] == r.route("kept")["scores"])
    check("teeth: stopwords are dropped from queries",
          router.tokenize(router.normalize("what is NOT kept")) == ["kept"])


# ---- held-out variants, generated at run time so a router that memorizes the golden queries fails

VARIANTS = {
    "upper-cased": lambda q: q.upper(),
    "re-spaced": lambda q: "  " + q.replace(" ", " \t ") + " !",
    "reordered": lambda q: " ".join(reversed(q.split())),
}
MAX_VARIANT_BASE = 1000  # skip the oversize boundary rows: padding them would change their size class


def held_out(cases, base):
    r = router.Router(router.load_corpus(CORPUS_DIR))
    for name, make in VARIANTS.items():
        bad, n = [], 0
        for c in cases:
            if c["reason"] in ("EMPTY_QUERY", "QUERY_TOO_LARGE") or len(c["query"]) > MAX_VARIANT_BASE:
                continue
            if name == "reordered" and c["tier"] != "retrieval":
                continue  # word order only carries no meaning for the bag-of-words tier
            n += 1
            problems = judge(c, r.route(make(c["query"])), (base or {}).get(c["id"]) if base else None)
            if problems:
                bad.append(f"{c['id']}: {problems[0]}")
        check(f"held-out {name} variants route like their golden case ({n} cases)", n > 0 and not bad,
              "; ".join(bad[:3]))
    zw = "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    miss = [hex(ord(z)) for z in zw if r.route("how long are lo" + z + "gs kept")["reason"] != "CACHE_HIT"]
    check(f"each of {len(zw)} listed zero-width characters inside a word is ignored", not miss, " ".join(miss))


def main():
    args = sys.argv[1:]
    if args not in ([], ["--write-baseline"]):
        print("usage: python3 verify.py [--write-baseline]")
        return 2
    if args:
        return write_baseline()
    print(f"tolerance: hops +{HOPS_TOL}, context_chars +{CHARS_TOL_PCT}% of baseline")
    try:
        cases, sha = load_golden(GOLDEN)
    except GateError as e:
        check(f"golden file loads ({e})", False)
        print(f"VERIFY {ok}/{total}")
        return 1
    check("golden file loads and is well formed", True)
    check(f"golden has at least {MIN_CASES} cases", len(cases) >= MIN_CASES, str(len(cases)))
    try:
        results = run_cases(cases)
    except router.RouterError as e:
        check(f"corpus loads ({e})", False)
        print(f"VERIFY {ok}/{total}")
        return 1
    check("corpus loads", True)
    base, err = load_baseline(BASELINE, sha, [c["id"] for c in cases])
    check("baseline.json is present, well formed, untouched and current", base is not None, err or "")
    for c in cases:
        problems = judge(c, results[c["id"]], (base or {}).get(c["id"]) if base else None)
        check(f"case {c['id']} ({c['tier']}/{c['reason']})", not problems, "; ".join(problems))
    teeth(cases, results)
    held_out(cases, base)
    if not args:  # the child run has an argument, so this cannot recurse
        r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--bogus"],
                           capture_output=True, text=True, timeout=120)
        check("an unknown flag exits 2 with a usage line", r.returncode == 2 and r.stdout.startswith("usage:"),
              f"rc={r.returncode}")
    print(f"VERIFY {ok}/{total}")
    return 0 if ok == total and total > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
