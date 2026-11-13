# AI 智能钢琴伴奏系统（AI-Piano）

第一阶段（Python 钢琴伴奏引擎 PoC）已完成：把「结构化音乐数据 → MIDI → FluidSynth 渲染 WAV」
链路真实跑通，并用自动化测试固定行为。第二阶段正在建设 MusicXML 解析与统一音乐数据模型，
当前版本已经可以把 MusicXML 解析成 `SongScore v2`，并直接交给伴奏引擎生成 MIDI / WAV。

不包含 Web 前端、乐谱图片识别和大型音乐生成模型。

## 已实现能力

- 统一音乐数据模型 `SongScore`（全局音符时间轴 / 休止符 / 声部与谱表 / Tie / Tempo Map / 调号与拍号事件）。
- C 大调音阶（C4–C5）与 C、F、G、Am 四个基础三和弦。
- 三种伴奏型：柱式和弦 `block`、分解和弦 `arpeggio`、低音加和弦 `bass_chord`。
- 规则生成的四小节前奏和四小节尾奏（按调性取和弦，不复制主歌进行）。
- 测试和弦进行 `C → G → Am → F`，4/4 拍、80 BPM，共 16 小节。
- 左右手分轨的 MIDI（两个乐器轨道，program 0 原声钢琴）。
- FluidSynth CLI 渲染 44.1 kHz / 16-bit / 立体声 WAV，并做峰值归一化与音频数据校验。
- MusicXML 解析（music21）：绝对拍位、跨小节音符、休止符、Tie、多声部 / 多谱表、
  调号（含小调读取）、拍号、Tempo Map、原始小节编号。
- 规则和弦推断（大调自然音阶），以及 MusicXML → `SongScore` → 伴奏 → MIDI / WAV 集成。
- 116 个 pytest 自动化测试。

## 目录结构

```
MIDI/
├── AGENTS.md
├── README.md
├── pytest.ini
├── .gitignore / .env.example
├── config/
│   ├── agent_models.yaml        # 开发智能体模型清单（声明用）
│   └── runtime_models.yaml      # 产品运行时功能引擎开关
├── backend/
│   ├── requirements.txt
│   ├── models/song_score.py     # SongScore v2 与全部公共数据结构
│   ├── music/
│   │   ├── theory.py            # 音高、音阶、和弦、调名
│   │   ├── piano_arranger.py    # 三种伴奏型
│   │   ├── section_generator.py # 前奏 / 尾奏和弦
│   │   ├── chord_analysis.py    # 大调自然音阶和弦推断
│   │   ├── musicxml_parser.py   # MusicXML → SongScore
│   │   ├── midi_generator.py    # pretty_midi 写入与检查
│   │   └── pipeline.py          # 歌曲构建、MusicXML 集成、渲染编排
│   ├── audio/audio_renderer.py  # FluidSynth 调用、WAV 校验与归一化
│   ├── cli/main.py              # 一条命令完成生成 + 渲染
│   └── tests/
│       ├── fixtures/musicxml/   # 人工校验过的 MusicXML 样本
│       └── test_*.py
├── assets/soundfonts/           # 本地 SoundFont（不提交二进制）
├── storage/{midi,audio,...}/    # 生成物
├── tools/                       # 本地 FluidSynth、wheel bootstrap、解析探针
└── docs/                        # 架构、数据模型、开发日志、测试报告
```

## 环境要求

| 组件 | 已验证版本 | 说明 |
| --- | --- | --- |
| Python | 3.11.18 | 由 conda 环境 `midi` 管理 |
| NumPy | 2.4.6 | WAV 采样检查与归一化 |
| SciPy | 1.17.1 | 后续信号处理预留 |
| music21 | 10.5.2 | MusicXML 解析与音乐理论对象 |
| pretty_midi | 0.2.11.post0 | MIDI 写入 / 读取 |
| mido | 1.3.3 | 测试中做独立 MIDI 解析校验 |
| soundfile | 0.14.0 | 音频文件读写（libsndfile 1.2.2） |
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
- 编曲器当前只支持大调；小调乐谱可以解析，但编曲时会得到明确错误
  `Unsupported harmony mode: minor key`，而不是解析失败。
- music21 会向临时目录写解析缓存；本机沙箱禁止写系统临时目录，因此解析器在导入后把
  `freezeThaw` 的 scratch 目录固定到 `storage/worktmp/music21`（需可写）。

运行测试：

```powershell
python -m pytest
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

- 编曲器只支持大调；小调 MusicXML 可以正常解析，但编曲会明确抛出
  `Unsupported harmony mode: minor key`。
- 编曲器暂不支持弱起 / 不规则小节、同曲中途变拍号；遇到时会给出明确错误。
  解析器本身可以读取这些信息。
- 和弦类型限于大三、小三、减、增、属七、大七、小七；C 大调四个基础和弦已覆盖。
- 和弦推断当前只用大调自然音阶 + 简单评分，不做转位、借用和弦或人工校正界面。
- 前奏/尾奏使用固定级数模板（IV–V–I–V / IV–V–I–I），换调会换和弦，但模板本身固定。
- 尚无 Web 界面、五线谱/简谱图片识别；Tone.js 播放属于后续阶段。
- FluidSynth 渲染使用单 SoundFont 的 program 0；换音色需要另配 SoundFont。
- WAV 尾部混响约 2–3 秒未裁剪，属于刻意保留的自然尾音。

## 文档

- `docs/architecture.md` — 模块关系与核心算法
- `docs/data-model.md` — SongScore 数据结构与字段约定
- `docs/development-log.md` — 开发记录
- `docs/test-report.md` — 实际执行的测试与验收结果
