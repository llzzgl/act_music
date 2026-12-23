# 多用户内测版架构与部署说明

本文档描述 `ai-piano` 从本地单机版升级到**多用户内测版（MVP）**后的数据库结构、认证鉴权、配额限流与容器部署方案。

## 1. 数据库表结构变更

在原有 `songs`、`assets`、`recognition_runs`、`score_revisions`、`chord_analyses`、`arrangements`、`playback_segments`、`jobs` 基础上，新增：

- `users`：保存用户账号（`id`、`email` 唯一、`username`、`password_hash`、`role`、`is_active`、时间戳）。
- `sessions`：保存服务端会话令牌的 SHA-256 哈希（`token_hash`、`user_id`、`user_agent`、`expires_at`、`created_at`），支持即时登出与过期清理。
- `usage_events`：记录每日识别（`recognition`）与伴奏生成（`arrangement`）调用事件，用于按用户限流配额。
- `songs.user_id`：关联 `users(id)` 并建立索引 `idx_songs_user_updated`。存量单机数据在 SQLite 迁移时保留为 `NULL`，不会丢失；如需将存量曲谱归属到首个管理员账号，可调用 `store.assign_orphan_songs(user_id)`。

PostgreSQL 建表脚本见 `backend/storage/postgres_schema.sql`。

## 2. 认证与鉴权方案

- **密码哈希**：使用 Python 标准库 `hashlib.scrypt`（随机 16 字节盐）与 `hmac.compare_digest` 恒定时间比对，无额外原生依赖。
- **会话机制**：登录后签发 256-bit 随机令牌，仅将 SHA-256 哈希存库；同时支持 `HttpOnly; SameSite=Lax` Cookie（浏览器端）和 `Authorization: Bearer <token>` 请求头（API/测试端）。
- **环境变量开关**：
  - `AUTH_REQUIRED=true`：强制所有 `/api/v1/songs*`、`/api/v1/assets/*`、`/api/v1/recognitions/*`、`/api/v1/arrangements/*` 校验登录态与资源归属权；未登录返回 `401`，访问他人资源返回 `404`。
  - `AUTH_REQUIRED=false`（默认本地开发）：保持单机模式免登录运行，兼容现有本地工作流与测试。
  - `ALLOW_REGISTRATION=true` + `INVITE_CODE=xxx`：内测期间可通过邀请码控制注册。
- **配额与上传保护**：
  - `DAILY_RECOGNITION_QUOTA`（默认 30 次/天）
  - `DAILY_ARRANGEMENT_QUOTA`（默认 60 次/天）
  - `MAX_UPLOAD_MB`（默认 20 MB）

## 3. 认证接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/auth/config` | 返回 `auth_required`、`allow_registration`、`invite_code_required` |
| `POST` | `/api/v1/auth/register` | 邮箱 + 密码（可选用户名/邀请码）注册并登录 |
| `POST` | `/api/v1/auth/login` | 邮箱 + 密码登录，设置 HttpOnly Cookie |
| `POST` | `/api/v1/auth/logout` | 吊销当前服务端会话并清除 Cookie |
| `GET` | `/api/v1/auth/me` | 获取当前用户信息与今日配额使用情况 |
| `GET` | `/healthz` | 容器健康检查（校验数据库连通性） |

## 4. 内测版部署步骤

```bash
cp .env.example .env
# 在 .env 中设置 GEMINI_API_KEY、INVITE_CODE、AUTH_REQUIRED=true 等变量
docker compose up -d --build
```

启动后服务默认监听 `80`/`443`（通过 `Caddyfile` 自动 HTTPS 与反向代理），前端托管在 `/app/`，API 文档在 `/docs`。
