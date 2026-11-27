"""问答：拼 prompt → 调模型 → 带出处输出 → 可存回笔记库。"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional

from . import frontmatter, llm, retrieve
from .config import Ctx

SYSTEM_PROMPT = """你是一名昆虫学（害虫防治方向）的研究助理，服务对象是实验室里的研究生。

硬性规则：
1. 只根据【资料】回答。资料里没有的具体数字（LC50、抗性倍数、剂量、年份、占比等）绝对不要编造，也不要凭常识补齐。
2. 每条关键结论后用 [[笔记名]] 标注出处，笔记名直接照抄资料标题方括号里的内容。
3. 资料不足时：先回答能回答的部分，再在“资料缺口”里写明缺什么、该查什么关键词或哪类文献。
4. 用中文回答；物种学名、药剂英文名、IRAC 作用机理分组等专业标识保留原文。
5. 不要写“根据提供的资料”这类开场白，直接给内容。

输出格式（Markdown）：
## 结论
## 依据
## 资料缺口
"""


def build_messages(query: str, hits: List[dict]) -> List[Dict[str, str]]:
    context = retrieve.context_block(hits)
    user = "【资料】\n%s\n\n【问题】\n%s" % (context, query)
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def render_prompt(messages: List[Dict[str, str]]) -> str:
    out = []
    for msg in messages:
        out.append("### %s\n%s" % (msg["role"], msg["content"]))
    return "\n\n".join(out)


def ask(ctx: Ctx, query: str, hits: List[dict]) -> str:
    messages = build_messages(query, hits)
    return llm.chat(ctx, messages)


def _slug(text: str, limit: int = 48) -> str:
    text = text.strip().replace("\n", " ")
    text = re.sub(r'[\\/:*?"<>|#\[\]^]', "", text)
    text = re.sub(r"\s+", "-", text).strip("-.")
    return (text[:limit] or "answer").strip("-.")


def save(
    ctx: Ctx,
    query: str,
    answer: str,
    hits: List[dict],
    model: str = "",
) -> Path:
    folder = ctx.vault_dir / "00-Inbox" / "QA"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d")
    path = folder / ("%s-%s.md" % (stamp, _slug(query)))
    index = 1
    while path.exists():
        path = folder / ("%s-%s-%d.md" % (stamp, _slug(query), index))
        index += 1

    sources = []
    for hit in hits:
        link = "[[%s]]" % hit["stem"]
        if link not in sources:
            sources.append(link)

    meta = {
        "type": "qa",
        "question": query,
        "asked": time.strftime("%Y-%m-%d %H:%M"),
        "model": model or "unknown",
        "sources": sources,
        "tags": ["qa"],
        "status": "draft",
    }

    rows = ["| # | 笔记 | 章节 | 行 |", "| --- | --- | --- | --- |"]
    for i, hit in enumerate(hits, 1):
        rows.append(
            "| %d | [[%s]] | %s | %s |"
            % (i, hit["stem"], hit.get("heading") or "—", hit.get("line", ""))
        )

    body = "\n".join(
        [
            "# %s" % query,
            "",
            "## 回答",
            "",
            answer.strip(),
            "",
            "## 检索到的依据",
            "",
            "\n".join(rows),
            "",
            "> [!warning] 自动生成，未经核对",
            "> 数字与结论请回到原文核实后再引用。",
            "",
        ]
    )
    path.write_text(frontmatter.dump(meta) + "\n" + body, encoding="utf-8")
    return path


def to_json(query: str, answer: str, hits: List[dict], saved: Optional[Path]) -> str:
    return json.dumps(
        {
            "question": query,
            "answer": answer,
            "sources": [
                {
                    "note": hit["stem"],
                    "path": hit["rel"],
                    "heading": hit.get("heading", ""),
                    "line": hit.get("line", 1),
                }
                for hit in hits
            ],
            "saved": str(saved) if saved else None,
        },
        ensure_ascii=False,
        indent=2,
    )
