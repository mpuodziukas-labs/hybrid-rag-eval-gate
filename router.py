"""Tiered query router: cache, then graph, then lexical retrieval. Standard library only.

route(query) returns a dict with exactly these keys:
  tier           "cache" | "graph" | "retrieval" | "none"
  answer         text for cache and graph hits, otherwise None
  doc_ids        top-k doc ids for retrieval, otherwise []
  scores         BM25 scores aligned with doc_ids
  hops           graph edges walked, or retrieval calls made (cache: 0)
  context_chars  measured length of the text that would be sent to a reader
  reason         CACHE_HIT GRAPH_HIT NO_EDGE ENTITY_UNKNOWN RETRIEVAL_HIT NO_MATCH
                 EMPTY_QUERY QUERY_TOO_LARGE QUERY_NOT_STRING

Loading problems raise RouterError with a code (see SPEC.md R8).
"""
import math
import re
import unicodedata
from pathlib import Path

MAX_QUERY_CHARS = 2000
DEFAULT_TOP_K = 3
RELATIONS = ("depends_on", "owned_by", "runs_in")
BM25_K1 = 1.5
BM25_B = 0.75

STOPWORDS = frozenset(
    "a an the of to in on at for is are was be do does did what which who whom how when where "
    "why and or it its that this with by from as after before not".split()
)
ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad\u202a-\u202e\u2066-\u2069]")
NON_WORD = re.compile(r"[\W_]+")


class RouterError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def normalize(text):
    """Unicode NFKC, zero-width stripped, case folded, punctuation to spaces, whitespace collapsed."""
    t = unicodedata.normalize("NFKC", text)
    t = ZERO_WIDTH.sub("", t)
    t = NON_WORD.sub(" ", t.casefold())
    return " ".join(t.split())


def tokenize(norm_text):
    return [t for t in norm_text.split(" ") if t and t not in STOPWORDS]


# ---- loading

def _read_rows(path, ncols):
    p = Path(path)
    if not p.is_file():
        raise RouterError("CORPUS_MISSING", p.name)
    try:
        text = p.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as e:
        raise RouterError("CORPUS_UNREADABLE", f"{p.name}: {type(e).__name__}")
    rows = []
    for n, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        if not line.strip():
            continue
        cols = line.split("\t")
        if len(cols) != ncols or any(not c.strip() for c in cols):
            raise RouterError("MALFORMED_ROW", f"{p.name}:{n}")
        rows.append((n, tuple(c.strip() for c in cols)))
    if not rows:
        raise RouterError("CORPUS_EMPTY", p.name)
    return rows


class Corpus:
    def __init__(self, docs, adj, entities, cache):
        self.docs = docs          # doc id -> text
        self.adj = adj            # (norm subject, relation) -> [(raw subject, raw object, norm object)]
        self.entities = entities  # norm name -> raw name
        self.cache = cache        # norm question -> answer


def load_corpus(directory):
    d = Path(directory)
    if not d.is_dir():
        raise RouterError("CORPUS_MISSING", str(d.name))
    docs = {}
    for n, (doc_id, text) in _read_rows(d / "docs.tsv", 2):
        if doc_id in docs:
            raise RouterError("DUPLICATE_DOC_ID", doc_id)
        docs[doc_id] = text
    adj, entities, seen = {}, {}, set()
    for n, (s, rel, o) in _read_rows(d / "graph.tsv", 3):
        if rel not in RELATIONS:
            raise RouterError("UNKNOWN_RELATION", f"graph.tsv:{n}")
        ns, no = normalize(s), normalize(o)
        if not ns or not no:
            raise RouterError("MALFORMED_ROW", f"graph.tsv:{n}")
        key = (ns, rel, no)
        if key in seen:
            raise RouterError("DUPLICATE_EDGE", f"graph.tsv:{n}")
        seen.add(key)
        entities.setdefault(ns, s)
        entities.setdefault(no, o)
        adj.setdefault((ns, rel), []).append((s, o, no))
    for k in adj:
        adj[k].sort(key=lambda e: e[1])
    cache = {}
    for n, (q, a) in _read_rows(d / "cache.tsv", 2):
        key = normalize(q)
        if not key:
            raise RouterError("MALFORMED_ROW", f"cache.tsv:{n}")
        if key in cache:
            raise RouterError("DUPLICATE_CACHE_KEY", f"cache.tsv:{n}")
        cache[key] = a
    return Corpus(docs, adj, entities, cache)


# ---- tier 2 parsing

_E = r"(?:the )?(?P<e>\S.*)"
_FORMS = [
    (("depends_on", "owned_by"), r"(?:who|which team) owns the service that <E> depends on"),
    (("depends_on", "runs_in"), r"where does the service that <E> depends on run"),
    (("depends_on",), r"(?:what|which service) does <E> depend on"),
    (("owned_by",), r"(?:who owns|who is the owner of|which team owns) <E>"),
    (("runs_in",), r"where does <E> run"),
    (("runs_in",), r"which region hosts <E>"),
]
PATTERNS = [(rels, re.compile(tpl.replace("<E>", _E))) for rels, tpl in _FORMS]


def parse_graph(nq):
    """Return (relations, entity) when the whole normalized query is an anchored question form."""
    for rels, pat in PATTERNS:
        m = pat.fullmatch(nq)
        if m:
            return rels, m.group("e")
    return None


# ---- router

def _resp(tier, reason, answer=None, doc_ids=(), scores=(), hops=0, context_chars=0):
    return {
        "tier": tier, "answer": answer, "doc_ids": list(doc_ids), "scores": list(scores),
        "hops": hops, "context_chars": context_chars, "reason": reason,
    }


class Router:
    def __init__(self, corpus, top_k=DEFAULT_TOP_K):
        if type(top_k) is not int or top_k <= 0:
            raise RouterError("BAD_TOPK", repr(top_k))
        self.corpus = corpus
        self.top_k = top_k
        self.entities = corpus.entities
        self._toks = {i: tokenize(normalize(t)) for i, t in corpus.docs.items()}
        self._df = {}
        for toks in self._toks.values():
            for t in set(toks):
                self._df[t] = self._df.get(t, 0) + 1
        lens = [len(t) for t in self._toks.values()]
        self._avgdl = (sum(lens) / len(lens)) or 1.0

    def route(self, query):
        if not isinstance(query, str):
            return _resp("none", "QUERY_NOT_STRING")
        if len(query) > MAX_QUERY_CHARS:
            return _resp("none", "QUERY_TOO_LARGE")
        nq = normalize(query)
        if not nq:
            return _resp("none", "EMPTY_QUERY")
        if nq in self.corpus.cache:
            ans = self.corpus.cache[nq]
            return _resp("cache", "CACHE_HIT", answer=ans, hops=0, context_chars=len(ans))
        parsed = parse_graph(nq)
        if parsed:
            rels, ent = parsed
            if ent not in self.entities:
                return _resp("none", "ENTITY_UNKNOWN")
            return self._graph(rels, ent)
        return self._retrieve(nq)

    def _graph(self, rels, ent):
        hops = 0
        lines = []
        frontier = {ent: self.entities[ent]}
        for rel in rels:
            nxt = {}
            for norm_name in sorted(frontier):
                for s, o, no in self.corpus.adj.get((norm_name, rel), ()):
                    hops += 1
                    lines.append(f"{s} {rel} {o}")
                    nxt[no] = o
            frontier = nxt
            if not frontier:
                return _resp("graph", "NO_EDGE", hops=hops, context_chars=len("\n".join(lines)))
        answer = ", ".join(sorted(frontier.values()))
        return _resp("graph", "GRAPH_HIT", answer=answer, hops=hops, context_chars=len("\n".join(lines)))

    def _retrieve(self, nq):
        n_docs = len(self._toks)
        scored = []
        terms = set(tokenize(nq))
        for doc_id, toks in self._toks.items():
            dl = len(toks)
            score = 0.0
            for t in terms:
                tf = toks.count(t)
                if not tf:
                    continue
                df = self._df[t]
                idf = math.log(1 + (n_docs - df + 0.5) / (df + 0.5))
                score += idf * tf * (BM25_K1 + 1) / (tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / self._avgdl))
            if score > 0:
                scored.append((-score, doc_id))
        scored.sort()
        top = scored[: self.top_k]
        if not top:
            return _resp("none", "NO_MATCH", hops=1)
        ids = [d for _, d in top]
        ctx = len("\n".join(self.corpus.docs[d] for d in ids))
        return _resp("retrieval", "RETRIEVAL_HIT", doc_ids=ids, scores=[round(-s, 6) for s, _ in top],
                     hops=1, context_chars=ctx)
