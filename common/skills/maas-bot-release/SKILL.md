---
name: maas-bot-release
description: 构建、推送 maas-bot linux/amd64 镜像到内网 Harbor，并安全发布、验收、回滚到扬州 Rancher c-5245m / aitoken-test 以及导出线上脱敏样本；不用于生产 aitoken 命名空间，不用于 aitoken-aigc-agent/rmb-web 的 Jenkins 发布（后者走 qiniu-maas-test-deploy）。
---

# MaaS-Bot 构建、内网 Harbor 推包与 `aitoken-test` 发布验收

本流程用于将本仓库构建为 `linux/amd64` 容器镜像，推送到 `xs-harbor.qiniu.io/maas-bot/maas-bot`，并发布或回滚至扬州 Rancher `c-5245m / aitoken-test` 命名空间；不修改生产 `aitoken` 命名空间与 `miko-bot-0`。

## 1. 生产零影响与安全红线

- **命名空间严格隔离**：全部 K8s 清单与 `kubectl apply` 锁定 `c-5245m` 集群与 `aitoken-test` 命名空间，严禁写入生产 `aitoken` 命名空间或触碰 `miko-bot-0`。
- **专用 MySQL 物理隔离**：仅连接 `aitoken-test` 内自带的 `maas-bot-mysql`（存放 7 张 `bot_*` 状态表），严禁指向任何生产业务数据库。
- **企微长连接单副本硬约束**：企微智能机器人同 `BotID` 只允许 1 个在线 WebSocket 连接，双连会互相触发 `disconnected_event` 踢下线并导致 SDK 停止重连。`StatefulSet/maas-bot` 必须保持 `replicas: 1`，发版前必须停掉本机残留测试进程。
- **凭据最小暴露**：严禁在终端日志、Markdown、配置 YAML 或 Git 提交中回显 `~/.secrets/*`、PAT、Secret 内容或 KubeConfig 原文。

## 2. 发版前门禁

1. 停掉本机调试中的 `maas-bot`/`tsbuddy` 进程（`node dist/index.js` / `tsx src/index.ts`），防止上线后同 BotID 顶号。
2. 在发布脚本支持自动检查前，先通过干跑预演确认工作区干净、无密钥泄漏且全量静态校验通过：
   ```bash
   pnpm run release:test -- --dry-run
   ```
   - `release:test` 内部强制扫描 `git ls-files -co --exclude-standard`（排除测试与示例模板）是否存在密钥特征，并运行 `pnpm run release:check`（`typecheck + build + vitest`，含 `k8s-manifest` 契约与 `MySQL` 集成测试）。

## 3. 构建与内网 Harbor 推包

1. 先登录内网镜像仓库 `docker login xs-harbor.qiniu.io`，再使用不可变 Tag（禁止 `latest`）执行构建推包：
   ```bash
   pnpm run release:test -- --tag <YYYYMMDD-label>
   ```
2. **三阶段分层机制**（见仓库 `Dockerfile`）：
   - `builder`（`FROM --platform=$BUILDPLATFORM`）：在宿主机原生架构上安装全量依赖并编译 TS，避免 Apple Silicon 上跨架构模拟编译。
   - `prod-deps`（目标架构 `linux/amd64`）：仅复制 `package.json` 与 `pnpm-lock.yaml`，以独立 BuildKit cache mount 安装 `--prod` 依赖，并清理 Debian glibc 环境中无用的 `@anthropic-ai/claude-agent-sdk-*-musl` 包及 `.pnpm` 提升软链（保留并断言目标架构 `claude` 可执行、零 `*musl*` 残留）。
   - `runtime`：先建持久化/密钥目录并赋权，再复制 `prod-deps` 的 `node_modules`，最后写入 `sql`、示例配置、`prompts`、`dist` 及 `APP_GIT_SHA` / `APP_BUILD_TIME` / OCI `LABEL`；纯 `src/` 代码改动不会失效 `node_modules`（仅重推约 600KB `dist` 层）。
3. `release:test` 会通过 `docker buildx imagetools inspect` 核对 Digest 与 `linux/amd64`/manifest 类型，并唯一更新 [deploy/k8s/02-maas-bot.yaml](deploy/k8s/02-maas-bot.yaml) 的 `image:` 字段。

## 4. `c-5245m / aitoken-test` 发布、验收与收尾

1. 若已配置临时 KubeConfig（`export KUBECONFIG=...`），先核实 `kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}'` 指向 `c-5245m`，再用 `--deploy` 发布或手动执行：
   ```bash
   pnpm run release:test -- --tag <YYYYMMDD-label> --deploy
   ```
2. 逐项核实以下实机指标均达标：
   - Pod 状态：`maas-bot-0` 为 `1/1 Running`、`RESTARTS=0`，运行 `image` 与推送 Digest/Tag 一致；
   - 健康检查：`curl -fsS http://127.0.0.1:8080/healthz` 返回 `ok` 且 `gitSha` 对齐；`curl -fsS http://127.0.0.1:8080/readyz` 返回 `200`（`mysql` 与 `wecom` 均就绪）；
   - PVC 仓库与鉴权：`/app/var/repos/aitoken-aigc-agent` 完整且企微长连接鉴权成功；
   - 同命名空间 `miko-bot-0` 状态与年龄未受干扰。
3. **收尾清理**：临时从 Rancher 下载的 KubeConfig 用完后**立即删除并用 `test ! -e <path>` 核实**。

## 5. 回滚与常见故障处置

- **快速回滚**：已知前一版 Harbor Tag 可用时，直接切回清单 Tag 并重部署（跳过本地构建）：
  ```bash
  pnpm run release:test -- --rollback <prev-tag> --deploy
  ```
- **StatefulSet `OrderedReady` 卡死**：若误发布错误配置导致新 Pod 陷入 `CrashLoopBackOff`，即使重新 `apply` 正确清单，StatefulSet 仍可能停留在坏 Pod 上等待就绪；修正并 `apply` 后手动删除卡住的 `maas-bot-0` 触发重建。
- **顶号导致 `/readyz` 返回 `503`**：收到 `disconnected_event` 后企微 SDK 会停止重连，`/readyz` 主动报未就绪（保留 liveness 不死循环重启）；先停掉本机冲突进程，再删除或重启 `maas-bot-0` 恢复连接。

## 6. 线上样本导出与评测闭环

`bot_chat_turns` 默认保留 30 天滚动清理，建议每周从测试环境 Pod 导出经 `Redactor` 二次脱敏的真实统计与评测草稿：

```bash
kubectl -n aitoken-test exec maas-bot-0 -- node dist/cli/export-samples.js --since 7d --format summary
kubectl -n aitoken-test exec maas-bot-0 -- node dist/cli/export-samples.js --since 7d --format bench-draft
```
