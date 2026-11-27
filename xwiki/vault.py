"""读笔记：frontmatter、正文、标题分段、wikilink 解析。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import frontmatter
from .config import Ctx

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
LINK_RE = re.compile(r"!?\[\[([^\]\n]{1,200})\]\]")
MD_LINK_RE = re.compile(r"\[[^\]\n]*\]\(([^)\n]+)\)")
CODE_FENCE_RE = re.compile(r"```.*?```", re.S)
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")

# 这些章节只有链接和书名，索引进来会抢排名
SKIP_HEADINGS = {"关联笔记", "相关笔记", "关联", "参考文献", "参考", "延伸阅读"}
MEDIA_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf", ".mp4", ".mov",
    ".zip", ".csv", ".xlsx", ".docx", ".pptx", ".bib", ".ris",
}


@dataclass
class Note:
    path: Path
    rel: str
    stem: str
    meta: Dict[str, object]
    body: str
    body_start: int
    mtime: float
    size: int

    @property
    def title(self) -> str:
        title = self.meta.get("title")
        return str(title) if title else self.stem

    @property
    def type(self) -> str:
        return str(self.meta.get("type") or "note")

    @property
    def aliases(self) -> List[str]:
        raw = self.meta.get("aliases") or self.meta.get("alias") or []
        if isinstance(raw, str):
            raw = [raw]
        return [str(x).strip() for x in raw if str(x).strip()]

    @property
    def tags(self) -> List[str]:
        raw = self.meta.get("tags") or []
        if isinstance(raw, str):
            raw = [raw]
        out = []
        for item in raw:
            out.extend(str(item).replace("，", ",").split(","))
        return [t.strip().lstrip("#") for t in out if t.strip()]

    @property
    def status(self) -> str:
        return str(self.meta.get("status") or "")


@dataclass
class Chunk:
    rel: str
    stem: str
    title: str
    heading: str
    line: int
    text: str
    aliases: List[str] = field(default_factory=list)
    type: str = "note"

    def as_dict(self) -> Dict[str, object]:
        return {
            "rel": self.rel,
            "stem": self.stem,
            "title": self.title,
            "heading": self.heading,
            "line": self.line,
            "text": self.text,
            "aliases": self.aliases,
            "type": self.type,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, object]) -> "Chunk":
        return cls(
            rel=str(d.get("rel", "")),
            stem=str(d.get("stem", "")),
            title=str(d.get("title", "")),
            heading=str(d.get("heading", "")),
            line=int(d.get("line", 1) or 1),
            text=str(d.get("text", "")),
            aliases=[str(a) for a in (d.get("aliases") or [])],
            type=str(d.get("type", "note") or "note"),
        )


def _excluded(rel: str, excludes: List[str]) -> bool:
    parts = rel.split("/")
    for ex in excludes:
        ex = ex.strip().strip("/")
        if not ex:
            continue
        if ex in parts or rel.startswith(ex + "/"):
            return True
    return False


def load_note(path: Path, vault: Path) -> Note:
    raw = path.read_text(encoding="utf-8", errors="replace")
    meta, body, body_start = frontmatter.split(raw)
    stat = path.stat()
    return Note(
        path=path,
        rel=path.relative_to(vault).as_posix(),
        stem=path.stem,
        meta=meta,
        body=body,
        body_start=body_start,
        mtime=stat.st_mtime,
        size=stat.st_size,
    )


def is_searchable(note: Note) -> bool:
    """frontmatter 里写 searchable: false 的笔记只给人看，不进索引。"""
    flag = note.meta.get("searchable", True)
    return str(flag).strip().lower() not in ("false", "no", "0", "off")


def iter_notes(
    ctx: Ctx, include_templates: bool = False, searchable_only: bool = False
) -> List[Note]:
    vault = ctx.vault_dir
    if not vault.is_dir():
        raise SystemExit("找不到 vault 目录：%s\n先创建笔记目录，或在 xwiki.json 里改 \"vault\"。" % vault)
    excludes = list(ctx.get("exclude", []) or [])
    if include_templates:
        excludes = [e for e in excludes if e != "_templates"]
    notes: List[Note] = []
    for path in sorted(vault.rglob("*.md")):
        rel = path.relative_to(vault).as_posix()
        if _excluded(rel, excludes):
            continue
        try:
            note = load_note(path, vault)
        except OSError:
            continue
        if searchable_only and not is_searchable(note):
            continue
        notes.append(note)
    return notes


def segments(body: str, start_line: int) -> List[Tuple[str, int, str]]:
    """按标题切段，返回 [(标题路径, 起始行, 文本)]。"""
    out: List[Tuple[str, int, str]] = []
    stack: List[Tuple[int, str]] = []
    cur: List[str] = []
    cur_start = start_line
    cur_head = ""

    def flush() -> None:
        if any(line.strip() for line in cur):
            out.append((cur_head, cur_start, "\n".join(cur)))

    for off, line in enumerate(body.splitlines()):
        m = HEADING_RE.match(line)
        if m:
            flush()
            level = len(m.group(1))
            title = m.group(2).strip()
            stack = [s for s in stack if s[0] < level]
            stack.append((level, title))
            cur_head = " > ".join(t for _, t in stack)
            cur = []
            cur_start = start_line + off + 1
        else:
            if not any(x.strip() for x in cur):
                cur_start = start_line + off
            cur.append(line)
    flush()
    return out


def _paragraphs(text: str, start_line: int) -> List[Tuple[int, str]]:
    paras: List[Tuple[int, str]] = []
    cur: List[str] = []
    cur_start: Optional[int] = None
    for off, line in enumerate(text.splitlines()):
        if not line.strip():
            if cur and cur_start is not None:
                paras.append((cur_start, "\n".join(cur)))
            cur, cur_start = [], None
        else:
            if cur_start is None:
                cur_start = start_line + off
            cur.append(line)
    if cur and cur_start is not None:
        paras.append((cur_start, "\n".join(cur)))
    return paras


def _pack(paras: List[Tuple[int, str]], target: int) -> List[Tuple[int, str]]:
    chunks: List[Tuple[int, str]] = []
    buf: List[str] = []
    size = 0
    start: Optional[int] = None
    for line, text in paras:
        if start is None:
            start = line
        buf.append(text)
        size += len(text)
        if size >= target:
            chunks.append((start, "\n\n".join(buf)))
            buf, size, start = [text], len(text), line
    if buf and any(x.strip() for x in buf) and start is not None:
        if not chunks or chunks[-1][1] != "\n\n".join(buf):
            chunks.append((start, "\n\n".join(buf)))
    return chunks


def _link_ratio(text: str) -> float:
    """链接占正文的比例，用来识别"纯链接块"。"""
    compact = re.sub(r"\s+", "", text)
    if not compact:
        return 0.0
    inside = sum(len(m.group(1)) for m in LINK_RE.finditer(text))
    return inside / len(compact)


def _heading_is_indexable(heading: str) -> bool:
    if not heading:
        return True
    return heading.split(" > ")[-1].strip() not in SKIP_HEADINGS


def chunks_for(note: Note, target: int = 600) -> List[Chunk]:
    out: List[Chunk] = []
    for heading, start, text in segments(note.body, note.body_start):
        if not _heading_is_indexable(heading):
            continue
        for line, chunk_text in _pack(_paragraphs(text, start), target):
            clean = chunk_text.strip()
            if not clean:
                continue
            if _link_ratio(clean) > 0.5:  # 纯链接列表，检索价值低
                continue
            out.append(
                Chunk(
                    rel=note.rel,
                    stem=note.stem,
                    title=note.title,
                    heading=heading,
                    line=line,
                    text=clean,
                    aliases=note.aliases,
                    type=note.type,
                )
            )
    return out


def extract_links(text: str) -> List[str]:
    # Obsidian 不会把代码块/行内代码里的 [[...]] 当链接
    text = CODE_FENCE_RE.sub(" ", text)
    text = INLINE_CODE_RE.sub(" ", text)
    out: List[str] = []
    for m in LINK_RE.finditer(text):
        raw = m.group(1)
        target = raw.split("|", 1)[0].split("#", 1)[0].strip().rstrip("\\").strip()
        if target:
            out.append(target)
    for m in MD_LINK_RE.finditer(text):
        target = m.group(1).strip()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        out.append(target)
    return out


def link_key(name: str) -> str:
    """wikilink 目标归一化：去路径、去 .md、小写。"""
    name = str(name).strip().replace("\\", "/")
    if name.endswith(".md"):
        name = name[:-3]
    name = name.split("/")[-1].strip()
    return name.lower()


def name_map(notes: List[Note]) -> Dict[str, str]:
    """key -> rel，包含文件名、title、aliases，方便 <笔记名> 与别名都能解析。"""
    mapping: Dict[str, str] = {}
    for note in notes:
        for candidate in [note.stem, note.title, *note.aliases]:
            key = link_key(candidate)
            if key and key not in mapping:
                mapping[key] = note.rel
    return mapping


def file_map(vault: Path) -> Dict[str, str]:
    """附件：basename(小写) -> rel，用于判断 [[xxx.pdf]] 是否有效。"""
    mapping: Dict[str, str] = {}
    for path in vault.rglob("*"):
        if path.is_file() and path.suffix.lower() in MEDIA_EXT:
            try:
                mapping.setdefault(path.name.lower(), path.relative_to(vault).as_posix())
            except ValueError:
                continue
    return mapping
