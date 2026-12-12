# 客户端适配指南

本文件供接到维护任务的客户端按需读取。通用规则在 `common/`；这里记录客户端绑定的模型型号、调用差异和已知能力边界，适配由当前客户端审阅，不由脚本机械替换。

## 维护方式

1. 先读 `AGENTS.md` 和相关公共源，再检查目标客户端当前的工具参数、配置、原生入口和文档。现有客户端规则可作为线索，不能用旧副本反推公共规则。
2. 保留 Claude Code 原文的任务划分和约束，只调整客户端绑定的模型型号、调用参数及路径；不重新归纳或弱化原文。模型写具体型号，不固定版本，也不能泛化成“轻量模型 / 中档模型”；调用时从当前可用列表取得对应的完整模型 ID。能力无法确认或型号不可用时明确说明，不编造参数或静默继承主模型。
3. 将各端完整、可审阅的全局规范放进 `reviewed/<客户端>/rules.md`。客户端自己的必要格式也写在成品里，不由安装器补写规则。
4. 对照公共源逐端审阅后，运行 `python3 scripts/review_rules.py --reviewer "当前客户端与审阅依据"` 记录来源及成品指纹，再运行全局同步和检查。该记录不能代替语义审阅。

公共源或本指南变更后，旧的审阅记录失效；脚本只能拒绝安装过期成品，不负责理解新规则或自动适配。项目 skills 同样由当前客户端先适配到项目公共源，项目脚本只安装源内容和明确登记的配置。

路径、JSON/TOML 格式及兼容开关等可执行登记仍在 `clients.py`；这些登记不代表模型或工具能力。客户端自带资源由各端维护，涉及信任、权限等变更沿用用户授权边界。

## 用户指定的第三方 skills

- `frontend-design`：用户明确要求作为独立全局 skill 在各端启用。权威来源是 Claude Code 已安装的 `frontend-design@claude-plugins-official` 插件中的 `skills/frontend-design/`；本次原样提取 `SKILL.md` 和 `LICENSE.txt` 到 `common/skills/frontend-design/`，来源版本及指纹记在 `ORIGIN.json`。这是用户指定提取的例外，不依赖原插件的启用开关，也不恢复其他禁用插件。后续更新由接到任务的客户端读取 Claude Code 的来源、审阅差异后更新公共源并同步。

## 模型型号对应

| 客户端 | 原 `haiku`：单点查找 | 原 `sonnet`：多源调研 |
|---|---|---|
| Claude Code | `haiku` | `sonnet` |
| Codex | `luna` | `terra` |
| Cursor | `composer` | `grok` |
| Grok Build | `grok` 标准档 | `grok` 标准档 |
| ZCode | `GLM Flash` | `GLM` 标准档 |
| Antigravity | `flash` | `pro` |

这是型号选择，不是可直接传给所有工具的统一 ID。Cursor 按用户指定：`composer` 对标原 `haiku`；`grok` 对标原 `sonnet` 与 `opus`（调研及更重的只读委派都用 `grok`）。Grok 本机目录只有标准和 Fast 变体；Fast 的目录说明标价更高，因此这里不把 Fast 当作便宜型号，也不编造 Mini 型号。ZCode 本机已连接的自定义通道仅确认有 GLM 标准档；Flash 只在当前已连接通道实际可用时使用，不自动切换通道或认证。Antigravity 的 `invoke_subagent` / 自定义 agent 的 `model` 只接受档位 `flash` / `pro` / `inherit`（及文档另列的 `flash_lite`），不能传完整 Gemini 模型 ID；`flash` 对标原 `haiku`，`pro` 对标原 `sonnet`。上述限制由执行任务的客户端当场核对。

<!-- client:claude -->
## Claude Code

- 保留原权威规范的 `Agent`、`model`、`haiku`、`sonnet` 和 fork 限制；型号不固定版本。其他端只按对应的型号和实际调用参数做必要适配。
- 全局规范用本端原生入口，refs 引用写成实际可读路径。
- 历史批量解析器目前只有这一种会话格式，入口在 `clients.py extract-sessions --client claude`；保留期读取 `cleanupPeriodDays`，未配置时原解析器默认 30 天。

<!-- client:codex -->
## Codex

- 以当前实际暴露的工具 schema 为准。当前会话的 `spawn_agent` 支持显式 `model`，指定模型时使用 `fork_turns="none"`；模型 ID 必须来自当前可用列表。
- 当前成品使用 `luna` 和 `terra` 型号，不固定版本。调用前从当前可用列表取得各自的完整模型 ID，不能直接假定工具接受型号简称。
- 项目 MCP 受项目配置和信任状态控制；只处理用户已授权目录，显式不信任时停止。
- 尚无本仓库维护的历史批量解析器，不能套用 Claude 的日志格式。

<!-- client:cursor -->
## Cursor

- 全局规则成品使用本端需要的 MDC 格式。2026-11-16 已在界面和本机存储核对第三方导入开关关闭；不能把默认文档中的兼容范围当成本机启用状态，也不能外推到 CLI。
- 型号按用户指定：`composer` 对标原 `haiku`（单点查找），`grok` 对标原 `sonnet` / `opus`（多源调研及更重只读委派）。调用或原生子 agent 定义使用当前可用列表中对应型号的完整模型 ID；不照搬其他端的调用方式。[官方子 agent 文档](https://cursor.com/docs/subagents)支持在原生定义中指定模型。若当前调用不支持指定或型号不可用，说明限制，不以继承主模型代替。
- 尚无本仓库维护的历史批量解析器。

<!-- client:grok -->
## Grok Build

- 使用原生规则、skills 和项目 MCP 入口。兼容扫描是否开启应读取本机配置，不能依赖默认值。
- 本机原生文档 `~/.grok/docs/user-guide/16-subagents.md` 确认 `spawn_subagent` 可显式传 `model`；按上表选择 `grok` 标准档的当前完整模型 ID。若模型继承开关隐藏了该参数，先说明限制，不修改用户设置或静默继承。
- 尚无本仓库维护的历史批量解析器。

<!-- client:zcode -->
## ZCode

- 使用原生规范与 skills 入口；MCP 配置采用本端已核对的结构，避免照搬其他客户端的字段形状。
- 使用 `GLM Flash` / `GLM` 标准档型号，运行时取得当前已连接通道中的完整模型 ID。[官方子 agent 文档](https://zcode.z.ai/cn/docs/subagents)确认原生子 agent 定义可指定具体模型；当前调用是否支持覆盖仍需核对，不照搬其他端参数。此处不自动新建子 agent 或更改用户通道。
- 尚无本仓库维护的历史批量解析器。

<!-- client:antigravity -->
## Antigravity

- 全局规范用本端原生入口 `~/.gemini/AGENTS.md`（无 frontmatter、始终生效）；refs 引用写成实际可读路径。全局 skills 安装到 `~/.gemini/config/skills/`；项目 skills / MCP 使用 `.agents/skills` 与 `.agents/mcp_config.json`（与 Codex 共用项目 skills 目录时由同步脚本去重）。[规则文档](https://antigravity.google/docs/rules/)、[skills 文档](https://antigravity.google/docs/skills/)、[MCP 文档](https://antigravity.google/docs/mcp/)。
- 型号按档位：`flash` 对标原 `haiku`（单点查找），`pro` 对标原 `sonnet`（多源调研）。[官方子 agent 文档](https://antigravity.google/docs/subagents/)确认 `invoke_subagent` 与自定义 agent YAML 的 `model` 仅接受 `inherit` / `flash` / `pro` 等档位，不接受完整模型 ID；不可用时说明限制，不以 `inherit` 静默继承主模型代替便宜只读委派。
- 尚无本仓库维护的历史批量解析器。
