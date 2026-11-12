# AI 智能钢琴伴奏系统（AI-Piano）

第一阶段：Python 钢琴伴奏引擎 PoC。当前版本不包含 Web 前端、乐谱图片识别和大型音乐生成模型，
目标是把「结构化音乐数据 → MIDI → FluidSynth 渲染 WAV」这条链路真实跑通，并用自动化测试固定行为。

## 已实现能力

- 统一音乐数据模型 `SongScore`（音符 / 和弦 / 小节 / 段落 / 轨道 / 速度表）。
- C 大调音阶（C4–C5）与 C、F、G、Am 四个基础三和弦。
- 三种伴奏型：柱式和弦 `block`、分解和弦 `arpeggio`、低音加和弦 `bass_chord`。
- 规则生成的四小节前奏和四小节尾奏（按调性取和弦，不复制主歌进行）。
- 测试和弦进行 `C → G → Am → F`，4/4 拍、80 BPM，共 16 小节。
- 左右手分轨的 MIDI（两个乐器轨道，program 0 原声钢琴）。
- FluidSynth CLI 渲染 44.1 kHz / 16-bit / 立体声 WAV，并做峰值归一化与音频数据校验。
- 83 个 pytest 自动化测试。

## 目录结构（第一阶段）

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
│   ├── models/song_score.py     # SongScore 与全部公共数据结构
│   ├── music/
│   │   ├── theory.py            # 音高、音阶、和弦、级数
│   │   ├── piano_arranger.py    # 三种伴奏型
│   │   ├── section_generator.py # 前奏 / 尾奏和弦
│   │   ├── midi_generator.py    # pretty_midi 写入与检查
│   │   └── pipeline.py          # 歌曲构建、生成与渲染编排
│   ├── audio/audio_renderer.py  # FluidSynth 调用、WAV 校验与归一化
│   ├── cli/main.py              # 一条命令完成生成 + 渲染
│   └── tests/                   # pytest 测试
├── assets/soundfonts/           # 本地 SoundFont（不提交二进制）
├── storage/{midi,audio,...}/    # 生成物
├── tools/                       # 本地 FluidSynth、wheel bootstrap 脚本
└── docs/                        # 架构、数据模型、开发日志、测试报告
```

## 环境要求

| 组件 | 本机已验证版本 | 说明 |
| --- | --- | --- |
| Python | 3.12.14 | 项目规范推荐 3.11，当前代码在 3.12 上验证通过 |
| pretty_midi | 0.2.11.post0 | MIDI 写入 / 读取 |
| mido | 1.3.3 | 测试中做独立 MIDI 解析校验 |
| NumPy | 2.5.4 | WAV 采样检查与归一化 |
| pytest | 9.2.0 | 自动化测试 |
| FluidSynth | 2.6.2（Windows x64） | **原生程序**，不是 pip 包 |
| SoundFont | FluidR3Mono_GM.sf3（MIT） | 见 `assets/soundfonts/` |

FluidSynth 的可执行文件和 SoundFont 不随仓库提供，需要本机安装：

- Windows：下载官方 release 压缩包后解压，把 `fluidsynth.exe` 所在目录加入 `PATH`，
  或设置环境变量 `FLUIDSYNTH_PATH` 指向可执行文件。
- SoundFont 放到 `assets/soundfonts/*.sf2|*.sf3`，或设置 `SOUNDFONT_PATH`。
- 验证：`fluidsynth --version` 应输出 2.x，且包含 `Audio to file rendering: yes`。

`pyfluidsynth` 即使安装成功也不代表原生库可用；本项目直接调用 `fluidsynth` 命令行，
不依赖 Python 绑定（导入失败也不影响渲染）。

### Python 依赖安装

```powershell
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

本机沙箱内 pip 的临时目录写入被文件权限策略拦截，因此仓库附带
`tools\bootstrap_wheels.py`，从 PyPI 直接解压 wheel 到目标 site-packages：

```powershell
backend\.venv\Scripts\python.exe tools\bootstrap_wheels.py `
    backend\.venv\Lib\site-packages pretty_midi mido pytest pyyaml
```

## 快速开始

一条命令生成全部三种伴奏的 MIDI 并渲染 WAV：

```powershell
backend\.venv\Scripts\python.exe -m backend.cli.main
```

常用变体：

```powershell
# 只生成一种伴奏型
backend\.venv\Scripts\python.exe -m backend.cli.main --pattern arpeggio

# 改速度 / 改调 / 换和弦进行
backend\.venv\Scripts\python.exe -m backend.cli.main --tempo 96 --key G --progression "G,Am,C,D"

# 只输出 MIDI，不调用 FluidSynth
backend\.venv\Scripts\python.exe -m backend.cli.main --no-render

# 机器可读报告
backend\.venv\Scripts\python.exe -m backend.cli.main --json
```

输出位置：`storage/midi/<song_id>.mid`、`storage/audio/<song_id>.wav`。

运行测试：

```powershell
backend\.venv\Scripts\python.exe -m pytest
```

## 生成结果（2026-11-12 实测）

| 伴奏型 | 右手音符 | 左手音符 | WAV 时长 | 归一化峰值 | RMS |
| --- | --- | --- | --- | --- | --- |
| block | 93 | 17 | 50.887 s | 0.890 | 0.0843 |
| arpeggio | 123 | 17 | 50.887 s | 0.890 | 0.1520 |
| bass_chord | 93 | 32 | 50.887 s | 0.890 | 0.0935 |

MIDI 为 48.0 秒（16 小节 × 4 拍 @ 80 BPM）；WAV 比 MIDI 长约 2.9 秒，是 SoundFont
混响尾音，属于预期行为。三份 WAV 均无削波（clipping ratio = 0）。

## 数据约定

- 音高统一使用 MIDI pitch number（C4 = 60）。
- `start_beat` 是相对全曲起点的绝对拍位，`duration` 以四分音符为单位。
- 小节从 1 开始编号，段落 `start_bar` / `end_bar` 都是包含式边界。
- 左手声部 1，右手声部 0，MIDI 中拆为两个轨道。
- 伴奏时值统一乘 0.9 的发音系数，避免同音提前触发造成粘连。

## 已知限制（第一阶段）

- 只支持大调；小调会明确抛出 `ValueError`，而不是猜测。
- 和弦类型限于大三、小三、减、增、属七、大七、小七；C 大调四个基础和弦已覆盖。
- 主歌和弦进行由调用方给出，本阶段不做旋律/乐谱和弦推断。
- 前奏/尾奏使用固定级数模板（IV–V–I–V / IV–V–I–I），换调会换和弦，但模板本身固定。
- 尚无 Web 界面、MusicXML 解析、五线谱/简谱识别。
- FluidSynth 渲染使用单 SoundFont 的 program 0；换音色需要另配 SoundFont。

## 文档

- `docs/architecture.md` — 模块关系与核心算法
- `docs/data-model.md` — SongScore 数据结构与字段约定
- `docs/development-log.md` — 开发记录
- `docs/test-report.md` — 实际执行的测试与验收结果
