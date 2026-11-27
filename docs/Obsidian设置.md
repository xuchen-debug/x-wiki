# Obsidian 设置

## 打开仓库

Obsidian → 左下角「打开其他仓库」→ **打开文件夹作为仓库** → 选 `x-wiki/vault`。

不要选 `x-wiki` 根目录，那样 `xwiki.json`、`index/` 会混进文件树。

仓库名建议改成 `昆虫知识库`（设置 → 关于 → 仓库名），这样标题栏更好看。

## 推荐插件

核心功能不依赖任何插件。下面按"值不值得装"排序：

| 插件 | 用途 | 必要性 |
| --- | --- | --- |
| **Dataview** | 让笔记里的查询块变成真正的表格（地图里的 `dataview` 代码块） | 强烈推荐 |
| **Obsidian Git** | 自动 commit/push，写论文时能回溯"我什么时候改的结论" | 强烈推荐 |
| **Templater** | 更强的模板（日期、文件名变量、脚本） | 推荐 |
| **Advanced Tables** | 表格编辑对齐（这个库表格很多） | 推荐 |
| **QuickAdd** | 一键捕获到 Inbox | 可选 |
| **Excalidraw** | 画生活史、试验设计示意图 | 可选 |
| **Style Settings** | 调主题 | 可选 |

装法：设置 → 第三方插件 → 关闭安全模式 → 浏览 → 搜索安装 → 启用。

> 本仓库自带的 CSS 片段（`vault/.obsidian/snippets/xwiki.css`）已在 `appearance.json` 里启用，作用是限制正文宽度、优化表格。如果没生效：设置 → 外观 → CSS 片段 → 刷新。

## 必须改的几个设置

设置 → 文件与链接：

| 设置项 | 值 | 原因 |
| --- | --- | --- |
| 新笔记默认位置 | `00-Inbox` | 先捕获，后整理 |
| 附件默认位置 | `90-Attachments` | 别让 PDF 散落各处 |
| 使用 Wiki 链接 | **开** | 本库的引用格式就是 `[[...]]` |
| 自动更新内部链接 | 开 | 重命名笔记时不丢链接 |

快捷键建议绑两个：

- `Ctrl/Cmd + O`：快速切换（默认已有）
- `Ctrl/Cmd + Shift + N`：新建到 Inbox

## 模板

两种用法，二选一即可：

**A. 用 CLI（推荐，不用配插件）**

```bash
xwiki new pest "稻纵卷叶螟"
xwiki new method "稻苗浸渍法"
```

会读 `vault/_templates/<type>.md`，替换 `{{title}}` 和 `{{date}}`，自动放到对应目录。

**B. 用 Templater**

设置 → Templater → 模板文件夹设为 `_templates`，然后给不同目录配"新建时自动套模板"。

## Dataview 查询

地图笔记里的查询块长这样：

````markdown
```dataview
TABLE scientific_name AS 学名, status AS 状态, updated AS 更新
FROM "20-Pests"
SORT file.name ASC
```
````

没装插件时它显示为代码块，不影响阅读；装了之后自动变成表格。几个常用查询：

```dataview
// 所有待补的卡片
TABLE status, updated
FROM ""
WHERE status = "stub" OR status = "abstract-only"
SORT updated ASC
```

```dataview
// 这个月读过但没写结论的文献
TABLE year, journal
FROM "70-Literature"
WHERE !contains(file.content, "一句话结论")
```

```dataview
// 按标签看
LIST FROM #鳞翅目
```

## 关系图（Graph View）

`Ctrl/Cmd + G` 打开。这个库的图会呈现"地图—物种卡—药剂卡—方法卡"的星形结构：

- 如果某张卡是**孤立的点** → 它没被链接，`xwiki links` 会报出来
- 如果某张卡是**超大枢纽**（连了几十张） → 说明它承担了太多职责，考虑拆

## 搜索

- `Ctrl/Cmd + Shift + F` 全文搜索，支持 `tag:#抗药性`、`path:20-Pests`
- 语义/模糊查询用终端：`xwiki search "..."`
- 两者的分工：Obsidian 搜索适合"我知道关键词"，`xwiki` 适合"我知道要问什么"

## 同步与备份

| 方案 | 适合 | 注意 |
| --- | --- | --- |
| **Obsidian Git**（推荐） | 有 GitHub 账号 | 免费、有历史；别把 `.env` 提交上去 |
| Obsidian Sync | 不想折腾 | 付费，官方端到端加密 |
| iCloud / 坚果云 | 只在 Mac + iPhone | 可能冲突，别两台设备同时编辑 |

**手机上看**：把 vault 放进 iCloud/Obsidian Sync 即可阅读；`xwiki` 命令行只在电脑上用。

## 从 Obsidian 回到终端

在仓库根目录开一个终端，进去就有：

```bash
cd ~/x-wiki
xwiki ask "褐飞虱什么时候打药"
```

或者用 `xwiki open "草地贪夜蛾"` 从终端反向跳回 Obsidian。
