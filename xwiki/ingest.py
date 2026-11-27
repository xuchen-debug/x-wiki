"""把外部资料变成笔记：DOI → 文献笔记；PDF → 摘录草稿。"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import frontmatter
from .config import Ctx

CROSSREF = "https://api.crossref.org/works/"
UA = "xwiki/0.1 (personal research wiki; mailto:noreply@example.com)"


def _get(url: str, timeout: int = 20) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise SystemExit("Crossref 返回 %s：%s" % (exc.code, url))
    except urllib.error.URLError as exc:
        raise SystemExit("连不上 Crossref（%s），检查网络或代理。" % getattr(exc, "reason", exc))


def _clean_abstract(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"^(Abstract|ABSTRACT)[:\s]*", "", text).strip()


def fetch_doi(doi: str) -> Dict[str, Any]:
    doi = doi.strip().replace("https://doi.org/", "").replace("http://dx.doi.org/", "").replace("doi:", "")
    data = _get(CROSSREF + urllib.parse.quote(doi))
    msg = data.get("message") or {}

    def first(key: str) -> str:
        value = msg.get(key) or []
        return str(value[0]) if isinstance(value, list) and value else str(value or "")

    authors: List[str] = []
    for person in msg.get("author") or []:
        family = person.get("family") or person.get("name") or ""
        given = person.get("given") or ""
        name = (family + " " + given).strip()
        if name:
            authors.append(name)

    year = ""
    for key in ("published", "issued", "published-print", "published-online", "created"):
        parts = (msg.get(key) or {}).get("date-parts") or []
        if parts and parts[0] and parts[0][0]:
            year = str(parts[0][0])
            break

    return {
        "doi": doi,
        "title": re.sub(r"\s+", " ", first("title")).strip(),
        "authors": authors,
        "year": year,
        "journal": first("container-title"),
        "volume": msg.get("volume") or "",
        "issue": msg.get("issue") or "",
        "pages": msg.get("page") or "",
        "abstract": _clean_abstract(msg.get("abstract") or ""),
        "url": msg.get("URL") or ("https://doi.org/" + doi),
        "type": msg.get("type") or "journal-article",
    }


def _slug_title(title: str, words: int = 4) -> str:
    ascii_words = re.findall(r"[A-Za-z][A-Za-z0-9\-]+", title)
    if len(ascii_words) >= 2:
        return "-".join(w.lower() for w in ascii_words[:words])
    cjk = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", title)
    return cjk[:10] or "untitled"


def note_filename(meta: Dict[str, Any]) -> str:
    first = (meta.get("authors") or ["Anon"])[0]
    family = first.split(" ")[0] if first else "Anon"
    family = re.sub(r"[^A-Za-z0-9\-]", "", family) or "Anon"
    year = meta.get("year") or "nd"
    return "%s%s-%s" % (family, year, _slug_title(str(meta.get("title") or "")))


def create_literature_note(ctx: Ctx, meta: Dict[str, Any], tags: Optional[List[str]] = None) -> Path:
    folder = ctx.vault_dir / "70-Literature"
    folder.mkdir(parents=True, exist_ok=True)
    name = note_filename(meta)
    path = folder / (name + ".md")
    index = 1
    while path.exists():
        path = folder / ("%s-%d.md" % (name, index))
        index += 1

    fm = {
        "type": "literature",
        "title": meta.get("title", ""),
        "authors": meta.get("authors", []),
        "year": meta.get("year", ""),
        "journal": meta.get("journal", ""),
        "doi": meta.get("doi", ""),
        "url": meta.get("url", ""),
        "tags": ["literature"] + list(tags or []),
        "status": "abstract-only",
        "added": time.strftime("%Y-%m-%d"),
    }

    abstract = meta.get("abstract") or "_（Crossref 没有摘要，需要手动补或读原文）_"
    body = f"""# {meta.get('title', '')}

> [!info] 元数据
> 作者：{'; '.join(meta.get('authors') or []) or '—'}
> 期刊：{meta.get('journal') or '—'} · {meta.get('year') or '—'}
> DOI：{meta.get('doi') or '—'}
> 链接：{meta.get('url') or '—'}

## 摘要（原文）

{abstract}

## 一句话结论

> [!todo] 补一句你自己的话：这篇到底证明了什么

## 研究问题

## 材料与方法

## 主要结果

## 与我的课题关系

## 局限 / 可质疑处

## 可引用的点

## 关联

- 相关害虫：
- 相关药剂 / 天敌：
- 同类文献：
"""
    path.write_text(frontmatter.dump(fm) + "\n" + body, encoding="utf-8")
    return path


def pdf_to_note(ctx: Ctx, pdf_path: Path, max_pages: int = 12) -> Path:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        raise SystemExit(
            "读 PDF 需要 pypdf：\n  python3 -m pip install --user pypdf\n"
            "（双栏论文的自动提取质量一般，建议只当摘录用，结论仍要自己读）"
        )

    if not pdf_path.is_file():
        raise SystemExit("找不到文件：%s" % pdf_path)

    reader = PdfReader(str(pdf_path))
    texts = []
    for page in reader.pages[:max_pages]:
        try:
            texts.append(page.extract_text() or "")
        except Exception:
            continue
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(texts)).strip()
    if not text:
        raise SystemExit("没提取到文字，可能是扫描版 PDF。")

    folder = ctx.vault_dir / "00-Inbox"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (pdf_path.stem + ".md")
    index = 1
    while path.exists():
        path = folder / ("%s-%d.md" % (pdf_path.stem, index))
        index += 1

    fm = {
        "type": "literature",
        "title": pdf_path.stem,
        "tags": ["literature", "pdf-extract"],
        "status": "raw",
        "added": time.strftime("%Y-%m-%d"),
        "source_file": str(pdf_path),
    }
    body = "\n".join(
        [
            "# %s" % pdf_path.stem,
            "",
            "> [!todo] 待整理",
            "> 1. 用 `## 一句话结论` 概括；2. 抓方法/结果/与课题关系；3. 补 frontmatter 的 authors/year/doi。",
            "",
            "## 原文摘录（自动提取，需校对）",
            "",
            "```text",
            text[:20000],
            "```",
            "",
        ]
    )
    path.write_text(frontmatter.dump(fm) + "\n" + body, encoding="utf-8")
    return path
