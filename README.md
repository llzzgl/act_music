# AI 智能钢琴伴奏系统（AI-Piano）

从五线谱 / 简谱图片或 MusicXML 到结构化乐谱（`SongScore`）、智能校验与交互式校对、和弦分析与编辑、多风格钢琴伴奏编排、MIDI/WAV 渲染，再到支持**多用户隔离与安全防护**的浏览器工作台的完整工程链路。

## 核心能力

- **多引擎乐谱识别（OMR）**：
  - **简谱识别**：优先调用 Dolce CLI 进行原生简谱识别与排版 SVG 生成，配合版面分析与 OpenCV / RapidOCR 混合校验；保留 Gemini Vision 与规则引擎作为分层回退。
  - **五线谱识别**：通过 Audiveris 5.11.0 独立子进程识别五线谱图片并转换为统一 `SongScore`。
- **独立乐谱校验与评价闭环（ScoreVerifier）**：
  - 拆分 `PitchValidator`、`DurationValidator`、`VisualValidator`、`JianpuOcrLocator`（RapidOCR + OpenCV 解耦）与 `MultiEngineVerifier`。
  - **时值与和弦安全**：按 `part_id / staff_id / voice_id` 声部与**时间区间并集**计算小节覆盖度，区分 `occupied_duration` / `covered_duration` / `bar_duration`；同拍位等时值和弦同步修正，异时值复合节奏禁止自动合并；支持 `shift_strategy`（`contiguous` / `preserve_start`）。
  - **八度置信度保护**：引入三态八度点证据（`detected` / `confirmed_none` / `unknown`）及 `base_octave_status`（`confirmed` / `inferred` / `unknown`），基础八度未确认时禁止自动覆盖。
  - **RapidOCR 混合定位**：优先用 `RapidOCR` 识别 `0–7` 简谱数字框（过滤中文歌词与非数字噪声），再交由 OpenCV 在数字局部区域提取八度点、下划线、附点与延长线；不匹配时诚实降级为 `localization_mismatch`。
  - **双维度评级闭环**：识别结束后将结构评级（`structure_grade`）与 `ScoreVerifier` 校验评级（`verification_grade`）汇总为最终 `grade` 与 `manual_review_required`。
- **和弦分析与多风格伴奏编曲**：
  - 支持大小调、转位、七和弦、挂留、增三、借用和弦及转调检测；支持人工改和弦、斜线和弦（如 `E/G#`）、拆分窗口、锁定及恢复。
  - 支持柱式（`block`）、分解（`arpeggio`）、低音加和弦（`bass_chord`）与旋律引导织体（`texture` / `--melody-mode guide`），兼容 4/4、3/4、6/8 等拍号、乐句表情踏板、终止加花、情绪速度预设、移调、前奏/尾奏与 0–2 小节过渡桥接。
- **Web 交互式工作台 & 曲库管理**：
  - 基于 FastAPI + SQLite + React/TypeScript，提供“上传 → 识别 → 对照校对 → 和弦编辑 → 伴奏生成 → 试听下载”闭环。
  - 支持 **OSMD 五线谱视图**、**Dolce 原生简谱 SVG 交互编辑**（实时防抖重排）与 **智能校验面板**（原图定位、逐条采纳/保留/撤销、局部二次识别）。
  - 曲库支持搜索、重命名、删除、批量重命名与批量删除（同步清理磁盘资产）。
- **多用户内测、安全加固与自动备份**：
  - 可选开启多用户认证（`AUTH_REQUIRED=true`）：`scrypt` 密码哈希、SHA-256 会话令牌（`HttpOnly; SameSite=Lax` Cookie + `Authorization: Bearer`）、邀请码注册门禁、全路由资源归属隔离、每日识别/编配配额与上传大小限制（`413`）。
  - 内置 `SecurityHardeningMiddleware` 与 `GZipMiddleware`：登录/注册按 IP 滑动窗口限流（`429`）、常见公网扫描路径静默空 `404` 拦截、URL 路径穿越（`..` / `%2e%2e` / `%00`）拦截、文件读写删强制限定在 `storage/` 工作区内、安全响应头及前端 JS GZip 压缩（约减少 73% 传输体积）。
  - 内置 SQLite 在线热备份（`PRAGMA integrity_check` + `gzip` + 14 天轮转）、`assets/` 增量镜像与 `worktmp/` 过期清理脚本。

## 项目结构

```text
ai-piano/
├── backend/
│   ├── main.py                      # FastAPI 入口
│   ├── auth.py                      # 认证依赖、密码哈希与会话管理
│   ├── security.py                  # 限流、探测拦截、路径边界校验与安全响应头
│   ├── config/                      # auth_config.py / env.py
│   ├── models/                      # SongScore、ChordEvent、ScoreVerification 等数据模型
│   ├── omr/                         # Audiveris / Dolce / Gemini / RapidOCR 与各类校验器
│   ├── music/                       # 乐理、和弦、织体编排、移调、过渡、MusicXML 导出与 MIDI 管线
│   ├── evaluation/                  # 识别与生成质量评估
│   ├── services/                    # 识别调度（含评级闭环）、资产、乐谱编辑、和弦与段落服务
│   ├── storage/                     # SQLite 存储、postgres_schema.sql（预留）与编解码
│   ├── audio/                       # FluidSynth WAV 渲染
│   ├── api/                         # app.py、auth_routes.py、routes.py、schemas.py
│   ├── cli/main.py                  # 命令行入口
│   └── tests/                       # 自动化测试与 fixtures
├── frontend/
│   ├── src/                         # App.tsx、AuthGate.tsx、JianpuView.tsx、VerificationPanel.tsx、Playback.tsx 等
│   └── dist/                        # 预构建静态产物（/app/ 直接访问）
├── scripts/
│   ├── backup_sqlite.sh             # SQLite 热备（14天）+ assets 增量镜像 + worktmp 清理（>7天）
│   ├── start_tailscale_beta.sh      # 多用户认证 + 自动备份循环 + Tailscale Funnel 启动
│   ├── start_tunnel_beta.sh         # Cloudflare Tunnel 启动脚本
│   ├── run-workbench.sh             # 本地工作台启动脚本
│   └── setup-macos.sh               # macOS 环境辅助脚本
├── config/                          # runtime_models.yaml / agent_models.yaml
├── assets/soundfonts/               # 本地 SoundFont 目录（不提交大文件）
├── storage/                         # 运行时数据（SQLite / assets / audio / worktmp，不提交）
├── backups/                         # 备份输出目录（不提交）
├── tools/                           # check.py 统一检查脚本与外部工具目录
├── docs/                            # 架构、数据模型、OMR、编曲、API 与多用户设计文档
├── Dockerfile / docker-compose.yml / Caddyfile
└── .env.example / pyproject.toml / environment.yml / uv.lock
```

## 快速开始

### 1. 环境准备

- **Python 3.11**：推荐使用 `uv sync` 或 `conda env create -f environment.yml && conda activate midi`。
- **可选依赖**：FluidSynth 2.x + `.sf2`/`.sf3`（音频渲染）、Dolce CLI（简谱原生识别与 SVG 排印）、Audiveris 5.11.0（五线谱识别）、Node.js 18+（仅修改前端源码重建 `frontend/dist/` 时需要）。
- 如需启用 Gemini 识别或调整认证/配额参数，复制 `.env.example` 为 `.env` 后按需填写。

### 2. 本地开发启动（单用户模式）

```bash
uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

访问 <http://127.0.0.1:8000/app/>（健康检查：`/healthz`，接口文档：`/docs`）。

### 3. 本地多用户认证测试

```bash
AUTH_REQUIRED=true \
ALLOW_REGISTRATION=true \
INVITE_CODE=$(openssl rand -hex 12) \
COOKIE_SECURE=false \
MIDI_DB_PATH=storage/app/midi_auth_test.sqlite3 \
uvicorn backend.main:app --host 127.0.0.1 --port 8001
```

使用独立测试库 `midi_auth_test.sqlite3`，避免影响默认单用户库 `storage/app/midi.sqlite3`。

### 4. 自动备份与维护

```bash
# 手动执行一次热备 + assets 增量镜像 + worktmp (>7天) 清理
./scripts/backup_sqlite.sh

# 启动多用户服务 + 每日自动备份循环 + Tailscale Funnel
INVITE_CODE=$(openssl rand -hex 12) ./scripts/start_tailscale_beta.sh
```

> **关于国内免 VPN 公网访问**：Tailscale Funnel 入口位于海外，国内直连通常较慢或超时。如需长期面向国内用户免 VPN 稳定访问且直连 Gemini API，建议使用香港/新加坡/日本直连优化 VPS（运行 `Dockerfile` + `Caddyfile`），或采用“静态托管前端（Pages）+ 亚太免费/轻量后端”的前后端分离方案。
>
> **关于 `docker-compose.yml`**：当前应用实际使用 **SQLite** 持久化；Compose 中预置的 PostgreSQL / Redis 尚未接入应用运行时，仅作为后续扩容架构预留（表结构见 `backend/storage/postgres_schema.sql`）。

### 5. 前端开发与 CLI

```bash
# 前端开发 / 构建
cd frontend && npm install && npm run dev
cd frontend && npm run build

# CLI 示例
python -m backend.cli.main --musicxml backend/tests/fixtures/musicxml/c_major_basic.musicxml --pattern arpeggio
python -m backend.cli.main --jianpu path/to/jianpu.jpg --pattern texture --melody-mode guide --emotion reverent
```

## 关键环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MIDI_DB_PATH` | `storage/app/midi.sqlite3` | SQLite 数据库文件路径 |
| `AUTH_REQUIRED` | `false` | 设为 `true` 开启强制登录与多用户隔离 |
| `ALLOW_REGISTRATION` | `true` | 是否允许注册新账号 |
| `INVITE_CODE` | 空 | 设置后注册必须校验邀请码 |
| `COOKIE_SECURE` | `true` | HTTPS 部署务必保持 `true`；本地 HTTP 调试设 `false` |
| `AUTH_LOGIN_RATE_LIMIT` | `10` | 每个 IP 在窗口期内允许的登录请求次数 |
| `AUTH_REGISTER_RATE_LIMIT` | `5` | 每个 IP 在窗口期内允许的注册请求次数 |
| `AUTH_RATE_LIMIT_WINDOW_SECONDS` | `60` | 限流滑动窗口秒数 |
| `DAILY_RECOGNITION_QUOTA` | 见 `.env.example` | 单用户每日识别次数上限 |
| `DAILY_ARRANGEMENT_QUOTA` | 见 `.env.example` | 单用户每日伴奏生成次数上限 |
| `MAX_UPLOAD_MB` | 见 `.env.example` | 单文件上传大小上限（超限返回 `413`） |

## 测试与检查

```bash
# 统一静态检查与全量测试
python tools/check.py

# 重点回归测试
pytest backend/tests/test_phase_a_validators.py backend/tests/test_jianpu_ocr.py backend/tests/test_recognition_grading_loop.py backend/tests/test_score_verifier.py -v
pytest backend/tests/test_auth_and_isolation.py backend/tests/test_security_hardening.py backend/tests/test_song_library_api.py -v

# 前端播放控制器测试
cd frontend && npm run test:controller
```

## 文档索引

- **架构与核心模型**：`docs/architecture.md`、`docs/data-model.md`、`docs/phase5-data-model.md`、`docs/MULTI_USER_ARCHITECTURE.md`
- **乐谱识别与校对**：`docs/omr.md`、`docs/jianpu.md`、`docs/jianpu-recognition-design.md`
- **编曲与播放器**：`docs/arrangement-planning.md`、`docs/texture-arrangement.md`、`docs/phase-c-expression.md`、`docs/emotion-tempo.md`、`docs/musicxml-export.md`、`docs/player-ab-tail.md`
- **API 与工作台**：`docs/api.md`、`docs/web-workbench-architecture.md`
