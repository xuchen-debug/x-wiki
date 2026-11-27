"""本地 / 公网站点服务：静态页面 + /api/search + /api/ask。

只用标准库。默认只监听 127.0.0.1；公网部署时给问答加口令，并注意发布范围。
"""
from __future__ import annotations

import gzip
import hmac
import json
import mimetypes
import os
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import answer, index as index_mod, llm, markdown, retrieve, site
from .config import Ctx
from .markdown import sec_id

MAX_BODY = 64 * 1024
MAX_QUESTION = 400
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}
COMPRESSIBLE = {".html", ".css", ".js", ".json", ".svg", ".txt", ".xml"}


class RateLimited(RuntimeError):
    pass


class App:
    def __init__(
        self,
        ctx: Ctx,
        site_dir: Path,
        *,
        token: str = "",
        rate_limit: int = 30,
        top_k: Optional[int] = None,
    ):
        self.ctx = ctx
        self.site_dir = Path(site_dir).resolve()
        self.token = token or ""
        self.rate_limit = max(1, int(rate_limit))
        self.top_k = top_k
        self._lock = threading.Lock()
        self._ask_lock = threading.Lock()
        self._ask_sem = threading.Semaphore(2)
        self._hits: Dict[str, List[float]] = {}
        self._cache: Dict[str, Tuple[float, dict]] = {}
        self.notes: Dict[str, dict] = {}
        self.built_at = ""
        self.reload()

    # ---------- 数据 ----------
    def reload(self) -> None:
        data = {}
        try:
            data = json.loads((self.site_dir / "notes.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        mapping = {}
        if not isinstance(data, dict):
            data = {}
        for note in data.get("notes", []):
            mapping[str(note.get("rel"))] = note
        with self._lock:
            self.notes = mapping
            self.built_at = str(data.get("generated") or "")

    def _urls(self) -> Dict[str, str]:
        with self._lock:
            return {rel: str(note.get("url") or "") for rel, note in self.notes.items()}

    # ---------- 检索 ----------
    def search(self, query: str, limit: Optional[int] = None) -> List[dict]:
        hits = retrieve.search(self.ctx, query, top_k=limit or self.top_k)
        urls = self._urls()
        out = []
        for hit in hits:
            rel = str(hit.get("rel"))
            out.append(
                {
                    "title": hit.get("title") or hit.get("stem"),
                    "stem": hit.get("stem"),
                    "rel": rel,
                    "heading": hit.get("heading", ""),
                    "line": hit.get("line", 1),
                    "text": hit.get("text", ""),
                    "score": hit.get("score", 0),
                    "url": urls.get(rel, ""),
                    "anchor": (
                        sec_id(str(hit.get("heading")))
                        if " > " in str(hit.get("heading") or "")
                        else ""
                    ),
                }
            )
        return out

    # ---------- 问答 ----------
    def _rate_check(self, ip: str) -> None:
        now = time.time()
        with self._lock:
            stamps = [t for t in self._hits.get(ip, []) if now - t < 3600]
            if len(stamps) >= self.rate_limit:
                raise RateLimited("每小时最多 %d 次提问，请稍后再试" % self.rate_limit)
            stamps.append(now)
            self._hits[ip] = stamps
            if len(self._hits) > 2000:  # 防止内存无限增长
                cutoff = now - 3600
                self._hits = {k: [t for t in v if t > cutoff] for k, v in self._hits.items() if any(t > cutoff for t in v)}

    def ask(self, question: str, ip: str = "") -> dict:
        question = (question or "").strip()
        if not question:
            raise ValueError("问题不能为空")
        if len(question) > MAX_QUESTION:
            raise ValueError("问题太长（上限 %d 字）" % MAX_QUESTION)

        key = question.lower()
        now = time.time()
        with self._lock:
            cached = self._cache.get(key)
            if cached and now - cached[0] < 86400:
                data = dict(cached[1])
                data["cached"] = True
                return data

        self._rate_check(ip)
        hits = retrieve.search(self.ctx, question, top_k=self.top_k)
        if not hits:
            raise LookupError("库里没有检索到相关内容。换个说法，或先补充笔记。")

        if not self._ask_sem.acquire(timeout=60):
            raise RateLimited("同时在处理的提问太多，请稍后再试")
        try:
            with self._ask_lock:  # 单进程内串行调用模型，避免突发费用
                text = answer.ask(self.ctx, question, hits)
        finally:
            self._ask_sem.release()

        urls = self._urls()
        sources = []
        seen = set()
        for hit in hits:
            rel = str(hit.get("rel"))
            if rel in seen:
                continue
            seen.add(rel)
            heading = str(hit.get("heading") or "")
            sources.append(
                {
                    "title": hit.get("title") or hit.get("stem"),
                    "stem": hit.get("stem"),
                    "url": urls.get(rel, ""),
                    "heading": heading,
                    "anchor": sec_id(heading) if " > " in heading else "",
                    "line": hit.get("line", 1),
                }
            )
        target = ""
        try:
            resolved = llm.resolve(self.ctx)
            if resolved:
                target = "%s/%s" % (resolved["provider"], resolved["model"])
        except llm.LLMError:
            target = ""

        payload = {
            "question": question,
            "answer": text,
            "sources": sources[:8],
            "model": target,
            "cached": False,
        }
        with self._lock:
            self._cache[key] = (now, payload)
            if len(self._cache) > 300:
                oldest = sorted(self._cache.items(), key=lambda kv: kv[1][0])[:100]
                for k, _ in oldest:
                    self._cache.pop(k, None)
        return payload


def _client_ip(handler: BaseHTTPRequestHandler, trust_proxy: bool = False) -> str:
    """只有明确配置了反向代理时才信任 X-Forwarded-For。

    直接暴露在公网时，任何人都能伪造这个头来绕过限流。
    """
    if trust_proxy:
        forwarded = handler.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return handler.client_address[0] if handler.client_address else ""


def _make_handler(app: App, cors: str = "", trust_proxy: bool = False):
    class Handler(BaseHTTPRequestHandler):
        server_version = "xwiki-site"
        protocol_version = "HTTP/1.1"
        timeout = 30

        # ---------- 工具 ----------
        def _send(
            self,
            status: int,
            body: bytes,
            content_type: str,
            *,
            headers: Optional[Dict[str, str]] = None,
            compress: bool = False,
        ) -> None:
            compressed = False
            if compress and len(body) > 1024 and "gzip" in self.headers.get("Accept-Encoding", ""):
                body = gzip.compress(body, 5)
                compressed = True
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if compressed:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, payload: object) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {"Cache-Control": "no-store"}
            if cors:
                headers["Access-Control-Allow-Origin"] = cors
                headers["Access-Control-Allow-Headers"] = "Content-Type, X-Ask-Token"
                headers["Access-Control-Allow-Methods"] = "POST, GET, OPTIONS"
            self._send(status, body, "application/json; charset=utf-8", headers=headers)

        def _error(self, status: int, message: str) -> None:
            self._json(status, {"error": message})

        def log_message(self, fmt: str, *args) -> None:
            if os.environ.get("XWIKI_WEB_QUIET"):
                return
            print("[web] %s - %s" % (self.address_string(), fmt % args))

        # ---------- 路由 ----------
        def do_OPTIONS(self) -> None:
            if not cors:
                self._send(204, b"", "text/plain")
                return
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", cors)
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Ask-Token")
            self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            if path == "/api/health":
                self._json(
                    200,
                    {
                        "ok": True,
                        "notes": len(app.notes),
                        "built_at": app.built_at,
                        "ask": True,
                        "ask_token_required": bool(app.token),
                    },
                )
                return
            if path.startswith("/api/"):
                self._error(404, "未知接口")
                return
            self._static(path)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            if path not in ("/api/search", "/api/ask"):
                self._error(404, "未知接口")
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._error(400, "Content-Length 无效")
                return
            if length <= 0 or length > MAX_BODY:
                self._error(413 if length > MAX_BODY else 400, "请求体为空或过大")
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._error(400, "请求体不是合法 JSON")
                return
            question = str(payload.get("q") or "").strip()

            if path == "/api/search":
                try:
                    limit = int(payload.get("k") or 10)
                except (TypeError, ValueError):
                    limit = 10
                limit = max(1, min(20, limit))
                try:
                    self._json(200, {"hits": app.search(question, limit)})
                except SystemExit as exc:
                    self._error(503, str(exc))
                except Exception as exc:  # noqa: BLE001
                    self._error(500, "检索失败：%s" % exc)
                return

            # /api/ask
            if app.token:
                provided = self.headers.get("X-Ask-Token", "")
                if not hmac.compare_digest(
                    str(provided).encode("utf-8"), app.token.encode("utf-8")
                ):
                    self._error(401, "需要口令")
                    return
            try:
                result = app.ask(question, _client_ip(self, trust_proxy))
                self._json(200, result)
            except RateLimited as exc:
                self._error(429, str(exc))
            except LookupError as exc:
                self._error(404, str(exc))
            except ValueError as exc:
                self._error(400, str(exc))
            except llm.LLMError as exc:
                self._error(502, "模型调用失败：%s" % exc)
            except SystemExit as exc:
                self._error(503, str(exc))
            except Exception as exc:  # noqa: BLE001
                self._error(500, "服务端错误：%s" % exc)

        # ---------- 静态 ----------
        def _static(self, path: str) -> None:
            if path.endswith("/"):
                path += "index.html"
            if path == "":
                path = "/index.html"
            rel = path.lstrip("/")
            target = (app.site_dir / rel).resolve()
            try:
                target.relative_to(app.site_dir)
            except ValueError:
                self._error(404, "页面不存在")
                return
            if target.is_dir():
                target = target / "index.html"
            if not target.is_file():
                self._not_found(path)
                return

            ext = target.suffix.lower()
            content_type = CONTENT_TYPES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            try:
                stat = target.stat()
                body = target.read_bytes()
            except OSError:
                self._error(500, "读取文件失败")
                return

            etag = '"%x-%x"' % (int(stat.st_mtime), stat.st_size)
            headers = {"ETag": etag}
            if ext in (".html", ".json", ".txt"):
                headers["Cache-Control"] = "no-cache"
            else:
                headers["Cache-Control"] = "public, max-age=3600"
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.end_headers()
                return
            self._send(
                200,
                body,
                content_type,
                headers=headers,
                compress=ext in COMPRESSIBLE,
            )

        def _not_found(self, path: str) -> None:
            body = (
                "<!doctype html><meta charset=utf-8><title>404</title>"
                '<style>body{font:16px/1.7 system-ui;max-width:40rem;margin:12vh auto;padding:0 20px;'
                "background:#f6f3ea;color:#1f2420}a{color:#2f6b4f}</style>"
                "<h1>页面不存在</h1><p><code>%s</code> 没有找到。</p>"
                '<p><a href="/">回到首页</a></p>' % markdown.esc(path)
            ).encode("utf-8")
            self._send(404, body, "text/html; charset=utf-8")


    return Handler


def serve(
    ctx: Ctx,
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    out_dir: Optional[Path] = None,
    token: str = "",
    rate_limit: int = 30,
    open_browser: bool = False,
    public: bool = False,
    watch: bool = False,
    cors: str = "",
    trust_proxy: bool = False,
) -> int:
    out = Path(out_dir or (ctx.root / str(ctx.get("web.out_dir", "site")))).resolve()
    if public:
        # 不只是页面：问答检索也不能碰未发表数据
        excludes = list(ctx.get("exclude", []) or [])
        for item in ("80-Experiments", "00-Inbox"):
            if item not in excludes:
                excludes.append(item)
        ctx.data["exclude"] = excludes
    print("正在生成站点与索引…")
    index_mod.build(ctx, quiet=True)
    site.build(ctx, out, ask_api="/api", public=public, quiet=True)
    app = App(ctx, out, token=token, rate_limit=rate_limit)
    handler = _make_handler(app, cors=cors, trust_proxy=trust_proxy)
    try:
        httpd = ThreadingHTTPServer((host, port), handler)
    except OSError as exc:
        print("启动失败：%s。换一个端口：--port 8081" % exc)
        return 1
    httpd.daemon_threads = True
    actual_port = httpd.server_address[1]
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = "http://%s:%d/" % (shown_host, actual_port)
    print("站点：%s" % url)
    print("笔记：%d 篇 · 问答：%s" % (len(app.notes), "需要口令" if token else "开放"))
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        print("警告：监听在 %s 且没有设置问答口令。公网使用时建议 --token 或 XWIKI_WEB_TOKEN。" % host)

    if watch:
        def watch_loop() -> None:
            while True:
                time.sleep(2.0)
                if site.needs_rebuild(ctx, out):
                    try:
                        index_mod.build(ctx, quiet=True)
                        site.build(ctx, out, ask_api="/api", public=public, quiet=True)
                        app.reload()
                        print("[watch] 笔记有改动，已重建站点与索引")
                    except Exception as exc:  # noqa: BLE001
                        print("[watch] 重建失败：%s" % exc)

        threading.Thread(target=watch_loop, daemon=True).start()
        print("监听笔记改动：已开启（Ctrl-C 退出）")

    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
    return 0
