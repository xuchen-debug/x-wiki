"""极简 Markdown → HTML 渲染器。

只覆盖 Obsidian 笔记里实际用到的语法，零依赖：

- 标题 / 段落 / 列表（可嵌套、任务项）/ 表格 / 引用 / 代码块
- Obsidian callout（``> [!todo] ...``）
- ``[[笔记]]`` / ``[[笔记|别名]]`` / ``[[笔记#小节]]`` 链接
- 粗体、斜体、行内代码、删除线、高亮、图片、外链

渲染时会转义所有原文，只有本模块生成的 HTML 才会进入页面。
"""
from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
LIST_RE = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)\s*([\w+-]*)\s*$")
HR_RE = re.compile(r"^\s{0,3}((\*\s*){3,}|(-\s*){3,}|(_\s*){3,})$")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")
CALLOUT_RE = re.compile(r"^\[!(\w+)\]([+-]?)\s*(.*)$")
TASK_RE = re.compile(r"^\[([ xX])\]\s+(.*)$")
WIKILINK_RE = re.compile(r"!?\[\[([^\]\n]{1,300})\]\]")
EMBED_RE = re.compile(r"!\[\[([^\]\n]{1,300})\]\]")
MD_IMAGE_RE = re.compile(r"!\[([^\]\n]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
ITALIC_RE = re.compile(r"(?<![\*\w])\*([^*\n]+)\*(?![\*\w])")
STRIKE_RE = re.compile(r"~~([^~\n]+)~~")
MARK_RE = re.compile(r"==([^=\n]+)==")
INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")

CALLOUT_META: Dict[str, Tuple[str, str]] = {
    # kind: (css 类名, 图标)
    "abstract": ("abstract", "◆"),
    "summary": ("abstract", "◆"),
    "tldr": ("abstract", "◆"),
    "todo": ("todo", "☐"),
    "warning": ("warning", "▲"),
    "caution": ("warning", "▲"),
    "danger": ("danger", "✕"),
    "error": ("danger", "✕"),
    "question": ("question", "?"),
    "help": ("question", "?"),
    "info": ("info", "i"),
    "tip": ("tip", "✦"),
    "hint": ("tip", "✦"),
    "important": ("tip", "✦"),
    "note": ("info", "i"),
    "example": ("example", "▸"),
    "quote": ("quote", "“"),
    "success": ("tip", "✓"),
    "failure": ("danger", "✕"),
}

MediaResolver = Callable[[str], Optional[str]]
LinkResolver = Callable[[str], Optional[str]]


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def attr(text: str) -> str:
    return html.escape(text, quote=True)


def sec_id(heading_path: str) -> str:
    """由标题路径生成稳定锚点，建索引和渲染共用。"""
    digest = hashlib.sha1(heading_path.encode("utf-8")).hexdigest()[:8]
    return "s-" + digest


def sanitize_url(url: str) -> str:
    value = html.unescape(url or "").strip()
    if not value or any(ch in value for ch in '<>"\'`\n\r\t'):
        return "#"
    low = value.lower()
    if low.startswith(("http://", "https://", "mailto:", "#", "/", "./", "../")):
        return value
    if re.match(r"^[\w./-]+$", value):  # 相对路径
        return value
    return "#"


def strip_markdown(text: str, limit: int = 0) -> str:
    """把 Markdown 压成纯文本，用于摘要与搜索提示。"""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"!\[\[[^\]]+\]\]", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[\[([^\]|#]+)(?:#[^\]|]*)?\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.M)
    text = re.sub(r"\[!\w+\][+-]?", " ", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", text, flags=re.M)
    text = re.sub(r"[*_~=`|]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


@dataclass
class Rendered:
    html: str
    toc: List[Dict[str, object]] = field(default_factory=list)
    title: str = ""


class MarkdownRenderer:
    def __init__(
        self,
        link_resolver: Optional[LinkResolver] = None,
        media_resolver: Optional[MediaResolver] = None,
    ):
        self.link_resolver = link_resolver or (lambda _target: None)
        self.media_resolver = media_resolver or (lambda _target: None)
        self.toc: List[Dict[str, object]] = []
        self._heading_stack: List[Tuple[int, str]] = []
        self._skip_title = False

    # ---------- 对外 ----------
    def render(self, body: str, title: str = "") -> Rendered:
        self.toc = []
        self._heading_stack = []
        self._skip_title = False
        lines = body.splitlines()
        while lines and not lines[0].strip():
            lines = lines[1:]
        # Obsidian 笔记习惯用第一行 H1 重复标题，页面模板已经显示标题。
        # 注意：H1 仍要进标题栈，这样锚点和索引里的 "标题 > 小节" 路径一致。
        if lines and title:
            first = HEADING_RE.match(lines[0])
            if first and len(first.group(1)) == 1:
                self._skip_title = True
        html_text = self._blocks(lines)
        return Rendered(html=html_text, toc=self.toc, title=title)

    # ---------- 行内 ----------
    def inline(self, text: str) -> str:
        if not text:
            return ""
        parts = INLINE_CODE_RE.split(text)
        out: List[str] = []
        for i, part in enumerate(parts):
            if i % 2 == 1:  # 行内代码
                out.append("<code>%s</code>" % esc(part))
            else:
                out.append(self._inline_markup(esc(part)))
        return "".join(out)

    def _inline_markup(self, text: str) -> str:
        text = MD_IMAGE_RE.sub(self._image_md, text)
        text = EMBED_RE.sub(self._image_embed, text)
        text = WIKILINK_RE.sub(self._wikilink, text)
        text = MD_LINK_RE.sub(self._md_link, text)
        text = BOLD_RE.sub(r"<strong>\1</strong>", text)
        text = ITALIC_RE.sub(r"<em>\1</em>", text)
        text = STRIKE_RE.sub(r"<del>\1</del>", text)
        text = MARK_RE.sub(r"<mark>\1</mark>", text)
        text = text.replace("\n", "<br>\n")
        return text

    def _wikilink(self, match: "re.Match[str]") -> str:
        raw = match.group(1)
        target, label = (raw.split("|", 1) + [None])[:2] if "|" in raw else (raw, None)
        target = target.strip()
        note_part, _, heading = target.partition("#")
        note_part = note_part.strip().rstrip("\\").strip()
        href = self.link_resolver(target)
        if not label:
            if note_part:
                label = note_part.split("/")[-1]
            else:
                label = heading or target
        if not href:
            return '<span class="broken-link" title="网站未收录这篇笔记">%s</span>' % label
        return '<a class="wikilink" href="%s">%s</a>' % (attr(href), label)

    def _md_link(self, match: "re.Match[str]") -> str:
        label, url = match.group(1), match.group(2)
        href = sanitize_url(url)
        external = href.startswith(("http://", "https://"))
        extra = ' target="_blank" rel="noopener noreferrer"' if external else ""
        return '<a href="%s"%s>%s</a>' % (attr(href), extra, label)

    def _image_md(self, match: "re.Match[str]") -> str:
        alt, src = match.group(1), match.group(2)
        href = self.media_resolver(src)
        if not href:
            return '<span class="missing-media">[图片：%s]</span>' % (alt or src)
        return '<img src="%s" alt="%s" loading="lazy">' % (attr(href), attr(alt))

    def _image_embed(self, match: "re.Match[str]") -> str:
        target = match.group(1).split("|", 1)[0].strip()
        href = self.media_resolver(target)
        if not href:
            return '<span class="missing-media">[附件：%s]</span>' % esc(target)
        low = target.lower()
        if low.endswith((".mp4", ".mov", ".webm")):
            return '<video src="%s" controls preload="metadata"></video>' % attr(href)
        if low.endswith(".pdf"):
            return '<a class="attachment" href="%s" target="_blank" rel="noopener">%s</a>' % (
                attr(href),
                esc(target),
            )
        return '<img src="%s" alt="%s" loading="lazy">' % (attr(href), attr(target))

    # ---------- 块级 ----------
    def _blocks(self, lines: List[str]) -> str:
        out: List[str] = []
        i = 0
        n = len(lines)
        while i < n:
            line = lines[i]
            if not line.strip():
                i += 1
                continue

            fence = FENCE_RE.match(line)
            if fence:
                i = self._code_block(lines, i, out)
                continue

            heading = HEADING_RE.match(line)
            if heading:
                self._heading(heading, out)
                i += 1
                continue

            if HR_RE.match(line):
                out.append("<hr>")
                i += 1
                continue

            if line.lstrip().startswith(">"):
                i = self._blockquote(lines, i, out)
                continue

            if self._is_table_start(lines, i):
                i = self._table(lines, i, out)
                continue

            if LIST_RE.match(line):
                i = self._list(lines, i, out)
                continue

            i = self._paragraph(lines, i, out)
        return "\n".join(out)

    def _heading(self, match: "re.Match[str]", out: List[str]) -> None:
        level = len(match.group(1))
        raw = match.group(2).strip()
        text = self._plain_inline(raw)
        while self._heading_stack and self._heading_stack[-1][0] >= level:
            self._heading_stack.pop()
        self._heading_stack.append((level, text))
        path = " > ".join(t for _, t in self._heading_stack)
        anchor = sec_id(path)
        if level == 1 and len(self._heading_stack) == 1 and self._skip_title:
            return  # 页面模板已经显示标题
        if level >= 2:
            self.toc.append({"level": level, "text": text, "id": anchor})
        out.append(
            '<h%d id="%s">%s<a class="anchor" href="#%s" aria-label="链接到本节">#</a></h%d>'
            % (level, anchor, self.inline(raw), anchor, level)
        )

    def _plain_inline(self, text: str) -> str:
        text = re.sub(r"[*_~=`]", "", text)
        text = re.sub(r"!?\[\[([^\]|#]+)(?:#[^\]|]*)?\|([^\]]+)\]\]", r"\2", text)
        text = re.sub(r"!?\[\[([^\]]+)\]\]", r"\1", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
        return text.strip()

    def _code_block(self, lines: List[str], i: int, out: List[str]) -> int:
        fence = FENCE_RE.match(lines[i])
        marker = fence.group(1) if fence else "```"
        lang = (fence.group(2) if fence else "").lower()
        body: List[str] = []
        i += 1
        while i < len(lines) and not lines[i].strip().startswith(marker):
            body.append(lines[i])
            i += 1
        i += 1  # 跳过结束围栏
        if lang in ("dataview", "dataviewjs", "query"):
            out.append(
                '<div class="callout callout-info"><div class="callout-title">'
                '<span class="callout-icon">i</span>Dataview 查询</div>'
                '<div class="callout-body"><p class="muted">这类查询只在 Obsidian 里执行，网页版不渲染结果。</p>'
                "<pre><code>%s</code></pre></div></div>" % esc("\n".join(body))
            )
        else:
            cls = ' class="language-%s"' % esc(lang) if lang else ""
            out.append("<pre><code%s>%s</code></pre>" % (cls, esc("\n".join(body))))
        return i

    def _blockquote(self, lines: List[str], i: int, out: List[str]) -> int:
        quoted: List[str] = []
        while i < len(lines) and (lines[i].lstrip().startswith(">") or not lines[i].strip()):
            if not lines[i].strip():
                # 引用中的空行：后面还是引用就保留
                if i + 1 < len(lines) and lines[i + 1].lstrip().startswith(">"):
                    quoted.append("")
                    i += 1
                    continue
                break
            stripped = re.sub(r"^\s*>\s?", "", lines[i], count=1)
            quoted.append(stripped)
            i += 1

        first = quoted[0] if quoted else ""
        callout = CALLOUT_RE.match(first)
        if callout:
            kind = callout.group(1).lower()
            css, icon = CALLOUT_META.get(kind, ("info", "i"))
            title = callout.group(3).strip()
            body_lines = quoted[1:]
            body_html = self._blocks(body_lines) if body_lines else ""
            title_html = (
                '<div class="callout-title"><span class="callout-icon">%s</span>%s</div>'
                % (esc(icon), self.inline(title) if title else "")
            )
            out.append(
                '<div class="callout callout-%s">%s%s</div>'
                % (css, title_html, body_html)
            )
        else:
            out.append("<blockquote>%s</blockquote>" % self._blocks(quoted))
        return i

    # ---------- 表格 ----------
    def _is_table_start(self, lines: List[str], i: int) -> bool:
        if i + 1 >= len(lines) or "|" not in lines[i]:
            return False
        return bool(TABLE_SEP_RE.match(lines[i + 1]))

    def _split_row(self, line: str) -> List[str]:
        line = line.strip()
        if line.startswith("|"):
            line = line[1:]
        if line.endswith("|") and not line.endswith("\\|"):
            line = line[:-1]
        cells: List[str] = []
        buf: List[str] = []
        depth = 0
        i = 0
        while i < len(line):
            if line.startswith("[[", i):
                depth += 1
                buf.append("[[")
                i += 2
                continue
            if line.startswith("]]", i) and depth:
                depth -= 1
                buf.append("]]")
                i += 2
                continue
            char = line[i]
            if char == "|" and depth == 0:
                cells.append("".join(buf).strip())
                buf = []
            else:
                buf.append(char)
            i += 1
        cells.append("".join(buf).strip())
        return cells

    def _table(self, lines: List[str], i: int, out: List[str]) -> int:
        header = self._split_row(lines[i])
        aligns: List[str] = []
        for cell in self._split_row(lines[i + 1]):
            cell = cell.strip()
            if cell.startswith(":") and cell.endswith(":"):
                aligns.append("center")
            elif cell.endswith(":"):
                aligns.append("right")
            else:
                aligns.append("")
        i += 2
        rows: List[List[str]] = []
        while i < len(lines) and lines[i].strip() and "|" in lines[i]:
            rows.append(self._split_row(lines[i]))
            i += 1

        def cell_html(tag: str, text: str, index: int) -> str:
            align = aligns[index] if index < len(aligns) else ""
            style = ' style="text-align:%s"' % align if align else ""
            return "<%s%s>%s</%s>" % (tag, style, self.inline(text), tag)

        head = "".join(cell_html("th", c, j) for j, c in enumerate(header))
        body = []
        for row in rows:
            cells = row + [""] * max(0, len(header) - len(row))
            body.append(
                "<tr>%s</tr>"
                % "".join(cell_html("td", c, j) for j, c in enumerate(cells[: len(header)]))
            )
        out.append(
            '<div class="table-wrap"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>'
            % (head, "".join(body))
        )
        return i

    # ---------- 列表 ----------
    def _list(self, lines: List[str], i: int, out: List[str]) -> int:
        items: List[Tuple[int, bool, str]] = []
        last = i
        while last < len(lines):
            line = lines[last]
            match = LIST_RE.match(line)
            if match:
                indent = len(match.group(1).replace("\t", "    "))
                ordered = match.group(2)[0].isdigit()
                items.append((indent, ordered, match.group(3).rstrip()))
                last += 1
                continue
            if not line.strip():
                # 空行后如果还是列表，算松散列表的一部分
                nxt = last + 1
                if nxt < len(lines) and LIST_RE.match(lines[nxt]):
                    last = nxt
                    continue
                break
            if line.startswith((" ", "\t")) and items:
                indent, ordered, content = items[-1]
                items[-1] = (indent, ordered, content + "\n" + line.strip())
                last += 1
                continue
            break

        tree: List[Dict[str, object]] = []
        stack: List[Tuple[int, List[Dict[str, object]]]] = [(-1, tree)]
        for indent, ordered, content in items:
            while len(stack) > 1 and indent <= stack[-1][0]:
                stack.pop()
            node: Dict[str, object] = {"content": content, "children": [], "ordered": ordered}
            stack[-1][1].append(node)  # type: ignore[union-attr]
            stack.append((indent, node["children"]))  # type: ignore[arg-type]
        out.append(self._list_html(tree))
        return last

    def _list_html(self, nodes: List[Dict[str, object]]) -> str:
        if not nodes:
            return ""
        ordered = bool(nodes[0].get("ordered"))
        tag = "ol" if ordered else "ul"
        parts = ["<%s>" % tag]
        for node in nodes:
            content = str(node.get("content") or "")
            task = TASK_RE.match(content)
            if task:
                checked = task.group(1).lower() == "x"
                content = task.group(2)
                cls = ' class="task"'
                check = (
                    '<input type="checkbox" disabled%s> '
                    % (" checked" if checked else "")
                )
                inner = check + self.inline(content)
            else:
                cls = ""
                inner = self.inline(content)
            children = node.get("children") or []
            child_html = self._list_html(children) if children else ""  # type: ignore[arg-type]
            parts.append("<li%s>%s%s</li>" % (cls, inner, child_html))
        parts.append("</%s>" % tag)
        return "".join(parts)

    # ---------- 段落 ----------
    def _paragraph(self, lines: List[str], i: int, out: List[str]) -> int:
        buf: List[str] = []
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                break
            if buf and (
                FENCE_RE.match(line)
                or HEADING_RE.match(line)
                or HR_RE.match(line)
                or line.lstrip().startswith(">")
                or LIST_RE.match(line)
                or self._is_table_start(lines, i)
            ):
                break
            buf.append(line)
            i += 1
        if buf:
            out.append("<p>%s</p>" % self.inline("\n".join(buf).strip()))
        return i


def render(body: str, title: str = "") -> Rendered:
    return MarkdownRenderer().render(body, title)
