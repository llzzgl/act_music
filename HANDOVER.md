# AI 智能钢琴伴奏系统 — macOS 迁移与开发交接说明

- 快照日期：2026-11-15
- 源码快照：阶段五完成（M5.0–M5.5），全部测试通过
- 原始环境：Windows 11 + Python 3.11.18 + Node 22.23.5 + Audiveris 5.11.0 + FluidSynth 2.6.2
- 目标环境：macOS（Apple Silicon 或 Intel）+ Homebrew

这份文档面向“另一个会话 / 另一位开发者”：解压后照着做即可运行、验证、继续开发。
如果只读一节，请读第 2 节和第 10 节。

---

## 1. 压缩包里有什么、没有什么

**包含**

| 内容 | 说明 |
| --- | --- |
| 全部已跟踪源码 | `backend/`、`frontend/`（含预构建 `dist/`）、`tools/*.py`、测试与 fixtures |
| 文档 | `README.md`、`AGENTS.md`、`docs/`（架构、数据模型、API、测试报告、开发日志、OMR、Web 工作台设计） |
| Git 历史 | 完整 `.git/`，包含阶段一至阶段五的提交 |
| 钢琴 SoundFont | `assets/soundfonts/FluidR3Mono_GM.sf3`（MIT，23.7 MB，未纳入 Git） |
| 自动化测试 | `backend/tests/`，当前共 340 个用例 |

**不包含（刻意排除）**

| 内容 | 原因 |
| --- | --- |
| `.venv/`、`.conda/`、`.uv-cache/` | Windows 虚拟环境不可跨平台，需在 macOS 新建 |
| `frontend/node_modules/` | 平台相关，`npm ci` 重建 |
| `tools/audiveris/`、`tools/lilypond/`、`tools/fluidsynth/`、`tools/node/`、`tools/uv/`、`tools/downloads/` | Windows 二进制，macOS 无法执行；改用 Homebrew / 官方 macOS 包 |
| `storage/app/` | 运行时 SQLite 与资产，内含 Windows 绝对路径，迁移后会失效；启动时自动重建 |
| `storage/worktmp/`、`storage/test-artifacts/`、`storage/audio/` | 临时文件与可再生音频 |

> 迁移后的第一次启动会创建空的 `storage/app/midi.sqlite3`，不会有旧歌曲记录，这是预期行为。

---

## 2. 十分钟跑起来

### 2.1 安装系统依赖

```bash
xcode-select --install            # 若尚未安装命令行工具
brew install python@3.11 node@22 fluid-synth
brew install lilypond             # 可选：只在重新生成 score_images 测试图时需要
```

Audiveris 可选；不装也能跑工作台和全部非 OMR 测试（OMR 用例会自动 skip）。安装方式见 5.3。

### 2.2 解压并初始化

```bash
tar -xzf ai-piano-macos-20261115.tar.gz
cd ai-piano
bash scripts/setup-macos.sh       # 建 .venv、装 Python 依赖、npm ci + 前端构建
```

脚本会先执行一次 `git reset`：压缩包保留完整 Git 历史，但不包含 Windows 专用的
`.git/index`，重建后 `git status` 才是干净的。

### 2.3 验证

```bash
source .venv/bin/activate
python tools/check.py             # ruff + compileall + pytest，期望 332 passed + 1 skip（简谱真实图测试默认 skip）
python tools/check.py --render    # 额外渲染一条 48 秒 MIDI -> WAV
```

### 2.4 启动工作台

```bash
bash scripts/run-workbench.sh     # 等价于 uvicorn backend.main:app --port 8000
open http://127.0.0.1:8000/app/
```

API 文档：`http://127.0.0.1:8000/docs`（FastAPI 自动生成），健康检查 `/api/v1/health`。

---

## 3. 验收基线（迁移后应看到的结果）

| 检查 | 期望 |
| --- | --- |
| `python tools/check.py` | `ruff=ok, compileall=ok, pytest=ok`，332 passed + 1 skip（简谱真实图测试默认 skip；未装 Audiveris 时 OMR 用例 skip） |
| `python tools/check.py --render` | 追加 `render=ok`；`storage/audio/poc-arpeggio-C-80bpm.wav` 约 50.887 s、44.1 kHz、峰值 0.89、RMS 0.152 |
| `curl -s localhost:8000/api/v1/health` | `{"status":"ok","schema_version":1}` |
| 打开 `/app/` | 三栏工作台：原图 / OSMD 乐谱 / 质量与修正；页面可直接上传图片 |
| 命令行 POC | `python -m backend.cli.main --pattern all --json` 生成 16 小节、3 种伴奏型 |

数字会因音频后端版本略有差异；时值、拍位、音高与结构断言必须一致。

---

## 4. 目录结构

```
ai-piano/
├── AGENTS.md                  项目开发规范（多智能体协作约定）
├── README.md                  功能、安装、用法（中文）
├── HANDOVER.md                本文件
├── pyproject.toml             Python 依赖（uv / pip 均可）
├── uv.lock                    uv 锁文件（在 Windows 上解析）
├── environment.yml            conda-forge 环境（可选路线）
├── pytest.ini / ruff.toml
├── backend/
│   ├── main.py                FastAPI 入口（app = create_app()）
│   ├── api/                   app.py / routes.py / schemas.py
│   ├── models/                SongScore v2、ChordEvent、KeySegment
│   ├── music/                 theory / chord_analysis / key_analysis /
│   │                          piano_arranger / section_generator /
│   │                          midi_timeline / tempo_map / musicxml_parser /
│   │                          chord_evaluation / pipeline
│   ├── omr/                   image_preprocessor / audiveris_engine /
│   │                          recognition / quality
│   ├── audio/                 FluidSynth 渲染与 WAV 校验
│   ├── evaluation/            五类 validator + 识别分级 + 统一报告
│   ├── storage/               SQLite schema、SongScore codec
│   ├── services/              assets / recognition_service / score_edit / chord_service
│   ├── cli/                   命令行入口
│   └── tests/                 340 个用例 + fixtures（musicxml / score_images / chords）
├── frontend/                  React + TS + Vite + OSMD + Tone.js
│   ├── src/                   App / Playback / api / styles
│   └── dist/                  预构建产物，FastAPI 挂载到 /app/
├── tools/                     check.py、bootstrap_wheels.py、engrave_fixtures.py 等
├── assets/soundfonts/         FluidR3Mono_GM.sf3
├── storage/                   runtime 数据（app / audio / reports / worktmp）
└── docs/                      架构、API、数据模型、测试报告、开发日志、OMR、Web 工作台
```

---

## 5. 环境细节

### 5.1 Python 3.11

两种路线任选其一，任选其一即可，不要混用：

**A. venv + pip（setup 脚本默认）**

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip wheel
python -m pip install -r backend/requirements-dev.txt
```

**B. uv（更快，推荐日常开发）**

```bash
brew install uv        # 或 curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync                # 读取 pyproject.toml + uv.lock，创建 .venv
uv run pytest -q
```

注意：`uv.lock` 是在 Windows 上生成的。如果 macOS 上 `uv sync` 提示某包缺少当前平台 wheel，
执行一次 `uv lock` 重新解析后再 `uv sync`，并把新的 `uv.lock` 提交。

**C. conda（可选）**

```bash
conda env create -f environment.yml
conda activate midi
python -m pip install -r backend/requirements-dev.txt
```

### 5.2 Node / 前端

`frontend/dist/` 已预构建，**只跑后端时不需要 Node**。修改前端后：

```bash
cd frontend
npm ci                 # 按 package-lock.json 安装
npm run build          # tsc --noEmit && vite build，产物写入 dist/
```

要点：

- `vite.config.ts` 的 `base` 必须是 `/app/`，否则 FastAPI 挂载后 JS/CSS 会 404。
- 开发模式 `npm run dev`（5173 端口）通过代理访问 `127.0.0.1:8000`。
- Node 22 LTS；Node 18 不保证可用（Vite 7 要求 ≥20.19）。

### 5.3 Audiveris（图片识别，可选）

版本：5.11.0，许可证 **AGPL-3.0**。项目只通过独立 JVM 子进程调用，未修改其源码。

macOS 上按以下顺序尝试：

1. 从 Audiveris 官方 Release 安装 macOS 包（`.dmg` / `.app`）。
2. 让程序找到它：设置环境变量指向包含 `app/` 与内置 Java 运行时的目录。

```bash
export AUDIVERIS_HOME="/Applications/Audiveris.app/Contents"
```

引擎会依次使用：

- `runtime/bin/java`（Linux 解包版）
- `runtime/Contents/Home/bin/java`（macOS `.app` 的 jpackage 布局）
- `runtime/bin/java.exe`（Windows）

也可以用 `AUDIVERIS_HOME` 指向任意解包目录，只要其中有 `app/audiveris-*.jar`。
Apple Silicon 上若官方包只有 x86_64，需要 Rosetta 2（`softwareupdate --install-rosetta`），
或改用 Docker/UTM 跑 Linux 版 Audiveris，再把 `AUDIVERIS_HOME` 指向解包目录。

没有 Audiveris 时：`test_omr.py` 中 5 个依赖引擎的用例会 `pytest.skip`，其余测试与工作台不受影响；
上传识别会在 run 状态中返回 `failed`，并给出引擎缺失的可读错误。

### 5.4 FluidSynth 与 SoundFont

```bash
brew install fluid-synth
fluidsynth --version        # 应输出 2.x
```

SoundFont 已随包提供：`assets/soundfonts/FluidR3Mono_GM.sf3`（MIT）。
如需自定义：设置 `SOUNDFONT_PATH=/path/to/piano.sf2`，或在 CLI 传 `--soundfont`。

验证：

```bash
.venv/bin/python -m backend.cli.main --pattern arpeggio --json
# 应生成 storage/midi/*.mid 与 storage/audio/*.wav
```

### 5.5 环境变量速查

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `AUDIVERIS_HOME` | Audiveris 解包目录 | `tools/audiveris`、`/Applications/Audiveris.app/Contents` 等 |
| `FLUIDSYNTH_PATH` | `fluidsynth` 可执行文件或所在目录 | PATH、`/opt/homebrew/bin`、`/usr/local/bin` |
| `SOUNDFONT_PATH` | 指定 `.sf2` / `.sf3` | `assets/soundfonts/*.sf2` 优先，其次 `.sf3` |
| `MIDI_DB_PATH` | SQLite 路径 | `storage/app/midi.sqlite3` |
| `LILYPOND_EXE` | LilyPond（仅生成测试图） | PATH 中的 `lilypond` |

### 5.6 为什么没有打包 Windows 二进制

`tools/` 下的 Audiveris、FluidSynth、LilyPond、Node、uv 都是 Windows 构建，macOS 无法执行；
`tools/bootstrap_wheels.py` 的 wheel 选择逻辑也针对 Windows ABI。迁移后一律用 Homebrew / pip / npm。

---

## 6. 常用命令

```bash
# 全量检查（推荐每次提交前）
python tools/check.py --render

# 只跑某个模块
python -m pytest backend/tests/test_api_m5_chords.py -q

# 规则引擎 POC（不依赖图片）
python -m backend.cli.main --pattern all --json

# MusicXML -> SongScore -> 和弦分析 -> 伴奏 -> MIDI/WAV
python -m backend.cli.main --musicxml backend/tests/fixtures/musicxml/c_major_basic.musicxml \
    --pattern arpeggio --json

# 图片 -> Audiveris -> SongScore -> 伴奏（需要 Audiveris）
python -m backend.cli.main --image backend/tests/fixtures/score_images/c_major_basic-p1.png \
    --pattern arpeggio --reference backend/tests/fixtures/musicxml/c_major_basic.musicxml --json

# 启动工作台
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

# 前端开发
cd frontend && npm run dev
```

---

## 7. 架构速览

```
图片 ──► image_preprocessor ──► Audiveris (JVM 子进程) ──► MusicXML
                                                          │
MusicXML ──────────────────────► musicxml_parser ──► SongScore v2
                                                          │
          key_analysis / chord_analysis / chord_evaluation ┤
                                                          ▼
                                   piano_arranger + section_generator
                                                          │
                                     midi_timeline (mido) ├──► MIDI
                                                          ▼
                                        FluidSynth CLI ──► WAV + 校验
```

Web 层（阶段五）：

```
React 工作台 ──► FastAPI /api/v1 ──► Store (SQLite)
                     │                  ├─ songs / assets
                     │                  ├─ recognition_runs（后台单线程 worker）
                     │                  ├─ score_revisions（不可变，manual 修订）
                     │                  ├─ chord_analyses（可锁定/拆分）
                     │                  └─ arrangements（stale 规则 + MIDI/WAV 资产）
                     └─ 静态挂载 frontend/dist 到 /app/
```

关键设计约束：

1. `SongScore` 是唯一音乐数据结构，所有模块不得自定义不兼容格式。
2. 绝对拍位以全曲为基准；小节只是时间轴上的窗口，音符允许跨小节。
3. MIDI 写入使用自有 `midi_timeline` + mido，不再依赖 pretty_midi 私有 tempo API。
4. 识别成功标准不是进程退出码：必须产生可解析、可验证的 `SongScore`。
5. 人工修改永远生成新 revision，不覆盖 OMR 原始结果；旧分析/伴奏标记 `stale`。
6. 任何“质量”输出都是逐项检查与风险提示，不给出单一音乐分数。

---

## 8. 数据模型与数据库

### SongScore v2 要点

- `MusicNote(pitch, start_beat, duration, velocity, voice, part_id, staff_id, voice_id, tie)`
- `Measure` 是窗口，`source_measure_number` 保留原始小节号；允许 pickup 与不等长小节
- `KeySignatureEvent` / `TimeSignatureEvent` / `TempoMap` 独立建模
- `performance_notes()` 合并延音线；`validate()` 检查时间轴、声部、重叠、事件完整性
- `ChordEvent(root_pc, quality, bass_pc, inversion, start_beat, duration, candidates, source, is_locked)`
- `KeySegment` 支持转调分段；`ChordAnalysis.key_segments` 记录调制位置

### SQLite 表

`songs`、`assets`、`recognition_runs`、`score_revisions`、`chord_analyses`、`arrangements`、`jobs`、`schema_meta`。
资产按内容寻址存放在 `storage/app/assets/<song_id>/{original,prepared,mxl,midi,audio,reports}`。

> 旧版本的资产路径以绝对路径写入数据库。迁移包没有带 `storage/app`，因此不存在失效路径；
> 新记录使用当前的绝对路径，仍然只适合本机使用。

### API 概览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/songs` | 新建歌曲 |
| POST | `/api/v1/songs/{id}/assets` | 上传图片/PDF（≤20 MB） |
| POST | `/api/v1/songs/{id}/recognitions` | 启动后台识别，202 |
| GET | `/api/v1/recognitions/{run_id}` | 轮询识别状态与问题 |
| GET | `/api/v1/songs/{id}/score` | 当前修订 SongScore |
| PATCH | `/api/v1/songs/{id}/score` | 音符修正，生成新修订 |
| GET | `/api/v1/songs/{id}/chords` | 和弦窗口与候选 |
| PATCH | `/api/v1/songs/{id}/chords/{index}` | 选择和弦并锁定 |
| POST | `/api/v1/songs/{id}/chords/{index}/split` | 按拍位拆分窗口 |
| POST | `/api/v1/songs/{id}/arrangements` | 生成伴奏（MIDI，可选 WAV） |
| GET | `/api/v1/arrangements/{id}/midi` | 下载 MIDI |
| GET | `/api/v1/arrangements/{id}/audio` | 下载 WAV |
| GET | `/app/` | 工作台静态页面 |

完整契约见 `docs/api.md`。

---

## 9. Git 历史与分支

仓库自带完整 `.git/`，可直接 `git log --oneline` 查看阶段一至阶段五的提交。

若迁移后 `git status` 显示大量“已修改”，几乎一定是换行符问题：

```bash
git config core.autocrlf input
git config core.eol lf
git status          # 应恢复干净
```

当前 HEAD 提交信息形如：

```
feat: add M5.5 browser playback with tempo, loop and export controls
```

建议在新机器上从 `main` 建分支开发，例如 `feature/phase6-player`。

---

## 10. 平台迁移注意事项（重点）

1. **路径已做跨平台处理**：`backend/omr/audiveris_engine.py` 支持 Windows/Linux/macOS 三种
   Java 布局；`backend/audio/audio_renderer.py` 支持 Homebrew 路径；`tools/check.py` 支持
   `.venv/bin/ruff`。这些改动在迁移快照中已包含。
2. **不要运行 `tools/bootstrap_wheels.py`**：它是为受限 Windows 沙箱写的离线 wheel 安装器，
   wheel 选择逻辑面向 Windows ABI。macOS 用 pip/uv 即可。
3. **`tools/check.py` 的 TMP/MPLCONFIGDIR 设置**：它把临时目录指到 `storage/worktmp`，
   在 macOS 上同样安全，无需修改。
4. **music21 缓存**：解析器把 `directoryScratch` 指到 `storage/worktmp/music21`，
   避免写入用户目录；macOS 上保持该行为即可。
5. **文件权限**：`scripts/*.sh` 已在 Git 索引中标记为可执行；若解压工具丢失权限，
   执行 `chmod +x scripts/*.sh`。
6. **大小写敏感**：macOS 默认卷不区分大小写。不要新增仅大小写不同的文件名。
7. **端口**：8000 被占用时用 `PORT=8010 bash scripts/run-workbench.sh`，并注意 Vite 代理
   默认指向 8000（开发模式需同步修改 `frontend/vite.config.ts`）。
8. **浏览器播放**：Tone.js 需要用户手势后才能启动 AudioContext；点“播放”即可。
9. **Audiveris 的 `.omr` 只读警告**：在受限环境里保存 `.omr` 会警告但导出照常；macOS 正常
   可写，不会再出现该警告。
10. **Apple Silicon**：Python 依赖有 arm64 wheel；FluidSynth/LilyPond 由 Homebrew 提供 arm64；
    Audiveris 若只有 x86_64 包，需 Rosetta。

---

## 11. 已知限制与未完成项

- **OMR 鲁棒性**：10 张测试图中 6 张产出 MusicXML、5 张能形成可用 SongScore；
  2–5 个音的稀疏谱例仍会 `No system found`（引擎限制，已做 20 组对照实验，不再继续调参）。
- **大谱表低音丢失**：Audiveris 对 `grand_staff` 只输出高音谱表；系统会给出
  `staff_expectation` 警告并要求人工检查，不会当作完整成功。
- **简谱识别**：已实现但仍是实验性（印刷版、单旋律、大调）；谱面和弦 OCR 只作预填，
  漏识别/低置信度项必须人工确认。见 `docs/jianpu.md`。
- ~~**乐谱回写**：音符修正后 OSMD 仍显示原始 OMR MusicXML。~~ 已由 M6.1
  `backend/music/musicxml_export.py` + `?source=revision` 解决（见 `docs/musicxml-export.md`）。
- **浏览器播放**：Tone.js 合成音色仅用于预览；正式音色以 FluidSynth 导出的 WAV 为准。
  真实听感尚未由工程代理确认，需要人工试听。
- **专业听辨**：`docs/listening-checklist.md` 中的专业复核仍待人工完成。
- **和弦算法**：阶段三功能已冻结，只增加了 Dev/Held-out 评测集；未引入生成式模型。
- **认证与多用户**：没有账号、云存储、协作或实时演唱跟踪。
- **WAV 尾音**：FluidSynth 混响尾约 2–3 秒，刻意保留；导出裁剪是后续选项。

---

## 12. 下一步建议（阶段六候选）

1. 播放器增强：~~导出时选择是否裁剪尾音、A/B 对比~~（M6.9 已完成）；真实钢琴采样（Tone.js Sampler）仍待做。
2. ~~SongScore→MusicXML 导出器~~（M6.1 已完成，见 `docs/musicxml-export.md`）。
3. 简谱识别 PoC（独立模块，不与五线谱 OMR 混用）。
4. 真实乐谱抽检集，逐步替代合成和弦评测集。
5. 若要商业化 / SaaS：先完成 Audiveris AGPL-3.0 合规评估。

---

## 13. 故障排查

| 症状 | 处理 |
| --- | --- |
| `ModuleNotFoundError: backend` | 在仓库根目录运行，或 `export PYTHONPATH=.` |
| `FluidSynth executable not found` | `brew install fluid-synth`；或 `export FLUIDSYNTH_PATH=$(which fluidsynth)` |
| `Audiveris not found` | 设置 `AUDIVERIS_HOME`；或忽略，OMR 用例会 skip |
| `test_omr` 全部 skip | 正常：未安装 Audiveris |
| `/app/` 白屏、JS 404 | 确认 `frontend/dist/index.html` 引用 `/app/assets/...`；`npm run build` 重构建 |
| 上传后一直 `queued` | 查看 uvicorn 日志；识别是单线程串行，前一个任务可能仍在跑 |
| `database is locked` | 确认只启动了一个 uvicorn；SQLite 已启用 WAL 与 busy_timeout |
| OSMD 不显示乐谱 | 检查 `/songs/{id}/score/musicxml` 是否 200；识别为 `failed` 时没有 MusicXML |
| 音频无声 | 浏览器需先点“播放”授权；确认 `/midi` 接口返回 200 |
| `uv sync` 报平台 wheel 缺失 | `uv lock` 重新解析后 `uv sync` |

---

## 14. 交接检查表

- [x] `python tools/check.py --render` 通过（332 passed + 1 skip，真实图测试默认 skip）
- [ ] `/api/v1/health` 返回 `schema_version: 1`
- [ ] `/app/` 可打开，上传一张 `backend/tests/fixtures/score_images/c_major_basic-p1.png` 能完成识别
- [ ] 识别结果 grade B、`manual_review_required=true`、可见 `measure_duration` 问题
- [ ] 能修改一个音符并保存为修订 2
- [ ] 能编辑和弦、拆分窗口并生成伴奏（MIDI/WAV 可下载）
- [ ] 能播放、变速、循环、跳转
- [ ] `git status` 干净，`git log` 可见阶段一至阶段五历史

---

## 15. 来源环境记录

| 组件 | 版本 / 说明 |
| --- | --- |
| 操作系统 | Windows 11（DSH 沙箱，工作区 `D:\LLMProject\MIDI`） |
| Python | 3.11.18（conda-forge 环境 `midi`；另有 uv `.venv`） |
| Node | 22.23.5，npm 10.9.9 |
| Audiveris | 5.11.0，Windows console 包，AGPL-3.0，经 lessmsi 解包 |
| FluidSynth | 2.6.2，Windows x64 构建，CLI 调用 |
| SoundFont | FluidR3Mono_GM.sf3，MIT，23,712,790 字节 |
| LilyPond | 2.24.4（仅用于生成 `score_images` 测试图） |
| 测试 | 228 passed（ruff 0，compileall 通过） |
| 渲染基线 | 48.0 s MIDI → 50.887 s WAV，44.1 kHz，峰值 0.89，RMS 0.152 |
| 最终提交 | `feat: add M5.5 browser playback with tempo, loop and export controls` |

迁移到 macOS 后，请把本表更新为实际版本，并把验证结果写入
`docs/development-log.md` 与 `docs/test-report.md`。

---

## 16. macOS 接续记录（2026-11-16 实测）

迁移包已在本机成功跑通，后续会话可直接复用以下环境，不必重复安装：

| 组件 | 实际位置 / 版本 |
| --- | --- |
| Python 环境 | `conda activate midi`（`~/miniforge3/envs/midi`，Python 3.11.18，由 `environment.yml` + `requirements-dev.txt` 创建） |
| FluidSynth | `/opt/homebrew/bin/fluidsynth` 2.6.2（Homebrew） |
| SoundFont | `assets/soundfonts/FluidR3Mono_GM.sf3`（随包） |
| Audiveris | `tools/audiveris/`（官方 5.11.0 macOS arm64 dmg 解包，`app/` + `runtime/Contents/Home/bin/java`；已被 `.gitignore` 忽略） |
| Node | `/opt/homebrew/opt/node@22/bin`（22.23.5 / npm 10.9.9，keg-only，需显式加入 PATH） |

已验证：

- `python tools/check.py` → ruff=ok、compileall=ok、pytest=ok，**274 collected / 273 passed + 1 skipped**（OMR 用例真实执行；简谱真实图测试默认 skip，设置 `JIANPU_REFERENCE_IMAGE` 后 274 全通过）。
- `python -m backend.cli.main --pattern arpeggio --json` → WAV 50.881 s、44.1 kHz、峰值 0.890、RMS 0.1520。
- `/api/v1/health` → `{"status":"ok","schema_version":1}`，`/app/` 与 `/docs` 均 200。
- `npm ci && npm run build` → 与提交的 `dist/` 相同的产物哈希。

跨平台修正（已提交）：`test_audio.py` 不再硬编码 `fluidsynth.exe`；
`test_api_m5_recognition.py` 在缺少 Audiveris 时 skip。

仍未由工程代理确认：浏览器内的真实播放听感与 OSMD 视觉结果。

### M6.2 简谱识别（2026-11-17）

- 新增 `backend/omr/jianpu_recognition.py`：OpenCV 连通域/小节线版面分析 → RapidOCR
  数字标签 → 3/6 左边缘凹口纠错 → 确定性时值/音高解析 → `SongScore`。
- 新增 `generate_from_jianpu`、CLI `--jianpu/--base-octave`；API
  `POST /songs/{id}/recognitions` 支持 `{"kind":"jianpu"}`；工作台上传区可选择
  “五线谱 / 简谱（数字谱图片）”。
- 参考图（1224×2720，`1=A`/`4/4`/80 BPM）实测：42 小节、154 音符（8 个跨小节连音合并）、A major；
  4 小节前奏 + 42 小节主体 + 4 小节尾奏，MIDI 446 音符，WAV 152.841 s、峰值 0.890。
  第 4 行 m3 末尾 `6` 曾被 OCR 读成 `4`，已用 4/6 闭孔数量特征修正；154 个音符逐行核对（含 8 个合并的跨小节连音）。
- 依赖新增 `opencv-python-headless 5.0.0.93`、`Pillow 13.0.0`、
  `rapidocr-onnxruntime 1.4.4`、`onnxruntime 1.32.0`；RapidOCR 模型随包离线运行。
- 文档：`docs/jianpu.md`；测试 `backend/tests/test_jianpu.py`（12 个常规用例 + 1 个真实图 opt-in）。

### M6.3 谱面和弦预填 + 歌曲曲式（2026-11-17）

- 简谱识别额外 OCR 每行上方的印刷和弦符号：调性感知纠错（`Fm→F#m`、`Cm→C#m`、
  `E/G→E/G#`）、合并标签拆分、1×/2×/加高 1× 三次检测、按小节映射；输出 42 小节
  完整网格（43 个窗口，第 14 小节 `C#m`+`F#m`），漏识别窗口用旋律推断补齐并 warning。
- `SongScore.metadata["chord_grid"]` 保存谱面网格；`GET /chords` 首次直接预填
  `source="printed"`，不再重新推断；`PATCH` 支持任意 `symbol`（斜线和弦），
  `restore-all` 回到谱面预填。
- `build_score_from_analysis` 增加 `body_repeats` / `song_sections`：重复主体，
  前奏取歌曲开头、尾奏取结尾并终止在主和弦；默认值保持 MusicXML 旧行为。
  CLI `--body-repeats`（简谱默认 2）、`--no-song-sections`；API/工作台同步。
- 参考曲全曲：42 小节主体 ×2 + 4 前奏 + 4 尾奏 = 92 小节 / 276 s，842 MIDI 音符，
  WAV 278.841 s、峰值 0.890、RMS 0.1507；文件
  `storage/audio/jianpu-980c1b9e2b-arpeggio.wav`。
- 测试：新增谱面网格预填/`symbol` 修正/`restore-all`、重复+歌曲曲式 API 与
  MusicXML 集成用例；全量 274 collected（273 passed + 1 opt-in skip），
  设置 `JIANPU_REFERENCE_IMAGE` 后全通过。

### M6.4 编排分析计划（Phase A，2026-11-21）

- 新增 `backend/models/arrangement_plan.py`（`ArrangementPlan` / `PhrasePlan` /
  `AnalyzedChord`）与 `backend/music/phrase_analysis.py`
  （`build_arrangement_plan`）。
- 输出：固定/可配置乐句窗口、级数与功能、转位/斜线和弦、终止式（PAC/IAC/HC/
  plagal/deceptive/none）、张力、旋律峰值/末音/密度、建议 HD/VD 与织体标签。
- CLI 新增 `--plan`、`--phrase-bars`；只接受 `--jianpu` 或 `--musicxml`，
  只分析、不写 MIDI/WAV。`plan_from_jianpu` 复用识别与谱面和弦网格，
  `plan_from_musicxml` 复用解析与和弦推断。
- 参考简谱：42 小节 / 11 个 4 小节乐句；开头 `I–V/A–IV64–iv64`，最后
  `V–I` 判 `PAC`；建议 HD 1.0–2.0、VD 2–3。
- 测试 `backend/tests/test_arrangement_plan.py`（8 个）+ CLI `--plan`（1 个）+
  参考简谱断言；当前 **300 collected / 299 passed + 1 skipped**。
- 文档 `docs/arrangement-planning.md`；未改伴奏渲染，Phase B/C 仍待实现。


### M6.5 跨小节延音弧（2026-11-22）

- 简谱识别新增 `_has_tie_arc`：在数字上方窄带检测横跨小节线的细弧线；
  `_merge_tied_notes` 只在检测到弧线或前一音占满整小节时合并同音高相邻音。
- 参考曲 162 → 154 个音符，8 处跨小节延音；45 秒处第 11→12 小节
  `5 | 5 - -` 由两个起音变为一个持续音。
- 试听 v3：50 小节、509 音符（154 旋律 + 355 伴奏），WAV 152.712 s，
  RMS 0.0970；测试 285 collected / 284 passed + 1 skipped，真实图 14 passed。
- 提交 `605e5b4`；文档 `docs/jianpu.md`、`docs/test-report.md` M6.5。

### M6.6 乐句织体 + 旋律引导（2026-11-23）

- 新增 `backend/music/texture_arranger.py` 与 `--pattern texture`：右手保留
  识别旋律，左手按 `ArrangementPlan` 的乐句 `suggested_texture`/HD/VD/张力
  在 hymn、ballad_arpeggio、pop_wide、outro_sustain 间切换。
- `ArrangementConfig` 允许 `texture`；`build_score_from_analysis` 支持该模式，
  CLI/API/工作台已接入。默认 `block`/`arpeggio`/`bass_chord` 行为不变。
- 参考曲 92 小节（4 前奏 + 42×2 主体 + 4 尾奏），817 音符（308 旋律 +
  509 左手伴奏），198 处 legato；MIDI 275.941 s，WAV 278.718 s、峰值 0.890、
  RMS 0.0965、削波 0。
- 测试新增 texture 集成、API、CLI 用例；文档 `docs/texture-arrangement.md`。

### M6.7 表情层 + 旋律引导 + 演奏段落（2026-11-23）

- 新增 `backend/music/expression.py`：乐句级力度、发音法、CC64 踏板和终止加花；
  力度由乐句拱形/张力/终止式决定，最后乐句收束。
- `texture` 新增 `expression` 和 `melody_mode`：`throughout` 保留全部旋律；
  `guide` 只在乐句头、终止和段落头两个小节放旋律，其余右手改和弦/琶音。
- `Track.control_changes` + MIDI CC64 写入/回读；`SongScore.metadata["segments"]`
  保存用户段落，新增 `GET/PUT /songs/{id}/segments`，播放器支持弱起与 0–2 小节
  过渡。工作台增加旋律模式、表情开关和段落标注面板。
- 参考曲 guide 版：92 小节、943 音符（118 旋律 + 316 右手织体 + 509 左手），
  189 个 CC64；MIDI 275.984 s，WAV 278.763 s、峰值 0.890、RMS 0.0881、削波 0。
- 测试 294 collected / 293 passed + 1 skipped；`tools/check.py --render` 通过。
- 文档 `docs/phase-c-expression.md`；API/数据模型/README/开发日志/测试报告同步更新。


### M6.8 情绪预设与速度建议（2026-11-23）

- 新增 `backend/music/emotion.py`：`neutral/passionate/solemn/reverent/joyful`
  五个情绪预设，分别给出推荐速度（none/100/72/60/112）与织体、力度、发音、
  踏板偏移；`apply_emotion` 调整 `ArrangementPlan` 的 HD/VD/纹理。
- `ArrangementConfig.emotion`、`ExpressionPlan.emotion` 和 API/CLI/前端均已接入；
  速度优先级为显式 tempo > 情绪推荐 > 乐谱速度，返回 `tempo_source`。
- 参考简谱 guide 版 `--pattern texture --melody-mode guide --emotion reverent`：
  92 小节、60 BPM、973 音符（406 右手 + 567 左手）、189 个 CC64；
  MIDI 367.979 s，WAV `storage/audio/jianpu-980c1b9e2b-texture-reverent.wav`
  370.743 s、峰值 0.890、RMS 0.0711；`--tempo` 可覆盖推荐速度。
- 修复低音重复音重叠（`texture_arranger._add` 裁剪/跳过），避免共享校验报
  `retriggered`。
- 测试 300 collected / 299 passed + 1 skipped；新增 `test_emotion.py` 5 例、
  CLI 情绪/速度 1 例。文档 `docs/emotion-tempo.md`。


### M6.9 伴奏 A/B 对比与尾音裁剪（2026-11-23）

- 新增 `GET /songs/{id}/arrangements`：按创建时间倒序返回已生成伴奏；渲染时把
  `score_summary`（小节/拍/时长/段落/音符数）写入 `config`，历史版本无需重新渲染
  也能被工作台播放。
- `POST /songs/{id}/arrangements` 新增 `trim_tail`，CLI 新增 `--trim-tail`。
  `audio_renderer.trim_wav_tail` 在归一化后按乐谱时长裁剪，并加 80 ms 淡出；
  默认 `false`，保持 FluidSynth 原有混响尾音。
- 工作台新增“版本 A/B 对比”面板：从历史版本选择 A/B，切换试听；切换会停止当前
  播放。生成伴奏新增“裁剪混响尾音”开关。
- 参考简谱验证：A = reverent 60 BPM、92 小节、368.0 s；B = joyful 112 BPM、
  92 小节、197.143 s，裁剪后 WAV 时长与乐谱时长一致（峰值 0.890、RMS 0.1114）。
- 测试 304 collected / 303 passed + 1 skipped（当次）；新增 WAV 裁剪单测与伴奏历史 API 测试。
  文档 `docs/player-ab-tail.md`；API/README/开发日志/测试报告同步更新。


### M6.11 平滑段间切换、歌词参考与简谱视图（2026-11-24）

- 播放器 WAV 源改为双音频缓冲：段落接段用 350 ms、循环回跳用 450 ms 音量交叉
  淡化，不再只做单元素 `currentTime` 跳转；MIDI 分支仍可实时变速。
- 现场接段改为按下一拍位：目标段落有弱起时在当前小节同一拍位接弱起，强拍落到
  下一小节线；接不上则顺延一小节。不再整体提前 `transition_bars` 小节，避免
  点“接下一段”后还要等一整段。
- Tone.js 合成从三角波改为较柔和的 FM 音色，并明确标注“非钢琴采样”，
  正式音色仍以 FluidSynth WAV 为准。
- 简谱识别新增歌词行 OCR：`extract_lyrics` 按行裁剪数字下方区域，过滤 CJK 文本，
  映射到全局小节，写入 `SongScore.metadata["lyrics"]`；参考图得到 18 条片段。
  工作台段落面板按小节列出歌词参考，可直接设为段落起点/终点。
- 乐谱面板增加“五线谱 / 简谱”标签；简谱视图由当前 SongScore 近似重排，
  显示级数、八度点、时值横线/下划线、小节线和歌词，且会随音符修正刷新。
- 测试 305 collected / 304 passed + 1 skipped；新增歌词映射单测，参考简谱 15 例全通过。
  前端构建 `frontend/dist/assets/index-BKnuCmhV.js` / `index-HlSn2EGI.css`。

### M6.12 段落谱面坐标与 guide 起音修正（2026-11-24）

- 段落标注统一按识别谱面的 1-based 小节号保存；播放器新增 `introBars`，
  在定位 WAV/MIDI 时加上 `config.intro_bars` 偏移。谱面第 8 小节、4 小节前奏
  会落到成品第 12 小节，按钮显示“谱面 8 / 成品 12”。
- `texture`/guide 模式在段落或乐句起点遇到跨小节长音时，从该小节起点补入
  剩余时值，不再因为音符起始在上一小节而丢掉段落第一个音；参考歌曲谱面第 8
  小节现在从成品第 12 小节正拍就有旋律。
- 变更段落会生成新的 manual 修订并使旧伴奏 stale；重新生成后 guide 的起音
  才会按新段落更新。
- 前端构建 `frontend/dist/assets/index-BKnuCmhV.js`（1,763.39 kB）/ `index-HlSn2EGI.css`；
  测试仍 305 collected / 304 passed + 1 skipped。

### M6.13 顺序播放、收句与段落入口（2026-11-26）

- 播放器默认不循环；选择段落只把播放头放到该段入口，之后按曲谱顺序继续，
  最后一节结束自然进入成品尾奏。只有勾选“循环”才在起止小节反复。
- 接段前检查当前小节弱起拍位之后是否还有旋律在响；若有，弱起顺延一小节，
  保证当前段最后一句完整，目标强拍仍落在小节线。
- 前端构建 `frontend/dist/assets/index-sOX8RfCp.js`（1,763.63 kB）/ `index-HlSn2EGI.css`；
  后端未改，测试仍 305 collected / 304 passed + 1 skipped。

### M6.14 按歌词句收尾（2026-11-26）

- 播放器新增“按歌词句收尾”开关，默认开启，行进中可随时切换。
- 接段时按中文标点识别当前歌词句；等到该句最后一个字对应的旋律音（含延音线合并
  后的时值）结束，再把目标弱起放到句末后的同拍位；目标强拍仍落在小节线。
- 关闭开关时只保证当前小节完整；无歌词的五线谱自动退回快速逻辑。
- 前端构建 `frontend/dist/assets/index-DNUfbmEw.js`（1,765.17 kB）/ `index-HlSn2EGI.css`；
  后端歌词增加 `line` 系统行号字段，测试仍 305 collected / 304 passed + 1 skipped。

### M6.15 统一时间轴（2026-11-29）

- 新增 `backend/music/timeline.py`：`ScoreTimeline.from_score()` 直接读取
  `SongScore.measures`，支持弱起、变拍、多段 tempo；提供
  `bar_to_beat`/`beat_to_bar`/`beat_to_seconds`/`seconds_to_beat` 等唯一换算入口。
- `SongScore` 增加 timeline 便捷方法；arrangement 摘要新增 `timeline` DTO。
- 前端新增 `frontend/src/timeline.ts`，`Playback.tsx` 的 WAV 当前拍位、MIDI
  调度、跳转、循环、接段、歌词句尾全部改用时间轴，不再使用固定
  `barBeats`/单一 BPM 算术。
- 旧 arrangement 没有 timeline 时由 `uniformTimeline()` 兼容；Tone.js 变速使用
  `scaleTimeline()` 仅缩放 tempo，不改变小节/拍位。
- 测试 313 collected / 312 passed + 1 skipped；`test_timeline.py` 6 例，API 测试
  额外断言 arrangement timeline。前端构建 `index-FrzAsrF5.js` /
  `index-HlSn2EGI.css`。
- P0-2 已完成：编曲器改用 `ScoreTimeline` 的小节窗口，支持弱起、不规则小节、
  多拍号和 body repeat 的 tempo/key/time 事件复制；`texture` 已使用真实小节窗口。
- P0-3 已完成独立段落存储：`playback_segments` 表 + `ScoreTimeline` 实际小节窗口；
  段落 PUT 不再创建 score revision，修改乐谱后仍可复用。前端构建
  `index-BR6VtqJt.js` / `index-HlSn2EGI.css`。`PlaybackController` 已接入
  `idle/preparing/playing/paused/transitioning/error` 状态与队列；`cd frontend && npm run test:controller`
  覆盖播放/过渡/停止/错误状态。


### M6.16 全局编曲计划（2026-11-29）

- 新增 `backend/music/global_plan.py`：`GlobalArrangementPlan`、`GlobalSection`、`GlobalPhrase`。
- 成品坐标由 `ScoreTimeline` 构建，支持前奏/主体重复/尾奏；基础 pattern 接入全局力度弧线。
- API 编曲摘要新增 `score.global_plan`；文档见 `docs/global-arrangement.md`。

### M6.17 动机前奏/尾奏（2026-11-29）

- `texture` 新增 `motif_sections`（API/CLI/UI），默认关闭。
- 前奏/尾奏引用源谱开头/结尾最多 2 小节；尾音归主音；测试 325 collected / 324 passed + 1 skipped。
- 前端构建 `index-Dsjo5Bym.js` / `index-HlSn2EGI.css`；新增 `docs/motif-sections.md`。

### M6.18 全局密度伴奏（2026-11-29）

- 基础 pattern 新增 `global_density`（API/CLI/UI），默认关闭。
- `arpeggio` 低密度段改为每拍一个音；`block` 低密度段每小节一次；高密度段扩大到 16 分/四次；左手低音不变。
- 测试 329 collected / 328 passed + 1 skipped；前端 `index-B_xMfVZB.js`。

### M6.19 间奏段（2026-11-29）

- 基础 pattern/`texture` 新增 `interlude_bars`（API/CLI/UI），默认 0；段落顺序 intro → body → interlude → outro。
- 基础 pattern 用通用 I–IV–V–I；`texture` 引用源谱结尾最多 2 小节动机。
- 测试 331 collected / 330 passed + 1 skipped；前端 `index-RQ1qCrk5.js`。

### M6.20 间奏纳入全局计划（2026-11-29）

- `GlobalArrangementPlan` 现在包含 `interlude` 段、总小节与间奏密度。
- 测试 332 collected / 331 passed + 1 skipped。

### M6.21 texture 非均匀小节（2026-11-29）

- `arrange_texture` 接收 `bar_windows`，旋律按源谱 `ScoreTimeline` 映射，伴奏/间奏按成品小节窗口定位；弱起、不规则小节和变拍号可用。
- 新增 `test_texture_supports_pickup_and_meter_changes`。
- 测试 333 collected / 332 passed + 1 skipped；前端 `index-RQ1qCrk5.js`。

### M6.22 和弦置信度（2026-11-29）

- `ChordEvent.confidence` 由 Viterbi 候选 margin 映射，API/UI 显示；`ChordEvaluation` 增加 mean confidence/Brier/ECE。
- dev/held-out Top-1 1.000；Brier 0.010/0.011，ECE 0.095/0.102；置信度仍是启发式，非后验概率。
- 测试 333 collected / 332 passed + 1 skipped；前端 `index-C5YBKDHY.js`。

### M6.23 TransitionPlan（2026-11-29）

- 新增 `frontend/src/transitionPlan.ts` 纯函数 `planTransition`，策略 `immediate/bar/phrase/auto`；Playback 只负责执行。
- `bar` 保护当前小节内未结束的高力度旋律；`phrase` 等歌词句结束并用同一弱起拍位；无歌词回退 `bar`。
- 播放器新增“接段”选择；`npm run test:transition` 覆盖 7 种场景；前端 `index-D4Dgypii.js`。

### M6.24 双和弦事件（2026-11-29）

- `analyze_chords(..., split_two_chord_bars=True)` 在块状双和弦小节输出两个半小节 ChordEvent；服务层默认启用，直接分析 API 保持单事件兼容。
- 新增 `test_split_two_chord_bars_emits_explicit_second_events`；全量 334 collected / 333 passed + 1 skipped。

### M6.25 间奏材料选择（2026-11-29）

- `select_interlude_phrase` 从非尾奏乐句中选择张力/密度最高者，最多取 2 小节；无可用乐句回退源谱结尾。
- `interlude_source`（start_bar/bars/reason/phrase_index/tension）写入 texture metadata；间奏动机与既有旋律/伴奏做同音高避让，输出前统一修复同音高重叠。
- 新增 `backend/tests/test_motif.py` 2 例；全量 336 collected / 335 passed + 1 skipped。

### M6.26 动机展开（2026-11-29）

- `develop_motif` 在间奏剩余空间内做移调模进，越界裁剪/跳过；`interlude_development=quote|sequence`。
- 新增测试；全量 337 collected / 336 passed + 1 skipped。

### M6.27 尾奏调式与踏板修正（2026-11-29）

- 歌曲自身尾奏按 `key_mode` 结束：小调歌曲最后一小节为小三和弦，不再强制大三。
- CC64 踏板改为在新和弦前释放、再踩下，避免同一拍同时 off/on；新增踏板事件断言。
- 全量 337 collected / 336 passed + 1 skipped。

### M6.28 低音声部过滤（2026-11-29）

- `_bass_note` 在存在 `voice=1`（左手）时只在左手音中取低音，避免右手高音被误判为转位低音；无左手声部时保持原逻辑。
- 新增 `test_bass_prefers_left_hand_voice_when_present`；全量 338 collected / 337 passed + 1 skipped。

### M6.29 编曲计划展示（2026-11-29）

- 工作台“和弦与伴奏”面板展示 `score.global_plan`：段落、成品小节、密度、织体，以及 pattern/BPM/乐句数；旧伴奏无字段时隐藏。
- 前端 `api.ts` 增加 `GlobalPlan`/`GlobalPlanSection` 类型；bundle `index-DmgXJrvz.js`、CSS `index-BozUxwL1.css`。
- 全量测试保持 338 collected / 337 passed + 1 skipped；`npm run build` 通过。

### M6.30 基础 pattern 踏板（2026-11-29）

- `block`/`arpeggio`/`bass_chord` 在 `expression=True` 时也写 CC64；`expression=False` 保持无 CC。
- 新增 `test_basic_pattern_expression_writes_pedal_too`；全量 339 collected / 338 passed + 1 skipped。

### M6.31 基础 pattern 乐句表情（2026-11-29）

- `block`/`arpeggio`/`bass_chord` 在 `expression=True` 时按源乐句 dynamic 调整力度，staccato 乐句缩短音符。
- 新增 `test_basic_pattern_expression_applies_phrase_dynamics`；全量 340 collected / 339 passed + 1 skipped。

### M6.32 乐句级计划展示（2026-11-29）

- `GlobalPhrase` 增加 `tension`；API 摘要的计划乐句带终止式/张力。
- 工作台计划面板增加乐句标签（P1 · 小节 · 终止式 · 张力），旧伴奏缺字段时按 0 显示。
- bundle `index-DimflCNp.js`、CSS `index-D1e4mQHE.css`；全量 340 collected / 339 passed + 1 skipped。

### M6.33 间奏展开控件（2026-11-29）

- API `ArrangeRequest.interlude_development`、service/config/score 摘要回显，取值 `quote|sequence`。
- 工作台间奏旁新增“间奏展开：原样引用/移调模进”；旧 `texture 不支持间奏` 提示已移除。
- 前端 `index-CW2YyAs7.js`；全量 340 collected / 339 passed + 1 skipped。

### M6.34 调内模进音程（2026-11-29）

- `sequence_interval()` 按调性给间奏模进选音程：大调 +4、小调 +3、无法解析回退 +3。
- 全量 341 collected / 340 passed + 1 skipped；ruff/compileall/pytest 通过。
