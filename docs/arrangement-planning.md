# 编排分析计划（Phase A）

## 状态

Phase A 已实现，属于“只分析、不改变音频”的一层。它把已识别的 `SongScore`
（简谱或 MusicXML）展开成可检查的 `ArrangementPlan`：乐句、和弦级数/功能、终止式、
张力、旋律统计，以及建议的横向/纵向织体密度。

Phase B 的首个产品化实现是 `--pattern texture`：它读取这份计划，保留旋律并
按乐句切换左手织体；默认的 `block`/`arpeggio`/`bass_chord` 仍不读取计划。
详见 [`docs/texture-arrangement.md`](texture-arrangement.md)；Phase C 的表情与段落见
[`docs/phase-c-expression.md`](phase-c-expression.md)。

## 命令

```bash
conda activate midi

# 简谱：识别 + 谱面和弦网格 + 4 小节乐句分析，只打印计划
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg --plan

# 机器可读输出（便于前端或后续渲染层消费）
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg --plan --json \
  > storage/worktmp/arrangement_plan.json

# MusicXML：可指定乐句长度；不会写 MIDI/WAV
python -m backend.cli.main \
  --musicxml backend/tests/fixtures/musicxml/c_major_basic.musicxml \
  --plan --phrase-bars 2 --json
```

`--plan` 目前只接受 `--jianpu` 或 `--musicxml`；与 `--pattern`、`--intro-bars` 等
生成参数互不影响。

## 输出结构

`backend/models/arrangement_plan.py`：

| 对象 | 关键字段 | 说明 |
| --- | --- | --- |
| `ArrangementPlan` | `song_id, title, key, mode, tempo, time_signature, bar_beats, total_bars, phrase_bars, phrases, warnings` | 全曲计划 |
| `PhrasePlan` | `index, section, start_bar, end_bar, start_beat, end_beat, chords, cadence, cadence_bar, tension, melody_peak, melody_peak_name, melody_final, melody_density, suggested_hd, suggested_vd, suggested_texture, notes` | 一个乐句 |
| `AnalyzedChord` | `symbol, roman, function, root_pc, quality, bass_pc, inversion, degree, start_beat, duration, tension` | 一个和弦窗口 |

`as_dict()` 可直接 `json.dumps`，不包含 dataclass 对象。

## 分析规则

### 和弦来源

1. 显式传入的 `ChordAnalysis`（人工编辑后的分析）；
2. `SongScore.chords`（简谱的谱面网格、MusicXML 的标注和弦）；
3. 都没有时调用 `analyze_chords(score)` 按旋律推断。

因此简谱会优先使用谱面上方的印刷和弦；漏识别小节仍保留 `source="inferred"` 的兜底，
并在计划 `warnings` 中带出识别警告。

### 乐句与段落

- 目前按固定 `phrase_bars`（默认 4）切分；最后一组可以不足 4 小节，并给出 warning。
- `section` 取与该乐句重叠的 `SongScore.sections` 名称；没有段落信息时为 `body`。
- 后续 Phase B 会加入基于终止式/重复的自动乐句边界，而不是只按固定小节数切。

### 级数与功能

- 以 `score.tonal_center or score.key` 为主音，支持大调/自然小调/和声小调音阶。
- 罗马数字：大小写表示和弦品质，前缀 `b/#` 表示借用的变化音级；转位写成
  `6`、`64`、`7`、`65`、`43`、`42`。
- 非和弦低音写成斜线，例如 `E/A → V/A`、`A/C# → I6`、`E/G# → V6`。
- 功能按级数粗分：`I/iii/vi → T`，`ii/IV → S`，`V/vii° → D`。

### 终止式

| 标签 | 判定（简化） |
| --- | --- |
| `PAC` | 末和弦为主和弦、前一个为属和弦、旋律末音落在主音、低音为根音 |
| `IAC` | 末和弦为主和弦、前一个为属和弦，但旋律/低音不完全满足 PAC |
| `plagal` | 前一个为下属和弦、末和弦为主和弦 |
| `HC` | 末和弦为属和弦 |
| `deceptive` | 属和弦后接六级 |
| `tonic` | 末和弦为主和弦、但不是上述进行 |
| `none` | 其他情况；计划会附注“未检测到终止式” |

这些是便于复核的启发式标签，不宣称是唯一的乐理答案；转位、经过音、挂留音都可能让
标签与教材分析不同。

### 张力与密度

- 单和弦张力：品质基础值 + 非调内根音 + 转位 + 非和弦低音 + 过短时值，裁剪到 `0..1`。
- 乐句张力：`0.65 × 和弦均值 + 0.2 × 旋律非和弦音比例 + 0.1 × 音区 + 和声节奏项`。
- 横向密度 `suggested_hd`（0.5–3.0）：以 `sin(pi*(i-0.5)/n)` 的拱形为基础，加入张力，
  旋律过密时略微降低；最后一组 ×0.7。
- 纵向密度 `suggested_vd`（1–4）：`hd ≥ 1.5 → 3`，`hd ≥ 2.2` 或张力 ≥ 0.55 → `4`。
- 织体标签：`hymn` / `ballad_arpeggio` / `pop_wide` / `outro_sustain`。
  它们只是 Phase B 的输入建议，当前不会改变实际伴奏。

### 旋律统计

- `melody_peak` / `melody_peak_name`：乐句内最高音。
- `melody_final`：乐句最后一个音的拼写。
- `melody_density`：每拍音符数。
- 旋律非和弦音比例参与张力计算，但不会被判为错误。

## 参考曲结果（42 小节简谱）

4 小节乐句，共 11 组；谱面 43 个和弦窗口（第 14 小节 `C#m` + `F#m` 各 2 拍）。
开头为 `I → V/A → IV64 → iv64`，最后两小节 `V → I`，判定 `PAC`；建议密度从
`hd 1.1 / vd 2` 的 `hymn` 逐步到 `hd 2.0 / vd 3`，尾句回到 `hd 1.0 / vd 2` 的
`outro_sustain`。

## 测试

```bash
python -m pytest backend/tests/test_arrangement_plan.py backend/tests/test_cli.py -q
JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py -q
```

覆盖：罗马数字/功能、斜线和弦 `V/A`、PAC/IAC/HC、密度拱形与 JSON 序列化、
MusicXML 推断和弦、空谱拒绝、CLI `--plan`，以及参考简谱的 42 小节/11 乐句/PAC 断言。

## 已知限制

- 乐句边界目前是固定小节数，不识别重复、弱起、扩展乐句。
- 终止式/张力是启发式，离调、经过和弦、挂留音可能被标成非终止或较高张力。
- 情感/表情还不是独立模型；Phase A 只提供张力、密度和织体标签作为后续
  `ExpressionPlan` 的输入。
- `--plan` 尚无 API/Web 面板；目前通过 CLI 和 JSON 消费。
