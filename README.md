# AI 智能钢琴伴奏系统（AI-Piano）

从五线谱 / 简谱图片或 MusicXML 到结构化乐谱（`SongScore`）、智能校验与交互式校对、和弦分析与编辑、多风格钢琴伴奏编排、MIDI/WAV 渲染，再到浏览器工作台的完整工程链路。

## 核心能力

- **多引擎乐谱识别（OMR）**：
  - **简谱识别**：优先调用 Dolce CLI 进行原生简谱识别与排版 SVG 生成，并结合版面分析与 OpenCV 视觉特征辅助校验；同时保留 OpenCV + RapidOCR 规则识别链路作为回退。
  - **五线谱识别**：通过 Audiveris 5.11.0 识别五线谱图片并转换为结构化 `SongScore`。
- **Score Verification & Correction Engine（独立乐谱校验引擎）**：
  - 拆分 `PitchValidator`、`DurationValidator`、`VisualValidator` 与 `MultiEngineVerifier`，与 OMR 主引擎解耦。
  - 逐音符校验时值、休止符、三连音/特殊节奏保护、跨小节连音（Tie）、弱起判定（结合小节线/结构/歌词）以及八度点视觉证据。
  - 支持对识别后发现的疑点小节按原图局部裁剪，按需触发 Gemini 二次识别并生成候选修正建议（可在界面中关闭或按需触发）。
- **和弦分析与人工编辑**：
  - 支持大调、自然小调、和声小调、转位、七和弦、挂留（sus2/sus4）、增三、借用和弦及转调检测，输出 Top-K 候选。
  - 支持人工改和弦、输入斜线和弦（如 `E/G#`）、按拍位拆分窗口、锁定及恢复自动分析。
- **多风格钢琴伴奏编曲**：
  - 支持柱式（`block`）、分解（`arpeggio`）、低音加和弦（`bass_chord`）与旋律引导织体（`texture` / `--melody-mode guide`）。
  - 支持 4/4、3/4、6/8 等拍号（含 6/8 分解伴奏织体）、乐句级力度与踏板表情、终止加花、情绪速度预设（`--emotion`）、移调、歌曲自身前奏/尾奏及主体重复。
  - 支持自由播放段落标注与 0–2 小节过渡桥接。
- **Web 交互式工作台**：
  - 基于 FastAPI + SQLite + React/TypeScript，提供“上传 → 识别 → 对照校对 → 和弦编辑 → 伴奏生成 → 试听下载”完整闭环。
  - 支持 **OSMD 五线谱视图** 与 **Dolce 原生简谱 SVG 交互视图**，点击音符可直接修改音高/八度/时值或一键合并拆分的连音，并实时防抖重排版渲染。
  - 内置**智能校验面板**，展示音高/八度/时值/结构疑点，支持定位原图、逐条采纳/保留/撤销、批量确认高置信度建议及局部二次识别。
  - 播放器支持导出 FluidSynth WAV 原声直放、Tone.js 合成变速预听、A/B 伴奏版本对比、按小节/段落接段及按歌词句收尾。
- **MIDI / 音频渲染与质量评价**：
  - 自研 `mido` + `TempoMap` 写入层（支持多段变速与拍位/Tick 精确换算），结合 FluidSynth 渲染 44.1 kHz / 16-bit 立体声 WAV 并进行峰值归一化。
  - 提供结构、MIDI、和声、编曲、音频及识别质量六维自动评估报告与 `MusicXML` 双向导出。

## 目录结构

```text
ai-piano/
├── pyproject.toml / uv.lock / .python-version   # Python 依赖声明与锁文件
├── environment.yml / pytest.ini                 # Conda 环境与 pytest 配置
├── .gitignore / .env.example                    # 忽略规则与环境变量模板
├── config/
│   ├── agent_models.yaml                        # 开发智能体模型配置
│   └── runtime_models.yaml                      # 运行时识别与推理引擎开关
├── backend/
│   ├── main.py                                  # FastAPI 应用入口
│   ├── models/                                  # SongScore、ChordEvent、ScoreVerification、ArrangementPlan 等数据模型
│   ├── music/                                   # 乐理、和弦分析/编辑、织体编排、移调、过渡、MusicXML 导入导出、MIDI 管线
│   ├── omr/                                     # 图像预处理、Audiveris/Dolce/Gemini 识别、rhythm_repair、ScoreVerifier 与验证器
│   ├── evaluation/                              # 识别与音乐生成质量评估
│   ├── api/                                     # FastAPI 路由与请求/响应 Schema
│   ├── services/                                # 识别调度、资产管理、乐谱编辑、和弦与段落服务
│   ├── storage/                                 # SQLite 持久化与 SongScore 编解码
│   ├── audio/                                   # FluidSynth WAV 渲染与音频校验
│   ├── cli/main.py                              # 命令行编曲与评测入口
│   └── tests/                                   # 自动化测试与 fixtures（MusicXML / 和弦评测集 / 谱面样本）
├── frontend/
│   ├── src/
│   │   ├── App.tsx                              # 工作台主界面与状态管理
│   │   ├── JianpuView.tsx                       # Dolce 原生简谱 SVG 交互编辑与实时重排视图
│   │   ├── VerificationPanel.tsx                # 智能疑点校验与局部二次识别面板
│   │   ├── Playback.tsx / playbackController.ts # 播放器 UI 与状态机
│   │   ├── timeline.ts / transitionPlan.ts      # 统一时间轴与段落过渡规划
│   │   └── api.ts / styles.css / main.tsx
│   ├── dist/                                    # 预构建静态产物（/app/ 直接访问）
│   └── package.json / vite.config.ts / tsconfig.json
├── assets/soundfonts/                           # 本地 SoundFont 目录（不提交大文件）
├── storage/                                     # 运行时生成物与 SQLite 库（不提交）
├── tools/                                       # check.py 统一检查脚本、引导与辅助工具
└── docs/                                        # 架构、数据模型、OMR、编曲与 API 文档
```

## 环境要求

| 组件 | 说明 |
| --- | --- |
| Python 3.11 | 建议使用 `uv`（`.venv`）或 Conda（`midi` 环境） |
| FluidSynth 2.x | 原生可执行程序，需加入 `PATH` 或配置 `FLUIDSYNTH_PATH` |
| SoundFont | `.sf2` / `.sf3` 放置于 `assets/soundfonts/` 或配置 `SOUNDFONT_PATH` |
| Dolce CLI（可选） | 用于简谱原生识别与交互式简谱 SVG 重排版 |
| Audiveris 5.11.0（可选） | 用于五线谱图片识别（独立子进程调用） |
| Node.js 18+（可选） | 仅在修改并重新构建 `frontend/` 时需要；`frontend/dist` 已预构建 |

### 安装 Python 环境

使用 `uv`（推荐）：

```bash
uv sync
```

或使用 Conda：

```bash
conda env create -f environment.yml
conda activate midi
```

如需启用 Gemini 辅助/局部二次识别，可复制 `.env.example` 为 `.env` 并填入对应配置。

## 快速开始

### 1. 启动 Web 工作台

```bash
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

浏览器访问 <http://127.0.0.1:8000/app/>：

1. 创建歌曲并上传 PNG / JPG / PDF 乐谱图片（支持自动识别、简谱或五线谱模式）。
2. 在左侧原图与右侧 **简谱（Dolce SVG）/ 五线谱（OSMD）** 对照界面中查看识别结果。
3. 通过**智能校验面板**定位音高、八度、时值或结构疑点，按需触发局部二次识别，或在简谱视图中点击音符直接修改音高、时值与合并连音并实时更新谱面。
4. 编辑或锁定和弦，选择伴奏织体、情绪/速度、前奏/尾奏与演奏段落后生成伴奏，并在播放器中试听对比或下载 MIDI / WAV / MusicXML。

前端开发模式（需本地 Node.js）：

```bash
cd frontend
npm install
npm run dev      # 开发服务器（代理 /api 到 8000 端口）
npm run build    # 构建生产包到 frontend/dist
```

### 2. 命令行（CLI）用法

```bash
# 基础示例：生成三种伴奏型 MIDI 与 WAV
python -m backend.cli.main

# 从 MusicXML 生成分解和弦伴奏
python -m backend.cli.main --musicxml backend/tests/fixtures/musicxml/c_major_basic.musicxml --pattern arpeggio

# 从五线谱图片识别并生成伴奏
python -m backend.cli.main --image backend/tests/fixtures/score_images/c_major_basic-p1.png --pattern arpeggio --no-render

# 从简谱图片生成旋律引导织体伴奏
python -m backend.cli.main --jianpu path/to/jianpu.jpg --pattern texture --melody-mode guide --emotion reverent

# 仅输出乐句、和声功能、终止式与织体规划分析
python -m backend.cli.main --jianpu path/to/jianpu.jpg --plan --json
```

输出默认写入 `storage/midi/<song_id>.mid`、`storage/audio/<song_id>.wav` 及 `storage/reports/<song_id>-evaluation.json`。

## 核心 API 概览

- `POST /api/v1/songs`、`POST /api/v1/songs/{id}/assets`：创建歌曲与上传乐谱文件。
- `POST /api/v1/songs/{id}/recognitions`、`GET /api/v1/recognitions/{run_id}`：触发后台识别与轮询进度/质量分级。
- `GET /api/v1/songs/{id}/verification`、`POST /api/v1/songs/{id}/verification/apply`：获取智能校验报告与采纳修正建议。
- `POST /api/v1/songs/{id}/verification/secondary`：仅对可疑小节裁剪原图并触发局部二次识别。
- `PATCH /api/v1/songs/{id}/score`、`POST /api/v1/songs/{id}/jianpu-svg`：保存音符人工修订与实时重排 Dolce 简谱 SVG。
- `GET /api/v1/songs/{id}/score/musicxml`：导出当前修订或识别原稿（`?source=recognition`）的 MusicXML。
- `PUT /api/v1/songs/{id}/chords`、`POST /api/v1/songs/{id}/arrangements`：编辑和弦并生成 MIDI / WAV 伴奏。

## 测试与检查

```bash
# 统一静态检查与全量测试（ruff + compileall + pytest）
python tools/check.py
python tools/check.py --render   # 额外执行一次 MIDI → WAV 渲染验收

# 单独运行后端测试
pytest -q

# 前端播放控制器测试
cd frontend && npm run test:controller
```

## 文档

- `docs/architecture.md` — 系统架构与核心算法
- `docs/data-model.md` — `SongScore` 数据模型与时间轴约定
- `docs/omr.md` — 五线谱识别（Audiveris）与质量分级
- `docs/jianpu.md` — 简谱识别实现与使用说明
- `docs/web-workbench-architecture.md` — Web 工作台页面与交互架构
- `docs/phase5-data-model.md` — 数据库表结构、API 与版本链
- `docs/arrangement-planning.md` — 乐句、终止式与织体规划
- `docs/texture-arrangement.md` — 旋律引导与伴奏织体生成
- `docs/phase-c-expression.md` — 表情、踏板与演奏段落
- `docs/emotion-tempo.md` — 情绪预设与推荐速度
- `docs/musicxml-export.md` — MusicXML 双向导出与往返验证
- `docs/player-ab-tail.md` — 播放器 A/B 对比与尾音裁剪
