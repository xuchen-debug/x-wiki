"""命令行入口：index / search / ask / chat / new / add-doi / pdf / links / stats / doctor / open。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import webbrowser
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__, answer, frontmatter, index as index_mod, ingest, llm, retrieve, vault
from . import server as web_server
from . import site as site_mod
from .config import Ctx

TYPE_DIRS = {
    "pest": "20-Pests",
    "beneficial": "30-Beneficials",
    "chemical": "40-Chemicals",
    "method": "50-Methods",
    "concept": "60-Concepts",
    "literature": "70-Literature",
    "moc": "10-Maps",
    "qa": "00-Inbox/QA",
    "labnote": "80-Experiments",
}


def _warn_stale(ctx: Ctx) -> None:
    reason = index_mod.staleness(ctx)
    if reason:
        print("（提示：索引已过期 —— %s。运行 xwiki index 更新）\n" % reason)


def _print_sources(hits: List[dict]) -> None:
    print("\n来源（Obsidian 里可直接点开）：")
    for hit in hits:
        head = "  [[%s]]" % hit["stem"]
        if hit.get("heading"):
            head += " §" + hit["heading"]
        print(head + "\n      %s:%s" % (hit["rel"], hit.get("line", 1)))


def _obsidian_url(path: Path) -> str:
    return "obsidian://open?path=" + urllib.parse.quote(str(path))


def _open_in_obsidian(path: Path) -> None:
    try:
        webbrowser.open(_obsidian_url(path))
    except Exception:
        print("无法唤起 Obsidian，手动打开：%s" % path)


# ---------------- 索引 ----------------

def cmd_index(args, ctx: Ctx) -> int:
    index_mod.build(ctx, embed=args.embed)
    return 0


# ---------------- 检索 ----------------

def cmd_search(args, ctx: Ctx) -> int:
    hits = retrieve.search(ctx, args.query, top_k=args.k)
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0
    if not hits:
        print("没有命中。换个关键词，或先 xwiki index。")
        return 1
    for i, hit in enumerate(hits, 1):
        head = "[[%s]]" % hit["stem"]
        if hit.get("heading"):
            head += " §" + hit["heading"]
        print("%d. %s  (%s:%s)" % (i, head, hit["rel"], hit.get("line", 1)))
        snippet = hit["text"].replace("\n", " ")
        print("   " + (snippet[:160] + "…" if len(snippet) > 160 else snippet))
    return 0


# ---------------- 问答 ----------------

def cmd_ask(args, ctx: Ctx) -> int:
    hits = retrieve.search(ctx, args.query, top_k=args.k)
    if not hits:
        print("没有检索到相关内容。")
        print("  1) 先建索引：xwiki index")
        print("  2) 换成笔记里出现过的说法再问")
        return 1

    if args.dry_run:
        print("dry-run：不调用模型，只展示检索结果与将要发送的 prompt\n")
        _print_sources(hits)
        print("\n" + "=" * 70 + "\n")
        print(answer.render_prompt(answer.build_messages(args.query, hits)))
        return 0

    if args.show_context:
        _print_sources(hits)
        for hit in hits:
            print("\n--- %s:%s ---\n%s" % (hit["rel"], hit.get("line", 1), hit["text"]))

    text = llm.chat(ctx, answer.build_messages(args.query, hits))

    if args.json:
        saved = answer.save(ctx, args.query, text, hits, _model_name(ctx)) if args.save else None
        print(answer.to_json(args.query, text, hits, saved))
        return 0

    print(text)
    _print_sources(hits)

    if args.save:
        path = answer.save(ctx, args.query, text, hits, _model_name(ctx))
        print("\n已存为笔记：%s" % path.relative_to(ctx.vault_dir))
        if args.open:
            _open_in_obsidian(path)
    elif args.open:
        note_path = ctx.vault_dir / hits[0]["rel"]
        _open_in_obsidian(note_path)
    return 0


def _model_name(ctx: Ctx) -> str:
    try:
        target = llm.resolve(ctx)
    except llm.LLMError:
        return ""
    return "%s/%s" % (target["provider"], target["model"]) if target else ""


# ---------------- 对话 ----------------

CHAT_HELP = """可用命令：
  /help            显示帮助
  /k N             每次检索的片段数（当前 %d）
  /notes           这次会话里引用过的笔记
  /save            把上一轮问答存进 vault/00-Inbox/QA
  /clear           清屏
  /quit            退出

直接输入问题回车即可。Ctrl-C 也能退出。"""


def cmd_chat(args, ctx: Ctx) -> int:
    try:
        import readline  # noqa: F401  让输入支持方向键
    except ImportError:
        pass

    k = int(args.k or ctx.get("retrieval.top_k", 8))
    model = _model_name(ctx)
    print("xwiki 对话  ·  模型：%s  ·  检索 %d 段/次" % (model or "未配置（仅检索）", k))
    _warn_stale(ctx)
    print("输入 /help 看命令，/quit 退出。\n")

    last = None
    used: List[str] = []
    while True:
        try:
            line = input("❯ ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line in ("/quit", "/exit", "/q"):
            break
        if line in ("/help", "/?", "?"):
            print(CHAT_HELP % k)
            continue
        if line.startswith("/k"):
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                k = max(1, min(30, int(parts[1])))
            print("检索片段数 = %d" % k)
            continue
        if line == "/clear":
            print("\033[2J\033[H", end="")
            continue
        if line == "/notes":
            if not used:
                print("还没有引用过笔记。")
            for name in dict.fromkeys(used):
                print("  [[%s]]" % name)
            continue
        if line == "/save":
            if not last:
                print("还没有可保存的问答。")
                continue
            path = answer.save(ctx, last[0], last[1], last[2], model)
            print("已存为：%s" % path.relative_to(ctx.vault_dir))
            continue

        hits = retrieve.search(ctx, line, top_k=k)
        if not hits:
            print("（没检索到相关内容，试试换个说法，或补充笔记）")
            continue
        _print_sources(hits)
        try:
            text = llm.chat(ctx, answer.build_messages(line, hits))
        except llm.LLMError as exc:
            print("\n[模型调用失败] %s" % exc)
            continue
        print("\n" + text)
        last = (line, text, hits)
        used.extend(hit["stem"] for hit in hits)
    return 0


# ---------------- 新建笔记 ----------------

def cmd_new(args, ctx: Ctx) -> int:
    ntype = args.type
    if ntype not in TYPE_DIRS:
        print("未知类型 %s。可选：%s" % (ntype, ", ".join(TYPE_DIRS)))
        return 1
    title = args.title.strip().replace("/", "-")
    if not title:
        print("标题不能为空。")
        return 1

    folder = ctx.vault_dir / TYPE_DIRS[ntype]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (title + ".md")
    if target.exists():
        print("已存在：%s" % target)
        return 1

    template = ctx.vault_dir / "_templates" / (ntype + ".md")
    if template.is_file():
        content = template.read_text(encoding="utf-8")
    else:
        content = frontmatter.dump(
            {"type": ntype, "title": title, "tags": [ntype], "status": "stub",
             "updated": time.strftime("%Y-%m-%d")}
        ) + "\n# %s\n\n" % title

    content = content.replace("{{title}}", title).replace(
        "{{date}}", time.strftime("%Y-%m-%d")
    )
    target.write_text(content, encoding="utf-8")
    print("已创建：%s" % target.relative_to(ctx.vault_dir))
    if args.open:
        _open_in_obsidian(target)
    return 0


# ---------------- 文献 ----------------

def cmd_add_doi(args, ctx: Ctx) -> int:
    meta = ingest.fetch_doi(args.doi)
    print("标题：%s" % (meta["title"] or "（空）"))
    print("作者：%s" % ("; ".join(meta["authors"][:6]) or "—"))
    print("期刊：%s %s" % (meta["journal"] or "—", meta["year"] or ""))
    path = ingest.create_literature_note(ctx, meta, args.tags)
    print("已创建：%s" % path.relative_to(ctx.vault_dir))
    if args.open:
        _open_in_obsidian(path)
    return 0


def cmd_pdf(args, ctx: Ctx) -> int:
    path = ingest.pdf_to_note(ctx, Path(args.path).expanduser())
    print("已创建：%s" % path.relative_to(ctx.vault_dir))
    return 0


# ---------------- 网站 ----------------

def cmd_site(args, ctx: Ctx) -> int:
    out = Path(args.out).expanduser() if args.out else None
    site_mod.build(
        ctx,
        out,
        ask_api=args.ask_api or "",
        public=args.public,
        include_unsearchable=args.all,
        noindex=args.noindex,
    )
    if args.ask_api:
        print("问答接口：%s（静态托管时需要服务端允许跨域）" % args.ask_api)
    else:
        print("提示：静态站点只有搜索；要带问答，用 xwiki serve 或 --ask-api 指向你的服务。")
    return 0


def cmd_serve(args, ctx: Ctx) -> int:
    token = args.token
    if token is None:
        token = os.environ.get("XWIKI_WEB_TOKEN") or str(ctx.get("web.ask_token", "") or "")
    port = args.port
    if port is None:
        port = int(os.environ.get("PORT") or ctx.get("web.port", 8080))
    host = args.host or os.environ.get("HOST") or "127.0.0.1"
    out = Path(args.out).expanduser() if args.out else None
    return web_server.serve(
        ctx,
        host=host,
        port=port,
        out_dir=out,
        token=str(token or ""),
        rate_limit=int(ctx.get("web.ask_rate_limit", 30) or 30),
        open_browser=args.open,
        public=args.public,
        watch=args.watch,
        cors=str(ctx.get("web.cors", "") or ""),
        trust_proxy=bool(args.trust_proxy or ctx.get("web.trust_proxy", False)),
    )


# ---------------- 体检 ----------------

def cmd_links(args, ctx: Ctx) -> int:
    notes = vault.iter_notes(ctx)
    names = vault.name_map(notes)
    files = vault.file_map(ctx.vault_dir)
    inbound: Dict[str, int] = {note.rel: 0 for note in notes}
    broken: List[Dict[str, str]] = []

    for note in notes:
        raw_meta = " ".join(str(v) for v in note.meta.values())
        for target in vault.extract_links(note.body + " " + raw_meta):
            key = vault.link_key(target)
            if key in names:
                if names[key] != note.rel:
                    inbound[names[key]] = inbound.get(names[key], 0) + 1
            elif key in files or (key + ".md") in files:
                continue
            else:
                broken.append({"note": note.rel, "target": target})

    orphans = [
        note.rel
        for note in notes
        if inbound.get(note.rel, 0) == 0
        and note.type not in ("moc",)
        and not note.rel.startswith(("00-Inbox", "_templates"))
    ]
    stubs = [
        note.rel
        for note in notes
        if note.status in ("stub", "todo", "raw") or len(note.body.strip()) < 200
    ]

    if args.json:
        print(json.dumps(
            {"broken": broken, "orphans": sorted(orphans), "stubs": sorted(stubs)},
            ensure_ascii=False, indent=2,
        ))
        return 0

    def section(title: str, rows: List[str]) -> None:
        print("\n%s（%d）" % (title, len(rows)))
        for row in rows[: args.limit]:
            print("  " + row)
        if len(rows) > args.limit:
            print("  … 还有 %d 条，用 --limit 调整" % (len(rows) - args.limit))

    print("笔记 %d 篇" % len(notes))
    section("断链", ["%s → [[%s]]" % (b["note"], b["target"]) for b in broken])
    section("孤儿笔记（没有任何笔记链进来）", sorted(orphans))
    section("空壳/待写（status 是 stub 或正文 < 200 字）", sorted(stubs))
    return 0


def cmd_stats(args, ctx: Ctx) -> int:
    notes = vault.iter_notes(ctx)
    types = Counter(note.type for note in notes)
    tags: Counter = Counter()
    for note in notes:
        tags.update(note.tags)
    chars = sum(len(note.body) for note in notes)
    links = sum(len(vault.extract_links(note.body)) for note in notes)
    meta = index_mod.load_meta(ctx)
    stale = index_mod.staleness(ctx)

    data = {
        "notes": len(notes),
        "chars": chars,
        "links": links,
        "types": dict(types.most_common()),
        "top_tags": dict(tags.most_common(12)),
        "index": {
            "exists": bool(meta),
            "chunks": len(meta.get("chunks", []) or []),
            "built_at": meta.get("built_at"),
            "stale": stale,
        },
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    print("笔记：%d 篇 · 正文 %d 字 · 内部链接 %d 个" % (len(notes), chars, links))
    print("\n类型分布：")
    for name, count in types.most_common():
        print("  %-12s %d" % (name, count))
    if tags:
        print("\n高频标签：")
        print("  " + "  ".join("#%s×%d" % (t, c) for t, c in tags.most_common(12)))
    print("\n索引：%d 个片段，建于 %s%s"
          % (data["index"]["chunks"], meta.get("built_at") or "—",
             "，已过期：" + stale if stale else ""))
    return 0


def cmd_doctor(args, ctx: Ctx) -> int:
    ok = True

    def line(mark: str, text: str) -> None:
        print("%s %s" % (mark, text))

    print("xwiki %s\n" % __version__)
    line("✓", "Python %s" % sys.version.split()[0])
    line("✓" if ctx.vault_dir.is_dir() else "✗", "vault: %s" % ctx.vault_dir)
    if not ctx.vault_dir.is_dir():
        ok = False

    try:
        notes = vault.iter_notes(ctx)
    except SystemExit:
        notes = []
    line("✓" if notes else "·", "笔记：%d 篇" % len(notes))

    meta = index_mod.load_meta(ctx)
    if not meta:
        line("✗", "索引：未建立（运行 xwiki index）")
        ok = False
    else:
        stale = index_mod.staleness(ctx)
        line("✓" if not stale else "!", "索引：%s 个片段，建于 %s%s"
             % (len(meta.get("chunks", []) or []), meta.get("built_at", "—"),
                "（过期：%s）" % stale if stale else ""))

    target = None
    model_error = False
    try:
        target = llm.resolve(ctx)
    except llm.LLMError as exc:
        model_error = True
        print("✗ 模型：%s" % exc)
        ok = False

    if target:
        line("✓", "模型：%s · %s · %s" % (target["provider"], target["model"], target["base_url"]))
        if target["provider"] == "ollama" and not llm.ollama_up(target["base_url"]):
            line("✗", "Ollama 没在跑：先执行 ollama serve")
            ok = False
    elif not model_error:
        line("·", "模型：未配置（仍可用 search / ask --dry-run）")

    embed_provider = str(ctx.get("embed.provider", "none"))
    if embed_provider in ("none", ""):
        line("·", "向量检索：关闭（只用 BM25，够用；想开就见 docs/配置与模型.md）")
    else:
        loaded = index_mod.load_vectors(ctx)
        line("✓" if loaded else "!", "向量检索：%s，%s"
             % (embed_provider, "已建 %d 条向量" % loaded[2] if loaded else "索引里还没有向量，xwiki index --embed"))

    templates = ctx.vault_dir / "_templates"
    line("✓" if templates.is_dir() else "·",
         "模板：%s" % ("%d 个" % len(list(templates.glob("*.md"))) if templates.is_dir() else "缺失"))

    obsidian = Path("/Applications/Obsidian.app")
    if sys.platform == "darwin":
        line("✓" if obsidian.exists() else "·",
             "Obsidian：%s" % ("已安装" if obsidian.exists() else "未检测到（obsidian.md 下载）"))

    print("\n%s" % ("一切就绪，可以 xwiki ask \"...\" 了。" if ok else "上面标 ✗ 的先处理。"))
    return 0 if ok else 1


def cmd_open(args, ctx: Ctx) -> int:
    notes = vault.iter_notes(ctx)
    names = vault.name_map(notes)
    key = vault.link_key(args.note)
    rel = names.get(key)
    if not rel:
        print("没找到笔记：%s" % args.note)
        return 1
    _open_in_obsidian(ctx.vault_dir / rel)
    print("已在 Obsidian 打开：%s" % rel)
    return 0


# ---------------- 参数 ----------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    # SUPPRESS：否则子命令的默认值会把主命令里的 --root 覆盖成 None
    common.add_argument(
        "--root", default=argparse.SUPPRESS, help="知识库根目录（默认向上查找 xwiki.json）"
    )

    parser = argparse.ArgumentParser(
        prog="xwiki",
        description="个人科研知识库：Obsidian 里点着看，命令行里问。",
        parents=[common],
    )
    parser.add_argument("-v", "--version", action="version", version="xwiki " + __version__)
    sub = parser.add_subparsers(dest="cmd", metavar="命令")

    p = sub.add_parser("index", parents=[common], help="扫描 vault，建立检索索引")
    p.add_argument("--embed", action="store_true", help="同时算向量（需要嵌入模型）")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("search", parents=[common], help="只检索笔记，不调用模型")
    p.add_argument("query")
    p.add_argument("-k", type=int, default=None, help="返回片段数")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("ask", parents=[common], help="提问，模型基于你的笔记回答并给出处")
    p.add_argument("query")
    p.add_argument("-k", type=int, default=None)
    p.add_argument("-n", "--dry-run", action="store_true", help="只看检索结果和 prompt，不调模型")
    p.add_argument("--save", action="store_true", help="把问答存进 vault/00-Inbox/QA")
    p.add_argument("--open", action="store_true", help="在 Obsidian 里打开结果笔记")
    p.add_argument("--json", action="store_true")
    p.add_argument("--show-context", action="store_true", help="打印检索到的原文")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("chat", parents=[common], help="进入对话模式")
    p.add_argument("-k", type=int, default=None)
    p.set_defaults(func=cmd_chat)

    p = sub.add_parser("new", parents=[common], help="按模板新建笔记")
    p.add_argument("type", choices=sorted(TYPE_DIRS))
    p.add_argument("title")
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("add-doi", parents=[common], help="按 DOI 生成文献笔记（Crossref）")
    p.add_argument("doi")
    p.add_argument("--tags", nargs="*", default=None)
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_add_doi)

    p = sub.add_parser("pdf", parents=[common], help="把 PDF 文本抽成草稿笔记（需 pypdf）")
    p.add_argument("path")
    p.set_defaults(func=cmd_pdf)

    p = sub.add_parser("links", parents=[common], help="检查断链、孤儿笔记、空壳笔记")
    p.add_argument("--json", action="store_true")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_links)

    p = sub.add_parser("stats", parents=[common], help="知识库概况")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("site", parents=[common], help="生成可发布的静态网站（搜索 + 分类浏览）")
    p.add_argument("-o", "--out", default=None, help="输出目录（默认 xwiki.json 的 web.out_dir）")
    p.add_argument("--ask-api", default="", help="问答 API 地址，如 https://your.app/api；留空则只有搜索")
    p.add_argument("--public", action="store_true", help="排除 80-Experiments/ 与 00-Inbox/（公网发布用）")
    p.add_argument("--all", action="store_true", help="连 searchable: false 的笔记也发布")
    p.add_argument("--noindex", action="store_true", help="加 noindex，禁止搜索引擎收录")
    p.set_defaults(func=cmd_site)

    p = sub.add_parser("serve", parents=[common], help="本地/公网服务：页面 + 搜索 + 问答 API")
    p.add_argument("--host", default=None, help="监听地址（默认 127.0.0.1；公网用 0.0.0.0）")
    p.add_argument("--port", type=int, default=None, help="端口（默认 8080，或环境变量 PORT）")
    p.add_argument("-o", "--out", default=None, help="站点输出目录")
    p.add_argument("--token", default=None, help="问答口令（也可用 XWIKI_WEB_TOKEN）")
    p.add_argument("--open", action="store_true", help="启动后打开浏览器")
    p.add_argument("--watch", action="store_true", help="笔记改动后自动重建")
    p.add_argument("--public", action="store_true", help="排除 80-Experiments/ 与 00-Inbox/")
    p.add_argument("--trust-proxy", action="store_true", help="信任 X-Forwarded-For（仅在反向代理后面时开）")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("doctor", parents=[common], help="环境自检")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("open", parents=[common], help="在 Obsidian 里打开某篇笔记")
    p.add_argument("note")
    p.set_defaults(func=cmd_open)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0

    ctx = Ctx(root=getattr(args, "root", None))
    try:
        return args.func(args, ctx) or 0
    except llm.LLMError as exc:
        print("\n[模型调用失败] %s" % exc)
        return 2
    except KeyboardInterrupt:
        print()
        return 130
