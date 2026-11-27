"""索引构建与加载：BM25 必选，向量可选。"""
from __future__ import annotations

import json
import time
from array import array
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .bm25 import BM25Index
from .config import Ctx
from .vault import chunks_for, iter_notes


def bm25_path(ctx: Ctx) -> Path:
    return ctx.index_dir / "bm25.json"


def vectors_bin_path(ctx: Ctx) -> Path:
    return ctx.index_dir / "vectors.bin"


def vectors_meta_path(ctx: Ctx) -> Path:
    return ctx.index_dir / "vectors.json"


def _fmt_size(num: int) -> str:
    size = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return "%.1f%s" % (size, unit)
        size /= 1024.0
    return "%.1fGB" % size


def build(ctx: Ctx, embed: bool = False, quiet: bool = False) -> Dict[str, object]:
    from . import llm  # 延迟导入，避免循环

    started = time.time()
    notes = iter_notes(ctx, searchable_only=True)
    chunks: List[dict] = []
    for note in notes:
        for chunk in chunks_for(note):
            chunks.append(chunk.as_dict())

    index = BM25Index(chunks)
    payload = index.to_dict()
    payload["built_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    payload["notes"] = len(notes)
    payload["vault"] = str(ctx.vault_dir)
    payload["max_mtime"] = max((n.mtime for n in notes), default=0.0)

    ctx.index_dir.mkdir(parents=True, exist_ok=True)
    tmp = bm25_path(ctx).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(bm25_path(ctx))

    result: Dict[str, object] = {
        "notes": len(notes),
        "chunks": len(chunks),
        "terms": len(index.df),
        "bytes": bm25_path(ctx).stat().st_size,
        "seconds": round(time.time() - started, 2),
        "embedded": 0,
    }

    if embed:
        texts = [_chunk_text(c) for c in chunks]
        vectors = llm.embed_texts(ctx, texts)
        if vectors:
            dim = len(vectors[0])
            flat = array("f")
            norms = []
            for vec in vectors:
                flat.extend(vec)
                norms.append(round(sum(v * v for v in vec) ** 0.5, 6))
            vectors_bin_path(ctx).write_bytes(flat.tobytes())
            meta = {
                "n": len(vectors),
                "dim": dim,
                "model": ctx.get("embed.model", ""),
                "provider": ctx.get("embed.provider", ""),
                "norms": norms,
                "built_at": payload["built_at"],
            }
            vectors_meta_path(ctx).write_text(
                json.dumps(meta, ensure_ascii=False), encoding="utf-8"
            )
            result["embedded"] = len(vectors)
        else:
            for path in (vectors_bin_path(ctx), vectors_meta_path(ctx)):
                if path.exists():
                    path.unlink()
            result["embed_error"] = "嵌入模型不可用，已回退为纯 BM25"

    if not quiet:
        print("已建索引：%d 篇笔记 → %d 个片段，%d 个词项，%s，用时 %.2fs"
              % (result["notes"], result["chunks"], result["terms"],
                 _fmt_size(int(result["bytes"])), result["seconds"]))
        if result["embedded"]:
            print("向量：%d 条 × %s 维（%s）"
                  % (result["embedded"], dim, ctx.get("embed.model", "")))
        elif embed:
            print("提示：%s" % result.get("embed_error", "未生成向量"))
    return result


def _chunk_text(chunk: dict) -> str:
    title = str(chunk.get("title") or "")
    heading = str(chunk.get("heading") or "")
    text = str(chunk.get("text") or "")
    head = " ".join(x for x in (title, heading) if x)
    return (head + "\n" + text).strip()


def load(ctx: Ctx) -> BM25Index:
    path = bm25_path(ctx)
    if not path.is_file():
        raise SystemExit("还没有索引。先运行：  xwiki index")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise SystemExit("索引文件损坏，删除 %s 后重新 xwiki index" % path)
    return BM25Index.from_dict(data)


def load_meta(ctx: Ctx) -> dict:
    path = bm25_path(ctx)
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def staleness(ctx: Ctx) -> Optional[str]:
    """索引是否落后于笔记改动。"""
    meta = load_meta(ctx)
    if not meta:
        return "未建索引"
    try:
        notes = iter_notes(ctx, searchable_only=True)
    except SystemExit:
        return None
    if len(notes) != int(meta.get("notes", -1)):
        return "笔记数量已变化（%s → %d）" % (meta.get("notes"), len(notes))
    newest = max((n.mtime for n in notes), default=0.0)
    if newest > float(meta.get("max_mtime", 0.0)) + 1e-6:
        return "有笔记在索引之后被修改"
    return None


def load_vectors(ctx: Ctx) -> Optional[Tuple[array, List[float], int, int]]:
    meta_path = vectors_meta_path(ctx)
    bin_path = vectors_bin_path(ctx)
    if not meta_path.is_file() or not bin_path.is_file():
        return None

    from . import llm

    if str(ctx.get("embed.provider", "none")).lower() in ("none", ""):
        return None  # 用户已关闭向量检索，不加载
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        n = int(meta["n"])
        dim = int(meta["dim"])
        norms = [float(x) for x in meta.get("norms", [])]
    except (json.JSONDecodeError, KeyError, OSError, ValueError):
        return None
    data = array("f")
    data.frombytes(bin_path.read_bytes())
    if len(data) != n * dim or len(norms) != n:
        return None
    return data, norms, n, dim
