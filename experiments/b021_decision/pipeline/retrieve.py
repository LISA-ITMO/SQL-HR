"""Find checklist items the way JobMatchAI combines searches.

Two ranked lists, BM25 and character-vector similarity, are fused with
reciprocal rank fusion. The query is the profile text. Each document is one
requirement from Dasha's checklist.
"""

from __future__ import annotations

import math
import re
from collections import Counter


def tokenize(text: str) -> list[str]:
    lowered = text.lower().replace("ё", "е")
    return re.findall(r"[a-zа-я0-9]+", lowered)


def ngrams(text: str, size: int = 3) -> Counter:
    compact = re.sub(r"\s+", " ", text.lower().replace("ё", "е"))
    if len(compact) < size:
        return Counter([compact]) if compact else Counter()
    return Counter(compact[index : index + size] for index in range(len(compact) - size + 1))


def cosine(left: Counter, right: Counter) -> float:
    if not left or not right:
        return 0.0
    dot = sum(left[key] * right[key] for key in left.keys() & right.keys())
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


class BM25:
    def __init__(self, documents: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.docs = [tokenize(document) for document in documents]
        self.k1 = k1
        self.b = b
        self.avg = sum(len(doc) for doc in self.docs) / max(len(self.docs), 1)
        self.df: Counter = Counter()
        for doc in self.docs:
            for term in set(doc):
                self.df[term] += 1
        self.n = len(self.docs)

    def score(self, query: str, index: int) -> float:
        terms = tokenize(query)
        doc = self.docs[index]
        if not doc:
            return 0.0
        counts = Counter(doc)
        total = 0.0
        for term in terms:
            if term not in counts:
                continue
            idf = math.log(1 + (self.n - self.df[term] + 0.5) / (self.df[term] + 0.5))
            freq = counts[term]
            total += idf * (freq * (self.k1 + 1)) / (freq + self.k1 * (1 - self.b + self.b * len(doc) / self.avg))
        return total


def fuse(query: str, documents: list[str], k: int = 60) -> list[tuple[int, float]]:
    bm25 = BM25(documents)
    lexical = [bm25.score(query, index) for index in range(len(documents))]
    query_vec = ngrams(query)
    dense = [cosine(query_vec, ngrams(document)) for document in documents]
    scores = [0.0] * len(documents)
    for ranked in (lexical, dense):
        order = sorted(range(len(documents)), key=lambda index: ranked[index], reverse=True)
        for rank, index in enumerate(order, start=1):
            if ranked[index] <= 0:
                continue
            scores[index] += 1 / (k + rank)
    return sorted(enumerate(scores), key=lambda item: item[1], reverse=True)
