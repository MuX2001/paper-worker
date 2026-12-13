# Paper Worker v0.2 开发任务

目标是让其他科研 Agent 用一条命令取得一篇论文的可读分析。正文以原生 Markdown 交付，遵循目标 Vault 的写作规范。Python 负责论文身份、证据收集、书目关联、校验和受保护写入。本文件记录 v0.2 的任务和验收条件。P0 和下游补充的独立 `fetch` 接口均已实施。P1 保留为后续工作。[验证记录](VERIFICATION.md)

## P0-01 · 富文本丢失诊断

- [x] 已定位 *Funnel Libraries for Real-Time Robust Feedback Motion Planning* 这次失败。对本地运行 `1601.04037/cd828b4a6ef8`，依次比较 `codex-result.json` 解码后的 `note_body`、`analysis.json`、`reviewed-analysis.md`、`note-candidate.md` 的托管区及 Vault 已保存笔记的托管区。统一换行并忽略区块边缘空白后，五份正文的 21,350 个字符完全一致，均无 `$` 定界符或 admonition 围栏。漏掉排版的是生成阶段，例如漏斗定义和边界导数条件被挤在同一段；当时的校验接受了这篇草稿。
- [x] 已核对时间和对照样本。Funnel 运行早于引入 Vault 写作上下文的提交 `27c8433`。之后的 *Attention Is All You Need* 运行经同一 JSON 接口成功生成了展示公式和 `ad-def`。原生 Markdown 的改造理由是让模型直接写最终文体、复用 Vault 规范并给出可验证的交付物。上述样本足以定位这次丢失；尚未独立验证 Obsidian 阅读视图的插件渲染。
- [x] 把两类样例缩成可提交的脱敏 fixture。回归时分别检查生成文件、候选笔记、最终文件；若文件中语法完好而阅读视图异常，再检查目标 Vault 的插件和渲染。自动测试报告区分文本保真与实际界面观察。

## P0 实施顺序和验收

### 1. Vault 合约与通用导出器（P0-03、P0-04）

- [x] 打开配置的 Vault 时从根目录发现 `.paper-worker.toml`。合约声明论文及综述目标目录、模板、写作规范、paper-analysis Skill 及其参考规范、可选范例和格式要求。路径相对 Vault 根目录解析；覆盖绝对路径、`..`、符号链接或 Windows junction 实际越界的情况。显式配置错误给出具体字段；可选范例缺失时继续。
- [x] 机器配置保存在安装侧本地 `config.yaml`，包括 Vault 位置、Codex 命令、服务配置及凭据。兼容现有 `obsidian_vault_dir`。工作区、缓存、日志、快照、候选文件和失败草稿均放在本地 worker 运行目录。CLI 即使从 Vault 内启动，也按本地配置目录解析路径；在创建目录、下载或启动 Codex **之前**检查写入位置。
- [x] 用合约驱动的 `obsidian.py` 替换 `athena.py`，供查询与导出共同使用。保留稳定标识符匹配、标题候选的作者/年份复核、冲突检测、快照校验、排他创建、托管区更新、人工字段及 Personal Notes 保护。检查现有 helper 对正文使用的 `strip()`、换行转换和在笔记旁生成临时文件的行为，覆盖有意义的尾随空格、缩进和提交失败。受保护提交产生的暂存也要满足运行文件留在 Vault 外的约束。
- [x] 提供可复制到 Athena 根目录的示例 manifest 和一次性迁移说明。示例直接引用现有 `notes-literature/papers`、`notes-literature/surveys`、`_template/_template_paper.md`、`AGENTS.md`、`.agents/skills/paper-analysis/` 下的 Skill 与规范，以及 `notes-literature/papers/Attention Is All You Need.md`。以真实文件布局建 fixture，验证论文和综述路由。`src/` 中清除 Athena 专用目录、范例标题、关联笔记名及提示词中的 Vault 名称。裸 Vault 使用中性内置模板、目录和可选格式规则，普通运行无需在 Vault 安装配置或脚本。

### 2. 原生 Markdown、格式校验与一次修复（P0-02、P0-03、P0-04）

- [x] `writing_context.py` 读取合约选定的规则、模板、Skill、规范和范例。范例只取写作相关正文，排除私人笔记；论文事实以本次来源为准。`audit_prompt.txt` 保留输入证据、文件职责和交付约定，写作细则由 Vault 维护。无 manifest 时使用中性说明。
- [x] `codex_runner.py` 以本次本地工作区为唯一所需可写范围。Codex 直接写 UTF-8 `analysis.md`，仅含托管区正文。独立的 `analysis.json` 保存最小索引，例如论文类型和既有队列消费的 `code_status`、`hype_flag`。运行 ID、来源版本、路径和校验结果由 Python 生成。审阅旧配置中的 Codex 启动参数，确保实际写权限与工作区边界一致。
- [x] 校验真实 Markdown 标题、托管边界和合约要求。开启相应规则时，数学论文须有可解析的行内或展示公式，以及语义化 `ad-*` 或 Obsidian callout；排除孤立美元符、普通代码示例里的标记等假阳性。仅对明确标注为非数学论文的情况豁免相应格式检查；分类和豁免原因可追溯，空正文、标题缺失等错误仍须处理。
- [x] 第一次失败时，将具体缺陷及位置交给 Codex，在同一工作区最多修复一次。再次失败返回结构化错误并保留本地草稿，Vault 中现有笔记不受影响。格式通过只表明可以交付，不会自动获得人工评审状态。
- [x] 导出器直接接收 `analysis.md`。保真样例覆盖 `$$...$$`、`\mathcal`、`\dot{x}`、`ad-def`、嵌套 callout、表格、双链、代码围栏和列表缩进。比较导出前后托管正文，并分别验证 Zotero 链接、frontmatter、人工正文、BOM 和 CRLF/LF。集成生成的链接和标记位置应可预期。

### 3. 前置身份查询与复用（P0-05）

- [x] 将查重提前至 PDF 下载、全文提取、GitHub 取证和 Codex 调用之前。尽量先在本地按版本无关的 arXiv ID、DOI、已有 Zotero 身份查找；必要时仅取元数据以消歧或确定精确版本。**笔记身份**与**分析版本**分别判定。同题异文、矛盾标识、多处命中和旧版受保护笔记均明确返回，禁止静默覆盖。
- [x] `ensure` 对同一精确版本的已有分析按当前 Vault 合约检查。已评审的有效笔记直接复用。**用户已确认，`analysis_status: incomplete` 的合格草稿也直接复用，向调用方明确返回“未评审”**，保留原状态和覆盖范围。两类命中均跳过下载和模型调用。缺失或不合格时，在适用的写入保护下执行分析；遇到已完成笔记的替换、无托管标记或身份冲突时返回需处理状态。
- [x] `run` 保留人工入口和现有开关；默认写 Vault 的路径同样执行前置查重。`--no-obsidian` 可继续只生成本地产物。`sync-zotero` 保持独立，`lookup` 查询不产生书目写入。回归覆盖重复调用及并发提交时笔记内容一致、匹配歧义可诊断。

### 4. 单篇 CLI、兼容性和发布（P0-06、P0-07）

| 命令 | v0.2 验收行为 |
| --- | --- |
| `fetch <id> --json`（下游补充） | 独立获取精确版本的 arXiv 元数据、PDF 和提取文本，返回可读的本地文件路径。部分获取时保留已有材料。无需分析或入库。 |
| `lookup <id> --json` | 只读查询身份、版本及分析状态，报告命中、缺失或冲突。不会调用模型、下载 PDF 或修改 Vault/Zotero。 |
| `ensure <id> --json` | 从有效笔记复用或执行单篇分析，区分复用、生成、需人工处理和失败。 |
| `run <id>`、`sync-zotero <id>`、`poll`、`gui` | 保留已有入口、配置和适用开关。GUI 仅适配结果，队列继续完成认领、成功或失败回写。 |
| `export <run-id>` | 排在 P1-05。用于从本地历史产物重新导出，可与 P0 的 Vault 笔记复用独立交付。 |

- [x] 冻结并记录 `lookup`、`ensure` 的 JSON 契约。至少可读出接口版本、结果状态、论文身份及精确版本、笔记或产物引用、分析/评审状态和可分支的错误码。对可解析的命令请求，stdout 恰好一个 JSON 对象，进度写 stderr；固定查询未命中、冲突和执行失败的退出码语义。用独立调用方解析成功、未命中、复用未评审草稿、修复耗尽和冲突样例。
- [x] 运行离线纯 Python `pytest`。使用临时 Vault 和本地运行目录、模拟 Codex 与网络；Windows 文件读写显式 UTF-8。检查富文本往返、一次修复成功及两次失败的调用数、非数学豁免、人工内容保护、缺失可选范例和裸 Vault 回退。检查命中复用时下载/模型调用数为零；监测创建和清理过程，验证导出笔记以外的运行文件始终位于 Vault 外。
- [x] 跑通现有 arXiv、Zotero、GitHub、PDF 取证、GUI、CLI、队列测试，核对 `result_json` 等既有消费者对精简索引的兼容性。保持当前支持的 Python 3.10+（含 TOML 读取）和 Windows 安装方式。
- [x] README 只增加使用说明：机器配置与 Vault manifest 分别放在哪里、裸库默认行为、Athena 迁移和两个 Agent 命令。开发细节及验证记录按需放入 `docs/`。P0-01 至 P0-07 通过后即可发布 v0.2，供下游 Literature Review Skill 调用。

## P1 后续任务

| ID | 交付与验收 |
| --- | --- |
| P1-01 | 以规范来源及精确版本缓存 PDF 和提取文本；重复运行复用，变化或损坏时重新获取。 |
| P1-02 | 抽离 Source Adapter，先用现有 arXiv 路径验证身份、元数据和全文获取与分析流程解耦。 |
| P1-03 | 在适配层支持 DOI 身份查询、元数据和合法可用全文；只有元数据时清楚报告全文缺口。 |
| P1-04 | 支持本地 PDF，记录文件身份和已知来源，直接使用用户提供的文件。 |
| P1-05 | 实现 `export <run-id>`，读取已有有效产物，按目标 Vault 当前合约校验并受保护导出，全程零模型调用。识别 v0.1 历史产物；缺少可用正文时返回明确结果。 |

版本范围限于单篇论文处理。文献搜索与调度、跨论文综合与 Related Work、RAG/向量库、多 Agent 编排、Vault 目录重组、GUI 重设计及重写 Zotero/Supabase 集成都在本轮范围之外。
