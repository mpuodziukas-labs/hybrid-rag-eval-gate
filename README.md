# hybrid-rag-eval-gate

Shows: a router that picks cache, graph or lexical retrieval per query. Every response carries measured hops and context size. A gate holds the router to a committed baseline. The gate fails on a wrong tier, a wrong answer, a missing relevant doc, or more hops or context than the baseline allows. Run it in 60s: `python3 verify.py`

<!-- if-then:begin sha=eb99d829 -->
Fails a router change that picks the wrong tier or grows context past the baseline.

| if | then | expect |
|---|---|---|
| you want to see 39 planted router and gate changes each turn the verify gate RED | run `python3 mutate.py` | exit 0, last lines below |

```text
killed   hops compared with greater-than: rc=1 VERIFY 92/93
killed   reason compare dropped: rc=1 VERIFY 92/93
killed   held-out variants not routed: rc=1 ok   teeth: stopwords are dropped from queries
killed   verify.py ignores an unknown flag: rc=1 VERIFY 92/93
mutants killed 39/39
```

| caught | limit |
|---|---|
| control VERIFY 93/93 rc=0; mutants killed 39/39; each planted change exits 1 with a lower VERIFY count, for example retrieval returns a fixed doc VERIFY 72/93 | Retrieval is lexical BM25 on one author's synthetic corpus. The baseline comes from the router under test, so it shows no regression, not a good target. |

Exit 0 means these checks passed on this repo's own cases. It does not grade any other result.
<!-- if-then:end -->

Requirements: Python 3, pytest.

All data in this repo is synthetic: the docs, the graph and the cache are invented, and no model, network or API key is used. Deterministic code stands in for every model.

This repo covers the per-query router and the regression gate. It does not compare cache, graph and plain retrieval on one corpus.

## Quickstart

Python 3.11, standard library only.

```
python3 verify.py                   # run the golden set against baseline.json, then the gate's own checks
python3 verify.py --write-baseline  # rewrite baseline.json; refuses while any case is wrong
                                    # any other argument exits 2 with a usage line
python3 mutate.py                   # plant single changes in a copy and confirm verify goes RED on each
python3 -m pytest -q -p no:cacheprovider tests/
```

`verify.py` prints the tolerance it applies on its first line, one line per check, and `VERIFY N/N` last. It exits 1 on any miss. Current results: `VERIFY 93/93`, `mutants killed 39/39`, `53 passed`. The golden set has 48 cases (`golden/cases.tsv`, count it with `wc -l`).

The last line of the gate output:

<!-- results:start -->
```text
VERIFY 93/93
```
<!-- results:end -->

`baseline.json` is written only by `--write-baseline`. It holds, per golden case, the tier, hops and context_chars the router produced. It also holds a digest of those entries and a hash of the golden file. A missing, empty, malformed, stale (golden file changed) or hand-edited baseline is a FAIL. The gate catches a hand edit when the digest no longer matches the entries.

## Selftest

`make selftest` runs the planted-bug check: each planted bug must make the tests fail.

## What is checked

| Check | Where | Fails when |
|---|---|---|
| Cache tier | `router.py`, cases `c01` to `c09` | a question differing only in case, punctuation, whitespace, width form or zero-width characters misses the cache, or a cached answer changes |
| Graph tier | cases `g01` to `g17` | the relation or entity is not parsed from the query, an unknown or look-alike entity gets any answer, or a two-edge query walks one edge |
| Prose is not routed to the graph | cases `s01` to `s04` | prose containing "depends on" or "who owns" reaches the graph |
| Lexical retrieval | cases `r01` to `r09`, `p01` | the relevant doc is not in the top-k, or ranking or k is changed |
| Hostile queries | cases `h01` to `h08`, `tests/test_hostile.py` | an empty, oversize, non-string or instruction-bearing query gets an answer instead of a named reason code |
| Exact hops | every case | hops differ from the expected count written in the golden row |
| Regression gate | `verify.py` | hops or context_chars exceed `baseline.json` plus the tolerance, or the tier differs from the baseline |
| Gate teeth | `verify.py` | a planted regression (doubled or ten-times context, extra hop, wrong tier, wrong answer, missing doc) is not flagged, or a planted corpus defect is not rejected |
| Corpus loading | `router.py` | a duplicate graph edge, duplicate cache key, duplicate doc id, malformed row, unknown relation, empty or missing file loads instead of raising its code |

Tiers and reason codes: `cache` / `CACHE_HIT`; `graph` / `GRAPH_HIT` or `NO_EDGE`; `retrieval` / `RETRIEVAL_HIT`; `none` / `ENTITY_UNKNOWN`, `NO_MATCH`, `EMPTY_QUERY`, `QUERY_TOO_LARGE`, `QUERY_NOT_STRING`.

## Why context_chars and not tokens or cost

There is no tokenizer and no price list in this repo, so any token or dollar figure would be invented. `context_chars` is the measured length of the text that would be sent to a reader. That text is the cached answer, the walked edges written as lines, or the joined top-k doc texts. It moves in the same direction as tokens and cost for the same text, which is enough to catch "retrieval got bigger". It is a proxy, and the repo makes no claim about real tokens or spend. Hops count graph edges walked or retrieval calls made. There is no timing check anywhere, because wall time depends on load.

## Honesty Statement

The corpus, graph, cache and golden questions are synthetic and were written for this repository. No model, no network and no API key is used. The case, check and mutant counts above are the printed output of the commands shown, nothing more. No production or client data was used.

## Limitations

- Retrieval is lexical (BM25 over whitespace tokens, no stemming), not embeddings. A paraphrase with no shared words misses; case `p01` shows one that still lands because it shares two words.
- The corpus, graph, cache and question forms are synthetic and written by one author, so the router and the golden set share blind spots. Real phrasings outside the anchored question forms fall to retrieval.
- No model answers are generated or judged. Cache and graph answers are strings from data files; retrieval returns doc ids, not an answer.
- `context_chars` is a proxy, not tokens or cost. A smaller context can still hold the wrong evidence; the gate only stops it from growing.
- The baseline is generated from the router under test, so the gate shows no regression against it, not that the baseline is a good target. The tolerance is a constant in `verify.py`. Widening it is a visible diff. The gate's own checks fail if it is widened enough to miss a doubled context.
- The gate flags growth only: more hops or a larger context than the baseline. A cheaper response that carries worse evidence passes unless its tier or answer changes.
- The gate's own tolerance checks run on one retrieval case. They test the comparison logic, not every case.
- The mutation check applies a hand-picked list of single changes. It shows the gate notices those, not every possible change.
- The baseline digest is a plain SHA-256 with no key. Someone who edits an entry and recomputes the digest and the golden hash produces a baseline the gate accepts. The gate trusts whoever can write `baseline.json`, so review that file in the diff.
- The held-out checks run three fixed rewrites: upper case, extra whitespace and punctuation, and word order for retrieval cases. A router that memorizes the golden queries fails them. One that handles those three rewrites but still fits the golden set is not caught.

## Layout

- `router.py`: normalization, loaders, graph question forms, BM25, the three-tier router
- `corpus/`: `docs.tsv` (docs), `graph.tsv` (typed edges), `cache.tsv` (canonical questions and answers)
- `golden/cases.tsv`: query, expected tier, reason, answer, relevant doc id, expected hops
- `baseline.json`: written by `python3 verify.py --write-baseline`, never by hand
- `verify.py`, `mutate.py`: the two commands above
- `tests/test_gate.py`: pytest wrapper plus fail-closed checks on baseline and golden
- `tests/test_hostile.py`: hostile queries and corpus defects, each with a named code
- `SPEC.md`: requirements, steelman, pre-mortem; `RED-RUN-1.txt`: the failing run before the code existed
