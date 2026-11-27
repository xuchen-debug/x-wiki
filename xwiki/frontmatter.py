"""Obsidian frontmatter 的极简读写（YAML 子集，支持标量/行内列表/块列表）。"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple

_FENCE = ("---", "...")


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if "\\" in inner:
            try:
                return json.loads(value) if value[0] == '"' else inner.replace("\\'", "'")
            except json.JSONDecodeError:
                return inner
        return inner
    return value


def _parse_lines(lines: List[str]) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    key: Any = None
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        indented = line[:1] in (" ", "\t")
        stripped = line.strip()
        if indented:
            if key is None:
                continue
            if stripped.startswith("- "):
                item = _unquote(stripped[2:])
                cur = meta.get(key)
                if isinstance(cur, list):
                    cur.append(item)
                elif cur in (None, ""):
                    meta[key] = [item]
                else:
                    meta[key] = [cur, item]
            continue
        if stripped.startswith("#"):
            continue
        if ":" not in stripped:
            continue
        k, v = stripped.split(":", 1)
        k, v = k.strip(), v.strip()
        if not k:
            continue
        key = k
        if v == "":
            meta[k] = ""
        elif v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            meta[k] = [_unquote(x) for x in inner.split(",") if x.strip()] if inner else []
        else:
            meta[k] = _unquote(v)
    return meta


def split(text: str) -> Tuple[Dict[str, Any], str, int]:
    """返回 (meta, body, body 起始行号[1-based])。"""
    if not text.startswith("---"):
        return {}, text, 1
    lines = text.splitlines()
    if lines[0].strip() not in _FENCE:
        return {}, text, 1
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() in _FENCE:
            end = i
            break
    if end is None:
        return {}, text, 1
    return _parse_lines(lines[1:end]), "\n".join(lines[end + 1 :]), end + 2


def _emit(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_emit(str(v)) for v in value) + "]"
    text = str(value)
    if text == "" or re.search(r"[:#\[\]{},'\"]", text) or text.strip() != text:
        return json.dumps(text, ensure_ascii=False)
    return text


def dump(meta: Dict[str, Any]) -> str:
    out = ["---"]
    for key, value in meta.items():
        out.append("%s: %s" % (key, _emit(value)))
    out.append("---")
    return "\n".join(out) + "\n"
