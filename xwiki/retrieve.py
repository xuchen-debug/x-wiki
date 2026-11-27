"""混合检索：BM25 + 向量，用 RRF 融合，再做每篇笔记限量。"""
from __future__ import annotations

from typing import Dict, List, Optional

from . import index as index_mod
from . import llm
from .config import Ctx
from .tokenize import tokenize

RRF_K = 60

# 地图类笔记是导航，不是事实；同分时让物种卡/药剂卡/方法卡优先
TYPE_WEIGHT = {"moc": 0.7, "meta": 0.2}


def _fuse(
    ranked_lists: List[List[int]], weights: List[float], k: int = RRF_K
) -> Dict[int, float]:
    scores: Dict[int, float] = {}
    for ranked in ranked_lists:
        for rank, idx in enumerate(ranked):
            w = weights[idx] if idx < len(weights) else 1.0
            scores[idx] = scores.get(idx, 0.0) + w / (k + rank + 1)
    return scores


def vector_hits(ctx: Ctx, query: str, limit: int) -> List[int]:
    loaded = index_mod.load_vectors(ctx)
    if not loaded:
        return []
    data, norms, n, dim = loaded
    vector = llm.embed_texts(ctx, [query], quiet=True)
    if not vector:
        return []
    q = vector[0]
    if len(q) != dim:
        return []
    qnorm = sum(v * v for v in q) ** 0.5 or 1.0
    scored = []
    for i in range(n):
        base = i * dim
        norm = norms[i] or 1.0
        dot = 0.0
        row = data[base : base + dim]
        for a, b in zip(q, row):
            dot += a * b
        scored.append((i, dot / (qnorm * norm)))
    scored.sort(key=lambda kv: kv[1], reverse=True)
    return [i for i, _ in scored[:limit]]


def search(
    ctx: Ctx,
    query: str,
    top_k: Optional[int] = None,
    per_note: Optional[int] = None,
    candidates: Optional[int] = None,
) -> List[dict]:
    query = (query or "").strip()
    if not query:
        return []
    if not tokenize(query):
        return []

    top_k = int(top_k or ctx.get("retrieval.top_k", 8))
    per_note = int(per_note or ctx.get("retrieval.per_note", 2))
    candidates = int(candidates or ctx.get("retrieval.candidate_k", 40))

    bm = index_mod.load(ctx)
    bm_hits = bm.search(query, candidates)
    ranked_lists = [[idx for idx, _ in bm_hits]]
    vec_hits = vector_hits(ctx, query, candidates)
    if vec_hits:
        ranked_lists.append(vec_hits)

    weights = [TYPE_WEIGHT.get(str(c.get("type", "")), 1.0) for c in bm.chunks]
    fused = _fuse(ranked_lists, weights, int(ctx.get("retrieval.rrf_k", RRF_K)))
    # 只用混合结果里出现过的 chunk
    order = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)

    results: List[dict] = []
    per_note_count: Dict[str, int] = {}
    seen_text = set()
    for idx, score in order:
        if idx < 0 or idx >= len(bm.chunks):
            continue
        chunk = dict(bm.chunks[idx])
        text = str(chunk.get("text") or "")
        if not text or text in seen_text:
            continue
        rel = str(chunk.get("rel") or "")
        if per_note_count.get(rel, 0) >= per_note:
            continue
        per_note_count[rel] = per_note_count.get(rel, 0) + 1
        seen_text.add(text)
        results.append(
            {
                "rel": rel,
                "stem": chunk.get("stem", ""),
                "title": chunk.get("title", ""),
                "heading": chunk.get("heading", ""),
                "line": chunk.get("line", 1),
                "text": text,
                "score": round(score, 6),
            }
        )
        if len(results) >= top_k:
            break
    return results


def context_block(results: List[dict], max_chars: int = 1400) -> str:
    blocks = []
    for i, hit in enumerate(results, 1):
        text = hit["text"]
        if len(text) > max_chars:
            text = text[:max_chars].rstrip() + " …"
        head = "[[%s]]" % hit["stem"]
        if hit.get("heading"):
            head += " §" + hit["heading"]
        blocks.append("[%d] %s（%s）\n%s" % (i, head, hit["rel"], text))
    return "\n\n".join(blocks)
