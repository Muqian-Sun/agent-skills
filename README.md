# agent-skills

跨客户端共用的全局规范和自定义 skills。初始底板严格从 Claude Code 提取，其他客户端旧版内容不参与合并。

```text
common/RULES.md                  通用全局规范
common/refs/                     语言与环境参考文档
common/skills/                   六个通用工作流程及 frontend-design
CLIENTS.md                      客户端语义适配指南，供维护客户端按需读取
clients.py                      已确认的路径、格式、数据读取工具
reviewed/<客户端>/rules.md       经维护客户端审阅的完整规则成品
reviewed/review.json              公共源与成品的审阅指纹
scripts/review_rules.py          记录已完成审阅的结果，不执行语义适配
scripts/sync.py                  安装已审阅规则、skills
projects.json                    项目目录、MCP 启动命令和唯一归属
scripts/sync_projects.py         项目 skills / MCP 同步、全局注册清理
scripts/audit_clients.py         各客户端的当前清单与差异审计
ORIGIN.json                      初始权威源的文件指纹和迁移说明
```

## 更新

**在哪个客户端更新，就由哪个客户端维护并同步。** 通用内容在 `common/`，语义适配按 `CLIENTS.md` 由当前客户端结合实际能力完成，不能只换名称或套固定映射。完整、可审阅的各端规则放在 `reviewed/`，它们是待安装成品，不是独立权威源。脚本只记录指纹、安装和核对，不生成规则语义。自定义 skills 和 refs 仍链接到公共源。

完成逐端适配和审阅后，在仓库运行：

```bash
python3 scripts/review_rules.py --reviewer "当前客户端与本次审阅依据"
python3 scripts/sync.py          # 只读预览
python3 scripts/sync.py --apply  # 直接安装并核对，不生成备份
python3 scripts/sync.py --check  # 不一致退出码 1，错误退出码 2
python3 clients.py --help        # 查看适配和会话读取命令
```

安装后的全局规范来自已审阅成品，不单独维护。公共规范或适配指南改变后，旧审阅记录失效，需先完成各端适配再同步；脚本会拒绝安装过期或未经记录的成品。新增、删除、改名 skill 后也要同步和检查。修改已有 skill 或 refs 时，共用链接会直接读取公共源。运行中的会话可能有缓存，需新开会话验证加载。

客户端适配保留 Claude Code 原文的任务划分和约束，只调整客户端绑定的型号、参数及路径。模型只写 `haiku`、`sonnet`、`luna`、`terra`、`composer`、`grok`、`flash`、`pro` 等型号，不固定版本；真正调用时再查当前可用的完整模型 ID 或本端接受的档位。不能把原来的具体型号泛化成“轻量模型 / 中档模型”。

## 项目同步

`projects.json` 记录 MCP 的唯一归属：像塑在 `douyin-texiao`，视频号在 `shipinhao-texiao`，比扬在 `kuaishou-texiao`，CityMCP 在 `citymcp`。REA、GoLand 和 CloudBase 的注册列入删除清单。项目 skills 由维护客户端先依据原权威源人工适配到 `.agent-config/skills/`，各端入口共用它，不放进全局。缺少公共源时停止，脚本不再自动回退或改写原客户端目录。

```bash
uv run python scripts/sync_projects.py          # 只读预览
uv run python scripts/sync_projects.py --apply  # 直接同步并移除全局泄漏，不生成备份
uv run python scripts/sync_projects.py --check
uv run python scripts/audit_clients.py         # 当前清单，输出不包含密钥值
```

项目同步保留原有无关设置和服务审批字段；先核对程序入口存在，再生成配置。客户端仍遵循各自的项目准入流程；只有清单中经用户明确授权的 `codex_trust=true` 项目才会补充缺失的 Codex 信任登记，显式不信任时停止。运行中的旧连接不会被本脚本强制中断。

## 来源和清理边界

- 通用规范保留原权威源的验证、证据、只读委派成本、AST、静默失败、算法、自我修正及交付规则。具体客户端表达由维护客户端核对能力后适配并审阅，不依赖脚本固定替换。维护说明保留在仓库约定和按需加载的维护 skill 中。
- `map-system`、`explain-project`、`new-project-workflow`、`git-workflow` 的正文和三份 refs 原样保留。
- 沉淀流程改名为 `sediment-global-rules`，只去除客户端绑定，并落实由当前客户端维护公共源、同步各端的职责。
- `mine-achievements` 保留采集和证据流程；会话记录保留期、实际格式及原解析器集中到适配文件。未实现的历史批量解析器明确报错，不能只换路径冒充支持。
- 安装器会清出托管全局 skills 入口中不在公共清单内的旧项，项目里的 skills 不会因此删除。
- 客户端自带工具、内置 skills、插件运行时、认证和模型配置各自维护。全局同步不操作 MCP；项目同步只管理 `projects.json` 指定的项目及其全局泄漏清理。
- 第三方 skills 以权威客户端的实际启用状态为准，不自动从禁用插件缓存或回收站中恢复内容。用户已明确指定将 Claude Code 插件中的 `frontend-design` 原样提取为独立全局 skill，含许可证；来源及指纹见 `ORIGIN.json`，启用例外见 `CLIENTS.md`。后续发现新的启用插件时，安装器会指出具体名称并停止，先核对其 skills 再纳入清单。
- 安装操作只处理本机文件，不操作账号规则或云端设置。账号里的旧规则需要单独删除，避免旧内容继续注入。

## 验证

```bash
uv run python -B -m unittest discover -s tests -v
uv run python -B tests/negative_checks.py
```

负向验证在临时副本中用 AST 注入真实故障，先重新解析确认注入生效，再要求测试变红，不改本机安装或真实公共源。

按用户要求，同步不生成备份。单个目标通过临时目录替换，失败时恢复该目标；整批同步出错会立即停止，已经完成的其他目标保留当前状态，修复后重新同步和核对。此前产生的历史备份保持原样。

Cursor 的额外技能审计会读取本机桌面端 `Include Third-Party Plugins, Skills, and Other Configs` 的实际开关；兼容目录候选、原生目录和通用目录候选分列，不将文件存在当作当前会话已加载，也不将桌面端状态套用到 CLI。
