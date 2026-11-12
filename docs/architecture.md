# 架构说明（第一阶段 PoC）

## 1. 范围

第一阶段只实现可独立运行的 Python 音乐引擎：人工给定调性、速度和弦进行，
生成带前奏/尾奏的钢琴伴奏 MIDI，并调用 FluidSynth 渲染 WAV。没有 HTTP 服务、
前端、图片识别和 AI 模型调用。

## 2. 数据流

```
PocConfig（调性 / 速度 / 进行 / 段落小节数 / 伴奏型）
   │
   ├─ theory.py            音名 → pitch class、音阶、三和弦、级数和弦
   ├─ section_generator.py 前奏、尾奏和弦（按调性取级数）
   ├─ piano_arranger.py    每个和弦 → 左右手 MusicNote 列表
   ├─ SongScore            统一数据模型 + validate()
   ├─ midi_generator.py    两个轨道写入 .mid，并回读检查
   └─ audio_renderer.py    fluidsynth CLI → .wav，归一化 + 波形校验
```

CLI `backend.cli.main` 把上述步骤串起来，一次处理 `block / arpeggio / bass_chord`
三种伴奏型（或指定的单个伴奏型）。

## 3. 模块职责与接口

| 模块 | 职责 | 主要接口 |
| --- | --- | --- |
| `backend/models/song_score.py` | 全项目唯一音乐数据结构 | `SongScore`、`MusicNote`、`Chord`、`Measure`、`Section`、`Track`、`ArrangementConfig`、`SongScore.validate()` |
| `backend/music/theory.py` | 乐理计算 | `pitch_class`、`midi_pitch`、`major_scale`、`diatonic_chord`、`chord_pitches`、`parse_chord` |
| `backend/music/section_generator.py` | 规则前奏/尾奏 | `build_intro`、`build_outro` |
| `backend/music/piano_arranger.py` | 三种伴奏型 | `arrange_chord`、`arrange_progression`、`arrange_final_chord`、`split_by_hand` |
| `backend/music/midi_generator.py` | MIDI 写入/检查 | `write_midi(score, path)`、`inspect_midi(path)` |
| `backend/audio/audio_renderer.py` | 原生渲染与音频校验 | `render_midi_to_wav`、`inspect_wav`、`find_fluidsynth`、`find_soundfont` |
| `backend/music/pipeline.py` | 编排 | `PocConfig`、`build_score`、`generate`、`summarize` |
| `backend/cli/main.py` | 一条命令入口 | `python -m backend.cli.main` |

模块之间只通过 `SongScore` 及 `MusicNote` / `Chord` 通信，伴奏模块不直接写 MIDI，
MIDI 模块不关心伴奏型。

## 4. 核心算法

### 4.1 音高与基础和弦

- 音名到 pitch class：`C=0 … B=11`，支持 `#` 与 `b`。
- `midi_pitch(root_pc, octave)` 采用 C4 = 60，即 `(octave + 1) * 12 + pc`。
- C 大调音阶为半音步长 `(0,2,4,5,7,9,11)`，C4–C5 得到
  `60,62,64,65,67,69,71,72`。
- 和弦音程：大三 `(0,4,7)`、小三 `(0,3,7)`、减 `(0,3,6)`、增 `(0,4,8)`、
  属七 `(0,4,7,10)`、大七 `(0,4,7,11)`、小七 `(0,3,7,10)`。
- C、F、G、Am 在 C 大调内直接由级数 I、IV、V、vi 生成，得到
  `C=[60,64,67]`、`F=[65,69,72]`、`G=[67,71,74]`、`Am=[57,60,64]`。

### 4.2 伴奏型

所有节奏位置都按 `chord.duration`（一小节的拍数）比例计算，因此 3/4、6/8 等
拍号不会写死成 4/4。每个音的发声时值乘以 0.9，留出释放间隙。

| 伴奏型 | 右手 | 左手 |
| --- | --- | --- |
| `block` | 第 0、1/2 小节处弹和弦，时值 = 半小节 × 0.9 | 全小节根音 |
| `arpeggio` | 每小节 8 个八分音符，音型 `根音-三音-五音-八度`，每 4 个音重音一次 | 全小节根音 |
| `bass_chord` | 第 1/4、3/4 小节处弹和弦，时值 = 1/4 小节 × 0.9 | 第 0、1/2 小节处弹根音，时值 = 半小节 × 0.9 |

力度：右手 `velocity × 段落系数`，左手为右手的 0.85；分解和弦每 4 个音再乘 1.05
形成重音。段落系数为前奏 0.7、主歌 1.0、尾奏 0.85。

结尾终止和弦 `arrange_final_chord`：右手整小节完整和弦，左手同时弹
八度 2 的低根音与八度 3 的根音，制造收束感。

### 4.3 前奏与尾奏

按调性级数生成，而不是复制主歌进行，因此换调后前奏/尾奏的和弦自动变化：

- 前奏：IV–V–I–V，最后一小节强制为 V，悬置到主歌第一小节解决。
- 尾奏：IV–V–I–I，最后一小节为 I，并由终止和弦写法延长。

`build_chords` 先把所有级数校验在 1..7，再按小节数循环取级数，最后强制末小节
为指定级数；小节数不是 4 时也能循环，且非法级数会报错而不是静默回绕。

### 4.4 MIDI 生成

- `pretty_midi.PrettyMIDI(initial_tempo=..., resolution=480)`。
- 每个 `Track` 对应一个 `Instrument`，program 0（Acoustic Grand Piano），
  轨道名 `right_hand` / `left_hand`，`is_drum=False`。
- 拍位通过 `SongScore.beat_to_seconds()` 转换；当前只支持单一速度，
  速度表存在多个速度时会写 TempoChange（第一阶段 CLI 不会产生多速度）。
- 写入前调用 `score.validate()`，检查小节连续、段落连续、音符一致、
  同轨道同音高不重叠。

### 4.5 WAV 渲染与校验

- 直接调用 `fluidsynth -ni -g <gain> -r 44100 -F out.wav soundfont.mid`，
  设置 `cwd` 到 exe 所在目录以加载同目录 DLL。
- 渲染后做峰值归一化（目标 0.89）：读取 int16 PCM，按整数增益缩放并写回，
  避免削波；若增益在 0.99–1.01 之间则跳过。
- `inspect_wav` 检查：文件存在、大于 44 字节头、16-bit、帧数非零、
  峰值大于 0.001；返回时长、峰值、RMS、削波比例。
- `verify_expected_duration` 保证 WAV 不短于乐谱理论时长（容差 0.5–1.0 s）。
  SoundFont 混响会让 WAV 长于 MIDI，这是允许的。

## 5. 关键设计决策

- **用 CLI 而不是 pyfluidsynth**：本机 pyfluidsynth 找不到原生库，而
  `fluidsynth.exe` 2.6.2 可稳定渲染；命令行方式也更容易在测试中定位失败。
- **左右手分轨**：满足验收中「声部可区分」，也方便后续前端单独静音/调整。
- **前奏/尾奏按调性取级数**：满足 AGENTS「不得固定套用某首歌曲进行」的要求。
- **发音系数 0.9**：避免同一音高在相邻节奏点重叠，`validate()` 会对重叠报错。
- **测试不使用 pytest 自带 tmp_path**：本机沙箱下 pytest 创建的临时目录会被
  加上仅当前进程可访问的 ACL，导致后续进程无法枚举；测试改用
  `storage/test-artifacts/` 下自建目录。

## 6. 已知技术风险

- 单一速度：`SongScore` 有 Tempo Map，但 CLI 与 MIDI 写入尚未做变速歌曲验证。
- SoundFont 依赖音色质量；换 SF2/SF3 后响度差异由归一化兜底，但音色本身不受控。
- Windows 音频渲染依赖本地原生二进制，不具备跨平台可移植性（代码本身跨平台，
  但需要对应平台的 FluidSynth）。
