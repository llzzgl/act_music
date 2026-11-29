# 全局编曲计划（GlobalArrangementPlan）

## 目标

`ArrangementPlan` 描述的是**源谱面**的乐句；实际成品会加前奏、重复主体、加尾奏。两者坐标不同，后续的力度、织体、接段和 UI 预览都需要一份“成品坐标”的全局计划。`GlobalArrangementPlan` 就是这层结构。

## 结构

```python
GlobalSection(
    name, kind, start_bar, end_bar, start_beat, end_beat,
    density, texture, phrase_indices
)
GlobalPhrase(
    index, section, source_phrase, start_bar, end_bar,
    start_beat, end_beat, density, texture, cadence
)
GlobalArrangementPlan(
    song_id, title, key, mode, tempo, total_bars, total_beats,
    bar_beats, pattern, emotion, melody_mode,
    sections, phrases, warnings
)
```

- `sections` 连续覆盖成品全部小节，名称与 `SongScore.sections` 一致：`intro`、`body`、`body_2`…、`outro`。
- `phrases` 由源谱面的 `ArrangementPlan.phrases` 映射到成品坐标；主体重复会生成多组乐句。
- `density_curve()` 给出各段密度，供 UI/调试/后续织体生成使用。
- 计划序列化在 `SongScore.metadata["global_plan"]`，并通过编曲摘要 `score.global_plan` 暴露给前端。

## 构建

`build_global_plan(source, phrase_plan, *, intro_bars, body_repeats, outro_bars, pattern, emotion, melody_mode)`

- 用 `ScoreTimeline` 的真实小节时长累加，而不是 `(bar-1)*bar_beats`。
- 前奏取源谱开头，尾奏取源谱结尾；主体重复按源谱整段复制。
- 每个成品的源小节映射回源谱乐句，得到 `GlobalPhrase`。

## 力度弧线

`apply_global_dynamics(notes, plan)` 对基础 pattern（block / arpeggio / bass_chord）做轻度、可解释的力度整形：

- 前奏最高 `0.82`；
- 尾奏最高 `0.80`；
- 主体乐句按密度 `0.84 + 0.06 * density / 3`；
- 其他情况 `0.90`。

这只改变力度，不改变音高、节奏或音符数量。`texture` 已有自己的 `ExpressionPlan`，不重复应用。

## 当前边界

- 没有 motif 发展；前奏/尾奏仍是“复制歌曲首尾”或通用终止式。
- 主体重复的力度曲线目前是平的；真正的全曲能量弧线（主歌→副歌→尾奏）还需要段落标记/歌词结构输入。
- 基础 pattern 只接入了全局力度；织体密度、声部数量、旋律协调仍主要在 `texture` 中实现。
- 全局计划是“成品坐标”的只读计划，不直接编辑；段落标注仍走 `playback_segments`。

## 工作台展示

生成伴奏后，“和弦与伴奏”面板显示编曲计划：段落、成品小节范围、密度和织体，
并显示 pattern、BPM、段落数与乐句数；生成新伴奏后还会列出各乐句的起止小节、终止式与张力。数据直接来自 `ArrangementOut.score.global_plan`，
没有额外请求；旧伴奏若没有该字段则自动隐藏。
