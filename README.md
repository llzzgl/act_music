# AI 智能钢琴伴奏系统（AI-Piano）

从乐谱图片或 MusicXML 到结构化乐谱、和弦分析、钢琴伴奏 MIDI/WAV，再到浏览器工作台的完整链路。

已完成：

- 阶段一：Python 钢琴伴奏引擎（三种伴奏型、前奏/尾奏、FluidSynth 渲染、自动化测试）。
- 阶段二：MusicXML 解析与 `SongScore v2`（全局拍位、跨小节音符、Tie、声部/谱表、Tempo Map）。
- 阶段三：大调/小调、转位、七和弦、sus/aug/借用和弦、转调检测、Top-K 候选与人工锁定。
- 阶段四：Audiveris 五线谱图片识别、质量分级与识别修正判定、OMR 质量报告。
- 阶段五：FastAPI + SQLite Web 工作台（上传 → 识别 → 对照 → 音符修正 → 和弦编辑 →
  伴奏生成 → 浏览器播放/下载）。
- M6.1：`SongScore → MusicXML` 导出器，修正后的乐谱在 OSMD 中重绘并可下载 `.musicxml`。
- M6.2（实验性）：印刷版简谱图片识别（OpenCV 版面分析 + RapidOCR 数字 + 规则解析），
  输出 `SongScore` 后复用和弦/伴奏/MIDI/WAV 链路。
- M6.3（实验性）：简谱谱面上方的和弦符号 OCR 预填 + 任意和弦符号人工修正；
  伴奏支持主体重复与歌曲自身前奏/尾奏，参考曲默认 2 遍主体、92 小节 / 约 4 分 39 秒。

迁移到 macOS 的环境、打包内容与交接步骤见 **[HANDOVER.md](HANDOVER.md)**。

## 已实现能力

- 统一音乐数据模型 `SongScore`（全局音符时间轴 / 休止符 / 声部与谱表 / Tie / Tempo Map / 调号与拍号事件）。
- C 大调音阶（C4–C5）与 C、F、G、Am 四个基础三和弦。
- 四种伴奏型：柱式和弦 `block`、分解和弦 `arpeggio`、低音加和弦 `bass_chord`，
  以及保留旋律、按乐句切换织体的 `texture`。
- 规则生成的四小节前奏和四小节尾奏（按调性取和弦，不复制主歌进行）。
- 测试和弦进行 `C → G → Am → F`，4/4 拍、80 BPM，共 16 小节。
- 左右手分轨的 MIDI（两个乐器轨道，program 0 原声钢琴）。
- 自研 MIDI 写入层：mido 负责文件级事件，`tempo_map` / `midi_timeline` 负责拍位与 tick 换算，
  不再依赖 pretty_midi 私有 `_tick_scales` API；支持多段变速与变速点往返校验。
- FluidSynth CLI 渲染 44.1 kHz / 16-bit / 立体声 WAV，并做峰值归一化与音频数据校验。
- MusicXML 解析（music21）：绝对拍位、跨小节音符、休止符、Tie、多声部 / 多谱表、
  调号（含小调读取）、拍号、Tempo Map、原始小节编号。
- Tie 合并边界处理：合并 START→CONTINUE→STOP，断开的 Tie 保留为独立音符并产生警告。
- 和弦分析支持大调、自然小调、和声小调与三和弦转位，返回 Top-K 候选
  （`ChordEvent` / `ChordCandidate`）；人工改和弦 / 锁定 / 恢复自动结果，
  编排版本 `ArrangementVersion` 按和弦摘要判定过期。
- 带人工标注的和弦评测集 + Top-1 / Top-3 / 根音 / 品质 / 转位五项指标。
- 调性检测与转调分段：按小节做自然音阶拟合 + 动态规划，输出 `KeySegment` 与转调提示。
- 支持挂留和弦（sus2 / sus4）、增三和弦、同名大小调借用和弦与离调（secondary dominant）。
- 自动质量评价：结构 / MIDI / 和声 / 编曲 / 音频五组检查，输出
  `MusicEvaluationReport` 风险提示（不输出笼统的"音乐分数"）。
- 五线谱图片识别（阶段四）：图片预处理 → Audiveris 5.11.0 → MusicXML →
  现有 `SongScore` → 和弦分析 → 伴奏 → MIDI/WAV；与人工参考 MusicXML 对比
  recall / onset / duration / 调性 / 拍号。
- 识别质量分级（A/B/C/D）接入统一评价报告：低 recall、缺谱表、结构非法都会
  `manual_review_required=true`，不再仅凭 Audiveris 退出码判定成功。
- 独立和弦 Dev/Held-out 评测集（30 乐句 / 124 窗口），转调单独统计
  precision / recall / 边界误差。
- 阶段五 Web 乐谱工作台（M5.0–M5.4）：FastAPI + SQLite 的数据模型与版本链
  （songs / assets / recognition_runs / score_revisions / chord_analyses /
  arrangements / jobs），上传与后台识别分离，识别进度可轮询；React 工作台
  左侧原图、右侧 OSMD 乐谱，展示 A/B/C/D 分级、逐小节问题、警告与错误。
  M5.3 增加音符修正表：可改音高 / 开始拍 / 时值 / 声部 / 谱表、增删音符，
  保存后生成新的 `manual` 修订并自动把旧和弦分析与伴奏标记为过期。
  M5.4 增加和弦与伴奏面板：Top-K 候选一键替换并锁定、恢复自动分析、
  按拍位拆分和弦窗口、直接输入和弦符号（含 `E/G#` 等斜线和弦），选择伴奏型 / 速度 /
  前奏 / 尾奏 / 主体重复后重新生成 MIDI + WAV。
  M5.5 增加浏览器播放条：默认播放导出的 FluidSynth WAV 原声，也可切换到
  Tone.js MIDI 合成分支做变速不变调预听；支持按小节循环、跳转与段落按钮、
  MIDI / WAV 下载；暂停/停止/跳转都会释放全部发声。
- M6.1 SongScore→MusicXML 导出器（`backend/music/musicxml_export.py`）：12 份样本
  往返验证音高/拍位/时值/谱表/Tie/调号/拍号/速度一致，跨小节音符自动拆 Tie，
  导出 `source=revision` 接口与 `.musicxml` 下载；见 `docs/musicxml-export.md`。
- M6.6（织体层）：`--pattern texture` 保留旋律，按 `ArrangementPlan` 的乐句密度/张力
  切换左手织体，并把旋律放在右手 guide line；详见 `docs/texture-arrangement.md`。
- M6.7（表情与演奏段落）：`--pattern texture` 增加乐句级力度、CC64 踏板、终止加花；
  `--melody-mode guide` 只在乐句/段落起点与终止处插入旋律，其余右手改织体；
  工作台可标注带弱起和 0–2 小节过渡的演奏段落；详见 `docs/phase-c-expression.md`。
- M6.8（情绪与速度建议）：`--emotion` 提供激情/庄重/肃穆/欢乐/中性预设；
  每个预设给出推荐速度并调整织体密度、音区/发音/踏板；手动 `--tempo` 始终优先；
  详见 `docs/emotion-tempo.md`。
- M6.4（分析层）：`--plan` 把简谱/MusicXML 展开为乐句、级数/功能、终止式、张力、
  旋律统计和建议织体密度，不改变 MIDI/WAV；见 `docs/arrangement-planning.md`。
- M6.9（播放器验收）：伴奏历史列表与 A/B 切换试听；`--trim-tail` / `trim_tail`
  可把 FluidSynth 混响尾音裁到乐谱时长；上传默认“自动识别”，五线谱失败会回退简谱；
  guide 模式右手伴奏限制在旋律之下。详见 `docs/player-ab-tail.md`。
- M6.10（试听源与现场导航）：播放器默认播放导出的 FluidSynth WAV，音色与下载
  文件一致；Tone.js 合成保留为“MIDI 合成（可变速）”预听分支。任意小节
  跳转不再被循环范围拉回；段落按钮可即时发射（M6.11 起改为按下一拍位接段）。
- M6.11（段落试听与读谱辅助）：WAV 段落接段改为双缓冲 350 ms 交叉淡化，
  循环回跳 450 ms；段落按钮按下一拍位接段，有弱起时在当前小节对应拍位接，
  接不上顺延一小节，不再整体提前 1–2 小节。MIDI 合成改为较柔和的 FM 音色
  并明确标注“非钢琴采样”。简谱识别额外
  OCR 歌词行，段落面板按小节列出歌词参考并可直接设为起点/终点；乐谱面板增加
  “五线谱 / 简谱”标签，简谱视图由当前 `SongScore` 近似重排并显示歌词。
- M6.12（段落坐标修正）：段落标注始终使用识别谱面的小节号；播放器按成品
  的前奏小节数自动加偏移，界面同时显示“谱面 / 成品”小节。guide 模式在段落
  起点遇到跨小节长音时，补入该长音在当前小节的剩余时值，避免段落开头只剩
  伴奏、旋律晚一小节才出现。
- M6.13（顺序播放与收句）：段落播放默认不循环，选中段落作为入口后按曲谱继续，
  最后一节唱完自然进入尾奏；循环需手动勾选。接段时若当前小节弱起拍位之后仍有
  旋律，弱起顺延一小节，避免切断当前段最后一句。
- M6.14（按歌词句收尾）：播放器新增“按歌词句收尾”开关，默认开启；接段等到当前
  歌词句最后一个字的旋律（含延音）结束再落弱起，开关可在行进中随时切换。无歌词
  数据时退回保当前小节。
- M6.15（统一时间轴）：新增 `ScoreTimeline`，按真实 `measures` 和高低 tempo map 换算
  小节/拍/秒；播放器改用 `frontend/src/timeline.ts`，WAV 跳转、MIDI 调度、接段和
  歌词句尾不再使用固定 BPM × 小节数。
- 326 个 pytest 自动化测试，`tools/check.py` 统一执行 ruff + compileall + pytest。

## 目录结构

```
MIDI/
├── AGENTS.md
├── README.md
├── pyproject.toml / uv.lock / .python-version   # uv 依赖声明与锁文件
├── environment.yml                              # conda-forge 环境
├── pytest.ini
├── .gitignore / .env.example
├── config/
│   ├── agent_models.yaml        # 开发智能体模型清单（声明用）
│   └── runtime_models.yaml      # 产品运行时功能引擎开关
├── backend/
│   ├── requirements.txt / requirements-dev.txt
│   ├── models/
│   │   ├── song_score.py        # SongScore v2 与全部公共数据结构
│   │   └── chord_event.py       # ChordEvent / 候选 / 人工校正 / 编排版本
│   ├── music/
│   │   ├── theory.py            # 音高、音阶、和弦、调名
│   │   ├── piano_arranger.py    # 三种基础伴奏型
│   │   ├── texture_arranger.py  # 旋律引导 + 乐句织体
│   │   ├── section_generator.py # 前奏 / 尾奏和弦
│   │   ├── chord_analysis.py    # 大小调 / 转位和弦推断与 Top-K 候选
│   │   ├── chord_editing.py     # 人工改和弦、锁定、恢复自动、版本过期
│   │   ├── chord_evaluation.py  # 标注集评测与指标
│   │   ├── musicxml_parser.py   # MusicXML → SongScore
│   │   ├── musicxml_export.py   # SongScore → MusicXML（修正后重绘/下载）
│   │   ├── tempo_map.py         # 拍位 ↔ 秒 ↔ tick
│   │   ├── midi_timeline.py     # mido 写入（conductor + 声部轨道）
│   │   ├── midi_generator.py    # MIDI 写出与检查
│   │   └── pipeline.py          # 歌曲构建、MusicXML 集成、渲染编排
│   ├── audio/audio_renderer.py  # FluidSynth 调用、WAV 校验与归一化
│   ├── evaluation/              # 自动质量评价（结构/MIDI/和声/编曲/音频/识别）
│   ├── omr/                     # 图片识别：预处理 / Audiveris / 简谱 / 结果 / 质量
│   │   └── jianpu_recognition.py # 简谱版面分析 + OCR + 规则解析
│   ├── api/                     # 阶段五 FastAPI：schemas / routes / app
│   ├── services/                # 资产保存、后台识别任务
│   ├── storage/                 # SQLite Store、SongScore 编解码
│   ├── cli/main.py              # 一条命令完成生成 + 渲染 + 评价报告
│   └── tests/
│       ├── fixtures/musicxml/   # 人工校验过的 MusicXML 样本
│       ├── fixtures/chords/     # 和弦评测集（major/minor/expected）
│       ├── fixtures/score_images/ # 由参考 MusicXML 排版的谱面图片 + manifest
│       └── test_*.py
├── frontend/                     # 阶段五工作台（React + TS + Vite + OSMD）
│   ├── src/{App.tsx,api.ts,main.tsx,styles.css}
│   ├── dist/                     # 已构建产物，`/app/` 直接可用
│   └── package.json / vite.config.ts / tsconfig.json
├── assets/soundfonts/           # 本地 SoundFont（不提交二进制）
├── storage/{midi,audio,...}/    # 生成物
├── tools/                       # check.py、FluidSynth、wheel bootstrap、探针
└── docs/                        # 架构、数据模型、依赖、开发日志、测试报告
```

## 环境要求

| 组件 | 已验证版本 | 说明 |
| --- | --- | --- |
| Python | 3.11.18 | 由 conda 环境 `midi` 或 uv 的 `.venv` 管理 |
| uv | 0.13.8 | 依赖锁定与干净环境重建（`tools/uv/uv.exe`） |
| NumPy | 2.4.6 | WAV 采样检查与归一化 |
| SciPy | 1.17.1 | 后续信号处理预留 |
| music21 | 10.5.2 | MusicXML 解析与音乐理论对象 |
| pretty_midi | 0.2.11.post0 | MIDI 写入 / 读取 |
| mido | 1.3.3 | 测试中做独立 MIDI 解析校验 |
| soundfile | 0.14.0 | 音频文件读写（libsndfile 1.2.2） |
| opencv-python-headless | 5.0.0.93 | 简谱图片版面分析 |
| Pillow | 13.0.0 | 图片读取 |
| rapidocr-onnxruntime | 1.4.4 | 简谱数字 OCR（CPU、离线） |
| onnxruntime | 1.32.0 | RapidOCR 推理运行时 |
| pytest | 9.2.0 | 自动化测试 |
| ruff | 0.17.5 | 静态检查 |
| FluidSynth | 2.6.2（Windows x64） | **原生程序**，不是 pip 包 |
| SoundFont | FluidR3Mono_GM.sf3（MIT） | 见 `assets/soundfonts/` |

FluidSynth 的可执行文件和 SoundFont 不随仓库提供，需要本机安装：

- Windows：下载官方 release 压缩包后解压，把 `fluidsynth.exe` 所在目录加入 `PATH`，
  或设置环境变量 `FLUIDSYNTH_PATH` 指向可执行文件。
- SoundFont 放到 `assets/soundfonts/*.sf2|*.sf3`，或设置 `SOUNDFONT_PATH`。
- 验证：`fluidsynth --version` 应输出 2.x，且包含 `Audio to file rendering: yes`。

`pyfluidsynth` 是可选的 Python 绑定：把 FluidSynth 的 `bin` 目录加入 `PATH` 后可以
正常 `import fluidsynth` 并加载 SoundFont（已验证导入、加载 SoundFont 与合成输出）。但本项目
的音频渲染仍直接调用 `fluidsynth` 命令行，不依赖该绑定，避免 DLL 搜索路径问题。

### 用 uv 创建干净环境（推荐）

`pyproject.toml` 声明全部版本，`uv.lock` 锁定 44 个包。干净环境重建步骤：

```powershell
$env:UV_CACHE_DIR = ".uv-cache"
$env:TMP = ".uv-tmp"; $env:TEMP = ".uv-tmp"
tools\uv\uv.exe lock      # 首次或依赖变化时
tools\uv\uv.exe sync      # 从空目录创建 .venv 并安装
.venv\Scripts\python.exe tools\check.py --render
```

`tools/check.py` 依次执行 ruff、compileall、pytest，`--render` 额外生成一份 MIDI 并
调用 FluidSynth 渲染 WAV，作为干净环境验收的最后一步。`.uv-cache/`、`.uv-tmp/`、
`tools/uv/` 不提交；`uv.lock` 必须提交。

### 用 conda 创建 Python 环境

Miniforge / conda 位于 `D:\miniforge3`（默认未加入 PATH）。从仓库根目录创建 `midi` 环境：

```powershell
conda env create -f environment.yml
conda activate midi
python -m pytest
```

`environment.yml` 固定 Python 3.11 和已验证的版本。music21、pretty_midi、mido、
soundfile 在 conda-forge 上没有可用版本（music21 只有 9.9.2，且没有 soundfile），
因此通过 `pip` 段落安装进入 conda 环境。

### 本机沙箱内的等价做法

当前开发沙箱禁止 conda 写 `D:\miniforge3\envs` 和用户目录，因此把环境建在仓库内的
前缀路径 `.conda\envs\midi`（已被 `.gitignore` 忽略）。每次运行前设置临时目录：

```powershell
$py = "D:\LLMProject\MIDI\.conda\envs\midi\python.exe"
$env:TMP = "D:\LLMProject\MIDI\.conda\tmp"
$env:TEMP = "D:\LLMProject\MIDI\.conda\tmp"
$env:MPLCONFIGDIR = "D:\LLMProject\MIDI\.conda\mplconfig"
```

该沙箱中 pip 写入临时目录会被权限策略拒绝，此时用 `tools\bootstrap_wheels.py`
从 PyPI 直接解压 wheel 到目标 site-packages：

```powershell
python tools\bootstrap_wheels.py `
    .conda\envs\midi\Lib\site-packages music21==10.5.2 pretty_midi==0.2.11.post0 mido==1.3.3 soundfile==0.14.0
```

脚本只选择与当前解释器 ABI 匹配的 wheel（不会把 cp312 的 numpy 装进 cp311 环境），
并跳过已安装的依赖；`conda` 与脚本不要同时安装同一个包，否则可能破坏 conda 的
硬链接包缓存。

## 快速开始

一条命令生成全部三种伴奏的 MIDI 并渲染 WAV：

```powershell
python -m backend.cli.main
```

以下命令默认已激活 `midi` 环境（`conda activate midi`）。在未激活的沙箱中，
把 `python` 换成上面定义的 `& $py`。

常用变体：

```powershell
# 只生成一种伴奏型
python -m backend.cli.main --pattern arpeggio

# 改速度 / 改调 / 换和弦进行
python -m backend.cli.main --tempo 96 --key G --progression "G,Am,C,D"

# 只输出 MIDI，不调用 FluidSynth
python -m backend.cli.main --no-render

# 机器可读报告
python -m backend.cli.main --json
```

输出位置：`storage/midi/<song_id>.mid`、`storage/audio/<song_id>.wav`。

每次生成后还会自动写出质量评价报告
`storage/reports/<song_id>-evaluation.json`，包含结构、MIDI、和声、编曲、音频五组检查，
以及 `warnings` 和 `manual_review_required`。它是风险提示，不是"音乐合格/不合格"的结论：

```powershell
# 自定义报告目录
python -m backend.cli.main --pattern arpeggio --report-dir storage\reports

# 跳过自动评价（只做生成/渲染）
python -m backend.cli.main --pattern arpeggio --no-evaluate
```

### 从 MusicXML 生成（第二阶段）

```powershell
# 解析 MusicXML，自动推断和弦，加 4 小节前奏 / 4 小节尾奏后生成 MIDI + WAV
python -m backend.cli.main `
    --musicxml backend\tests\fixtures\musicxml\c_major_basic.musicxml --pattern arpeggio

# 只生成 MIDI，或一次生成三种伴奏型
python -m backend.cli.main --musicxml .\score.musicxml --no-render
python -m backend.cli.main --musicxml .\score.musicxml --pattern all --json
```

解析与编曲职责分离：

- 解析器接受大调和小调 MusicXML，并保留调号、拍号、Tempo Map、休止符、Tie、声部信息。
- 编曲器支持大调、自然小调与和声小调；小调乐谱可以直接解析并编曲，
  前奏/尾奏使用同一调式级数模板。
- music21 会向临时目录写解析缓存；本机沙箱禁止写系统临时目录，因此解析器在导入后把
  `freezeThaw` 的 scratch 目录固定到 `storage/worktmp/music21`（需可写）。

### 从五线谱图片生成（第四阶段）

```powershell
# 识别图片 → 推断和弦 → 伴奏 MIDI（先不渲染，便于检查）
python -m backend.cli.main `
    --image backend\tests\fixtures\score_images\c_major_basic-p1.png `
    --pattern arpeggio --no-render

# 识别 + 与人工参考 MusicXML 对比 + 渲染 WAV
python -m backend.cli.main `
    --image backend\tests\fixtures\score_images\c_major_basic-p1.png `
    --reference backend\tests\fixtures\musicxml\c_major_basic.musicxml `
    --pattern arpeggio
```

识别链路与已知限制见 [`docs/omr.md`](docs/omr.md)：Audiveris 5.11.0（AGPL-3.0）以独立 CLI 子进程运行，
参考真值始终是人工核对的 MusicXML；短小稀疏谱例可能返回 `No system found`，此时不会用猜测结果冒充成功。

### 从简谱图片生成（M6.2，实验性）

```bash
conda activate midi
python -m backend.cli.main \
  --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern arpeggio --base-octave 3 --json

# 保留旋律 + 按乐句切换织体（M6.6）
python -m backend.cli.main \
  --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern texture --base-octave 3 --json

# Phase C：只在乐句/段落起点引导旋律，带力度/踏板/加花
python -m backend.cli.main --jianpu score.jpg --pattern texture --melody-mode guide --emotion reverent --no-render
python -m backend.cli.main \
  --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern texture --melody-mode guide --base-octave 3 --json

# 关闭表情层
python -m backend.cli.main \
  --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern texture --no-expression --base-octave 3 --json
```

默认使用谱面上方的和弦符号（OCR 预填，漏识别处推断补齐）、2 遍主体和歌曲自身
前奏/尾奏；要回到单遍或通用前奏/尾奏，加 `--body-repeats 1 --no-song-sections`。

`--base-octave` 表示首调 `1` 的八度（默认 3，即 `1=A3`）；图片头部有 `1=A`、`4/4`、
`♩=80` 时自动采用，也可用 `--key` / `--tempo` 覆盖。识别详情、参考图实测与限制见
[`docs/jianpu.md`](docs/jianpu.md)。当前只支持规范印刷版、单旋律、大调简谱；
Web 工作台上传时选择“简谱（数字谱图片）”，识别后同样可校对音符、编辑和弦并生成伴奏。

### 只看编排分析（M6.4）

```bash
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg --plan
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg --plan --json
```

输出乐句、罗马数字/功能、终止式、张力、旋律统计和建议的横向/纵向织体密度；
只分析，不写 MIDI/WAV。规则与限制见 [`docs/arrangement-planning.md`](docs/arrangement-planning.md)。

## 阶段五 Web 乐谱工作台（M5.3）

```powershell
# 启动 API 与工作台（frontend/dist 已构建并提交，无需 Node 即可打开页面）
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/app/>：拖入 PNG/JPG/PDF（≤20 MB）→ 创建歌曲 → 上传 →
后台识别（`queued → processing → needs_review/complete/failed`）→ 左侧原图、右侧
OSMD 乐谱、逐小节问题与 A/B/C/D 分级。识别不到可信结果时显示 `failed`，不会伪造成功。

M5.3 在页面底部提供音符修正表：音高（MIDI）、开始拍、时值、声部、谱表可改，可增删
音符并填写修订说明；保存调用 `PATCH /api/v1/songs/{id}/score`，生成新的 `manual`
修订，旧和弦分析与伴奏被标记为 stale。保存后工作台用导出器把新修订重新渲染到
OSMD，并提供“下载 MusicXML”；识别原稿仍可通过 `?source=recognition` 取得。

- 数据库与上传文件：`storage/app/midi.sqlite3`、`storage/app/assets/`（均不提交）。
- 前端开发模式：`cd frontend; npm run dev`（Vite 代理 `/api` 到 8000 端口，页面在 `/app/`）。
- 重新构建：`npm run build`；本沙箱内 esbuild 需要一次 `danger-full-access` 才能 spawn。
- 播放控制器状态机测试：`cd frontend; npm run test:controller`。
- 接口、版本链与状态机见 [`docs/phase5-data-model.md`](docs/phase5-data-model.md)，
  页面与校正范围见 [`docs/web-workbench-architecture.md`](docs/web-workbench-architecture.md)。

统一检查（ruff + compileall + pytest，共 326 个测试）：

```powershell
python tools\check.py
python tools\check.py --render   # 追加一次 MIDI → WAV 验收
```

## 生成结果（2026-11-12 实测）

| 伴奏型 | 右手音符 | 左手音符 | WAV 时长 | 归一化峰值 | RMS |
| --- | --- | --- | --- | --- | --- |
| block | 93 | 17 | 50.887 s | 0.890 | 0.0843 |
| arpeggio | 123 | 17 | 50.887 s | 0.890 | 0.1520 |
| bass_chord | 93 | 32 | 50.887 s | 0.890 | 0.0935 |

MIDI 为 48.0 秒（16 小节 × 4 拍 @ 80 BPM）；WAV 比 MIDI 长约 2.9 秒，是 SoundFont
混响尾音，属于预期行为。三份 WAV 均无削波（clipping ratio = 0）。

### MusicXML 集成实测（2026-11-13）

输入 `backend/tests/fixtures/musicxml/c_major_basic.musicxml`（2 小节 C 大调音阶）：
推断出主歌和弦 `C G`，加 4 小节前奏 / 4 小节尾奏后共 10 小节 / 20 秒。

| 伴奏型 | 右手音符 | 左手音符 | MIDI 音符 | 时长 |
| --- | --- | --- | --- | --- |
| block | 57 | 11 | 68 | 20.0 s |
| arpeggio | 75 | 11 | 86 | 20.0 s |
| bass_chord | 57 | 20 | 77 | 20.0 s |

同一份输入经 `--pattern arpeggio` 渲染的 WAV 为 22.89 秒、peak 0.890、RMS 0.1356（含混响尾音）。

## 和弦推断评测（第三阶段准备）

带人工标注的评测集位于 `backend/tests/fixtures/chords/`：

- `major/`：C / F / G 大调 I–IV–V–I 分解和弦进行，另含 Cmaj7–Dm7–G7–Cmaj7 七和弦进行。
- `minor/`：A 小调 i–iv–V–i 进行（含升七级，用于验证和声小调）。
- `inversions/`：G7/B 转位进行。
- `borrowed/`：C 大调中借用 Fm 的进行。
- `suspended/`：Csus4–C–Gsus4–G 挂留进行。
- `expected/`：逐小节标注 root / quality / bass / 可接受候选集合的 JSON。

指标由 `backend/music/chord_evaluation.py` 计算：Top-1 命中率、Top-3 召回、根音准确率、
和弦品质准确率、转位准确率。得分是启发式评分，不是概率。

| 数据集 | 小节 | Top-1 | Top-3 | 根音 | 品质 | 转位 |
| --- | --- | --- | --- | --- | --- | --- |
| c_major_progression | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| f_major_progression | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| g_major_cadence | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| a_minor_progression | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| c_major7_progression | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| g7_first_inversion | 2 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| c_major_borrowed | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| c_sus | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

当前数据集只有 8 条、30 个和弦窗口，含七和弦与转位，但仍多为分解和弦，**不能**据此宣称
“和弦分析已达到实用精度”。它只用于防止回归，后续需要加入密集柱式、
旋律音与和弦外音混合、歧义窗口等更难的样本。

## 数据约定

- 音高统一使用 MIDI pitch number（C4 = 60）。
- `start_beat` 是相对全曲起点的绝对拍位，`duration` 以四分音符为单位；音符可以跨越小节线，
  小节只是时间轴上的查询窗口（按音符起始拍归属）。
- 小节从 1 开始编号，段落 `start_bar` / `end_bar` 都是包含式边界。
- 每个音符携带 `part_id` / `staff_id` / `voice_id` / `tie`；右手声部 0，左手声部 1，MIDI 中拆为两个轨道。
- `tempo_map`、`key_signature_events`、`time_signature_events` 都以绝对拍位记录变化点。
- 伴奏时值统一乘 0.9 的发音系数，避免同音提前触发造成粘连。
- 解析结果保留 `source_measure_number`（原始乐谱编号）与内部连续的 `measure_number`。

## 已知限制

- 小调目前按“自然小调 / 和声小调”二选一，尚未支持旋律小调、调式交替与离调；
  转位只在低音有明确证据时才被选中。
- 人工改和弦已接入 HTTP API 与工作台：候选替换、任意符号输入、拆分、恢复；简谱的
  谱面和弦 OCR 仍可能漏检/误检，必须在工作台确认后再作为最终伴奏依据。
- 编曲器已支持弱起、不规则小节和同曲中途变拍号；`texture` 模式目前仍要求
  全曲等长小节，可改用 `block` / `arpeggio` / `bass_chord`。
- 和弦类型包括大三、小三、减、增、挂二、挂四、属七、大七、小七、半减七；
  C 大调四个基础和弦已覆盖。
- 和弦推断以自然音阶拟合 + 简单评分为主，可返回 Top-K 候选与人工修改/锁定结构；
  借用和弦只取同名大小调，转调只按整小节分段，
  七和弦限 `maj7` / `min7` / `dom7` / `m7b5`，增三/挂留只在主音与属音上生成。
- 基础和弦评测集（8 条 / 30 窗口）是简单进行，指标不能代表真实乐谱难度。
- 新增的 Dev/Held-out 独立评测集（30 乐句 / 124 窗口）显示：单和弦小节 Top-1 0.91，
  但“每小节两个和弦”按单和弦窗口建模会整体判错（3 个乐句 Top-1 为 0），
  转调边界还会晚 2 小节；本阶段按约定未修改算法。
- 三种参考伴奏（block / arpeggio / bass_chord）已由开发者试听，未发现明显问题；
  WAV 也已通过时长、峰值、RMS、削波与 PCM 有效性检查。专业听辨（乐句、声部进行）
  仍待阶段三里程碑复核，见 `docs/listening-checklist.md`。
- 前奏/尾奏使用固定级数模板（IV–V–I–V / IV–V–I–I），换调会换和弦，但模板本身固定。
- 五线谱图片识别已接入 Audiveris，但短小稀疏谱例（2–5 个音）会返回
  `No system found`；大谱表可能漏低音声部。10 张图片中 6 张有 MusicXML、
  5 张能形成可用 SongScore。
- 简谱识别是实验功能：只支持规范印刷版、单旋律、大调；参考图 42 小节/154 音符（8 个跨小节连音已合并）已逐行
  核对音级，其中 `6` 被 OCR 读成 `4` 的案例已用“闭孔数量”特征修正。时值、八度基准和
  其他字体仍可能出错，不能把自动识别当作无需校对。
- 工作台已支持“上传 → 识别 → 对照查看 → 音符修正 → 和弦编辑 → 生成伴奏 →
  浏览器播放 / 下载”的完整闭环；修正后的乐谱由 SongScore→MusicXML 导出器
  在 OSMD 中重绘并可下载；浏览器默认直接播放后端 FluidSynth + SoundFont 导出的
  WAV，Tone.js FM 合成只作为可变速预听分支。
- FluidSynth 渲染使用单 SoundFont 的 program 0；换音色需要另配 SoundFont。
- WAV 尾部混响约 2–3 秒未裁剪，属于刻意保留的自然尾音。

## 文档

- `docs/architecture.md` — 模块关系与核心算法
- `docs/data-model.md` — SongScore 数据结构与字段约定
- `docs/dependencies.md` — 四类依赖与复现检查
- `docs/listening-checklist.md` — 三种伴奏的人工试听验收表
- `docs/omr.md` — 五线谱图片识别（Audiveris）链路、数据集、质量分级与限制
- `docs/chord-hard-dataset.md` — 独立和弦 Dev/Held-out 评测集与基线指标
- `docs/musicxml-export.md` — SongScore→MusicXML 导出器、往返验证与限制
- `docs/web-workbench-architecture.md` — 阶段五 Web 音乐工作台方案
- `docs/phase5-data-model.md` — 阶段五数据库表、API、状态机与版本链
- `docs/jianpu-recognition-design.md` — 简谱识别设计
- `docs/jianpu.md` — 简谱识别实现、命令、API、实测与限制
- `docs/arrangement-planning.md` — 乐句/功能/终止式/张力与建议织体
- `docs/texture-arrangement.md` — 旋律引导 + 乐句织体
- `docs/phase-c-expression.md` — 力度/踏板/加花、旋律模式与演奏段落
- `docs/emotion-tempo.md` — 情绪预设与推荐速度
- `docs/player-ab-tail.md` — 伴奏 A/B 对比与尾音裁剪
- `docs/development-log.md` — 开发记录
- `docs/test-report.md` — 实际执行的测试与验收结果

## 阶段五：Web 乐谱工作台（M5.0 / M5.1 / M5.2）

```powershell
.venv\Scripts\python.exe -m uvicorn backend.main:app --port 8000
# 工作台：http://127.0.0.1:8000/app/
```

- `POST /api/v1/songs` 创建歌曲
- `POST /api/v1/songs/{id}/assets` 上传 PNG/JPG/PDF（≤ 20 MB）
- `POST /api/v1/songs/{id}/recognitions` 后台排队识别
- `GET /api/v1/recognitions/{run_id}` 轮询状态、A/B/C/D 分级与逐小节问题
- `GET /api/v1/songs/{id}/score/musicxml` 返回识别出的 MusicXML（供 OSMD 渲染）
- `GET /api/v1/assets/{asset_id}/file` 返回原图

识别在工作线程中执行（SQLite job 表 + 单 worker，无 Redis/Celery），
API 不会把 Audiveris 退出码当作成功；`needs_review` 会在 `GET /songs/{id}` 与
`GET /recognitions/{run_id}` 中明确返回。数据模型见 `docs/phase5-data-model.md`，
接口与页面设计见 `docs/web-workbench-architecture.md`。
