# paper-worker

输入 arXiv 链接、编号或本地 PDF，按目标 Obsidian Vault 的写作规则生成或复用笔记。同步 Zotero 时，书目加入选定分类，原文作为子附件保存。正式笔记保留 Personal Notes 和人工维护的属性。

<table>
  <tr>
    <th width="50%">论文入库</th>
    <th width="50%">搜索 Zotero 子分类</th>
  </tr>
  <tr>
    <td><a href="docs/screenshots/import-paper.png"><img src="docs/screenshots/import-paper.png" alt="输入 arXiv 链接，确认 Obsidian 仓库和 Zotero 目标分类" /></a></td>
    <td><a href="docs/screenshots/zotero-collections.png"><img src="docs/screenshots/zotero-collections.png" alt="按“机器学习”筛选分类，查看 Transformer 的完整路径" /></a></td>
  </tr>
</table>

## 快速开始

在仓库根目录打开 PowerShell，用 Python 3.10 或更高版本安装，然后获取第一篇论文。

```powershell
if (!(Test-Path '.venv')) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -e ".[queue]"
.\.venv\Scripts\paper-worker.exe fetch 1706.03762v1 --json
```

生成分析时需先登录 Codex CLI。可用 `.\.venv\Scripts\paper-worker.exe gui` 或已有桌面快捷方式打开界面，在「设置」选择 Vault 根目录。使用本地同步时先打开 Zotero 10+，启用[本地 API](https://www.zotero.org/support/dev/web_api/v3/local_api)。

## 桌面入库

1. 粘贴 arXiv 链接或编号，也可以拖入单篇 PDF、选择文件或把文件拖到 Windows 快捷方式上。启动时只填入来源，确认后再运行。
2. 勾选 Zotero 时，点「选择 Zotero 目标分类」，输入任意层级的名称筛选。选中后核对完整路径。开始入库时，选择会保存到本机 `zotero.collection_key`，下次默认选中。新建分类后可点「刷新」。未选择或分类失效时不会写到根目录。
3. 点「开始入库」生成或复用分析。已有笔记只缺附件或分类时，也可用「仅同步 Zotero」，不会调用 Codex，也不会改动笔记。Zotero 可能为多个写入步骤分别请求授权。已有条目保留其他分类，已存储的相同文件直接复用，文件不同则保留原附件。
4. 顶部显示 Codex 账户周额度已用比例及本地重置时间。启动和任务结束后自动更新，也可点击刷新。该数值包含账户其他任务，读取失败不阻止入库。运行日志默认折叠。

### 本地 PDF

优先采用 PDF 属性、首页标题或文件名。识别到明确 DOI 时，分析和书目同步会用 DOI 查询 [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)，查不到时沿用本地信息。未知年份留空。本地 PDF 以期刊文章类型登记，建议核对缺少 DOI 的条目。原文件不移动，分析使用运行目录内的副本。按内容 SHA-256 识别同一文件，名称变化不影响复用。已有关联笔记但文件版本不同时需人工核对。纯图片扫描件请先 OCR，或仅同步 Zotero 附件。

## 两处配置

| 位置 | 内容 |
| --- | --- |
| 本机 `config.yaml` | Vault 路径 `obsidian_vault_dir`、`cache_dir`、Codex 和 Zotero/GitHub/Supabase 设置。源码安装默认使用项目根目录，wheel 安装默认使用 `~/.paper-worker/`。CLI 支持 `--config <path>`。 |
| Vault 根目录 `.paper-worker.toml` | 可同步的论文/综述目录、模板、写作规则、Skill、可选范例和格式要求。所有路径相对 Vault 根目录。 |

本地配置的完整字段见 [config.example.yaml](config.example.yaml)。运行缓存默认在本地配置旁的 `.cache/`。为支持原子提交，将缓存设在与 Vault 相同的卷上、Vault 目录之外。分析正文、简短 JSON 索引、快照和失败草稿均在运行目录内。

**Athena 迁移**只需将 [示例合约](examples/athena/.paper-worker.toml) 复制为 Vault 根目录的 `.paper-worker.toml`，即可沿用已有 paper-analysis Skill、模板和 Attention 范例。wheel 安装的示例位于安装环境的 `share/paper-worker/examples/athena/`。已有合约可逐项对照。其他 Vault 可从空目录开始；默认将新笔记写入 `papers/` 或 `surveys/`，不强制公式或 admonition。

## 命令

```powershell
.\.venv\Scripts\paper-worker.exe collections
.\.venv\Scripts\paper-worker.exe gui "D:\Papers\article.pdf"
.\.venv\Scripts\paper-worker.exe run "D:\Papers\article.pdf" --collection ABCD1234
.\.venv\Scripts\paper-worker.exe lookup 1706.03762v1 --json
.\.venv\Scripts\paper-worker.exe ensure 1706.03762v1 --json
.\.venv\Scripts\paper-worker.exe run 1706.03762 --no-obsidian --no-zotero
.\.venv\Scripts\paper-worker.exe sync-zotero 1706.03762
.\.venv\Scripts\paper-worker.exe poll --limit 3
```

将示例 `ABCD1234` 替换为 `collections` 列出的目标分类 key。GUI 已记住目标时可省略 `--collection`。CLI 的 `run`、`ensure`、`sync-zotero` 支持单次指定分类。未配置 Zotero 分类且仅需笔记时可加 `--no-zotero`。远程队列仅接受 arXiv 来源。

`fetch` 将元数据、PDF 和提取文本写到本机缓存，无需配置 Vault、Codex 或 Zotero。下游工具可按 JSON 中的绝对路径读取已取得的文件。

`lookup` 只读。指定版本且按 arXiv ID 命中笔记时可离线查询；未指定版本或需按 DOI/标题补查时会请求 arXiv 元数据。`ensure` 和默认的 `run` 会在下载 PDF 前检查复用。同一版本的合格草稿直接返回 `reused`、`analysis_status: incomplete` 和 `reviewed: false`。新生成的草稿也标为未评审。GUI 和 `run` 在启用 Zotero 时仍会核对分类和附件，必要时重新获取原文。Agent 调用 `ensure` 命中笔记时继续跳过下载与书目写入。

## 文档

- [开发与下游对接](docs/DEVELOPMENT.md) — CLI 接口、Literature Review 调用示例和测试命令。
- [版本计划](docs/PROJECT_PLAN.md) — v0.2 的交付范围、验收条件和后续任务。
- [验证记录](docs/VERIFICATION.md) — 自动化测试、真实 arXiv 调用和实际联调进度。
