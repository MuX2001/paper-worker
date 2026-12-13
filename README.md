# paper-worker

输入一篇论文的 arXiv 链接或 ID，可以获取原文、复用已有分析，或让 Codex 按目标 Obsidian Vault 的写作规则生成笔记。新分析可关联 Zotero 书目。正式笔记保留 Personal Notes 和人工维护的属性。

## 快速开始

在仓库根目录打开 PowerShell，用 Python 3.10 或更高版本安装，然后获取第一篇论文。

```powershell
if (!(Test-Path '.venv')) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -e ".[queue]"
.\.venv\Scripts\paper-worker.exe fetch 1706.03762v1 --json
```

生成分析时需先登录 Codex CLI。可用 `.\.venv\Scripts\paper-worker.exe gui` 或已有桌面快捷方式打开界面，在 Settings 选择 Vault 根目录。使用 Zotero 本地模式时，先启动 Zotero 并启用本地 API。

## 两处配置

| 位置 | 内容 |
| --- | --- |
| 本机 `config.yaml` | Vault 路径 `obsidian_vault_dir`、`cache_dir`、Codex 和 Zotero/GitHub/Supabase 设置。源码安装默认使用项目根目录，wheel 安装默认使用 `~/.paper-worker/`。CLI 支持 `--config <path>`。 |
| Vault 根目录 `.paper-worker.toml` | 可同步的论文/综述目录、模板、写作规则、Skill、可选范例和格式要求。所有路径相对 Vault 根目录。 |

本地配置的完整字段见 [config.example.yaml](config.example.yaml)。运行缓存默认在本地配置旁的 `.cache/`。为支持原子提交，将缓存设在与 Vault 相同的卷上、Vault 目录之外。分析正文、简短 JSON 索引、快照和失败草稿均在运行目录内。

**Athena 迁移**只需将 [示例合约](examples/athena/.paper-worker.toml) 复制为 Vault 根目录的 `.paper-worker.toml`，即可沿用已有 paper-analysis Skill、模板和 Attention 范例。wheel 安装的示例位于安装环境的 `share/paper-worker/examples/athena/`。已有合约可逐项对照。其他 Vault 可从空目录开始；默认将新笔记写入 `papers/` 或 `surveys/`，不强制公式或 admonition。

## 命令

```powershell
.\.venv\Scripts\paper-worker.exe lookup 1706.03762v1 --json
.\.venv\Scripts\paper-worker.exe ensure 1706.03762v1 --json
.\.venv\Scripts\paper-worker.exe run 1706.03762 --no-obsidian --no-zotero
.\.venv\Scripts\paper-worker.exe sync-zotero 1706.03762
.\.venv\Scripts\paper-worker.exe poll --limit 3
```

`fetch` 将元数据、PDF 和提取文本写到本机缓存，无需配置 Vault、Codex 或 Zotero。下游工具可按 JSON 中的绝对路径读取已取得的文件。

`lookup` 只读。指定版本且按 arXiv ID 命中笔记时可离线查询；未指定版本或需按 DOI/标题补查时会请求 arXiv 元数据。`ensure` 和默认的 `run` 会在下载 PDF 前检查复用。同一版本的合格草稿直接返回 `reused`、`analysis_status: incomplete` 和 `reviewed: false`。新生成的草稿也标为未评审。已复用笔记的书目可用 `sync-zotero` 单独登记。

## 文档

- [开发与下游对接](docs/DEVELOPMENT.md) — CLI 接口、Literature Review 调用示例和测试命令。
- [版本计划](docs/PROJECT_PLAN.md) — v0.2 的交付范围、验收条件和后续任务。
- [验证记录](docs/VERIFICATION.md) — 自动化测试、真实 arXiv 调用和实际联调进度。
