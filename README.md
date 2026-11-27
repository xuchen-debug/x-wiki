# x-wiki

给昆虫学 / 害虫防治方向研究生的个人知识库：**在 Obsidian 里点着看，在终端里问着查，在浏览器里搜着看**。

这不是一套笔记模板，而是三层结构：

| 层 | 在哪里 | 做什么 | 为什么这样设计 |
| --- | --- | --- | --- |
| **知识层** | `vault/**/*.md` | 你写、你读、互相链接 | 文件是唯一事实源；Git 可版本化；十年后还能用任何编辑器打开 |
| **检索层** | `index/`（可删可重建） | BM25 + 可选向量 | 不依赖云服务，离线可用；中文按"单字 + 二元组"切，不用装分词库 |
| **表达层** | 本地或云端模型 | 把检索到的片段组织成答案 | 模型只是**表达器**，不是知识源 |

核心原则只有一条：**每个结论都要能点回笔记**。模型引用的格式就是 Obsidian 的 `[[链接]]`，所以回答可以直接粘进笔记用。

```
        你写笔记                     提问
           │                          │
           ▼                          ▼
   vault/*.md  ──索引──►  index/bm25.json  ──检索──►  top-k 片段
        ▲                  （+ vectors）                  │
        │                                                  ▼
        └────────── [[出处链接]] ◄──── 模型组织语言 ◄──── prompt
```

## 现在有什么

- **28 篇示范笔记**（25 篇进检索）：5 个害虫、4 个天敌、4 个药剂、3 个方法、3 个概念、6 张内容地图
- **零依赖 CLI**：只用 Python 标准库，Python 3.9+ 就能跑
- **可发布的网站**：`xwiki site` 生成静态站（浏览器内 BM25 搜索），`xwiki serve` 加上带出处的问答 API
- 命令：`index` `search` `ask` `chat` `site` `serve` `new` `add-doi` `pdf` `links` `stats` `doctor` `open`

> [!IMPORTANT] 示范笔记的定位
> 内容是按教科书级共识写的**骨架**，具体数字（LC50、抗性倍数、剂量、防治指标）**故意留空并标了 `> [!todo]`**。
> 这是设计而不是遗漏——科研知识库最怕"看起来完整但没有出处"。你的任务是把它们换成你文献里的真实数据。

## 5 分钟跑起来

### 1）用 Obsidian 打开

下载 [Obsidian](https://obsidian.md) → **打开文件夹作为仓库** → 选这个项目里的 `vault/` 目录。

你会看到 `10-Maps/00-开始在这里.md`，从那里开始点。

### 2）建索引

```bash
cd ~/x-wiki
python3 -m xwiki index
```

### 3）配一个模型（二选一）

**A. 云端（快、便宜，适合非保密内容）**

```bash
cp .env.example .env
# 编辑 .env，填 XWIKI_API_KEY=sk-...
```

`xwiki.json` 里默认已经指向 DeepSeek（`https://api.deepseek.com/v1` + `deepseek-chat`）。换别家只改 `base_url` / `model`，见 [docs/配置与模型.md](docs/配置与模型.md)。

**B. 本地（免费、数据不出机器，适合未发表数据）**

```bash
# 先装 Ollama：https://ollama.com
ollama pull qwen2.5:7b-instruct
```

`llm.provider` 设成 `auto` 时，没有 API Key 就会自动用本地 Ollama。

### 4）问一句

```bash
python3 -m xwiki ask "玉米心叶期防治草地贪夜蛾，用什么药、什么时候打最合适"
```

输出形如：

```
## 结论
心叶期是唯一有效的窗口，幼虫钻入心叶前（1–3 龄）必须打……

## 依据
- ……心叶期施药效果最好 [[草地贪夜蛾]]
- 甲维盐（IRAC 6）、氯虫苯甲酰胺（IRAC 28）…… [[甲氨基阿维菌素苯甲酸盐]] [[氯虫苯甲酰胺]]

## 资料缺口
笔记里没有本地的防治指标数值，需要查当地植保站发布的标准……

来源（Obsidian 里可直接点开）：
  [[草地贪夜蛾]] §防治方法 > 化学防治
      20-Pests/草地贪夜蛾.md:79
```

想让它变方便，装一个全局命令：

```bash
python3 -m pip install --user -e .
xwiki ask "褐飞虱为什么难防"
```

或者直接用包装脚本（不安装也能从任意目录运行）：

```bash
export PATH="$HOME/x-wiki/bin:$PATH"
xwiki doctor
```

## 三种用法

### Obsidian 里「点着看」

- 从 `10-Maps/00-开始在这里.md` 进入，顺着 `[[链接]]` 走
- `Ctrl/Cmd + O` 快速切换笔记；`Ctrl/Cmd + G` 看关系图
- 装了 **Dataview** 插件后，地图里的查询会自动生成表格（没装就显示成代码块，不影响阅读）
- 笔记里的 `> [!todo]` / `> [!warning]` 是原生 Callout，不需要插件

推荐插件和设置见 [docs/Obsidian设置.md](docs/Obsidian设置.md)。

### 终端里「问着查」

```bash
# 只检索，不花钱、不联网
xwiki search "抗性倍数怎么分级"

# 问答（带出处）
xwiki ask "二化螟对氯虫苯甲酰胺的抗性现在什么水平"

# 只看看会喂给模型什么（调试用，不调用模型）
xwiki ask "浸叶法怎么做" -n

# 多轮对话
xwiki chat

# 把这次问答存成笔记，回流进知识库
xwiki ask "..." --save --open
```

`--save` 会把问答写进 `vault/00-Inbox/QA/`，带 frontmatter 和来源表，标了「未经核对」。**这是知识回流的关键动作**：问出来的东西不落盘，下次还得重问。

### 浏览器里「搜着看 / 问着查」

```bash
# 本地：页面 + 搜索 + 问答，改笔记自动重建
xwiki serve --open --watch

# 生成静态站：只有搜索，产物在 site/，可直接丢给 GitHub Pages
xwiki site --public
```

搜索是纯前端的：构建时把笔记切片写进 `search-index.json`，浏览器里用和 CLI 同一套分词 + BM25。静态托管也能搜，不需要后端；**问答**需要服务端持有模型 Key，所以只有 `serve`（或 `--ask-api` 指向的服务）才有。

发布范围、GitHub Pages / Docker / VPS 部署、口令与限流，见 [docs/发布网站.md](docs/发布网站.md)。

## 文献怎么进来

| 来源 | 命令 | 说明 |
| --- | --- | --- |
| DOI | `xwiki add-doi 10.1016/j.cropro.2020.105xxx` | 走 Crossref 拉题录 + 摘要，生成结构化文献卡 |
| PDF | `xwiki pdf ~/Downloads/xxx.pdf` | 需要 `pip install --user pypdf`；双栏论文提取质量一般，当摘录用 |
| Zotero | 导出 BibTeX / 手动 | 目前建议：DOI 批量导，Zotero 只做管理 |
| 自己写 | `xwiki new literature "作者年份-关键词"` | 套模板 |

**一篇文献笔记的最小可用标准**：有 `## 一句话结论`，有 `doi`，并且至少链到 1 个物种卡或方法卡。做不到就先标 `status: abstract-only`，别假装读完了。

## 命令速查

| 命令 | 干什么 |
| --- | --- |
| `xwiki index` | 扫 vault 建索引（秒级，每次改完笔记跑一下） |
| `xwiki index --embed` | 同时算向量（需嵌入模型，见配置文档） |
| `xwiki search "关键词"` | 只检索，不调用模型 |
| `xwiki ask "问题"` | 检索 + 模型回答 + 出处 |
| `xwiki ask "问题" -n` | dry-run：只看检索结果和 prompt |
| `xwiki ask "问题" --save --open` | 存进 `00-Inbox/QA` 并用 Obsidian 打开 |
| `xwiki chat` | 对话模式（`/help` 看命令） |
| `xwiki site` | 生成静态网站到 `site/`（搜索 + 分类浏览） |
| `xwiki serve` | 起网站：页面 + 搜索 + 问答 API |
| `xwiki new pest "稻纵卷叶螟"` | 按模板新建笔记 |
| `xwiki add-doi <doi>` | 按 DOI 建文献笔记 |
| `xwiki pdf <路径>` | PDF 抽文本成草稿 |
| `xwiki links` | 断链 / 孤儿笔记 / 空壳笔记体检 |
| `xwiki stats` | 知识库概况 |
| `xwiki doctor` | 环境自检（先跑这个） |
| `xwiki open "草地贪夜蛾"` | 在 Obsidian 里打开指定笔记 |

## 目录结构

```
x-wiki/
├── vault/                  ← Obsidian 仓库（知识层，唯一事实源）
│   ├── 00-Inbox/           速记、待整理、QA 存档
│   ├── 10-Maps/            内容地图（先看这里）
│   ├── 20-Pests/           害虫物种卡
│   ├── 30-Beneficials/     天敌卡
│   ├── 40-Chemicals/       药剂卡
│   ├── 50-Methods/         实验/调查方法
│   ├── 60-Concepts/        概念
│   ├── 70-Literature/      文献笔记
│   ├── 80-Experiments/     自己的试验（可选：排除出检索）
│   ├── 90-Attachments/     PDF、图片
│   └── _templates/         模板
├── xwiki/                  ← CLI 与网站源码（零依赖）
│   └── webassets/          站点 CSS / JS / 图标
├── site/                   ← 生成的网站，可删除重建（已 gitignore）
├── index/                  ← 检索索引，可删除重建（已 gitignore）
├── tests/                  单元测试
├── xwiki.json              配置
└── docs/                   说明书
```

## 必读：隐私与学术诚信

**1. 未发表数据不要发给云端模型，也不要发到公网。**
`80-Experiments/` 下的内容如果涉及未发表数据，用本地 Ollama，或者在 `xwiki.json` 的 `"exclude"` 里加上 `"80-Experiments"`，让它根本不进索引：

```json
"exclude": ["_templates", ".obsidian", ".trash", "node_modules", "90-Attachments", "80-Experiments"]
```

**2. 模型会编数字。**
prompt 里已经强制"资料里没有的具体数字不许编"，但这只是降低概率，不是消除。**任何 LC50、抗性倍数、剂量、年份，引用前必须回原文核对。**

**3. 引用要有层级。**
`笔记 → 文献笔记 → 原论文 DOI`。只有第一层不算数。

**4. 单篇笔记写 `searchable: false` 可以只给人看、不进检索。**
适合草稿、私人记录、格式示例。网站默认也不发布这类笔记（除非 `xwiki site --all`）。

**5. 公网发布用 `--public`。**
`xwiki site --public` / `xwiki serve --public` 会排除 `80-Experiments/` 和 `00-Inbox/`；`serve --public` 下问答检索也碰不到它们。发布前仍然要自己看一眼 `site/notes/` 的文件列表——**页面会把 frontmatter 里的额外字段显示出来**，别把私人备注写进 frontmatter。

## 常见问题

**Q：中文检索准不准？**
这套用"中文单字 + 二元组"做 BM25，"抗药性""二化螟""浸叶法"这类专业词命中率不错；实测 25 篇笔记里定位准确。笔记多了（>500 篇）再考虑加向量。

**Q：要不要开向量检索？**
先用纯 BM25 跑一个月。当出现"我记得写过但搜不到"的情况，再开 `embed`。向量能提升语义召回，但要多装一个模型、索引也变大。

**Q：为什么不直接把 PDF 全塞进去？**
因为"文件多"不等于"知识多"。检索质量取决于**笔记的颗粒度**：一张卡一件事、标题写清楚、术语统一。PDF 原文塞进去只会让检索变糊。

**Q：会不会锁死在这套工具上？**
不会。知识层就是纯 Markdown + YAML frontmatter，Obsidian、VS Code、GitHub 都能读。`index/` 与 `site/` 随时可删可重建，`xwiki/` 是几千行标准库代码，看得懂也改得动。

## 接下来可以做什么

- 装 Obsidian Git 插件，让整个 vault 自动版本化（写论文时能回溯"我什么时候改的这条结论"）
- 把 `xwiki` 包成 MCP server，让 Claude Desktop / Cursor 直接调用（`retrieve.search` 已经是纯函数，包一层就行）
- 给 `70-Literature` 加 Better BibTeX 自动同步
- 用 `80-Experiments` 记录每次毒力测定，积累自己的毒力基线数据库

细节文档：

- [docs/发布网站.md](docs/发布网站.md) — 静态发布 / 服务器部署 / 口令与限流
- [docs/工作流.md](docs/工作流.md) — 每天/每周怎么用，避免建完就荒
- [docs/配置与模型.md](docs/配置与模型.md) — DeepSeek / Ollama / 嵌入模型 / 成本
- [docs/Obsidian设置.md](docs/Obsidian设置.md) — 插件、模板、同步、手机端
- [AGENTS.md](AGENTS.md) — 让 AI 助手按规范维护这个库
