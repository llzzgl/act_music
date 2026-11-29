# 统一音乐数据模型 `SongScore`（v2）

所有模块只使用 `backend/models/song_score.py` 中的数据结构。任何涉及音高、绝对拍位、
时值、小节编号、声部、Tie、调号 / 拍号 / 速度事件的修改，都必须先改这个文件，并同步
调整测试与文档。

第二阶段把模型从「以小节为中心」调整为「以整首歌曲的绝对时间轴为中心」：音符是全局
事件，小节只是时间轴上的查询窗口。

## 1. 全局约定

| 约定 | 取值 |
| --- | --- |
| 音高 | MIDI pitch number，0–127，C4 = 60 |
| 时间单位 | 四分音符（quarter note）；4/4 拍一小节 = 4.0 |
| `start_beat` | 从全曲起点算起的绝对拍位 |
| `duration` | 时值，单位四分音符；可以跨越小节线 |
| 小节编号 | 内部编号从 1 开始且连续；原始编号另存 `source_measure_number` |
| 段落边界 | `start_bar` / `end_bar` 均为包含式 |
| 声部 | `voice` 0 = 右手，1 = 左手（`VOICE_RIGHT` / `VOICE_LEFT`） |
| 归属 | 每个音符带 `part_id` / `staff_id` / `voice_id` |
| 速度 | `tempo`（BPM）+ `tempo_map`（绝对拍位上的变化点） |
| 误差 | 浮点比较统一使用 `EPS = 1e-6` |

## 2. 结构

```
SongScore
├── song_id, title
├── key                    调性名（如 "C major" / "A minor"）
├── tempo                  BPM
├── time_signature         TimeSignature(numerator, denominator)
├── tempo_map              tuple[TempoMark(beat, bpm)]
├── key_signature_events   tuple[KeySignatureEvent(beat, tonic, mode, fifths)]
├── time_signature_events  tuple[TimeSignatureEvent(beat, time_signature)]
├── measures               tuple[Measure]      # 时间轴窗口，不拥有音符
├── sections               tuple[Section]
├── chords                 tuple[Chord]
├── tracks                 tuple[Track]        # 伴奏/演奏视图
├── notes                  tuple[MusicNote]    # 全曲音符（解析结果）
├── rests                  tuple[Rest]
├── parts                  tuple[Part]
├── arrangement            ArrangementConfig
└── metadata               dict[str, Any]
```

`measures` 中的 `notes` 是「在该小节**起始**的音符」；一个音符可以持续到后面的小节，
但它只出现在起始小节里。`SongScore.notes` 是权威的全曲列表，`tracks` 是右手 / 左手
演奏视图，三者必须描述同一批音符，`validate()` 会校验。

## 3. 数据类

### TieState

```python
class TieState(str, Enum):
    NONE = "none"
    START = "start"
    CONTINUE = "continue"
    STOP = "stop"

    @classmethod
    def parse(cls, value: TieState | str) -> TieState: ...
```

### MusicNote（frozen）

```python
MusicNote(pitch: int, start_beat: float, duration: float,
          velocity: int = 80, voice: int = VOICE_RIGHT,
          part_id: str = "P1", staff_id: int = 1, voice_id: int = 1,
          tie: TieState = TieState.NONE)
```

- 校验：`0 <= pitch <= 127`、`start_beat >= 0`、`duration > 0`、`1 <= velocity <= 127`、
  `voice ∈ {0, 1}`、`staff_id >= 1`、`voice_id >= 1`；`tie` 接受字符串并转成 `TieState`。
- 派生属性：`end_beat`、`hand`。

### Rest

```python
Rest(start_beat: float, duration: float,
     part_id: str = "P1", staff_id: int = 1, voice_id: int = 1)
```

休止符不进入 `notes` / `tracks`，只用于保留乐谱节奏信息。

### Chord

```python
Chord(symbol: str, root_pc: int, quality: str,
      start_beat: float, duration: float, bass_pc: int | None = None)
```

`quality ∈ {maj, min, dim, aug, dom7, maj7, min7, m7b5}`；`bass_pc` 用于转位低音。

### Part

```python
Part(part_id: str, name: str, staff_ids: tuple[int, ...] = (1,))
```

钢琴大谱表解析为一个 `Part("P1", "Piano", (1, 2))`，而不是两个互不相关的声部。

### Measure

```python
Measure(measure_number: int, start_beat: float, duration: float,
        notes: tuple[MusicNote, ...] = (),
        source_measure_number: int | None = None,
        time_signature: TimeSignature | None = None)
```

- `measure_number` 是内部连续编号；`source_measure_number` 保留原始乐谱编号（弱起可为 0）。
- 小节的 `duration` 可以短于拍号长度（弱起），但不能超过；`validate()` 按
  `start_beat == 上一小节 end_beat` 校验连续性。

### TempoMark / TimeSignature

```python
TempoMark(beat: float, bpm: float)
TimeSignature(numerator: int, denominator: int)   # denominator ∈ {1,2,4,8,16}
```

`TimeSignature.bar_beats = numerator * 4 / denominator`（4/4 → 4.0，6/8 → 3.0）。

### KeySignatureEvent / TimeSignatureEvent

```python
KeySignatureEvent(beat: float, tonic: int, mode: str = "major", fifths: int = 0)
TimeSignatureEvent(beat: float, time_signature: TimeSignature)
```

- `tonic` 是音级 0–11；`mode ∈ {"major", "minor"}`。
- 事件不晚于歌曲结束，按拍位严格递增；第一个事件必须在 0 拍。

### Track

```python
Track(index: int, name: str, program: int, hand: Hand,
      notes: tuple[MusicNote, ...],
      control_changes: tuple[ControlChange, ...] = ())
```

`notes` 中每个音符的 `voice` 必须等于 `hand.voice`；`program` 为 General MIDI 音色
（0 = Acoustic Grand Piano）。`control_changes` 记录 MIDI CC 事件，Phase C 用
`controller=64` 表示延音踏板。

### ArrangementConfig

```python
ArrangementConfig(pattern: str, intro_bars=4, body_bars=8, outro_bars=4,
                  right_hand_octave=4, left_hand_octave=3,
                  final_bass_octave=2, velocity=80, program=0,
                  expression: bool = True,
                  melody_mode: str = "throughout",
                  emotion: str = "neutral")
```

- 伴奏型 `pattern ∈ {"block", "arpeggio", "bass_chord", "texture"}`；解析器输出的未编曲乐谱使用
  `"none"`，编曲函数会拒绝它。
- 三个段落小节数可以有一个为 0，但不能全为 0。
- `expression` 控制力度/踏板/终止加花；`melody_mode` 为 `throughout` 或 `guide`。
- `emotion` 为 `neutral|passionate|solemn|reverent|joyful`；它只影响推荐速度、织体密度/音区和表情，不改变和弦与旋律。
- `motif_sections` 是编曲调用参数（不是 `ArrangementConfig` 字段）：仅 `texture` 使用，前奏/尾奏引用源谱开头/结尾最多 2 小节，默认 false。

### ControlChange

```python
ControlChange(beat: float, controller: int, value: int)
```

`beat` 是绝对拍位，`controller`/`value` 为 0–127；当前用于 CC64 延音踏板。

### 用户演奏段落

用户段落存放在 `SongScore.metadata["segments"]`，不占用连续的 `sections`。
每项包含 `name`、`start_bar`、`start_offset_beats`、`end_bar`、`transition_bars`
以及服务端计算的 `start_beat` / `end_beat` / `play_from_beat`。详见
[`docs/phase-c-expression.md`](phase-c-expression.md)。

### 歌词参考

简谱识别的歌词 OCR 结果存放在 `SongScore.metadata["lyrics"]`，每项为
`{"bar": int, "text": str, "confidence": float, "line": int}`，`bar` 是全局 1-based 小节号，
`line` 是 OCR 系统行号（仅辅助定位，不代表歌词句边界）。
它只作为段落标注的参考，不参与 MIDI/WAV 生成，也不保证逐字准确；前端在
“演奏段落标注”面板和简谱视图中展示。

### SongScore

```python
SongScore(song_id, title, key, tempo, time_signature, tempo_map,
          measures, sections, chords, tracks, arrangement, metadata={},
          notes=(), rests=(), parts=(),
          key_signature_events=(), time_signature_events=(),
          key_signature=None, tonal_center=None)
```

`key_signature` 是乐谱实际写出的调号，`tonal_center` 是分析或人工确认的调性中心。
两者必须分开：只看调号无法区分 C 大调与 A 小调，解析器默认把两者都填成同一个标签，
第三阶段可以由分析或用户分别修改。

派生属性 / 方法：

- `total_bars` = 小节数；`total_beats` = 最后一小节结束拍位；`bar_beats`。
- `all_notes`：`notes` 非空时用 `notes`，否则用各轨道音符拼接（阶段一兼容）。
- `key_event`：第一个调号事件或 `None`。
- `beat_to_seconds(beat)`：按 `tempo_map` 分段积分。
- `duration_seconds`：全曲理论时长。
- `performance_notes(warnings=None)`：合并 Tie 链，返回真正需要发声的音符；传入
  `warnings` 列表时会追加断开的 START / STOP 诊断信息。
- `validate()`：见下一节。

## 4. `validate()` 校验内容

1. `tempo > 0`；`tempo_map` 非空、首个标记在 0 拍且 BPM 与 `tempo` 一致、拍位严格递增。
2. 至少一个小节；内部编号从 1 连续；`start_beat` 紧接上一小节结束；设置拍号时
   `duration` 不得超过该拍号长度；`source_measure_number >= 0`。
3. 段落连续覆盖全曲（允许无段落）。
4. `measures` 中音符的多重集与 `notes` 完全一致（比较 voice / pitch / start / duration /
   part / staff / voice_id / tie）；每个音符起始拍不得越过全曲结束。
5. `tracks` 非空时，轨道音符与 `notes` 完全一致，且各轨道声部互不重复；同一轨道内
   同音高不得在上一音结束前重新触发。
6. 和弦、休止符不得超出全曲；调号 / 拍号事件从 0 拍开始且严格递增；`part_id` 唯一。

## 5. Tie 合并规则

`performance_notes()` 按 `(part_id, staff_id, voice_id, pitch)` 分组，在以下条件同时
满足时把当前音符延长到下一个音符：

- `abs(next.start_beat - current.end_beat) <= EPS`；
- `next.tie ∈ {CONTINUE, STOP}`。

最后一个音符的 tie 变为 `NONE`；没有匹配 `STOP` 的 `START` 保持原样，解析器会记录
warning，不会静默丢弃。

## 6. 辅助函数

- `measure_at_beat(measures, beat)`：返回包含该拍位的小节。
- `with_measure_notes(measures, notes)`：按音符起始拍重新分桶，允许跨小节音符。
- `notes_by_measure(notes, bar_beats, total_bars)`：兼容阶段一的等长小节分桶，
  内部委托给 `with_measure_notes`。
- `parse_progression(progression)`：去空格、去空项，返回非空和弦符号元组。

## 7. 和弦分析结构（`backend/models/chord_event.py`）

```python
ChordCandidate(root_pc, quality, score, bass_pc=None, inversion=0, symbol="")
ChordEvent(root_pc, quality, start_beat, duration, bass_pc=None, inversion=0,
           symbol="", candidates=(), confidence=None,
           source=ChordSource.INFERRED, is_locked=False)
KeySegment(start_beat, duration, tonic, mode, score=0.0)
ChordAnalysis(key_signature, tonal_center, events, warnings=(), key_segments=())
ArrangementVersion(version, chords_digest, midi_path, wav_path=None, created_at="")
```

- `ChordSource ∈ {inferred, musicxml, printed, manual}`；`printed` 表示简谱谱面上 OCR 的
  和弦，`manual_edited(**changes)` 会把 `source` 置为 `manual` 并锁定，自动分析不得覆盖锁定事件。
- `candidates` 是 Top-K 候选，`score` 是启发式评分；`confidence` 是 0–1 的 margin 映射，
  不是后验概率，界面只能显示为“置信度”。
- `ChordAnalysis.to_chords()` 产出编曲器使用的 `Chord`；`chord_digest(events)` 对
  规范化 JSON 做 SHA-256，`ArrangementVersion.is_stale(digest)` 判断旧 MIDI/WAV 是否过期。
- 候选包含三和弦与 `maj7`/`min7`/`dom7`/`m7b5`，以及 `sus2`/`sus4`/`aug`（和声小调 III+、vii°7 暂不支持）。
- 默认每个分析窗口一个 `ChordEvent`；服务层启用 `split_two_chord_bars=True` 时，块状双和弦小节会输出两个半小节事件。
- 和弦事件带 `bass_pc` / `inversion`；推断器在大调、自然小调、和声小调内评分，
  每个 root/quality 取低音证据支持的最佳转位，`symbol` 用斜杠形式（如 `C/E`）。
- 简谱识别可把按小节对齐的谱面和弦网格写入 `SongScore.metadata["chord_grid"]`，
  每项含 `symbol/root_pc/quality/bass_pc/inversion/source/confidence`，供和弦编辑器预填。
- `ChordAnalysis.digest` 等于 `chord_digest(events)`；`backend/music/chord_editing.py`
  提供 `manual_edit` / `set_inversion` / `lock_event` / `unlock_event` /
  `restore_auto` / `merge_preserving_locks` / `new_arrangement_version` /
  `stale_versions`。编辑后的 `ChordAnalysis` 可以直接交给
- `key_segments` 记录按小节检测到的调性分段（`KeySegment`），`modulations` 返回第一段之后的转调；
  `backend/music/key_analysis.py` 用自然音阶拟合 + 动态规划，转调需要连续两小节支撑，
  单小节借用和弦不会被误判为转调。
  `pipeline.build_score_from_analysis` 重新编曲；旧 `ArrangementVersion` 会因摘要变化而
  `is_stale()`。

## 8. 自动质量评价结构（`backend/evaluation/`）

```python
CheckStatus ∈ {pass, warn, fail, skip}
CheckResult(name, status, message, metrics={})
CheckSection(name, checks=())        # counts/failed/warned/status
MusicEvaluationReport(song_id, title, pattern, structure, midi, harmony,
                      arrangement, audio)
evaluate_song(score, *, midi_path=None, wav_path=None) -> MusicEvaluationReport
```

- 五个 section 分别由 `score_validator` / `midi_validator` / `harmony_validator` /
  `arrangement_validator` / `audio_validator` 产生。
- `FAIL` 只用于可证明的数据错误（未配对 Note On、时间轴断裂、静音/削波 WAV 等）；
  和声与编曲的合理性问题使用 `WARN`，提示人工复核，不直接判定对错。
- `manual_review_required` 是路由提示（存在任何 WARN/FAIL），不是质量结论。
- `as_dict()` 输出稳定 JSON：`summary{fail,warn,pass,skip,manual_review_required}`、
  `structure_checks` / `midi_checks` / `harmony_checks` / `arrangement_checks` /
  `audio_checks`、`warnings`、`manual_review_required`。
- 没有 MIDI/WAV 时对应 section 为 `skip`；validator 内部异常会转成
  `validator_error` FAIL，避免异常吞掉报告。

## 9. MusicXML 映射（`backend/music/musicxml_parser.py`）

| 音乐信息 | 来源 | SongScore 字段 |
| --- | --- | --- |
| 绝对拍位 | `element.getOffsetInHierarchy(score)` | `MusicNote.start_beat` |
| 时值 | `duration.quarterLength` | `MusicNote.duration` |
| 音高 | `note.pitch.midi` | `MusicNote.pitch` |
| 谱表 | PartStaff 的 `-StaffN` 后缀 | `staff_id` / `Part.staff_ids` |
| 声部 | `getContextByClass(stream.Voice)` | `voice_id` |
| Tie | `note.tie.type` | `MusicNote.tie` |
| 休止符 | `note.isRest` | `Rest` |
| 调号 | `KeySignature.sharps`（有 `<mode>` 时是 `Key`） | `KeySignatureEvent` |
| 拍号 | `meter.TimeSignature` | `TimeSignatureEvent` |
| 速度 | `tempo.MetronomeMark` | `TempoMark` |
| 弱起 / 原始编号 | `measure.number` | `source_measure_number` |

music21 的 `KeySignature.asKey()` 对小调并不可靠（会把 A 小调报成 C 大调），解析器
统一用 `(7 * fifths) % 12`（大调）与 `(7 * fifths + 9) % 12`（小调）计算主音。

## 10. 阶段衔接

- 第三阶段和弦分析写入 `ChordAnalysis` / `SongScore.chords`，人工修正修改
  `ChordEvent`（`source="manual"`、`is_locked=True`）后再编曲。
- 第四阶段段落控制使用 `Section` 的包含式边界和 `tempo_map`。
- 前端展示与播放使用同一份 `SongScore` 的 JSON 序列化结果。

## 11. 图片识别结果结构（`backend/omr/`）

```python
ScoreRecognitionResult(
    status,            # "ok" | "partial" | "failed"
    source_path,       # 原图 / PDF
    source_type,       # image | pdf
    engine,            # "audiveris"
    engine_version,    # 从 jar manifest 读取
    song_score,        # 解析成功时的 SongScore，可为 None
    mxl_path,          # Audiveris 输出的 MusicXML
    prepared_images,   # 预处理后的逐页 PNG
    output_files,      # .omr / 日志等全部产物
    warnings, errors,
    metadata,          # 各阶段耗时、命令、统计
    statistics,        # parts / staves / measures / notes / rests / duration_beats
    quality_report,    # 与参考对比的 6 项指标（可省略）
    manual_review_required,  # 由分级决定
    grade,             # "A" | "B" | "C" | "D"
)

RecognitionQuality(
    reference_notes, recognized_notes, matched,
    missing, extra,          # NoteDiff(pitch, start_beat, duration)
    onset_matches, duration_matches,
    key_reference, key_recognized,
    time_signature_reference, time_signature_recognized,
)

RecognitionAssessment(
    grade,                   # A 高置信 / B 需复核 / C 先校正 / D 重新上传
    manual_review_required,  # grade != "A"
    checks,                  # CheckResult 列表，进入 MusicEvaluationReport.recognition
    quality_report,          # 写入 ScoreRecognitionResult 的紧凑指标
    messages,
)
```

- `status` 只在 OMR 无输出、解析失败或存在错误时为 `failed`；有警告（缺调号/缺速度、
  忽略装饰音、未匹配 Tie）时为 `partial`，便于调用方区分“可用但有风险”。
- `RecognitionQuality` 的 `note_recall` / `onset_accuracy` / `duration_accuracy`
  用于对比与分级；它们决定 `manual_review_required`，但不会自动改写乐谱。
- `assess_recognition` 的检查项：`recognition_status`、`note_evidence`、
  `structural_validity`、`part_coverage`、`note_recall`、`note_precision`、
  `onset_accuracy`、`duration_accuracy`、`key_signature`、`time_signature`。
  任一 FAIL → C（无乐谱为 D），任一 WARN → B，全部通过 → A。
- 识别结果不改变 `SongScore` 的既有约定：仍然使用绝对拍位、MIDI 音高、
  `part_id` / `staff_id` / `voice_id` / `tie`。


## 编排分析计划（M6.4）

`backend/models/arrangement_plan.py` 定义只读的分析层：

- `AnalyzedChord`：显示符号、罗马数字、功能（T/S/D/?）、根音/低音、转位、级数、拍位、张力。
- `PhrasePlan`：乐句范围、段落、和弦窗口、终止式、张力、旋律峰值/末音/密度、
  建议 HD/VD 与织体标签。
- `ArrangementPlan`：全曲元数据、乐句元组与警告；`as_dict()` 可直接 JSON 序列化。

它不进入 `SongScore` 的权威字段，也**不**改变 `SongScore.notes`、`chords` 或
`arrangement`；Phase B 才把计划翻译成实际音符。

## 时间轴 DTO（M6.15）

`ScoreTimeline.from_score(score)` 生成只读时间轴，arrangement 摘要以 `timeline`
字段返回：

```json
{
  "bars": [{"bar": 1, "start_beat": 0, "duration": 4, "end_beat": 4,
            "numerator": 3, "denominator": 4, "time_signature": "3/4",
            "bar_beats": 3, "is_pickup": false}],
  "tempo_map": [{"beat": 0, "bpm": 96}],
  "time_signature_events": [{"beat": 0, "numerator": 3, "denominator": 4}],
  "total_beats": 4,
  "duration_seconds": 2.5,
  "warnings": []
}
```

- `bar` 从 1 开始，`start_beat`/`duration` 来自 `Measure`，不是
  `time_signature.bar_beats`。
- 第 1 小节 `duration < bar_beats` 视为弱起（`is_pickup: true`）。
- 前端 `frontend/src/timeline.ts` 只消费该 DTO；旧安排无 `timeline` 时才用
  `uniformTimeline()`。
- 段落标注仍存识别谱面的 1-based 小节号；播放器用 `introBars` 映射到成品小节。


## 编曲元数据

`SongScore.metadata["global_plan"]` 保存成品坐标的 `GlobalArrangementPlan`（sections/phrases/density_curve），不影响 `SongScore.sections` 的小节级语义。
