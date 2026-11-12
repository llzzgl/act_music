# 统一音乐数据模型 `SongScore`

第一阶段所有模块都只使用 `backend/models/song_score.py` 中的数据结构。任何涉及音高、
绝对拍位、时值、小节编号、声部、和弦位置和段落范围的修改，都必须先改这个文件并
同步调整测试与文档。

## 1. 全局约定

| 约定 | 取值 |
| --- | --- |
| 音高 | MIDI pitch number，0–127，C4 = 60 |
| 时间单位 | 四分音符（quarter note）；4/4 拍一小节 = 4.0 |
| `start_beat` | 从全曲起点算起的绝对拍位 |
| `duration` | 时值，单位四分音符 |
| 小节编号 | 从 1 开始，必须连续 |
| 段落边界 | `start_bar` / `end_bar` 均为包含式 |
| 声部 | 0 = 右手，1 = 左手（`VOICE_RIGHT` / `VOICE_LEFT`） |
| 速度 | `tempo`（BPM）+ `tempo_map`（预留变速） |

## 2. 结构

```
SongScore
├── song_id, title
├── key                    调性名（如 "C major"）
├── tempo                  BPM
├── time_signature         TimeSignature(numerator, denominator)
├── tempo_map              tuple[TempoMark(beat, bpm)]
├── measures               tuple[Measure(measure_number, start_beat, duration, notes)]
├── sections               tuple[Section(name, start_bar, end_bar)]
├── chords                 tuple[Chord(symbol, root_pc, quality, start_beat, duration, bass_pc)]
├── tracks                 tuple[Track(index, name, program, hand, notes)]
├── arrangement            ArrangementConfig(pattern, 段落小节数, 音区, 力度, program)
└── metadata               dict[str, Any]（前奏/主歌/尾奏和弦等生成信息）
```

`SongScore.measures` 与 `SongScore.tracks` 引用同一批不可变 `MusicNote`
对象：`measures` 是「按小节查看」的视图，`tracks` 是「按手/轨道查看」的视图。
`validate()` 会校验两种视图描述的音符完全一致，任何一个视图被篡改都会报错。

## 3. 各数据类

### MusicNote（frozen）

```python
MusicNote(pitch: int, start_beat: float, duration: float,
          velocity: int = 80, voice: int = VOICE_RIGHT)
```

- 校验：`0 <= pitch <= 127`、`start_beat >= 0`、`duration > 0`、`1 <= velocity <= 127`、
  `voice ∈ {0, 1}`。
- 派生属性：`end_beat`、`hand`。

### Chord

```python
Chord(symbol: str, root_pc: int, quality: str,
      start_beat: float, duration: float, bass_pc: int | None = None)
```

- `quality` 必须是 `QUALITY_SYMBOLS` 的键：`maj / min / dim / aug / dom7 / maj7 / min7`。
- `bass_pc` 用于转位低音；为空时使用根音。
- `symbol` 是展示名（如 `Am`），由 `theory.chord_symbol` 生成。

### Measure

```python
Measure(measure_number: int, start_beat: float, duration: float,
        notes: tuple[MusicNote, ...] = ())
```

`measure_number >= 1`；`notes` 是**在该小节内起始**的音符（跨小节音符由
`notes_by_measure` 拒绝，第一阶段不允许跨小节延音）。

### Section

```python
Section(name: str, start_bar: int, end_bar: int)
```

`start_bar >= 1` 且 `end_bar >= start_bar`；`validate()` 要求段落从第 1 小节开始、
无空档、恰好覆盖全曲。

### TempoMark / TimeSignature

```python
TempoMark(beat: float, bpm: float)
TimeSignature(numerator: int, denominator: int)   # denominator ∈ {1,2,4,8,16}
```

`TimeSignature.bar_beats = numerator * 4 / denominator`（4/4 → 4.0，6/8 → 3.0）。

### Track

```python
Track(index: int, name: str, program: int, hand: Hand, notes: tuple[MusicNote, ...])
```

`notes` 中每个音符的 `voice` 必须等于 `hand.voice`；`program` 为 General MIDI
音色编号（0 = Acoustic Grand Piano）。

### ArrangementConfig

```python
ArrangementConfig(pattern: str, intro_bars=4, body_bars=8, outro_bars=4,
                  right_hand_octave=4, left_hand_octave=3,
                  final_bass_octave=2, velocity=80, program=0)
```

- `pattern ∈ {"block", "arpeggio", "bass_chord"}`。
- 三个段落小节数可以有一个为 0，但不能全为 0。

### SongScore

```python
SongScore(song_id, title, key, tempo, time_signature, tempo_map,
          measures, sections, chords, tracks, arrangement, metadata={})
```

派生属性：

- `total_bars` = 小节数。
- `total_beats` = 最后一小节 `start_beat + duration`。
- `notes` = 所有轨道音符的扁平列表。
- `bar_beats` = 拍号换算后的小节拍数。
- `beat_to_seconds(beat)`：按 `tempo_map` 分段积分，得到秒数。
- `duration_seconds`：全曲理论时长。

## 4. `validate()` 校验内容

1. `tempo > 0`，`tempo_map` 非空、首个标记在 0 拍且 BPM 与 `tempo` 一致、
   拍位严格递增。
2. 至少一个小节；小节编号从 1 连续，`start_beat` 与 `duration` 符合拍号。
3. 段落连续覆盖全曲（允许无段落）。
4. `measures` 与 `tracks` 描述的音符集合完全一致。
5. 各轨道声部互不重复。
6. 同一轨道内同音高不得在上一音结束前重新触发（防止 MIDI 粘连）。
7. 和弦结束位置不得超出全曲。

## 5. 辅助函数

- `notes_by_measure(notes, bar_beats, total_bars)`：把音符按绝对拍位分桶成
  `Measure` 元组；音符越界或跨小节时抛 `ValueError`。
- `parse_progression(progression)`：去空格、去空项，返回非空和弦符号元组。

## 6. 与后续阶段的衔接

- 第二阶段 `score_parser.py` 输出 `SongScore`，不得另建音符结构。
- 第三阶段和弦推断写入 `SongScore.chords`，人工修正也修改该字段。
- 第四阶段段落控制使用 `Section` 的包含式小节边界和 `tempo_map`。
- 前端展示与播放使用同一份 `SongScore` 的 JSON 序列化结果。
