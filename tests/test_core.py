import json
import tempfile
import unittest
from pathlib import Path

from xwiki import frontmatter, index as index_mod, retrieve, vault
from xwiki.bm25 import BM25Index
from xwiki.config import Ctx
from xwiki.tokenize import tokenize


class TestTokenize(unittest.TestCase):
    def test_chinese_bigrams(self):
        tokens = tokenize("草地贪夜蛾")
        self.assertIn("草地", tokens)
        self.assertIn("夜蛾", tokens)

    def test_english_words(self):
        tokens = tokenize("Bt Cry1Ac 抗性")
        self.assertIn("bt", tokens)
        self.assertIn("cry1ac", tokens)

    def test_stopwords_removed(self):
        self.assertNotIn("the", tokenize("the resistance"))

    def test_fullwidth_normalized(self):
        self.assertIn("2024", tokenize("２０２４"))


class TestFrontmatter(unittest.TestCase):
    def test_scalars_and_inline_list(self):
        text = "---\ntype: pest\ntags: [a, b]\n---\n正文"
        meta, body, start = frontmatter.split(text)
        self.assertEqual(meta["type"], "pest")
        self.assertEqual(meta["tags"], ["a", "b"])
        self.assertEqual(body.strip(), "正文")
        self.assertEqual(start, 5)

    def test_block_list(self):
        text = "---\naliases:\n  - 秋粘虫\n  - FAW\n---\n"
        meta, _, _ = frontmatter.split(text)
        self.assertEqual(meta["aliases"], ["秋粘虫", "FAW"])

    def test_quoted_value(self):
        meta, _, _ = frontmatter.split('---\ntitle: "含: 冒号"\n---\n')
        self.assertEqual(meta["title"], "含: 冒号")

    def test_no_frontmatter(self):
        meta, body, start = frontmatter.split("# 标题\n正文")
        self.assertEqual(meta, {})
        self.assertEqual(start, 1)

    def test_roundtrip(self):
        meta = {"type": "pest", "tags": ["a", "b"], "title": "草地: 贪夜蛾"}
        dumped = frontmatter.dump(meta)
        again, _, _ = frontmatter.split(dumped + "正文")
        self.assertEqual(again["tags"], ["a", "b"])
        self.assertEqual(again["title"], "草地: 贪夜蛾")


class TestBM25(unittest.TestCase):
    def test_ranking(self):
        chunks = [
            {"rel": "a.md", "stem": "a", "title": "抗药性监测", "heading": "", "text": "抗药性监测 方法 生物测定 LC50"},
            {"rel": "b.md", "stem": "b", "title": "水稻害虫", "heading": "", "text": "水稻 二化螟 枯心 白穗"},
        ]
        bm = BM25Index(chunks)
        hits = bm.search("抗药性 监测", limit=2)
        self.assertEqual(hits[0][0], 0)

    def test_serialization(self):
        chunks = [{"rel": "a.md", "stem": "a", "title": "t", "heading": "", "text": "苏云金芽孢杆菌 Bt"}]
        bm = BM25Index(chunks)
        again = BM25Index.from_dict(bm.to_dict())
        self.assertEqual(again.n, 1)
        self.assertEqual(again.search("Bt")[0][0], 0)

    def test_empty_query(self):
        bm = BM25Index([{"rel": "a.md", "stem": "a", "title": "t", "heading": "", "text": "x"}])
        self.assertEqual(bm.search(""), [])


class TestChunking(unittest.TestCase):
    def _note(self, body):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        tmp.write("---\ntype: pest\ntitle: 测试虫\n---\n" + body)
        tmp.close()
        path = Path(tmp.name)
        return vault.load_note(path, path.parent)

    def test_heading_path(self):
        note = self._note("# 测试虫\n\n## 防治\n\n内容一\n")
        chunks = vault.chunks_for(note)
        heads = " | ".join(c.heading for c in chunks)
        self.assertIn("防治", heads)

    def test_link_list_section_skipped(self):
        note = self._note("## 关联笔记\n\n- [[二化螟]]\n- [[赤眼蜂]]\n")
        self.assertEqual(vault.chunks_for(note), [])

    def test_body_links_still_kept(self):
        note = self._note("## 防治\n\n用 [[苏云金芽孢杆菌]] 防治低龄幼虫效果较好，注意傍晚施药。\n")
        chunks = vault.chunks_for(note)
        self.assertEqual(len(chunks), 1)
        self.assertIn("苏云金芽孢杆菌", chunks[0].text)


class TestLinks(unittest.TestCase):
    def test_strip_alias_and_heading(self):
        self.assertEqual(vault.extract_links("[[草地贪夜蛾|FAW]]"), ["草地贪夜蛾"])
        self.assertEqual(vault.extract_links("[[草地贪夜蛾#识别]]"), ["草地贪夜蛾"])

    def test_ignore_code(self):
        self.assertEqual(vault.extract_links("`[[链接]]`"), [])
        self.assertEqual(vault.extract_links("```\n[[x]]\n```"), [])

    def test_ignore_http_markdown_links(self):
        self.assertEqual(vault.extract_links("[a](https://example.com)"), [])

    def test_link_key(self):
        self.assertEqual(vault.link_key("20-Pests/草地贪夜蛾.md"), "草地贪夜蛾")
        self.assertEqual(vault.link_key("草地贪夜蛾"), vault.link_key("草地贪夜蛾.md"))


class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "vault" / "20-Pests").mkdir(parents=True)
        (root / "xwiki.json").write_text(json.dumps({"vault": "vault", "index_dir": "index"}), encoding="utf-8")
        (root / "vault" / "20-Pests" / "草地贪夜蛾.md").write_text(
            "---\ntype: pest\ntitle: 草地贪夜蛾\naliases: [FAW]\n---\n"
            "# 草地贪夜蛾\n\n## 抗药性\n\n对双酰胺类药剂抗性风险中高，需轮换用药。\n",
            encoding="utf-8",
        )
        (root / "vault" / "20-Pests" / "二化螟.md").write_text(
            "---\ntype: pest\ntitle: 二化螟\n---\n"
            "# 二化螟\n\n## 为害\n\n水稻分蘖期造成枯心，穗期造成白穗。\n",
            encoding="utf-8",
        )
        self.ctx = Ctx(root=root)
        index_mod.build(self.ctx, quiet=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_search_finds_species(self):
        hits = retrieve.search(self.ctx, "草地贪夜蛾 抗性", top_k=3)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["stem"], "草地贪夜蛾")

    def test_search_respects_per_note(self):
        hits = retrieve.search(self.ctx, "水稻 枯心", top_k=5, per_note=1)
        self.assertLessEqual(len([h for h in hits if h["stem"] == "二化螟"]), 1)

    def test_no_hit(self):
        self.assertEqual(retrieve.search(self.ctx, "量子纠缠"), [])

    def test_staleness_detects_change(self):
        self.assertIsNone(index_mod.staleness(self.ctx))
        new_note = self.ctx.vault_dir / "20-Pests" / "褐飞虱.md"
        new_note.write_text("---\ntype: pest\n---\n# 褐飞虱\n", encoding="utf-8")
        self.assertIsNotNone(index_mod.staleness(self.ctx))

    def test_searchable_false_excluded(self):
        hidden = self.ctx.vault_dir / "20-Pests" / "内部.md"
        hidden.write_text("---\ntype: pest\nsearchable: false\n---\n# 内部\n\n秘密数据 只给自己看\n", encoding="utf-8")
        index_mod.build(self.ctx, quiet=True)
        self.assertEqual(retrieve.search(self.ctx, "秘密数据"), [])


if __name__ == "__main__":
    unittest.main()
