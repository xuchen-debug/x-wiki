"""BM25 检索（纯标准库实现，支持中文单字+二元组）。"""
from __future__ import annotations

import math
from collections import Counter
from typing import Dict, List, Optional, Tuple

from .tokenize import tokenize


class BM25Index:
    def __init__(self, chunks: List[dict], k1: float = 1.5, b: float = 0.75):
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        self.tfs: List[Counter] = []
        self.dls: List[int] = []
        df: Counter = Counter()
        for chunk in chunks:
            text = " ".join(
                str(chunk.get(k, "") or "") for k in ("title", "heading", "text")
            )
            extra = " ".join(str(a) for a in (chunk.get("aliases") or []))
            tf = Counter(tokenize(text + " " + extra))
            self.tfs.append(tf)
            self.dls.append(sum(tf.values()))
            for term in tf:
                df[term] += 1
        self.df = df
        self.n = len(chunks)
        self.avgdl = (sum(self.dls) / self.n) if self.n else 0.0
        self._postings: Optional[Dict[str, List[Tuple[int, int]]]] = None

    # ---------- 序列化 ----------
    def to_dict(self) -> dict:
        return {
            "version": 1,
            "k1": self.k1,
            "b": self.b,
            "n": self.n,
            "avgdl": self.avgdl,
            "df": dict(self.df),
            "chunks": [
                dict(c, tf=dict(self.tfs[i]), dl=self.dls[i])
                for i, c in enumerate(self.chunks)
            ],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BM25Index":
        obj = cls.__new__(cls)
        obj.k1 = float(data.get("k1", 1.5))
        obj.b = float(data.get("b", 0.75))
        obj.chunks = [dict(c) for c in data.get("chunks", [])]
        obj.tfs = [Counter(c.pop("tf", {}) or {}) for c in obj.chunks]
        obj.dls = [int(c.pop("dl", 0) or 0) for c in obj.chunks]
        obj.df = Counter(data.get("df", {}))
        obj.n = int(data.get("n", len(obj.chunks)))
        obj.avgdl = float(data.get("avgdl", 0.0))
        obj._postings = None
        return obj

    # ---------- 检索 ----------
    def _ensure_postings(self) -> Dict[str, List[Tuple[int, int]]]:
        if self._postings is None:
            postings: Dict[str, List[Tuple[int, int]]] = {}
            for idx, tf in enumerate(self.tfs):
                for term, count in tf.items():
                    postings.setdefault(term, []).append((idx, count))
            self._postings = postings
        return self._postings

    def _idf(self, term: str) -> float:
        df = self.df.get(term, 0)
        if df <= 0:
            return 0.0
        return math.log(1.0 + (self.n - df + 0.5) / (df + 0.5))

    def search(self, query: str, limit: int = 40) -> List[Tuple[int, float]]:
        terms = Counter(tokenize(query))
        if not terms or not self.n:
            return []
        postings = self._ensure_postings()
        scores: Dict[int, float] = {}
        for term, qtf in terms.items():
            plist = postings.get(term)
            if not plist:
                continue
            idf = self._idf(term)
            if idf <= 0:
                continue
            for idx, tf in plist:
                dl = self.dls[idx] or 1
                denom = tf + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1.0))
                scores[idx] = scores.get(idx, 0.0) + idf * tf * (self.k1 + 1) / denom * (
                    1.0 + math.log(qtf)
                )
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        return ranked[:limit]
