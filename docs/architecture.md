# 架构说明（阶段一 PoC + 阶段二 MusicXML 解析）

## 1. 范围

- 阶段一：可独立运行的 Python 音乐引擎。人工给定调性、速度和弦进行，生成带前奏 /
  尾奏的钢琴伴奏 MIDI，并调用 FluidSynth 渲染 WAV。
- 阶段二：用 music21 解析 MusicXML，转换为统一的 `SongScore v2`，推断和弦后直接交给
  阶段一的伴奏引擎。只处理结构化乐谱数据，不做图片识别。

没有 HTTP 服务、前端、图片识别和 AI 模型调用。

## 2. 数据流

路径 A（阶段一，人工和弦）：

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

路径 B（阶段二，MusicXML）：

```
score.musicxml
   │
   ├─ musicxml_parser.py   music21 → 全局音符 / 休止符 / 小节 / 事件
   ├─ chord_analysis.py    按小节窗口推断大调自然音阶和弦
   └─ pipeline.py          build_score_from_musicxml()
                           = 解析结果 + 前奏 / 尾奏 + 三种伴奏型
                            → write_midi → render_midi_to_wav
```

CLI `backend.cli.main` 把两条路径都串起来，一次处理
`block / arpeggio / bass_chord` 三种伴奏型（或指定的单个伴奏型）。

## 3. 模块职责与接口

| 模块 | 职责 | 主要接口 |
| --- | --- | --- |
| `backend/models/song_score.py` | 全项目唯一音乐数据结构 | `SongScore`、`MusicNote`、`Rest`、`Part`、`Chord`、`Measure`、`Section`、`Track`、`KeySignatureEvent`、`TimeSignatureEvent`、`TieState`、`SongScore.validate()`、`performance_notes()` |
| `backend/music/theory.py` | 乐理计算 | `pitch_class`、`midi_pitch`、`major_scale`、`diatonic_chord`、`parse_chord`、`parse_key_name`、`key_tonic_from_fifths` |
| `backend/music/section_generator.py` | 规则前奏/尾奏 | `build_intro`、`build_outro` |
| `backend/music/piano_arranger.py` | 三种伴奏型 | `arrange_chord`、`arrange_progression`、`arrange_final_chord`、`split_by_hand` |
| `backend/music/chord_analysis.py` | 大调自然音阶和弦推断 | `infer_chords`、`resolve_key`、`diatonic_candidates`、`score_candidate`、`roman_numeral` |
| `backend/music/musicxml_parser.py` | MusicXML → `SongScore` | `parse_musicxml`、`MusicXMLParseResult`、`ParseStatistics` |
| `backend/music/midi_generator.py` | MIDI 写入/检查 | `write_midi(score, path)`、`inspect_midi(path)` |
| `backend/audio/audio_renderer.py` | 原生渲染与音频校验 | `render_midi_to_wav`、`inspect_wav`、`find_fluidsynth`、`find_soundfont` |
| `backend/music/pipeline.py` | 编排 | `PocConfig`、`build_score`、`generate`、`build_score_from_musicxml`、`generate_from_musicxml`、`summarize` |
| `backend/cli/main.py` | 一条命令入口 | `python -m backend.cli.main`（`--musicxml` 切换路径 B） |

模块之间只通过 `SongScore` 及其数据类通信；伴奏模块不直接写 MIDI，MIDI 模块不关心
伴奏型，解析模块不关心编曲。

## 4. 核心算法

### 4.1 音高与基础和弦

- 音名到 pitch class：`C=0 … B=11`，支持 `#` 与 `b`。
- `midi_pitch(root_pc, octave)` 采用 C4 = 60，即 `(octave + 1) * 12 + pc`。
- C 大调音阶为半音步长 `(0,2,4,5,7,9,11)`，C4–C5 得到 `60,62,64,65,67,69,71,72`。
- 和弦音程：大三 `(0,4,7)`、小三 `(0,3,7)`、减 `(0,3,6)`、增 `(0,4,8)`、
  属七 `(0,4,7,10)`、大七 `(0,4,7,11)`、小七 `(0,3,7,10)`。
- 调号主音由五度数换算：大调 `(7*fifths) % 12`，小调 `(7*fifths + 9) % 12`。

### 4.2 伴奏型

所有节奏位置都按 `chord.duration`（该和弦占的拍数）比例计算，因此 3/4、6/8 不会
写死成 4/4。每个音的发声时值乘以 0.9，留出释放间隙。

| 伴奏型 | 右手 | 左手 |
| --- | --- | --- |
| `block` | 第 0、1/2 小节处弹和弦，时值 = 半小节 × 0.9 | 全小节根音 |
| `arpeggio` | 每小节 8 个八分音符，音型 `根音-三音-五音-八度`，每 4 个音重音一次 | 全小节根音 |
| `bass_chord` | 第 1/4、3/4 小节处弹和弦，时值 = 1/4 小节 × 0.9 | 第 0、1/2 小节处弹根音，时值 = 半小节 × 0.9 |

力度：右手 `velocity × 段落系数`，左手为右手的 0.85；分解和弦每 4 个音再乘 1.05。
段落系数：前奏 0.7、主歌 1.0、尾奏 0.85。

终止和弦 `arrange_final_chord`：右手整小节完整和弦，左手同时弹八度 2 的低根音与
八度 3 的根音。

### 4.3 前奏与尾奏

按调性级数生成，而不是复制主歌进行：

- 前奏：IV–V–I–V，最后一小节强制为 V，悬置到主歌第一小节解决。
- 尾奏：IV–V–I–I，最后一小节为 I，并由终止和弦写法延长。

`build_chords` 先校验所有级数在 1..7，再按小节数循环，最后强制末小节为指定级数。

### 4.4 MusicXML 解析

1. 在 `converter.parse` 之前把 `freezeThaw.environLocal["directoryScratch"]` 指向
   `storage/worktmp/music21`，否则 music21 会尝试写系统临时目录并被沙箱拒绝。
2. 大谱表在 music21 中是两个 `PartStaff`（`P1-Staff1` / `P1-Staff2`），解析器按
   `-StaffN` 后缀合并成一个 `Part("P1", "Piano", (1, 2))`，并保留每个音符的谱表号。
3. 小节取自第一个 part，`start_beat = measure.getOffsetInHierarchy(score)`，
   `duration = measure.duration.quarterLength`，原始编号写入 `source_measure_number`。
   小节之间允许不同长度（弱起）。
4. 音符 / 休止符遍历 `part.recurse().notesAndRests`，绝对拍位用
   `getOffsetInHierarchy(score)`，时值用 `duration.quarterLength`；和弦展开成多个
   `MusicNote`，装饰音跳过并记录 warning。
5. 声部归属：`getContextByClass(stream.Voice)`；谱表 1 → 右手，谱表 2 → 左手。
6. 调号：MusicXML 带 `<mode>` 时 music21 给出 `key.Key`（有 `.mode`），否则只给
   `KeySignature`（无 `.mode`，按大调处理）。不能用 `asKey()` 判断小调。
7. 拍号 / 速度事件去重后写入 `time_signature_events` / `tempo_map`；缺失或不是从 0 拍
   开始时，补 4/4、C 大调、120 BPM，并记录 warning。
8. 解析结果先过 `SongScore.validate()`；失败时错误写入 `errors`，`song_score` 置为
   `None`。小调乐谱不算错误。

### 4.5 和弦推断（`chord_analysis`）

- 以每个小节为一个窗口，候选为调内七个三和弦（自然音阶）。
- 评分 = 和弦音覆盖率 − 非和弦音惩罚（0.6/音） + 强拍匹配（起始拍在小节第一拍，
  权重 1.6） + 低音根音奖励（0.8） + 进行奖励（V–I 1.5、IV–I 1.2、ii–V 1.0 等）
  + 首小节主和弦奖励（0.4） + 终止奖励（末小节 I 1.5、V 0.5） − 减三和弦惩罚 0.2。
- 小调直接抛 `UnsupportedHarmonyError("Unsupported harmony mode: minor key")`，
  这是「解析能力」与「编曲能力」解耦的边界。

### 4.6 MIDI 生成

- `pretty_midi.PrettyMIDI(initial_tempo=..., resolution=480)`。
- 每个 `Track` 对应一个 `Instrument`（program 0，Acoustic Grand Piano），
  轨道名 `right_hand` / `left_hand`。
- 拍位通过 `SongScore.beat_to_seconds()` 转换。
- 多速度：pretty_midi 没有公开的 tempo-change API，写入器直接序列化
  `midi._tick_scales`；`write_midi` 按 `(tick, seconds-per-tick)` 构造该列表并调用
  `_update_tick_to_time()`，同时写入 `time_signature_changes` 与
  `key_signature_changes`。`inspect_midi` 回读 `tempo_changes` 供测试校验。
- 写入前调用 `score.validate()`。

### 4.7 WAV 渲染与校验

- `fluidsynth -ni -g <gain> -r 44100 -F out.wav soundfont midi`，`cwd` 设为 exe 目录
  以加载同目录 DLL。
- 渲染后做峰值归一化（目标 0.89），int16 PCM 按整数增益缩放；增益在 0.99–1.01
  之间时跳过。
- `inspect_wav` 检查：文件存在、大于 44 字节头、16-bit、帧数非零、峰值大于 0.001；
  返回时长、峰值、RMS、削波比例。
- `verify_expected_duration` 保证 WAV 不短于乐谱理论时长（容差 0.5–1.0 s）。
  SoundFont 混响会让 WAV 长于 MIDI，这是允许的。

## 5. 关键设计决策

- **以全局时间轴组织音符**：跨小节延音、弱起、多声部偏移不再需要截断或伪造小节。
- **小节是窗口而不是容器**：音符只按起始拍归属小节，查询与 MIDI 写入都用绝对拍位。
- **解析与编曲解耦**：解析器接受小调，编曲器明确拒绝；错误信息稳定可测。
- **用 CLI 而不是 pyfluidsynth**：本机 pyfluidsynth 找不到原生库，`fluidsynth.exe`
  2.6.2 可稳定渲染，命令行也便于测试定位失败。
- **music21 scratch 目录固定在仓库内**：沙箱不允许写系统临时目录，且
  `environment.set()` 会写用户目录的 settings.xml（同样被拒）。
- **左右手分轨**：满足验收中「声部可区分」，方便后续前端单独静音/调整。
- **测试不使用 pytest 自带 tmp_path**：本机沙箱下 pytest 创建的临时目录会被加上
  仅当前进程可访问的 ACL；测试改用 `storage/test-artifacts/` 下自建目录。

## 6. 已知技术风险

- 编曲器暂不支持弱起 / 不规则小节、同曲中途变拍号；解析器可以读，但集成会明确报错。
- 和弦推断只覆盖大调自然音阶三和弦，未做转位、借用和弦、七和弦与人工校正 UI。
- 多速度 MIDI 依赖 pretty_midi 私有字段（`_tick_scales`），升级 pretty_midi 时需回归。
- SoundFont 依赖音色质量；换 SF2/SF3 后响度由归一化兜底，但音色本身不受控。
- Windows 音频渲染依赖本地原生二进制，不具备跨平台可移植性（代码本身跨平台）。
