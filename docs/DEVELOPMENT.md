# v0.2 单篇处理接口

## 持久化与复用

`vault.py` 解析根目录合约。缺失可选范例时继续；显式配置的模板和规则必须可读。模板需要 YAML 元数据、一对 `<!-- paper-analysis:begin -->` / `<!-- paper-analysis:end -->` 和托管区之后的 Personal Notes。规则列表按声明顺序加载，可包含 Skill 和参考规范。带所有权标记的写作范例只取托管正文。

`pipeline.py` 将笔记身份匹配与分析版本匹配分开。确认同一 arXiv 版本、来源和当前格式要求后即可复用。不带版本的 ID 先解析当前版本。查询和命中复用不下载 PDF、不调用模型；两项都允许已评审和未评审的合格分析。机器索引仅在本地保存，按托管正文摘要关联。换机或清理缓存后，合格笔记仍可复用，队列对未知的代码审计结果保留空值。跨版本的已完成分析、向旧版本降级、身份冲突和 legacy 笔记都需要复核。

`codex_runner.py` 在独立的本地运行目录调用 `codex exec`，显式选择 workspace-write、关闭权限升级，保留真实 PDF、文本、图页和仓库证据作为输入。模型直接写 UTF-8 `analysis.md`，最终回复是短索引并保存为 `analysis.json`。索引含论文类型、代码状态、主张审计标记及简短理由、数学适用性和豁免理由。旧配置的 `--full-auto` 自动沿用新写入策略。可设置模型、推理强度和本地模型提供者。

`markdown.py` 检查真实标题和正文，普通代码围栏内的示例语法不计作科学排版。合约的 `require_math` 与 `require_admonition` 可分别开启。非数学分类与非空理由须同时出现。原生 Markdown 中的独立注释 `<!-- non-mathematical: REASON -->` 保留相同理由，随笔记同步。失败后给出具体检查项，最多再调用 Codex 一次。此检查只判断结构与符号表示；科学结论的评审状态单独记录。

`obsidian.py` 接收已生成的 Markdown 文件。导出时沿用目标笔记的换行约定，并在 Overview 中插入已验证的 Zotero 链接。正文的反斜杠、行尾空格、表格、围栏和缩进均不经过 Markdown 重排。快照及暂存位于运行缓存。同一论文的本机提交使用文件锁，并在提交前复核预期快照；创建时排他发布，更新时以同卷原子替换保护现有笔记。运行缓存与目标目录跨卷时需要调整本机 `cache_dir`。

## Agent CLI v1

`fetch`、`lookup` 和 `ensure` 接受 arXiv ID、URL 或本地 PDF 路径。本地 PDF 的 `arxiv_id` 为空字符串，`source_sha256` 标识文件内容，`analysis_source` 为 `urn:sha256:<摘要>`，`analysis_version` 为 `sha256:<摘要>`。有效命令使用 `--json` 时，stdout 只包含一个 JSON 对象，进度日志写到 stderr。调用方可用 `--config <path>` 指定本机 YAML 配置。相对缓存路径以配置文件所在目录为基准，因此从其他工作目录启动也能找到同一份配置对应的产物。

### 原文获取

`fetch <id> --json` 的 `schema_version` 为 `1`。成功取得 arXiv 材料时，`arxiv_id` 含精确版本。无版本输入以 arXiv 元数据解析的版本为准，显式版本必须匹配。每次调用在本机缓存创建独立目录，返回三个可空的本机绝对路径。

| `status` | 可读取的路径 | `error_code` | 退出码 |
| --- | --- | --- | --- |
| `fetched` | `metadata_path`、`pdf_path`、`text_path` | `null` | 0 |
| `partial` | 元数据和原始 PDF | `text_unavailable` | 0 |
| `partial` | 仅元数据 | `pdf_unavailable` | 0 |
| `failed` | 无 | `invalid_id`、`paper_not_found`、`metadata_unavailable` 或 `execution_failed` | 1 |

未取得的文件路径为 `null`。`detail` 提供失败原因，完整成功时为 `null`。只接受纯文本的调用方应检查 `text_path`；可以读取 PDF 的调用方也可使用 `pdf_path`。PDF 仅含图片时保留原件。

| 路径字段 | 文件 | 内容 |
| --- | --- | --- |
| `metadata_path` | `metadata.json` | UTF-8 JSON 对象。含 `arxiv_id`、`title`、`authors`（字符串数组）、`abstract`、`published`、`url`、`pdf_url` 和 `doi`。来源未提供 DOI 时为 `""`。 |
| `pdf_path` | `paper.pdf` | 对应版本的 arXiv PDF，可交给本机 PDF 阅读器。 |
| `text_path` | `paper.txt` | 从 PDF 提取的 UTF-8 文本，使用 `--- PDF page N ---` 标记从 1 开始的物理页码。 |

### Literature Review 调用示例

在已安装 `paper-worker` 的虚拟环境中运行以下 Python 示例，或把命令名换成可执行文件的绝对路径。示例优先选取文本，其次选取 PDF；只有元数据时保留标题用于筛选。调用进程需要能读取 worker 返回的本机路径。跨机处理时应传输所选文件。

```python
import json
import subprocess
from pathlib import Path

run = subprocess.run(
    ["paper-worker", "fetch", "1706.03762v1", "--json"],
    stdout=subprocess.PIPE,
    encoding="utf-8",
)
result = json.loads(run.stdout)
if result["schema_version"] != 1:
    raise RuntimeError(f"Unsupported schema version {result['schema_version']}")
if result["status"] == "failed":
    raise RuntimeError(f"{result['error_code']}: {result['detail']}")

metadata = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
source = result["text_path"] or result["pdf_path"]
print(metadata["arxiv_id"], metadata["title"])
if source:
    print(source)
else:
    print(result["error_code"], result["detail"])
```

引用时可用精确 `arxiv_id` 和元数据中的 DOI 对应书目记录。稳定 CiteKey 和 BibTeX 由下游选用的 Zotero 或其他书目工具提供。

### 分析查询与生成

`lookup <id> --json` 与 `ensure <id> --json [--no-zotero]` 各输出一个对象。`schema_version` 当前为 `1`。调用方先看 `status`，再按需要读取字段。

| status | 含义 | 退出码 |
| --- | --- | --- |
| `available` / `missing` / `invalid` | 查询命中有效分析、未命中、已有草稿尚不可复用 | 0 |
| `reused` / `generated` | 复用同版本笔记或完成新分析 | 0 |
| `partial` | `ensure` 未能下载 arXiv PDF，已同步 Zotero 书目，未生成分析 | 1 |
| `needs_review` | 歧义、来源版本冲突或受保护的更新 | 2 |
| `failed` | 执行失败或一次修复后仍无合格草稿 | 1 |

`arxiv_id` 标识请求的论文（成功解析时含已知版本），`note_version` 表明笔记实际分析的来源版本。`note_path`、`analysis_path` 和 `run_id` 是可空引用。复用已有笔记时读取 `note_path`；`generated` 同时返回本地正文路径。`analysis_status` 保留原始状态，`reviewed` 为 true、false 或 null。`error_code` 供程序分支，`detail` 用于展示原因。当前错误码包括 `pdf_unavailable`、`review_required`、`identity_conflict`、`draft_invalid` 和 `execution_failed`。

启用 Zotero 后，如果已取得 arXiv 元数据，但下载 PDF 时发生网络错误、HTTP 错误或返回非 PDF 内容，程序会只同步书目和分类。登记成功后，`run` 和 `sync-zotero` 输出提示并以 0 退出。`ensure --json` 返回 `partial`、`error_code: pdf_unavailable`、`zotero_key` 和 `zotero_uri`。由于没有生成分析，队列任务记为 `failed`，原因中注明已同步书目。重试时程序会复用已有书目。

此回退不适用于本地 PDF、`--no-zotero`、文本提取失败或 Zotero 写入失败。`fetch` 仍只写本地缓存。

## 人工入口与服务配置

| 命令 | 行为及配置 |
| --- | --- |
| `run <id>` | 执行单篇分析，默认登记 Zotero 并导出到 Vault。`--no-zotero` 跳过书目登记，`--no-obsidian` 将分析保留在本机工作目录。 |
| `sync-zotero <id>` | 同步书目、目标分类和存储型 PDF 子附件。本地模式使用 Zotero 10+ 本地 API，每次写入可能单独请求授权。Web 模式使用配置中的库 ID 和 API key。 |
| `poll --limit N` | 从 Supabase 的 `paper_tasks` 表按创建时间处理最多 N 个待办，默认 3 个。配置 `supabase.url` 和 `supabase.key` 后运行。成功回写 `done` 与结果，失败回写 `failed` 和原因。表结构见 [supabase.sql](../sql/supabase.sql)。 |
| `gui` | 启动入库面板，支持拖入本地 PDF、选择分类、查看账户周额度和单独同步 Zotero。配置 Supabase 后可处理队列。 |

## 开发与验证

在仓库根目录运行以下 PowerShell 命令。项目计划、接口说明和验证记录放在 `docs/`。仅供本机使用的开发笔记放在 `docs/local/`，该目录由 Git 忽略。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,queue]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
.\.venv\Scripts\python.exe -m build
```

`tests/fixtures/flattened.md` 与 `rich.md` 对应同一数学概念的两种写法。测试覆盖初稿、修复、候选及最终 Markdown、人工区域保护、裸库写入隔离、并发提交和从另一进程解析 CLI JSON。HTTP 和 Codex 使用受控替身。科研内容质量和 Obsidian 插件阅读视图需要独立的实机评审。

### 入库与复用

`collections` 列出当前库的分类 key 和完整路径。同步必须显式选择目标，`--collection` 可覆盖已保存的 key。`run` 与桌面面板即使复用笔记也会补齐所选分类与 PDF，`ensure` 复用时不做外部写入。Zotero 书目和附件写入可能部分成功，失败时重跑会先核对已有条目与附件，避免覆盖不同版本。新建笔记记录已核验附件的 key 和源文件摘要，已复用的笔记不回写。

[Zotero 本地写入与授权](https://www.zotero.org/support/dev/web_api/v3/local_api)和 [Web 附件上传](https://www.zotero.org/support/dev/web_api/v3/file_upload)共用三阶段流程。Codex 用量通过 [App Server](https://learn.chatgpt.com/docs/app-server) 的 `account/rateLimits/read` 查询，按 10,080 分钟识别周窗口。
