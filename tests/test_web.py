import gzip
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from xwiki import index as index_mod
from xwiki import markdown, site, vault
from xwiki.config import Ctx
from xwiki.server import App, _make_handler


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class MarkdownTest(unittest.TestCase):
    def _render(self, body, title="草地贪夜蛾"):
        resolver = lambda target: "notes/x.html" if target.startswith("氯虫") else None  # noqa: E731
        return markdown.MarkdownRenderer(resolver).render(body, title)

    def test_heading_ids_stable(self):
        first = self._render("## 识别\n\n内容\n")
        second = self._render("## 识别\n\n别的段落\n")
        self.assertEqual(first.toc[0]["id"], second.toc[0]["id"])

    def test_title_h1_not_duplicated(self):
        result = self._render("# 草地贪夜蛾\n\n## 识别\n\n内容\n")
        self.assertNotIn("<h1", result.html)
        self.assertEqual(result.toc[0]["text"], "识别")

    def test_wikilink(self):
        result = self._render("用 [[氯虫苯甲酰胺]] 打。\n")
        self.assertIn('href="notes/x.html"', result.html)
        self.assertIn("氯虫苯甲酰胺", result.html)

    def test_broken_wikilink(self):
        result = self._render("见 [[不存在的笔记]]。\n")
        self.assertIn('class="broken-link"', result.html)

    def test_callout_and_table(self):
        body = "> [!todo] 待补\n> 需要查文献。\n\n| 项目 | 值 |\n| --- | --- |\n| LC50 | 待补 |\n"
        result = self._render(body)
        self.assertIn("callout-todo", result.html)
        self.assertIn("<table>", result.html)
        self.assertIn("待补", result.html)

    def test_table_with_wikilink_alias(self):
        body = "| 药剂 | 备注 |\n| --- | --- |\n| [[氯虫苯甲酰胺|氯虫]] | 内吸 |\n"
        result = self._render(body)
        self.assertIn('href="notes/x.html"', result.html)
        self.assertEqual(result.html.count("<td>"), 2)

    def test_task_list(self):
        result = self._render("- [x] 已完成\n- [ ] 未完成\n")
        self.assertEqual(result.html.count('type="checkbox"'), 2)
        self.assertIn("checked", result.html)

    def test_html_is_escaped(self):
        result = self._render("正常 <script>alert(1)</script>\n")
        self.assertNotIn("<script>", result.html)
        self.assertIn("&lt;script&gt;", result.html)

    def test_javascript_url_neutralized(self):
        result = self._render("[点我](javascript:alert(1))\n")
        self.assertNotIn("javascript:", result.html)

    def test_strip_markdown_removes_callout_marker(self):
        text = markdown.strip_markdown("> [!warning] 注意\n> 抗性倍数必须写清楚")
        self.assertNotIn("warning", text)
        self.assertIn("抗性倍数", text)


class SiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write(self.root / "xwiki.json", json.dumps({"vault": "vault", "index_dir": "index"}))
        _write(
            self.root / "vault" / "20-Pests" / "草地贪夜蛾.md",
            "---\ntype: pest\ntitle: 草地贪夜蛾\naliases: [FAW]\nstatus: draft\n"
            "scientific_name: Spodoptera frugiperda\nupdated: 2026-01-01\ntags: [pest]\n---\n"
            "# 草地贪夜蛾\n\n> [!abstract] 一句话\n> 玉米上的迁飞性害虫。\n\n"
            "## 识别\n\n头部有倒 Y 纹，用 [[氯虫苯甲酰胺]] 防治。\n\n"
            "## 关联笔记\n\n- [[氯虫苯甲酰胺]]\n",
        )
        _write(
            self.root / "vault" / "40-Chemicals" / "氯虫苯甲酰胺.md",
            "---\ntype: chemical\ntitle: 氯虫苯甲酰胺\nirac_group: 28\n---\n"
            "# 氯虫苯甲酰胺\n\n## 作用机理\n\n鱼尼丁受体抑制剂，[[草地贪夜蛾]] 上常用。\n",
        )
        _write(
            self.root / "vault" / "10-Maps" / "玉米害虫.md",
            "---\ntype: moc\ntitle: 玉米害虫\n---\n# 玉米害虫\n\n- [[草地贪夜蛾]]\n",
        )
        _write(
            self.root / "vault" / "20-Pests" / "内部.md",
            "---\ntype: pest\ntitle: 内部\nsearchable: false\n---\n# 内部\n\n秘密数据。\n",
        )
        _write(
            self.root / "vault" / "80-Experiments" / "试验一.md",
            "---\ntype: labnote\ntitle: 试验一\n---\n# 试验一\n\n未发表数据。\n",
        )
        self.ctx = Ctx(root=self.root)
        index_mod.build(self.ctx, quiet=True)
        self.out = self.root / "site"

    def tearDown(self):
        self.tmp.cleanup()

    def _built(self, **kwargs):
        site.build(self.ctx, self.out, quiet=True, **kwargs)
        return json.loads((self.out / "notes.json").read_text(encoding="utf-8"))

    def test_build_pages_and_links(self):
        data = self._built()
        rels = {note["rel"] for note in data["notes"]}
        self.assertIn("20-Pests/草地贪夜蛾.md", rels)
        self.assertNotIn("20-Pests/内部.md", rels)
        page = self.out / urllib.parse.unquote(
            next(n["url"] for n in data["notes"] if n["stem"] == "草地贪夜蛾")
        )
        html = page.read_text(encoding="utf-8")
        self.assertIn("草地贪夜蛾", html)
        self.assertNotIn('class="broken-link"', html)
        self.assertIn("../notes/%E6%B0%AF%E8%99%AB%E8%8B%AF%E7%94%B2%E9%85%B0%E8%83%BA.html", html)

    def test_search_index_and_anchors(self):
        self._built()
        index = json.loads((self.out / "search-index.json").read_text(encoding="utf-8"))
        self.assertGreater(len(index["chunks"]), 0)
        for chunk in index["chunks"]:
            if chunk.get("anchor"):
                page = self.out / urllib.parse.unquote(chunk["url"])
                self.assertIn('id="%s"' % chunk["anchor"], page.read_text(encoding="utf-8"))

    def test_public_excludes_sensitive_paths(self):
        data = self._built(public=True)
        rels = {note["rel"] for note in data["notes"]}
        self.assertNotIn("80-Experiments/试验一.md", rels)

    def test_unsearchable_can_be_included(self):
        data = self._built(include_unsearchable=True)
        self.assertIn("20-Pests/内部.md", {note["rel"] for note in data["notes"]})

    def test_needs_rebuild(self):
        self._built()
        self.assertFalse(site.needs_rebuild(self.ctx, self.out))
        note = self.root / "vault" / "20-Pests" / "草地贪夜蛾.md"
        stamp = note.stat().st_mtime + 30
        os.utime(note, (stamp, stamp))
        self.assertTrue(site.needs_rebuild(self.ctx, self.out))

    def test_media_copied(self):
        media = self.root / "vault" / "90-Attachments" / "leaf.png"
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"\x89PNG\r\n\x1a\n")
        note = self.root / "vault" / "20-Pests" / "草地贪夜蛾.md"
        note.write_text(
            note.read_text(encoding="utf-8") + "\n![叶片](90-Attachments/leaf.png)\n",
            encoding="utf-8",
        )
        self._built()
        self.assertTrue((self.out / "media" / "leaf.png").is_file())
        page = self.out / urllib.parse.unquote(
            next(n["url"] for n in json.loads((self.out / "notes.json").read_text(encoding="utf-8"))["notes"] if n["stem"] == "草地贪夜蛾")
        )
        self.assertIn("../media/leaf.png", page.read_text(encoding="utf-8"))

    def test_ask_api_flag(self):
        self._built(ask_api="/api")
        html = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn('"askApi": "/api"', html)
        self.assertIn("问一句", html)

    def test_static_has_no_ask_tab(self):
        self._built()
        html = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("问一句", html)


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._quiet = os.environ.get("XWIKI_WEB_QUIET")
        os.environ["XWIKI_WEB_QUIET"] = "1"
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        _write(root / "xwiki.json", json.dumps({"vault": "vault", "index_dir": "index"}))
        _write(
            root / "vault" / "20-Pests" / "草地贪夜蛾.md",
            "---\ntype: pest\ntitle: 草地贪夜蛾\n---\n# 草地贪夜蛾\n\n## 识别\n\n头部有倒 Y 纹，用 [[氯虫苯甲酰胺]]。\n",
        )
        _write(
            root / "vault" / "40-Chemicals" / "氯虫苯甲酰胺.md",
            "---\ntype: chemical\ntitle: 氯虫苯甲酰胺\n---\n# 氯虫苯甲酰胺\n\n## 机理\n\n鱼尼丁受体。\n",
        )
        cls.ctx = Ctx(root=root)
        index_mod.build(cls.ctx, quiet=True)
        cls.out = root / "site"
        site.build(cls.ctx, cls.out, ask_api="/api", quiet=True)
        cls.app = App(cls.ctx, cls.out, token="s3cret", rate_limit=5)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(cls.app))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()
        if cls._quiet is None:
            os.environ.pop("XWIKI_WEB_QUIET", None)
        else:
            os.environ["XWIKI_WEB_QUIET"] = cls._quiet

    def _url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def test_index(self):
        with urllib.request.urlopen(self._url("/")) as resp:
            body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertIn(b"xwiki", body.lower())

    def test_gzip_for_search_index(self):
        req = urllib.request.Request(self._url("/search-index.json"), headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
            data = json.loads(gzip.decompress(resp.read()).decode("utf-8"))
            self.assertGreater(len(data["chunks"]), 0)

    def test_search_api(self):
        payload = json.dumps({"q": "倒 Y 纹", "k": 3}).encode("utf-8")
        req = urllib.request.Request(
            self._url("/api/search"), data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(data["hits"])
        self.assertEqual(data["hits"][0]["title"], "草地贪夜蛾")

    def test_ask_requires_token(self):
        payload = json.dumps({"q": "怎么识别"}).encode("utf-8")
        req = urllib.request.Request(
            self._url("/api/ask"), data=payload, headers={"Content-Type": "application/json"}
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 401)

    def test_ask_with_token(self):
        payload = json.dumps({"q": "怎么识别草地贪夜蛾"}).encode("utf-8")
        req = urllib.request.Request(
            self._url("/api/ask"),
            data=payload,
            headers={"Content-Type": "application/json", "X-Ask-Token": "s3cret"},
        )
        with mock.patch("xwiki.server.answer.ask", return_value="## 结论\n\n头部有倒 Y 纹 [[草地贪夜蛾]]") as fake:
            with mock.patch("xwiki.server.llm.resolve", return_value=None):
                with urllib.request.urlopen(req) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(data["answer"], "## 结论\n\n头部有倒 Y 纹 [[草地贪夜蛾]]")
        self.assertTrue(data["sources"])
        self.assertTrue(fake.called)


if __name__ == "__main__":
    unittest.main()
