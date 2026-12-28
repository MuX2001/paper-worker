# paper-worker

> **You Only Parse Once.** 一次解析，随时复用。

面向本地科研工作流的文献入库与上下文构建工具。输入 arXiv 链接、编号或本地 PDF，`paper-worker` 调用本地 Codex CLI，按目标 Obsidian Vault 的写作契约生成或复用结构化笔记；启用 Zotero 同步时，将书目归入指定分类并将原文保存为子附件。更新或复用正式笔记时，保留 `Personal Notes` 及人工维护的属性。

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

## 设计定位

`paper-worker` 针对本地 Agent 辅助文献工作流中的五个工程问题设计：

- **一次性上下文构建与复用**：避免已读文献在后续检索或引用时反复解析原始 PDF 文本。入库阶段一次性完成文本提取、元数据对齐与结构化分析，沉淀为可复用的本地标准化上下文。
- **约束输出结构**：直接调用 Agent 自由生成笔记易产生格式漂移与字段缺失。通过 Vault 根目录的 `.paper-worker.toml` 显式声明目录结构、模板、写作规则与参考范例，强制输出对齐既定规范。
- **隔离执行与受控写入**：向 Agent 直接开放知识库写权限存在文件散落与破坏性覆盖的风险。生成过程全程隔离在运行缓存目录内，校验完成后执行原子提交，不侵入人工维护字段。
- **Obsidian 与 Zotero 职责解耦**：在自动化评阅流程中手动维护 Zotero 效率低下；而在 Obsidian 中管理书目元数据，或通过第三方连接器将两端强行耦合，则会引入脆弱的状态依赖。`paper-worker` 仅作为轻量级单向入库工具一次性完成笔记生成与书目归档——入库完成后，Obsidian 仅承载文本知识库，Zotero 仅管理书目与附件，两端独立运行、互不干扰。如有需求可使用其他插件实现互通，本工具不实现该功能。
- **自动化文献综述的前置底座**：通过幂等的 CLI JSON 接口（`fetch` / `lookup` / `ensure`）向下游暴露标准化本地文献索引，作为 Automated Literature Review 的前置基础设施。


## 环境要求与快速开始

前置依赖：Windows PowerShell、Python 3.10+。生成分析需预先登录 Codex CLI；使用本地书目同步需先启动 Zotero 10+ 并启用[本地 API](https://www.zotero.org/support/dev/web_api/v3/local_api)。

在仓库根目录打开 PowerShell 安装环境，并抓取第一篇论文至本地缓存：

```powershell
if (!(Test-Path '.venv')) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -e ".[queue]"
.\.venv\Scripts\paper-worker.exe fetch 1706.03762v1 --json
```

可通过 `.\.venv\Scripts\paper-worker.exe gui` 或桌面快捷方式启动图形界面，首次使用时在「设置」中指定 Obsidian Vault 根目录。

## 桌面入库

1. **指定来源**：粘贴 arXiv 链接或编号，或拖入单篇 PDF、手动选择文件、将 PDF 拖放至 Windows 快捷方式。启动时仅预填来源路径，人工确认后执行。
2. **选择分类**：勾选 Zotero 后点击「选择 Zotero 目标分类」，支持按任意层级名称筛选并核对完整路径。执行入库时所选分类会持久化至本机 `zotero.collection_key` 作为下次默认项；在 Zotero 新建分类后点击「刷新」即可重载。未选择分类或目标分类失效时，拒绝向 Zotero 根目录写入。
3. **执行同步**：点击「开始入库」生成或复用分析。若已有笔记仅缺少 PDF 附件或分类归属，可使用「仅同步 Zotero」（不调用 Codex，不改动笔记文件）。写入期间 Zotero 可能会分步请求本地授权。已存在的书目条目保留其原有其他分类；已存储的相同文件直接复用，内容不同的文件保留原附件。
4. **状态监控**：顶部状态栏显示 Codex 账户周额度已用比例及本地重置时间（统计范围包含同账户下其他任务），在启动与任务结束时自动刷新，也可手动点击刷新；额度读取失败不阻塞入库。运行日志默认折叠。

> [!TIP]
> **PDF 入库失败时，先展开日志，确认失败在哪一步。**
> - **从 arXiv 下载 PDF 失败**时，只要已取得论文元数据并启用了 Zotero 同步，程序就会在所选分类中新建或复用书目，跳过 Codex 分析，不改动 Obsidian 笔记。稍后用同一 arXiv 编号重试「开始入库」可继续分析，只需补附件则选「仅同步 Zotero」。
> - **向 Zotero 上传附件失败**时，书目可能已经写入。用原来的来源和分类重试「仅同步 Zotero」，程序会核对已有条目并补传附件。
> - **只想给已有书目补全文**时，若条目有 DOI 或网址，且没有 PDF 或 EPUB 附件，可在 Zotero 中右键点击书目，选择「查找全文」。找到的版本可能与指定的 arXiv 版本不同。

### 本地 PDF 处理规范

- **元数据解析**：依次读取 PDF 内置属性、首页标题或文件名。识别到明确 DOI 时，分析与书目同步会向 [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) 查询标准元数据，未命中时回退至本地信息（未知年份留空）。本地 PDF 统一按「期刊文章」类型登记，建议对缺失 DOI 的条目进行人工核对。
- **文件隔离与哈希判重**：不移动原始 PDF，分析过程仅操作运行目录内的副本。基于文件内容 `SHA-256` 判重，修改文件名不影响复用；若已有关联笔记但 PDF 内容版本不一致，需人工介入核对。
- **扫描件限制**：纯图片扫描件需预先完成 OCR，或仅执行 Zotero 附件同步。

## 配置结构

本机环境参数与知识库写作契约相互分离：

| 配置文件 | 位置与加载优先级 | 配置项范围 |
| --- | --- | --- |
| `config.yaml` | 源码安装默认读取项目根目录；wheel 安装默认读取 `~/.paper-worker/`；CLI 支持 `--config <path>` 覆盖。 | `obsidian_vault_dir`、`cache_dir`、Codex 参数及 Zotero / GitHub / Supabase 连接设置。完整字段定义见 [`config.example.yaml`](config.example.yaml)。 |
| `.paper-worker.toml` | 目标 Obsidian Vault 根目录（内部路径均相对于 Vault 根目录解析）。 | 允许同步的论文/综述目录、笔记模板、写作规则、关联 Skill、可选范例及格式约束。 |

运行缓存默认位于本地配置文件同级的 `.cache/` 目录，用于存放分析正文、简短 JSON 索引、状态快照与失败草稿。为支持笔记写入时的原子提交，需将 `cache_dir` 配置在与 Vault 相同的磁盘卷上、且位于 Vault 目录之外。

- **默认初始化**：未配置自定义契约的 Vault 可直接从空目录启动，新笔记默认写入 `papers/` 或 `surveys/`，不强制要求公式块或 Admonition 语法。
- **示例合约（Athena 规范）迁移**：将 [`examples/athena/.paper-worker.toml`](examples/athena/.paper-worker.toml)（wheel 安装位于环境目录下的 `share/paper-worker/examples/athena/`）复制为 Vault 根目录的 `.paper-worker.toml`，即可直接启用配套的 `paper-analysis` Skill、模板与 Attention 范例；既有合约可按字段逐项对照迁移。

## 命令行接口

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

使用时将示例中的 `ABCD1234` 替换为 `collections` 输出的目标分类 Key；若 GUI 已保存默认分类则可省略 `--collection`。CLI 的 `run`、`ensure`、`sync-zotero` 均支持单次指定分类；未配置 Zotero 分类且仅需生成笔记时可附加 `--no-zotero`。远程队列消费（`poll`）仅接受 arXiv 来源。

### 子命令语义与复用边界

| 子命令 | 读写边界与复用行为 |
| --- | --- |
| `fetch` | **仅写入本地缓存**：拉取元数据、PDF 与提取文本，无需配置 Vault、Codex 或 Zotero。下游工具可直接按返回 JSON 中的绝对路径读取文件。 |
| `lookup` | **只读查询**：指定明确版本号且按 arXiv ID 命中本地笔记时可完全离线返回；未指定版本号或需按 DOI / 标题补查时请求 arXiv 元数据。 |
| `ensure` | **下游 Agent 幂等接口**：在下载 PDF 前检查复用。命中同版本合格草稿时直接返回 `reused`、`analysis_status: incomplete` 与 `reviewed: false`，并跳过原文下载与 Zotero 书目写入（新生成草稿同样标记为 `reviewed: false`）。 |
| `run` | **完整入库管线**：同样在下载前执行复用检查；但启用 Zotero 时（含 GUI 模式）仍会核对目标分类与子附件完整性，缺失附件时重新获取原文补齐。 |

## 文档

- [开发与下游对接](docs/DEVELOPMENT.md) — CLI JSON 协议定义、下游调用示例与测试命令。
- [版本计划](docs/PROJECT_PLAN.md) — v0.2 交付范围、验收条件与后续任务。
- [验证记录](docs/VERIFICATION.md) — 自动化测试、真实 arXiv 调用与双端联调进度。

## 适用范围与维护约定

`paper-worker` 是我为自己的科研工作流写的工具，按现状公开。后续更新以我的实际使用需求为准。

完整入库流程仅在 **Windows（PowerShell）+ Codex CLI + Obsidian + Zotero 10+（本地 API）** 下验证过。macOS、Linux 桌面环境及旧版 Zotero 未做适配。纯图片扫描件请先自行完成 OCR。

工具按次解析文献并单向入库，不在 Obsidian 与 Zotero 之间持续双向同步，也不内置第三方大模型 SDK 或提供密钥托管。笔记模板和写作规范可通过 `.paper-worker.toml` 自行配置。

**Issue 仅用于报告在上述环境中可复现、且阻塞核心入库流程的缺陷。** 请附上相关软件版本、最小复现步骤和脱敏后的报错信息。信息不全或超出维护范围的 Issue 可能会被直接关闭，恕不逐一回复。

我不提供一对一的安装、配置或排障支持，也不受理功能扩展和平台适配请求。如需定制，请自行 Fork 修改。
