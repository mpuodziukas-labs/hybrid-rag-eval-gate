# SPEC: hybrid-rag-eval-gate

Problem: show a query router that picks a tier per query (cache, graph, lexical retrieval), reports measured hops and context size on every response, and a regression gate that fails a change when routing, answers or retrieval size get worse than a committed baseline.

Audience: a reviewer who wants to run one command and see the result.

Scope: this repo is the per-query router and the regression gate. It does not benchmark cache, graph and plain retrieval against each other.

## Requirements (each is pass or fail)
- R1. Tier 1, cache: a query whose normalized form equals a normalized cache key is answered from the cache with reason `CACHE_HIT`, hops 0. Normalization covers case, punctuation, whitespace runs, Unicode NFKC and zero-width characters.
- R2. Tier 2, graph: the router parses both the relation and the entity out of the query using anchored question forms, checks the entity exists in the graph, and answers only from edges walked. A two-edge query walks two edges per branch. Reason `GRAPH_HIT`. hops is the count of edges walked.
- R3. An unknown entity (including a look-alike with a Cyrillic letter) returns tier `none`, no answer, reason `ENTITY_UNKNOWN`, hops 0. It never returns another entity's answer. A known entity with no edge of the asked relation returns tier `graph`, no answer, reason `NO_EDGE`.
- R4. Prose that merely contains relation words ("depends on", "who owns") does not reach the graph unless the whole query is one of the anchored question forms.
- R5. Tier 3, retrieval: BM25 written in the standard library over the doc file, top-k doc ids with scores, hops 1 (one retrieval call). A query with no scoring term returns tier `none`, reason `NO_MATCH`, hops 1.
- R6. Every response carries `tier`, `answer`, `doc_ids`, `scores`, `hops`, `context_chars`, `reason`. `context_chars` is the measured length of the text that would be sent to a reader: the answer (cache), the walked edges as text (graph), the joined top-k doc texts (retrieval).
- R7. Empty or whitespace or zero-width-only queries return `EMPTY_QUERY`. A query over the size limit returns `QUERY_TOO_LARGE` before any processing. A non-string query returns `QUERY_NOT_STRING`.
- R8. Corpus loading fails closed with a named code: `CORPUS_MISSING`, `CORPUS_UNREADABLE`, `CORPUS_EMPTY`, `MALFORMED_ROW`, `UNKNOWN_RELATION`, `DUPLICATE_DOC_ID`, `DUPLICATE_EDGE`, `DUPLICATE_CACHE_KEY`. A `top_k` that is not a positive int (zero, negative, bool, string, float) is `BAD_TOPK`.
- R9. `golden/cases.tsv` holds at least 30 cases: paraphrases, an unknown entity, prose with relation words, two-edge graph queries, empty and hostile queries. Each row states expected tier, reason, answer or relevant doc id, and expected hops. A missing, empty or malformed golden file is a FAIL.
- R10. The gate: `python3 verify.py` checks every case for tier, reason, answer, relevant doc in top-k, exact hops, and that hops and context_chars do not exceed `baseline.json` by more than the stated tolerance. `baseline.json` is written only by `python3 verify.py --write-baseline`, which refuses to write while any case is wrong. A missing, empty, malformed, hand-edited (digest mismatch) or stale (golden changed) baseline is a FAIL. An unknown command-line argument exits 2 with a usage line. The gate also routes run-time variants of the golden queries (upper-cased, re-spaced, reordered for retrieval) and requires the same outcome, so a router that memorizes golden queries fails.
- R11. `python3 verify.py` also proves the gate has teeth: planted regressions (doubled context, extra hop, wrong tier, wrong answer, missing relevant doc) are each flagged, and planted corpus defects are each rejected with their code.
- R12. `python3 verify.py` prints `VERIFY N/N` as the last line and exits 1 on any miss.
- R13. `python3 mutate.py` copies the repo to `.tmp/`, confirms the control passes, then applies single-change mutants (at least: hard-coded graph entity, changed cached answer, fixed retrieval doc, multiplied context, normalization removed, relation parse reduced to substring, baseline check removed, constant hop count) and each must turn verify RED. Last line `mutants killed K/K`.
- R14. No dollars, no token counts, no timing assertion anywhere.

## Out of scope
Embeddings, a real tokenizer, any model call, answer generation or grading, real corpora, latency.

## Steelman (what this does NOT prove)
A skeptic would say: retrieval is lexical, so a paraphrase with no shared words fails by design and the repo shows that rather than fixing it; the corpus, the graph and the question forms are written by one author, so the router and the golden set share blind spots; anchored question forms catch only the shapes someone wrote down, so a real user phrasing falls to retrieval; context_chars is a proxy, and a smaller context can still hold the wrong evidence; and a green gate shows no regression against a baseline the same author generated, not that the baseline is a good target.

## Pre-mortem (three ways it fails in real use)
- A team widens the tolerance or regenerates the baseline after every red run, so the gate never fails. Mitigation: the baseline is written only when every case is correct, carries a digest, and the tolerance is a printed constant in `verify.py`; a loosened tolerance is a visible diff.
- A new question form is added to the router and starts catching prose, sending it to the graph with a confident wrong answer. Mitigation: the prose cases in the golden set fix tier and answer, and the substring mutant proves they would notice.
- Graph or cache data grows a duplicate or a near-duplicate (case variant, NBSP padding) and a lookup silently picks one. Mitigation: loaders reject duplicates after normalization with a named code, and verify plants each defect on every run.

## Commands

| step | command | what it proves |
|---|---|---|
| oracle | `python3 verify.py` | every golden case, the baseline gate and the gate's own teeth checks pass, last line `VERIFY N/N` |
| test suite | `make test` | the gate and the pytest suite pass on the working tree and in a fresh clone |
| mutation pass | `make mutants` | each planted router or gate change turns verify RED, last line `mutants killed K/K` |
| results block | `make check` | the README results line equals what `report.py` prints from a fresh run |
