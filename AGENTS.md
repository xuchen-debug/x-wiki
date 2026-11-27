# AGENTS.md

给 AI 助手（Claude Code / DSH / Cursor / Copilot）的维护说明。人也可以读。

## 这个仓库是什么

`vault/` 是一个 Obsidian 知识库，`xwiki/` 是配套的检索与问答 CLI。你的工作是**维护 `vault/` 里的 Markdown 笔记**，不是改程序（除非用户明确要求）。

## 目录职责

| 目录 | 放什么 | 一张卡几件事 |
| --- | --- | --- |
| `00-Inbox/` | 未整理内容 | 可以乱 |
| `10-Maps/` | 内容地图（MOC） | 只放链接和视角 |
| `20-Pests/` | 害虫物种 | 一件事 |
| `30-Beneficials/` | 天敌 | 一件事 |
| `40-Chemicals/` | 农药有效成分 | 一件事 |
| `50-Methods/` | 实验/调查方法 | 一件事，要能照着做 |
| `60-Concepts/` | 概念 | 一件事 |
| `70-Literature/` | 文献笔记 | 一篇一篇 |
| `80-Experiments/` | 用户自己的试验 | 一次一次 |
| `90-Attachments/` | 文件 | 不放笔记 |
| `_templates/` | 模板 | 用 `{{title}}` `{{date}}` 占位 |

## frontmatter 规范

```yaml
---
type: pest | beneficial | chemical | method | concept | literature | moc | qa | labnote | meta
title: 中文名
aliases: [别名, 英文名, 学名]     # 影响 [[链接]] 能否解析
tags: [pest, 鳞翅目]
status: stub | draft | reviewed | example
updated: 2026-11-23
sources: ["[[Zhang2024-FAW]]"]
searchable: false                  # 可选，true 时省略
---
```

物种卡额外字段：`scientific_name` `order` `family` `crops`
药剂卡额外字段：`english_name` `cas` `irac_group` `mode_of_action`

## 硬规则

1. **不编造数字。** LC50、抗性倍数、剂量、防治指标、年份、占比 —— 没有来源就写 `> [!todo]` 占位，**绝不填估算值或"典型值"**。
2. **不编造文献。** 不确定的 DOI / 作者 / 年份不要写。需要文献时，让用户提供 DOI 或明说"这里需要补文献"。
3. **每张新卡至少 1 个 `[[链接]]`**，否则它是孤儿。优先链到已有的物种/药剂/方法卡。
4. **中文正文，专业标识保留原文**（学名、药剂英文名、IRAC 分组、基因名）。
5. **追加优于新建。** 新事实先看有没有对应的卡，有就加进去，没有再新建。
6. **改完跑 `xwiki index`**，让检索跟上。
7. 拿不准就标 `status: stub` + `> [!todo]`，**不要用流畅的文字掩盖空洞**。

## 常见任务

### 整理一篇文献

```bash
xwiki add-doi 10.xxxx/xxxx        # 生成卡片骨架
```

然后填：`## 一句话结论`（必须）、`## 材料与方法`（可复用的参数写具体）、`## 主要结果`（只留支撑结论的 2–3 个数据）、`## 与我的课题关系`、`## 可引用的点`。最后把它链到相关物种卡/药剂卡。

### 往物种卡里补内容

先读整张卡，理解现有结构，再在对应小节追加。**不要重排已有内容**，不要删除用户的 `> [!question]`。

### 回答专业问题

先 `xwiki search "关键词"` 看库里有什么。库里有就基于库回答并给 `[[链接]]`；库里没有就直说"库里没有"，并给出应该查的方向（关键词、文献类型）。**不要用通用知识冒充库内知识。**

### 体检

```bash
xwiki links      # 断链 / 孤儿 / 空壳
xwiki stats      # 数量与类型分布
```

## 命令速查

```bash
xwiki index              # 建索引（改完笔记必跑）
xwiki search "词"        # 只检索
xwiki ask "问题"         # 检索 + 回答
xwiki ask "问题" -n      # 只看 prompt，不调模型
xwiki new pest "名字"    # 按模板新建
xwiki add-doi <doi>      # DOI → 文献卡
xwiki site --public      # 生成网站（公网发布用）
xwiki serve              # 本地起网站（搜索 + 问答）
xwiki links              # 链接体检
xwiki doctor             # 环境自检
```

## 禁止

- 批量重写用户已有的笔记（除非明确要求）
- 删除 `90-Attachments/` 里的文件
- 把 `80-Experiments/` 的内容发到云端 API（那是未发表数据）
- 修改 `xwiki.json` 里的模型配置而不告知用户
- 手改 `site/` 里的生成物（要改就改 `vault/` 再 `xwiki site`）
- 在笔记里写入"根据资料显示""综上所述"这类空话
