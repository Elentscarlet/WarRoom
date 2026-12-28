# WarRoom 服务端部署指南（VPS + Docker Compose）

本文档介绍如何在一台全新的 Linux VPS 上使用 Docker Compose 部署 **WarRoom** 服务端，并启用 DeepSeek AI、玩家访问密钥校验、WSS 加密反代与对局日志埋点。

---

## 0. 架构与目录隔离说明

- 服务端使用 Python 3.12，东线默认模型为 V3.3，保留 V3.2 和 V3.1 权重，使用 NumPy 在 CPU 上推理。
- 默认监听 WebSocket 端口 `8765`，同时提供健康检查接口 `GET /health`。
- 通过挂载宿主机 `./runtime` → 容器 `/app/runtime`（`WARROOM_AI_DIR=/app/runtime`），所有运行时敏感文件与镜像完全隔离：
  ```text
  runtime/
  ├── deepseek.ini      # DeepSeek API 密钥与预算/思考参数（chmod 600）
  ├── ai_keys.json      # 玩家访问密钥库（仅存 SHA-256 哈希，自动创建）
  ├── logs/ai/          # 每局 AI 决策日志（.json）与战报（.md），含结局埋点
  └── logs/human_wins/  # 真人胜局回放，读档续局在 resumed/，请定期备份
  ```
- **切勿单文件挂载** `ai_keys.json`（Linux Docker 单文件挂载会导致原子替换写盘报 `Device or resource busy`），请始终挂载整个 `./runtime` 目录。

---

## 1. 服务器前置准备

推荐配置：任意 **1C1G 及以上** Linux VPS（Ubuntu 22.04 / 24.04 或 Debian 12），能够访问 `api.deepseek.com`。

### 1.1 安装 Docker 与 Docker Compose 插件

```bash
# Ubuntu / Debian 官方一键安装
curl -fsSL https://get.docker.com | sh
sudo systemctl enable --now docker

# 验证安装
docker --version
docker compose version
```

### 1.2 配置防火墙（UFW）

- **方案 A：直连 8765 端口（快速测试 / 内测）**
  ```bash
  sudo ufw allow 22/tcp
  sudo ufw allow 8765/tcp
  sudo ufw enable
  ```
- **方案 B：搭配域名 + Caddy/Nginx 走 HTTPS/WSS（公网正式部署强烈推荐）**
  ```bash
  sudo ufw allow 22/tcp
  sudo ufw allow 80/tcp
  sudo ufw allow 443/tcp
  sudo ufw enable
  ```
  > 云厂商后台（阿里云/腾讯云/AWS/Vultr 等）的安全组也需同步放行对应端口。

---

## 2. 上传服务端代码

提供两种方式，任选其一。建议在 VPS 上固定一个持久化目录（如 `/opt/warroom`），避免升级时丢失 `runtime/`。

### 方式一：上传内含 NumPy 的服务端包（推荐）

v1.0.7 请使用 [内含 NumPy 的 Docker 修复包](https://github.com/Elentscarlet/WarRoom/releases/download/v1.0.7/warroom-server-v1.0.7-offline-numpy-docker.tar.gz)。包内提供 Linux x86-64 和 ARM64 的 Python 3.12 wheel，构建时校验 SHA-256 并从本地安装。首次拉取基础镜像和安装可选的 Gemini CLI 仍需要联网。使用下载好的包可跳过本地打包步骤。

在 Windows 开发机执行 Docker 打包脚本（自动跳过本地 `deepseek.ini`、`ai_keys.json`、日志和 Godot 客户端资源）：

```powershell
# 默认读取 VERSION 并运行测试。首次打包时由开发机下载两个架构的 wheel。
powershell -ExecutionPolicy Bypass -File packaging\build_server_docker.ps1

# 已验证的 wheel 缓存在 build/numpy-cp312，后续打包可复用。
```

上传修复包到 VPS 并解压到 `/opt/warroom`。升级时使用原部署目录，保留 `runtime/` 和 `.env`，无需重新初始化配置。

```bash
# 本地终端上传
scp dist/warroom-server-v1.0.7-offline-numpy-docker.tar.gz root@你的VPS_IP:/tmp/

# 登录 VPS 解压
sudo mkdir -p /opt/warroom
tar -xzf /tmp/warroom-server-v1.0.7-offline-numpy-docker.tar.gz -C /opt/warroom --strip-components=1
cd /opt/warroom
```

### 方式二：VPS 直接 `git clone`

源码不包含 wheel，构建时默认访问 PyPI。可在 `.env` 里将 `NUMPY_INDEX_URL` 指向可访问的可信 Python 包索引。不要在构建参数中填写密钥。VPS 无法访问包索引时请使用方式一。

```bash
sudo mkdir -p /opt/warroom
git clone <你的仓库地址> /opt/warroom
cd /opt/warroom
```

---

## 3. 初始化运行目录与 `deepseek.ini`

```bash
cd /opt/warroom
mkdir -p runtime/logs/ai
cp server/deepseek.example.ini runtime/deepseek.ini
nano runtime/deepseek.ini
```

推荐的线上配置示例（按需调整）：

```ini
[deepseek]
api_key = sk-你的专用DeepSeek密钥
endpoint = https://api.deepseek.com/chat/completions
balance_path = /user/balance
model = deepseek-flash
thinking = enabled
reasoning_effort = low
combat_thinking = disabled
timeout_seconds = 120
max_response_bytes = 33554432

# 线上费用与并发护栏
budget_yuan = 1.00
daily_budget_yuan = 20.00
max_concurrent_ai = 4
invalid_reply_retries = 1

# 开启 AI 决策日志与结局埋点（写入 runtime/logs/ai/）
log_ai_io = true
```

安全建议与权限设置（容器内以非 root 用户 `uid=10001` 运行）：

```bash
chmod 600 runtime/deepseek.ini
sudo chown -R 10001:10001 runtime
```

> **提示**：
> - 强烈建议使用独立小额 DeepSeek 账号并在 DeepSeek 控制台同时设置月度消费上限。
> - 修改 `runtime/deepseek.ini` 中的预算、模型或思考强度后**无需重启容器**，下一次 AI 请求自动热生效。

---

## 4. 启动服务与健康检查

### 启动命令

```bash
cd /opt/warroom

# 方案 A：直接对外暴露 8765 端口
docker compose up -d --build

# 方案 B：前置 Caddy/Nginx 反代时，仅监听本机回环口（更安全）
WARROOM_BIND_IP=127.0.0.1 docker compose up -d --build
```

支持的环境变量（可在 `.env` 中固定，避免每次重启手输）：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WARROOM_BIND_IP` | `0.0.0.0` | 宿主机监听地址（反代时建议改为 `127.0.0.1`） |
| `WARROOM_PORT` | `8765` | 服务端口 |
| `WARROOM_RUNTIME_DIR` | `./runtime` | 宿主机持久化目录路径 |

### 验证服务状态

```bash
# 查看容器状态（应显示 Up / healthy）
docker compose ps

# 健康检查
curl http://127.0.0.1:8765/health
# 预期返回: {"status": "ok", "version": "..."}

# 查看实时运行日志
docker compose logs -f --tail=50
```

---

## 5. 生成并分发玩家 AI 访问密钥

玩家通过 `WR-XXXX-XXXX-XXXX` 密钥进入云端 DeepSeek AI 模式：
- `runtime/ai_keys.json` 仅保存密钥的 **SHA-256 哈希**，明文只在 `generate` 时打印一次，请立即记录并分发。
- 只要 `ai_keys.json` 中存在至少 1 个密钥，服务端就会**自动对 DeepSeek AI 模式开启强制验密**，并放行持有效密钥的远端玩家。
- 同一局读档恢复不再重复扣减使用次数。

### 常用密钥管理命令

```bash
cd /opt/warroom

# 1. 批量生成 10 个密钥，每个最多开 5 局（--max-uses 0 表示不限次数）
docker compose exec warroom-server python -m server.warroom_server.ai.access_keys generate -n 10 --max-uses 5 --note "朋友内测"

# 2. 查看所有密钥的使用次数、备注与状态
docker compose exec warroom-server python -m server.warroom_server.ai.access_keys list

# 3. 吊销指定密钥（支持完整密钥或前缀 ID，如 WR-AB3D）
docker compose exec warroom-server python -m server.warroom_server.ai.access_keys revoke WR-AB3D
```

---

## 6. 公网 HTTPS / WSS 反向代理（强烈推荐）

由于玩家输入的 AI 密钥随 WebSocket 传输，公网部署强烈建议通过域名套 TLS（`wss://`）。

### 方案一：Caddy（最省事，自动申请与续期免费证书）

1. 将域名（如 `warroom.example.com`）的 A 记录解析到 VPS 公网 IP。
2. 安装 Caddy：
   ```bash
   sudo apt update && sudo apt install -y caddy
   ```
3. 编辑 `/etc/caddy/Caddyfile`：
   ```caddy
   warroom.example.com {
       reverse_proxy 127.0.0.1:8765
   }
   ```
4. 重载 Caddy：
   ```bash
   sudo systemctl reload caddy
   ```
   Caddy 会自动申请 Let's Encrypt 证书并原生支持 WebSocket 长连接。

### 方案二：Nginx + Certbot

1. 配置 `/etc/nginx/sites-available/warroom`：
   ```nginx
   server {
       listen 443 ssl http2;
       server_name warroom.example.com;

       ssl_certificate     /etc/letsencrypt/live/warroom.example.com/fullchain.pem;
       ssl_certificate_key /etc/letsencrypt/live/warroom.example.com/privkey.pem;

       location / {
           proxy_pass http://127.0.0.1:8765;
           proxy_http_version 1.1;
           proxy_set_header Upgrade $http_upgrade;
           proxy_set_header Connection "upgrade";
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_read_timeout 3600s;
           proxy_send_timeout 3600s;
       }
   }
   ```
2. 启用站点并重载 Nginx：
   ```bash
   sudo ln -s /etc/nginx/sites-available/warroom /etc/nginx/sites-enabled/
   sudo nginx -t && sudo systemctl reload nginx
   ```

> 启用反代后，请在 `/opt/warroom/.env` 中写入 `WARROOM_BIND_IP=127.0.0.1` 并重新 `docker compose up -d`，禁止外部绕过反代直连 `8765`。

---

## 7. 客户端连接方式

- **单人 AI 模式**：
  1. 打开游戏客户端 → 点击 **「单人模式」**。
  2. 在底部「云端 AI 服务器 IP/域名」栏填写 `你的VPS_IP`（直连 8765）或 `wss://warroom.example.com`（反代模式）。
  3. 选择「东线战场」→ 点击「开始游戏」→ 选择「德国/苏联 · DeepSeek（计费）」。
  4. 输入分配的 `WR-XXXX-XXXX-XXXX` 密钥（默认勾选「记住密钥」，下次无需重复输入）。
- **多人联机模式**：
  1. 点击 **「多人模式」**，填写玩家 ID（默认勾选「记住ID」，下次自动填充）和服务器地址。
  2. 点击「创建房间(云服务器)」或输入 4 位房间号加入。

---

## 8. 对局日志、结局埋点与数据分析

所有单人 AI 对局日志会自动写入宿主机 `/opt/warroom/runtime/logs/ai/`：
- `<match_id>.json`：完整结构化调用记录；每当对局**分出胜负 / 投降**，或玩家在**第 3 回合及以上离开对局**时，末尾会自动追加一条 `"event": "match_summary"` 结局埋点（包含规则/造价指纹、`ai_outcome`、`estimated_leader`、终局指标、AI 记忆和脱敏费用）。
- `<match_id>.md`：对应的可读战报，末尾附带「对局结局汇总」段落。

### 定期拉回本地分析

```powershell
# 在本地 Windows 终端同步云端战报
scp -r root@你的VPS_IP:/opt/warroom/runtime/logs/ai ./cloud_logs
```

### 清理 30 天前的旧日志

```bash
find /opt/warroom/runtime/logs/ai -type f -mtime +30 -delete
```

---

## 9. 日常更新与升级

升级代码时**不要删除 `/opt/warroom/runtime`**：

```bash
# 若使用打包上传方式
tar -xzf /tmp/warroom-server-v新版本-offline-numpy-docker.tar.gz -C /opt/warroom --strip-components=1

# 若使用 git 方式
cd /opt/warroom && git pull

# 重建并平滑重启容器（runtime/ 下的配置、密钥和日志完整保留）
cd /opt/warroom
docker compose up -d --build
```

---

## 10. 常见问题排查

| 现象 | 排查与解决 |
| --- | --- |
| 构建时报 `No matching distribution found for numpy` | 检查前面的网络、代理或索引报错。使用方式一的修复包，确认部署目录的 `docker/numpy/` 中有两个 `.whl` 文件，再执行 `docker compose up -d --build`。 |
| 启动后无法写日志或生成密钥报 `PermissionError` | 宿主机 `runtime/` 属主不对，执行 `sudo chown -R 10001:10001 /opt/warroom/runtime` 后重试 |
| 客户端提示连接超时 | 检查 `docker compose ps`、VPS 防火墙 `ufw status` 与云厂商安全组是否放行 `8765`（或 `443`） |
| 玩家输入密钥提示无效 | 执行 `access_keys list` 确认未吊销且未超 `max_uses`；检查是否多复制了空格 |
| AI 回复提示 `DAILY_BUDGET` | 已达当日全服预算上限（UTC 0 点自动重置），可调高 `runtime/deepseek.ini` 的 `daily_budget_yuan` 立即恢复 |
| Nginx 反代下隔一分钟掉线 | 确认 Nginx 配置了 `proxy_read_timeout 3600s;` 及 `Upgrade` / `Connection "upgrade"` 头 |
| 升级后想查看当前运行版本 | `curl http://127.0.0.1:8765/health` 查看返回的 `version` 字段 |
