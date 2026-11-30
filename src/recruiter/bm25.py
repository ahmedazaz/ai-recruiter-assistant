"""Okapi BM25 keyword ranking: the traditional-ATS baseline (brief §6), later the lexical half of hybrid search.

Deliberately literal, like a keyword ATS: lowercase, no stemming, a short stopword list. Tokens such
as node.js, c++ and c# are kept whole. Redaction placeholders ([NAME], [EMAIL], ...) are dropped so
they never count as matching terms.

Score of a document D for a query Q (unique query terms t):
    sum_t IDF(t) * f(t, D) * (k1 + 1) / (f(t, D) + k1 * (1 - b + b * |D| / avgdl))
    IDF(t) = ln(1 + (N - df(t) + 0.5) / (df(t) + 0.5))      (Lucene's non-negative variant)
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping

K1 = 1.5
B = 0.75

PLACEHOLDER = re.compile(r"\[(?:NAME|EMAIL|PHONE|URL|LOCATION)\]")
TOKEN = re.compile(r"[a-z0-9]+(?:[.+#][a-z0-9]+)*[+#]*")
STOPWORDS = frozenset("""
a about above after all also an and any are as at be been being both but by can could do does
during each either for from had has have having he her here his how i if in into is it its
just may me more most must my no nor not of on once only or other our out over own per same she
should so some such than that the their them then there these they this those through to too
under until up us very was we were what when where which while who whom why will with within
would you your yours
""".split())


def tokenize(text: str) -> list[str]:
    text = PLACEHOLDER.sub(" ", text).lower()
    return [t for t in TOKEN.findall(text) if t not in STOPWORDS]


class BM25:
    def __init__(self, docs: Mapping[str, str], k1: float = K1, b: float = B) -> None:
        if not docs:
            raise ValueError("BM25 needs at least one document")
        self.k1, self.b = k1, b
        self.tf = {doc_id: Counter(tokenize(text)) for doc_id, text in docs.items()}
        self.length = {doc_id: sum(tf.values()) for doc_id, tf in self.tf.items()}
        self.avgdl = sum(self.length.values()) / len(self.length) or 1.0
        df: Counter[str] = Counter()
        for tf in self.tf.values():
            df.update(tf.keys())
        n = len(self.tf)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def score(self, doc_id: str, query_terms: set[str]) -> float:
        tf, norm = self.tf[doc_id], self.k1 * (1 - self.b + self.b * self.length[doc_id] / self.avgdl)
        return sum(self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + norm) for t in query_terms if tf[t])

    def rank(self, query: str) -> list[tuple[str, float]]:
        """All documents, best first; ties are broken by document id so the order is reproducible."""
        terms = set(tokenize(query))
        return sorted(((d, self.score(d, terms)) for d in self.tf), key=lambda x: (-x[1], x[0]))
