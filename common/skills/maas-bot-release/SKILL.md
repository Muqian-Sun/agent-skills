---
name: maas-bot-release
description: 构建、推送 maas-bot linux/amd64 镜像到内网 Harbor，经 Rancher API 临时 KubeConfig 执行 MySQL 迁移并安全发布、验收、回滚到扬州 Rancher c-5245m / aitoken-test 以及导出线上脱敏样本；不用于生产 aitoken 命名空间，不用于 aitoken-aigc-agent/rmb-web 的 Jenkins 发布（后者走 qiniu-maas-test-deploy）。
---

# MaaS-Bot 构建、内网 Harbor 推包与 `aitoken-test` 发布验收

本流程用于将本仓库构建为 `linux/amd64` 容器镜像，推送到 `xs-harbor.qiniu.io/maas-bot/maas-bot`，并发布或回滚至扬州 Rancher `c-5245m / aitoken-test` 命名空间；不修改生产 `aitoken` 命名空间与 `miko-bot-0`。

## 1. 生产零影响与安全红线

- **命名空间严格隔离**：全部 K8s 清单与 `kubectl apply` 锁定 `c-5245m` 集群与 `aitoken-test` 命名空间，严禁写入生产 `aitoken` 命名空间或触碰 `miko-bot-0`。
- **专用 MySQL 物理隔离**：仅连接 `aitoken-test` 内自带的 `maas-bot-mysql`（存放全部 `bot_*` 状态表，表与必需列定义以仓库 `src/core/storage/types.ts` 的 `REQUIRED_TABLES` / `REQUIRED_AUDIT_LOG_COLUMNS` 为准），严禁指向任何生产业务数据库。
- **企微长连接单副本硬约束**：企微智能机器人同 `BotID` 只允许 1 个在线 WebSocket 连接，双连会互相触发 `disconnected_event` 踢下线并导致 SDK 停止重连。`StatefulSet/maas-bot` 必须保持 `replicas: 1`，发版前必须停掉本机残留测试进程。
- **凭据最小暴露**：严禁在终端日志、Markdown、配置 YAML 或 Git 提交中回显 `~/.secrets/*`、PAT、Secret 内容或 KubeConfig 原文。

## 2. 发版前门禁

1. 停掉本机调试中的 `maas-bot`/`tsbuddy` 进程（`node dist/index.js` / `tsx src/index.ts`），防止上线后同 BotID 顶号：
   - 用 `ps -Ao pid=,command= | grep -E 'tsbuddy|maas-bot' | grep -v grep` 精准核对本仓无运行中进程。
   - `scripts/release-test.sh` 内置的进程扫描会匹配本机任意 `node ... dist/index.js` 或 `tsx ... src/index.ts`，若本机同时跑着其他无关仓库的 `src/index.ts` 会误报；**仅在已精准确认零本仓进程后**，可在 `--deploy` 时追加 `--ignore-local-running`。
2. 先通过干跑预演确认工作区干净、无密钥泄漏且全量静态校验通过：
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

## 4. `c-5245m / aitoken-test` 临时凭据、Schema 迁移、发布与验收

### 4.1 通过 Rancher API 构造临时 KubeConfig（首选，无需打开浏览器）

1. 本机 `~/.secrets/rancher.json` 包含 `base_url`（`https://rancher.qiniu.io`）、`default_cluster`（`c-5245m`）和 `token`。直接复用该 token 以 `0600` 权限生成临时 KubeConfig（不调用 `generateKubeconfig` 另签新长期 token，不打印 token 原文；token 含冒号须用 `json.dumps` 引号转义）：
   ```bash
   python3 - <<'PY'
   import json, os

   cfg = json.load(open(os.path.expanduser("~/.secrets/rancher.json"), encoding="utf-8"))
   base_url = cfg["base_url"].rstrip("/")
   cluster = cfg["default_cluster"]
   token = cfg["token"]
   assert cluster == "c-5245m" and token, "unexpected rancher.json cluster or empty token"

   kc_path = "/tmp/maas-bot-c5245m-tmp-kc.yaml"
   body = (
       "apiVersion: v1\n"
       "kind: Config\n"
       f"current-context: {json.dumps(cluster)}\n"
       "clusters:\n"
       f"- name: {json.dumps(cluster)}\n"
       "  cluster:\n"
       f"    server: {json.dumps(f'{base_url}/k8s/clusters/{cluster}')}\n"
       "contexts:\n"
       f"- name: {json.dumps(cluster)}\n"
       "  context:\n"
       f"    cluster: {json.dumps(cluster)}\n"
       "    namespace: aitoken-test\n"
       "    user: rancher-api\n"
       "users:\n"
       "- name: rancher-api\n"
       "  user:\n"
       f"    token: {json.dumps(token)}\n"
   )
   fd = os.open(kc_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
   with os.fdopen(fd, "w", encoding="utf-8") as f:
       f.write(body)
   print(f"wrote {kc_path} (0600) -> {base_url}/k8s/clusters/{cluster}")
   PY
   ```
2. 指向确认与 RBAC 预检（确认 server 含 `c-5245m` 且当前 token 在 `aitoken-test` 具备发版权限；若 `auth can-i` 返回 `no` 或 `401`/`403`，停止并回退到 Rancher Web UI 导出临时 KubeConfig）：
   ```bash
   export KUBECONFIG=/tmp/maas-bot-c5245m-tmp-kc.yaml
   kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}'; echo
   kubectl -n aitoken-test auth can-i get pods
   kubectl -n aitoken-test auth can-i create pods/exec
   kubectl -n aitoken-test auth can-i patch statefulsets.apps
   kubectl -n aitoken-test auth can-i update configmaps
   ```

### 4.2 已有持久化 PVC 的 MySQL Schema 幂等迁移（涉及表结构变更时必做）

1. 已有持久化 PVC 的 `maas-bot-mysql-0` 不会重跑 `/docker-entrypoint-initdb.d`。上线依赖新表或新列的镜像**前**，在 MySQL Pod 内使用容器已有环境变量执行幂等迁移 SQL（避免密码出现在宿主机命令行或日志）：
   ```bash
   kubectl -n aitoken-test exec -i maas-bot-mysql-0 -- \
     sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -h 127.0.0.1 -u "$MYSQL_USER" "$MYSQL_DATABASE"' \
     < sql/<00X_migration.sql>
   ```
2. 若本次同步更新了 `deploy/k8s/01-mysql.yaml`（如更新 `ConfigMap/maas-bot-mysql-init` 内的初始化 SQL），先运行 `kubectl diff -n aitoken-test -f deploy/k8s/01-mysql.yaml` 确认仅 `ConfigMap/maas-bot-mysql-init` 变更、不会意外触发 `StatefulSet/maas-bot-mysql` 重建，再执行 `kubectl apply -n aitoken-test -f deploy/k8s/01-mysql.yaml`。

### 4.3 执行发布

```bash
pnpm run release:test -- --tag <YYYYMMDD-label> --deploy
```

- 若步骤 3 已完成推包、Digest 校验与 `deploy/k8s/02-maas-bot.yaml` 更新，也可直接 `kubectl apply -n aitoken-test -f deploy/k8s/02-maas-bot.yaml && kubectl -n aitoken-test rollout status statefulset/maas-bot --timeout=180s` 避免重复构建。

### 4.4 实机验收（逐项达标）

- **Pod 状态**：`maas-bot-0` 为 `1/1 Running`、`RESTARTS=0`，运行 `image` 与推送 Digest/Tag 一致；
- **启动日志与 Schema 校验**：`kubectl -n aitoken-test logs maas-bot-0 --tail=100` 确认 `[UnifiedBot] MySQL 表校验通过 (<N> 张表就绪)`（`<N>` 与当前 `REQUIRED_TABLES.length` 一致）且无启动报错；
- **健康检查**：`curl -fsS http://127.0.0.1:8080/healthz` 返回 `ok` 且 `gitSha` 对齐；`curl -fsS http://127.0.0.1:8080/readyz` 返回 `200`（`mysql` 与 `wecom` 均就绪）；
- **指标探针**：`curl -fsS http://127.0.0.1:8080/metrics | grep -E '^maas_bot_(wecom_authenticated|wecom_connected|wecom_kicked|queue_active)'` 确认 `wecom_authenticated 1`、`wecom_connected 1`、`wecom_kicked 0`；
- **PVC 仓库与鉴权**：`/app/var/repos/aitoken-aigc-agent` 完整且企微长连接鉴权成功；
- **隔离核对**：同命名空间 `miko-bot-0` 状态与年龄未受干扰。

### 4.5 收尾清理与清单归档

1. 临时 KubeConfig（无论由 Rancher API 生成还是 Web UI 下载）用完后**立即删除并用 `test ! -e <path>` 核实**。
2. 实机验收通过后，将更新后的 `deploy/k8s/02-maas-bot.yaml` 镜像 Tag（及如有变动的 `01-mysql.yaml`）提交并推送到远端（如 `chore(deploy): release <TAG> to aitoken-test`），保持代码仓清单与线上运行版本一致。

## 5. 回滚与常见故障处置

- **快速回滚**：已知前一版 Harbor Tag 可用时，直接切回清单 Tag 并重部署（跳过本地构建）：
  ```bash
  pnpm run release:test -- --rollback <prev-tag> --deploy
  ```
- **StatefulSet `OrderedReady` 卡死**：若误发布错误配置导致新 Pod 陷入 `CrashLoopBackOff`，即使重新 `apply` 正确清单，StatefulSet 仍可能停留在坏 Pod 上等待就绪；修正并 `apply` 后手动删除卡住的 `maas-bot-0` 触发重建。
- **顶号导致 `/readyz` 返回 `503`**：收到 `disconnected_event` 后企微 SDK 会停止重连，`/readyz` 主动报未就绪（保留 liveness 不死循环重启）；先停掉本机冲突进程，再删除或重启 `maas-bot-0` 恢复连接。
- **Rancher API 凭据失效或权限不足（`401`/`403`）**：`kubectl auth can-i` 报 `no` 或鉴权失败时，不要反复试探或绕过；更新 `~/.secrets/rancher.json` token 或回退至 Rancher Web UI 导出临时 KubeConfig。

## 6. 线上样本导出与评测闭环

`bot_chat_turns` 默认保留 30 天滚动清理，建议每周从测试环境 Pod 导出经 `Redactor` 二次脱敏的真实统计与评测草稿：

```bash
kubectl -n aitoken-test exec maas-bot-0 -- node dist/cli/export-samples.js --since 7d --format summary
kubectl -n aitoken-test exec maas-bot-0 -- node dist/cli/export-samples.js --since 7d --format bench-draft
kubectl -n aitoken-test exec maas-bot-0 -- node dist/cli/export-samples.js --since 7d --only-negative-feedback --format bench-draft
```
