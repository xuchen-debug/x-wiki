"""把 vault 生成一个可发布的静态网站。

产物（默认 ``site/``）::

    site/
    ├── index.html            首页：搜索 + 分类浏览 + 问答
    ├── notes/<笔记>.html      每篇笔记一页，[[链接]] 已解析
    ├── assets/               style.css / app.js / favicon.svg
    ├── media/                笔记里引用到的图片、PDF
    ├── search-index.json     客户端 BM25 用的索引（与 CLI 同款分词）
    ├── notes.json            笔记元数据（标题、类型、别名、链接）
    └── .build.json           构建标记，供 serve --watch 判断是否需要重建

只依赖标准库；问答按钮只有在 ``ask_api`` 非空时才启用（由 ``xwiki serve`` 提供）。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import markdown, vault
from .bm25 import BM25Index
from .config import Ctx
from .markdown import attr, esc, sec_id, strip_markdown

TYPE_ORDER = [
    "moc", "pest", "beneficial", "chemical", "method",
    "concept", "literature", "qa", "labnote", "meta", "note",
]
TYPE_LABEL = {
    "moc": "内容地图",
    "pest": "害虫",
    "beneficial": "天敌",
    "chemical": "药剂",
    "method": "方法",
    "concept": "概念",
    "literature": "文献",
    "qa": "问答存档",
    "labnote": "试验记录",
    "meta": "说明",
    "note": "其他",
}
TYPE_ICON = {
    "moc": "图", "pest": "虫", "beneficial": "敌", "chemical": "药",
    "method": "法", "concept": "念", "literature": "文", "qa": "问", "labnote": "记", "meta": "说",
}
STATUS_LABEL = {
    "stub": "占位",
    "draft": "草稿",
    "reviewed": "已校",
    "example": "示例",
    "abstract-only": "仅摘要",
}
FIELD_LABEL = {
    "scientific_name": "学名",
    "order": "目",
    "family": "科",
    "crops": "寄主",
    "english_name": "英文名",
    "cas": "CAS",
    "irac_group": "IRAC 组",
    "mode_of_action": "作用机理",
    "category": "类别",
    "doi": "DOI",
    "journal": "期刊",
    "year": "年份",
    "authors": "作者",
    "question": "问题",
    "asked": "提问时间",
    "model": "模型",
}
FIELD_ORDER = list(FIELD_LABEL)
SKIP_META = {
    "type", "title", "tags", "status", "updated", "sources", "aliases",
    "alias", "searchable", "created", "cssclass", "publish",
}
SENSITIVE_PREFIXES = ("80-Experiments/", "00-Inbox/")
ASSET_NAMES = ("style.css", "app.js", "favicon.svg")

_ASSET_VERSION: Optional[str] = None


def _asset_version() -> str:
    """内容哈希，给 CSS/JS 加 ?v=，避免浏览器拿旧缓存。"""
    global _ASSET_VERSION
    if _ASSET_VERSION is None:
        digest = hashlib.sha1()
        for name in ASSET_NAMES:
            try:
                digest.update((_assets_dir() / name).read_bytes())
            except OSError:
                pass
        _ASSET_VERSION = digest.hexdigest()[:8]
    return _ASSET_VERSION


# ---------------------------------------------------------------- 数据


@dataclass
class SiteNote:
    note: vault.Note
    url: str                 # 相对站点根：notes/xxx.html（已 percent-encode）
    anchors: Dict[str, str]  # 小写标题路径 / 末级标题 -> 锚点
    summary: str


def _uniq_urls(notes: List[vault.Note]) -> Dict[str, str]:
    used: Dict[str, str] = {}
    urls: Dict[str, str] = {}
    for note in notes:
        stem = re.sub(r'[\\/:*?"<>|]', "-", note.stem).strip() or "note"
        candidate = stem
        while candidate.lower() in used and used[candidate.lower()] != note.rel:
            suffix = hashlib.sha1(note.rel.encode("utf-8")).hexdigest()[:4]
            candidate = "%s-%s" % (stem, suffix)
        used[candidate.lower()] = note.rel
        urls[note.rel] = "notes/%s.html" % urllib.parse.quote(candidate)
    return urls


def _anchors(note: vault.Note) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for path, _start, _text in vault.segments(note.body, note.body_start):
        if not path:
            continue
        anchor = sec_id(path)
        out[path.lower()] = anchor
        out.setdefault(path.split(" > ")[-1].lower(), anchor)
    return out


def _summary(note: vault.Note, limit: int = 110) -> str:
    abstract = re.search(
        r"^\s*>\s*\[!abstract\][^\n]*\n((?:\s*>.*\n?)+)", note.body, re.M
    )
    if abstract:
        block = re.sub(r"^\s*>\s?", "", abstract.group(1), flags=re.M)
        text = strip_markdown(block)
        if text:
            return text[:limit].rstrip() + ("…" if len(text) > limit else "")
    for para in re.split(r"\n\s*\n", note.body):
        if para.lstrip().startswith(("|", "#", "```", "> [!")):
            continue
        text = strip_markdown(para)
        if len(text) >= 16:
            return text[:limit].rstrip() + ("…" if len(text) > limit else "")
    return ""


def _subtitle(note: vault.Note) -> str:
    for key in ("scientific_name", "english_name"):
        value = note.meta.get(key)
        if value:
            return str(value)
    aliases = note.aliases
    return aliases[0] if aliases else ""


def _as_text(value: object) -> str:
    if isinstance(value, (list, tuple)):
        return "、".join(str(v) for v in value if str(v).strip())
    return str(value)


class Linker:
    """把 wikilink 目标解析成站内 URL。"""

    def __init__(self, urls: Dict[str, str], anchors: Dict[str, Dict[str, str]]):
        self.urls = urls
        self.anchors = anchors
        self.names: Dict[str, str] = {}

    def add_notes(self, notes: List[vault.Note]) -> None:
        for note in notes:
            for candidate in [note.stem, note.title, *note.aliases]:
                key = vault.link_key(candidate)
                if key:
                    self.names.setdefault(key, note.rel)

    def __call__(self, target: str, current_rel: str = "") -> Optional[str]:
        note_part, _, heading = str(target).partition("#")
        note_part = note_part.strip()
        heading = heading.strip()
        if not note_part:
            rel = current_rel
        else:
            key = vault.link_key(note_part)
            rel = self.names.get(key, "")
            if not rel and key.endswith(".md"):
                rel = self.names.get(key[:-3], "")
            if not rel:
                return None
        url = self.urls.get(rel)
        if not url:
            return None
        if heading:
            anchor = self.anchors.get(rel, {}).get(heading.lower())
            if anchor:
                return url + "#" + anchor
        return url


# ---------------------------------------------------------------- 资产


def _assets_dir() -> Path:
    return Path(__file__).resolve().parent / "webassets"


def _clean_notes_dir(out: Path) -> None:
    notes_dir = out / "notes"
    if notes_dir.is_dir():
        shutil.rmtree(notes_dir)
    notes_dir.mkdir(parents=True, exist_ok=True)


def _guard_out_dir(ctx: Ctx, out: Path) -> None:
    out = out.resolve()
    if out == Path("/") or out == Path.home():
        raise SystemExit("拒绝写入 %s：请换一个输出目录" % out)
    if out == ctx.root or out == ctx.vault_dir or out in ctx.vault_dir.parents:
        raise SystemExit("输出目录不能是知识库根目录或 vault 本身：%s" % out)


def _copy_assets(out: Path) -> None:
    src = _assets_dir()
    dest = out / "assets"
    dest.mkdir(parents=True, exist_ok=True)
    for name in ASSET_NAMES:
        source = src / name
        if not source.is_file():
            raise SystemExit("缺少站点资源：%s" % source)
        shutil.copyfile(source, dest / name)


# ---------------------------------------------------------------- 页面


def _chips(note: vault.Note) -> str:
    parts = ['<span class="chip chip-type">%s</span>' % esc(TYPE_LABEL.get(note.type, note.type))]
    status = note.status
    if status:
        parts.append(
            '<span class="chip chip-status status-%s">%s</span>'
            % (esc(re.sub(r"[^a-z-]", "", status.lower()) or "unknown"),
               esc(STATUS_LABEL.get(status, status)))
        )
    for tag in note.tags[:5]:
        parts.append('<span class="chip">#%s</span>' % esc(tag))
    return "".join(parts)


def _facts(note: vault.Note, renderer: markdown.MarkdownRenderer) -> str:
    rows: List[str] = []
    for key in FIELD_ORDER:
        if key not in note.meta or not _as_text(note.meta[key]).strip():
            continue
        value = _as_text(note.meta[key])
        if key == "scientific_name":
            value_html = "<em>%s</em>" % esc(value)
        elif key == "question":
            value_html = esc(value)
        else:
            value_html = renderer.inline(value)
        rows.append("<div><dt>%s</dt><dd>%s</dd></div>" % (esc(FIELD_LABEL[key]), value_html))
    sources = note.meta.get("sources")
    if isinstance(sources, str):
        sources = [sources]
    if sources:
        links = [renderer.inline(str(s)) for s in sources if str(s).strip()]
        if links:
            rows.append('<div><dt>来源</dt><dd>%s</dd></div>' % " · ".join(links))
    if not rows:
        return ""
    return '<dl class="facts">%s</dl>' % "".join(rows)


def _toc_html(toc: List[Dict[str, object]]) -> str:
    if not toc:
        return ""
    items = []
    for entry in toc:
        level = int(entry["level"])
        if level > 4:
            continue
        items.append(
            '<li class="toc-l%d"><a href="#%s">%s</a></li>'
            % (level, attr(str(entry["id"])), esc(str(entry["text"])))
        )
    if not items:
        return ""
    return (
        '<nav class="side-block toc" aria-label="本页目录"><h2>本页目录</h2>'
        "<ul>%s</ul></nav>" % "".join(items)
    )


def _backlinks_html(items: List[SiteNote], base: str = "") -> str:
    if not items:
        return ""
    links = "".join(
        '<li><a href="%s%s">%s</a><span class="bl-sub">%s</span></li>'
        % (
            base,
            attr(item.url),
            esc(item.note.title),
            esc(TYPE_LABEL.get(item.note.type, item.note.type)),
        )
        for item in items
    )
    return (
        '<section class="side-block backlinks"><h2>链接到这篇的笔记</h2>'
        "<ul>%s</ul></section>" % links
    )


def _layout(
    *,
    site_title: str,
    page_title: str,
    description: str,
    base: str,
    body: str,
    page_kind: str,
    config: Dict[str, object],
    noindex: bool = False,
) -> str:
    full_title = page_title if page_title == site_title else "%s · %s" % (page_title, site_title)
    config_json = json.dumps(config, ensure_ascii=False).replace("</", "<\\/")
    robots = '<meta name="robots" content="noindex">' if noindex else ""
    top_search = ""
    if page_kind == "note":
        top_search = (
            '<form class="topsearch" action="%sindex.html" method="get" role="search">'
            '<input type="search" name="q" placeholder="搜索笔记…" aria-label="搜索笔记">'
            "</form>" % base
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(full_title)}</title>
<meta name="description" content="{attr(description)}">
{robots}
<link rel="icon" href="{base}assets/favicon.svg?v={_asset_version()}">
<script>try{{var t=localStorage.getItem("xwiki-theme");if(t)document.documentElement.dataset.theme=t;}}catch(e){{}}</script>
<link rel="stylesheet" href="{base}assets/style.css?v={_asset_version()}">
</head>
<body data-page="{page_kind}" data-base="{attr(base)}">
<a class="skip" href="#main">跳到正文</a>
<header class="topbar">
  <a class="brand" href="{base}index.html">
    <span class="brand-mark">虫</span>
    <span class="brand-text">{esc(site_title)}</span>
  </a>
  {top_search}
  <nav class="topnav" aria-label="主导航">
    <a href="{base}index.html#browse">分类</a>
    <a href="{base}index.html#recent">最近更新</a>
  </nav>
  <button class="theme-toggle" type="button" title="切换深色 / 浅色" aria-label="切换深色 / 浅色">◐</button>
</header>
{body}
<footer class="site-foot">
  <p>{esc(site_title)} · 内容以 <code>vault/</code> 里的 Markdown 为准 · 由 xwiki 生成</p>
  <p class="muted">笔记链接、锚点、检索索引均在构建时生成；数字与结论请回到原文核对。</p>
</footer>
<script>window.XWIKI_CONFIG = {config_json};</script>
<script src="{base}assets/app.js?v={_asset_version()}" defer></script>
</body>
</html>
"""


def _note_card(item: SiteNote, base: str) -> str:
    note = item.note
    subtitle = _subtitle(note)
    status = ""
    if note.status in ("stub", "abstract-only"):
        status = '<span class="mini-status">%s</span>' % esc(STATUS_LABEL.get(note.status, note.status))
    sub = '<span class="note-sub">%s</span>' % esc(subtitle) if subtitle else ""
    summary = (
        '<p class="note-summary">%s</p>' % esc(item.summary) if item.summary else ""
    )
    return (
        '<li class="note-item"><a href="%s%s">'
        '<span class="note-title">%s%s</span>%s%s</a></li>'
        % (base, attr(item.url), esc(note.title), status, sub, summary)
    )


def _home(
    *,
    site_title: str,
    description: str,
    items: List[SiteNote],
    chunks: int,
    generated: str,
    ask_api: str,
    base: str = "",
) -> str:
    by_type: Dict[str, List[SiteNote]] = {}
    for item in items:
        by_type.setdefault(item.note.type, []).append(item)
    for group in by_type.values():
        group.sort(key=lambda it: it.note.title)

    mocs = by_type.get("moc", [])
    mocs.sort(key=lambda it: (0 if it.note.stem.startswith("00") else 1, it.note.title))

    sections: List[str] = []
    if mocs:
        cards = "".join(_note_card(item, base) for item in mocs)
        sections.append(
            '<section class="block" id="maps"><div class="block-head">'
            '<h2>内容地图</h2><p class="muted">不知道从哪看，就从这里进</p></div>'
            '<ul class="note-grid">%s</ul></section>' % cards
        )

    browse: List[str] = []
    for type_key in TYPE_ORDER:
        group = by_type.get(type_key)
        if not group:
            continue
        links = "".join(
            '<li><a href="%s%s">%s</a>%s</li>'
            % (
                base,
                attr(item.url),
                esc(item.note.title),
                '<span class="mini-status">占位</span>'
                if item.note.status == "stub"
                else "",
            )
            for item in group
        )
        browse.append(
            '<section class="type-block" id="type-%s">'
            '<h3><span class="type-icon">%s</span>%s<span class="count">%d</span></h3>'
            '<ul class="type-list">%s</ul></section>'
            % (
                esc(type_key),
                esc(TYPE_ICON.get(type_key, "·")),
                esc(TYPE_LABEL.get(type_key, type_key)),
                len(group),
                links,
            )
        )

    recent = sorted(items, key=lambda it: it.note.mtime, reverse=True)[:8]
    recent_html = "".join(
        '<li><a href="%s%s">%s</a><span class="meta">%s · %s</span></li>'
        % (
            base,
            attr(item.url),
            esc(item.note.title),
            esc(TYPE_LABEL.get(item.note.type, item.note.type)),
            esc(str(item.note.meta.get("updated") or time.strftime("%Y-%m-%d", time.localtime(item.note.mtime)))),
        )
        for item in recent
    )

    ask_enabled = bool(ask_api)
    ask_attr = "" if ask_enabled else " disabled"
    ask_hint = (
        "回答由模型根据库内笔记生成，不是文献结论；LC50、剂量等数字请回原文核对。"
        if ask_enabled
        else "问答需要在服务器上运行 xwiki serve（或部署带 API 的服务）。静态网站只有搜索。"
    )

    hero = f"""<main id="main" class="home">
<section class="hero">
  <p class="eyebrow">PERSONAL KNOWLEDGE BASE</p>
  <h1>{esc(site_title)}</h1>
  <p class="lede">{esc(description)}</p>
  <div class="searchbox" role="search">
    <span class="search-icon" aria-hidden="true">⌕</span>
    <input id="q" type="search" autocomplete="off" spellcheck="false"
           placeholder="搜索笔记：草地贪夜蛾、抗性倍数、浸叶法…" aria-label="搜索笔记">
    <button id="search-btn" type="button">搜索</button>
  </div>
  <div class="mode-tabs" role="tablist">
    <button class="tab active" data-tab="search" role="tab" aria-selected="true">搜索</button>
    <button class="tab" data-tab="ask" role="tab" aria-selected="false">问一句</button>
  </div>
  <p class="statline">{len(items)} 篇笔记 · {chunks} 个检索片段 · {esc(generated)} 更新</p>
</section>

<section id="results" class="results" hidden aria-live="polite"></section>

<section id="ask-panel" class="ask-panel" hidden>
  <form id="ask-form">
    <label for="ask-q">基于库内笔记回答，带出处</label>
    <textarea id="ask-q" rows="2" placeholder="例如：玉米心叶期防治草地贪夜蛾，用什么药、什么时候打？"{ask_attr}></textarea>
    <div class="ask-actions">
      <span class="hint">{esc(ask_hint)}</span>
      <button type="submit" class="primary"{ask_attr}>提问</button>
    </div>
  </form>
  <div id="ask-answer" class="ask-answer"></div>
</section>
"""

    browse_html = f"""<section class="block" id="browse">
  <div class="block-head"><h2>按类型浏览</h2><p class="muted">共 {len(items)} 篇</p></div>
  <div class="type-grid">{''.join(browse)}</div>
</section>
<section class="block" id="recent">
  <div class="block-head"><h2>最近更新</h2><p class="muted">按文件修改时间</p></div>
  <ul class="recent-list">{recent_html}</ul>
</section>"""

    body = hero + '<div class="home-lower">' + "".join(sections) + browse_html + "</div></main>"
    return _layout(
        site_title=site_title,
        page_title=site_title,
        description=description,
        base=base,
        body=body,
        page_kind="home",
        config={
            "base": base,
            "askApi": ask_api,
            "siteTitle": site_title,
        },
    )


def _note_page(
    *,
    item: SiteNote,
    site_title: str,
    base: str,
    body_html: str,
    toc: List[Dict[str, object]],
    facts: str,
    backlinks: List[SiteNote],
    noindex: bool,
) -> str:
    note = item.note
    type_label = TYPE_LABEL.get(note.type, note.type)
    subtitle = _subtitle(note)
    stub_notice = ""
    if note.status in ("stub", "abstract-only"):
        stub_notice = (
            '<div class="notice"><strong>这张卡片还没写完</strong>'
            "<span>status: %s。内容仅供定位，引用前请补文献。</span></div>"
            % esc(note.status)
        )
    breadcrumb = (
        '<nav class="crumbs" aria-label="面包屑"><a href="%sindex.html">首页</a>'
        '<span>/</span><a href="%sindex.html#type-%s">%s</a><span>/</span>'
        "<span>%s</span></nav>"
        % (base, base, esc(note.type), esc(type_label), esc(note.title))
    )
    sub_html = '<p class="note-subtitle">%s</p>' % esc(subtitle) if subtitle else ""
    aside = '<aside class="side">%s%s</aside>' % (
        _toc_html(toc),
        _backlinks_html(backlinks, base),
    )
    main = f"""{breadcrumb}
<article class="note">
  <header class="note-head">
    <h1>{esc(note.title)}</h1>
    {sub_html}
    <div class="chips">{_chips(note)}</div>
  </header>
  {stub_notice}
  {facts}
  <div class="note-body">
    {body_html}
  </div>
</article>
{aside}"""
    body = '<main id="main" class="note-layout">%s</main>' % main
    return _layout(
        site_title=site_title,
        page_title=note.title,
        description=item.summary or "%s · %s" % (type_label, note.title),
        base=base,
        body=body,
        page_kind="note",
        config={"base": base, "askApi": ""},
        noindex=noindex,
    )


# ---------------------------------------------------------------- 构建


class SiteBuilder:
    def __init__(
        self,
        ctx: Ctx,
        out_dir: Optional[Path] = None,
        *,
        ask_api: str = "",
        public: bool = False,
        include_unsearchable: bool = False,
        noindex: bool = False,
        quiet: bool = False,
    ):
        self.ctx = ctx
        self.out = Path(out_dir or (ctx.root / str(ctx.get("web.out_dir", "site")))).resolve()
        self.ask_api = (ask_api or "").rstrip("/")
        self.public = public
        self.include_unsearchable = include_unsearchable
        self.noindex = noindex
        self.quiet = quiet
        self.site_title = str(ctx.get("web.title", "昆虫学知识库") or "昆虫学知识库")
        self.description = str(
            ctx.get("web.description", "害虫防治与昆虫学笔记：可搜索、可追溯出处。")
        )
        self.media: Dict[str, str] = {}      # 目标 basename -> 源路径
        self.media_urls: Dict[str, str] = {}  # 源相对路径 -> 站内 URL
        self.file_map: Dict[str, str] = {}

    # ---------- 收集 ----------
    def _collect(self) -> Tuple[List[vault.Note], List[vault.Note]]:
        notes = vault.iter_notes(self.ctx, searchable_only=not self.include_unsearchable)
        skipped: List[vault.Note] = []
        kept: List[vault.Note] = []
        for note in notes:
            if self.public and note.rel.startswith(SENSITIVE_PREFIXES):
                skipped.append(note)
            else:
                kept.append(note)
        return kept, skipped

    def _warn_private(self, notes: List[vault.Note]) -> None:
        if self.public or self.quiet:
            return
        sensitive = [n.rel for n in notes if n.rel.startswith(SENSITIVE_PREFIXES)]
        if sensitive:
            print("注意：以下笔记会被发布（加 --public 可排除 80-Experiments/ 与 00-Inbox/）：")
            for rel in sensitive[:8]:
                print("  - %s" % rel)
            if len(sensitive) > 8:
                print("  … 还有 %d 篇" % (len(sensitive) - 8))

    # ---------- 媒体 ----------
    def _copy_media(self, note: vault.Note, target: str) -> Optional[str]:
        target = target.split("|", 1)[0].strip()
        if not target or target.startswith(("http://", "https://", "data:")):
            return target or None
        source: Optional[Path] = None
        rel_key = ""
        if target.lower() in self.file_map:
            rel_key = self.file_map[target.lower()]
            source = self.ctx.vault_dir / rel_key
        else:
            for candidate in (
                (note.path.parent / target).resolve(),
                (self.ctx.vault_dir / target).resolve(),
            ):
                try:
                    candidate.relative_to(self.ctx.vault_dir)
                except ValueError:
                    continue
                if candidate.is_file():
                    source = candidate
                    rel_key = candidate.relative_to(self.ctx.vault_dir).as_posix()
                    break
        if not source or not source.is_file():
            return None
        if rel_key in self.media_urls:
            return self.media_urls[rel_key]
        try:
            if source.stat().st_size > 50 * 1024 * 1024:
                return None
        except OSError:
            return None
        name = source.name
        stem, suffix = name.rsplit(".", 1) if "." in name else (name, "")
        candidate_name = name
        i = 1
        used = {key.lower() for key in self.media}
        while candidate_name.lower() in used:
            candidate_name = "%s-%d.%s" % (stem, i, suffix) if suffix else "%s-%d" % (stem, i)
            i += 1
        self.media[candidate_name] = str(source)
        url = "../media/%s" % urllib.parse.quote(candidate_name)
        self.media_urls[rel_key] = url
        return url

    def _write_media(self) -> None:
        if not self.media:
            return
        dest = self.out / "media"
        dest.mkdir(parents=True, exist_ok=True)
        for name, source in self.media.items():
            try:
                shutil.copyfile(Path(source), dest / name)
            except OSError:
                continue

    # ---------- 主流程 ----------
    def build(self) -> Dict[str, object]:
        started = time.time()
        _guard_out_dir(self.ctx, self.out)
        self.out.mkdir(parents=True, exist_ok=True)
        _clean_notes_dir(self.out)
        _copy_assets(self.out)

        notes, skipped = self._collect()
        self._warn_private(notes)
        self.file_map = vault.file_map(self.ctx.vault_dir)

        linker = Linker(_uniq_urls(notes), {})
        linker.add_notes(notes)

        items: List[SiteNote] = []
        for note in notes:
            anchors = _anchors(note)
            linker.anchors[note.rel] = anchors
            items.append(
                SiteNote(
                    note=note,
                    url=linker.urls[note.rel],
                    anchors=anchors,
                    summary=_summary(note),
                )
            )
        by_rel = {item.note.rel: item for item in items}

        # 反向链接（只统计进站笔记之间的链接）
        inbound: Dict[str, List[str]] = {item.note.rel: [] for item in items}
        for item in items:
            for target in vault.extract_links(item.note.body):
                key = vault.link_key(target)
                rel = linker.names.get(key)
                if rel and rel != item.note.rel:
                    inbound.setdefault(rel, []).append(item.note.rel)

        # 单篇页面
        for item in items:
            note = item.note
            def resolver(target, _rel=note.rel):
                href = linker(target, _rel)
                return "../" + href if href else None

            media = lambda target, _note=note: self._copy_media(_note, target)  # noqa: E731
            renderer = markdown.MarkdownRenderer(resolver, media)
            rendered = renderer.render(note.body, note.title)
            backlinks = [
                by_rel[rel]
                for rel in dict.fromkeys(inbound.get(note.rel, []))
                if rel in by_rel
            ]
            facts = _facts(note, renderer)
            page = _note_page(
                item=item,
                site_title=self.site_title,
                base="../",
                body_html=rendered.html,
                toc=rendered.toc,
                facts=facts,
                backlinks=backlinks,
                noindex=self.noindex,
            )
            target = self.out / urllib.parse.unquote(item.url)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(page, encoding="utf-8")

        self._write_media()

        # 搜索索引：直接复用 CLI 的分段与 BM25，保证网页和终端命中一致
        chunks: List[dict] = []
        for note in notes:
            for chunk in vault.chunks_for(note):
                data = chunk.as_dict()
                data["url"] = linker.urls[note.rel]
                heading_key = str(chunk.heading)
                # 只有文档标题（H1）的片段没有独立标题元素，直接回页面顶部
                data["anchor"] = (
                    linker.anchors[note.rel].get(heading_key.lower(), "")
                    if " > " in heading_key
                    else ""
                )
                data["updated"] = str(note.meta.get("updated") or "")
                chunks.append(data)
        bm25 = BM25Index(chunks)
        index_payload = bm25.to_dict()
        index_payload.update(
            {
                "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "site_title": self.site_title,
                "notes": len(items),
            }
        )
        self._write_json("search-index.json", index_payload)

        counts: Dict[str, int] = {}
        for item in items:
            counts[item.note.type] = counts.get(item.note.type, 0) + 1
        generated = time.strftime("%Y-%m-%d %H:%M")
        notes_payload = {
            "site_title": self.site_title,
            "generated": generated,
            "types": [
                {"key": key, "label": TYPE_LABEL.get(key, key), "count": counts[key]}
                for key in TYPE_ORDER if key in counts
            ],
            "notes": [
                {
                    "rel": item.note.rel,
                    "stem": item.note.stem,
                    "title": item.note.title,
                    "type": item.note.type,
                    "status": item.note.status,
                    "updated": str(item.note.meta.get("updated") or ""),
                    "tags": item.note.tags,
                    "aliases": item.note.aliases,
                    "url": item.url,
                    "summary": item.summary,
                }
                for item in items
            ],
        }
        self._write_json("notes.json", notes_payload)

        home = _home(
            site_title=self.site_title,
            description=self.description,
            items=items,
            chunks=len(chunks),
            generated=generated,
            ask_api=self.ask_api,
        )
        (self.out / "index.html").write_text(home, encoding="utf-8")
        (self.out / "robots.txt").write_text(
            "User-agent: *\nDisallow: /\n" if self.noindex else "User-agent: *\nAllow: /\n",
            encoding="utf-8",
        )
        # GitHub Pages 默认走 Jekyll；这个文件让它按原样发布
        (self.out / ".nojekyll").write_text("", encoding="utf-8")

        marker = {
            "built_at": time.time(),
            "generated": generated,
            "notes": len(items),
            "chunks": len(chunks),
            "skipped_count": len(skipped),
            "vault_mtime": max((n.mtime for n in notes), default=0.0),
            "seconds": round(time.time() - started, 2),
        }
        self._write_json(".build.json", marker)
        if not self.quiet:
            print(
                "已生成站点：%d 篇笔记 → %d 个检索片段，%d 个页面，用时 %.2fs"
                % (len(items), len(chunks), len(items) + 1, marker["seconds"])
            )
            if skipped:
                print("已排除 %d 篇（--public）：%s" % (len(skipped), "、".join(n.rel for n in skipped[:3])))
            print("输出：%s" % self.out)
            print("本地预览：python3 -m xwiki serve --open（会重新生成站点并加上问答）")
        return marker

    def _write_json(self, name: str, payload: object) -> None:
        tmp = self.out / (name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(self.out / name)


def build(
    ctx: Ctx,
    out_dir: Optional[Path] = None,
    *,
    ask_api: str = "",
    public: bool = False,
    include_unsearchable: bool = False,
    noindex: bool = False,
    quiet: bool = False,
) -> Dict[str, object]:
    return SiteBuilder(
        ctx,
        out_dir,
        ask_api=ask_api,
        public=public,
        include_unsearchable=include_unsearchable,
        noindex=noindex,
        quiet=quiet,
    ).build()


def needs_rebuild(ctx: Ctx, out_dir: Optional[Path] = None) -> bool:
    out = Path(out_dir or (ctx.root / str(ctx.get("web.out_dir", "site")))).resolve()
    marker_path = out / ".build.json"
    if not marker_path.is_file():
        return True
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    try:
        notes = vault.iter_notes(ctx, searchable_only=True)
    except SystemExit:
        return True
    if len(notes) != int(marker.get("notes", -1)):
        return True
    newest = max((n.mtime for n in notes), default=0.0)
    return newest > float(marker.get("vault_mtime", 0.0)) + 1e-6
