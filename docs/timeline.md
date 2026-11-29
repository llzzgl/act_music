# 统一时间轴（ScoreTimeline）

## 目标

播放、接段、歌词对齐和 WAV 跳转必须共享同一套「小节号 ↔ 绝对拍位 ↔ 秒」坐标，
不能再假设每小节都是 `time_signature.bar_beats` 拍、全曲只有一个 BPM。

本轮已把编曲器接到同一时间轴：introduction/body/outro、body repeat 和事件复制
都基于 `ScoreTimeline` 的真实小节窗口，不再使用固定 `bar_beats` 计算小节数。

## 后端

`backend/music/timeline.py` 提供：

```python
BarPosition(bar, start_beat, duration, time_signature,
            is_pickup=False, source_measure_number=None)
ScoreTimeline.from_score(score)
```

`ScoreTimeline` 直接读取 `SongScore.measures` 的 `start_beat/duration`，因此：

- 弱起小节是第 1 小节且 `duration < time_signature.bar_beats`；
- 变拍、不规则小节只要 `measures` 连续且首尾相接就能表示；
- `tempo_map` 使用 `TempoMap` 的多段速度，而不是单个 `tempo`。

主要方法：

| 方法 | 说明 |
| --- | --- |
| `bar_to_beat(bar, beat_in_bar=0)` | 1-based 小节号转绝对拍位 |
| `beat_to_bar(beat)` | 绝对拍位转 `(bar, beat_in_bar)`；小节线归下一小节 |
| `bar_at_beat(beat)` | 返回所在 `BarPosition` |
| `bar_to_seconds` / `beat_to_seconds` | 按多段 tempo 积分 |
| `seconds_to_beat` / `seconds_to_bar` | 反向换算，用于 WAV 当前时间 |
| `as_dict()` | 返回 `bars[]`、`tempo_map`、`time_signature_events` 等 DTO |

`SongScore` 增加 `timeline()`、`bar_to_beat()`、`beat_to_bar()`、
`seconds_to_beat()`、`seconds_to_bar()` 便捷方法。

`GET /songs/{id}/arrangements` / `POST .../arrangements` 的 `score` 摘要现在包含
`timeline` DTO。旧安排没有该字段，前端会退回 `uniformTimeline()` 兼容。

## 前端

`frontend/src/timeline.ts` 是唯一的换算入口：

- `timelineFromPayload(raw, fallback)`：有后端 DTO 时使用它，否则用旧摘要构造
  等长小节时间轴；
- `barToBeat`、`beatToBar`、`beatToSeconds`、`secondsToBeat`、`barToSeconds`；
- `scaleTimeline(timeline, factor)`：仅用于 Tone.js 合成器的全局变速，不改变
  小节/拍位，只缩放 tempo。

`Playback.tsx` 已不再用 `(bar - 1) * barBeats`、`beat * 60 / bpm` 或
`audio.currentTime * bpm / 60`。WAV 当前拍位由 `secondsToBeat(timeline, currentTime)`
得到；MIDI 调度用 `beatToSeconds` 计算音符开始/结束；接段、循环、歌词句尾、
跳转都走同一时间轴。

WAV 源不使用 `scaleTimeline`，因为 FluidSynth 导出的音频已经固化了速度；
Tone.js 合成器仍允许变速，所以只对合成分支缩放 tempo。

## 测试

`backend/tests/test_timeline.py` 覆盖：

- 等长小节和 barline 归属；
- 弱起小节；
- 4/4 → 3/4 变拍；
- 多段 tempo 往返；
- `SongScore` 便捷方法；
- DTO 可 JSON 序列化。

`backend/tests/test_api_m5_chords.py` 额外断言 arrangement 摘要带 `timeline`、
小节起点和 `total_beats`。

## 编曲器接入（P0-2）

- `build_score_from_analysis` 不再拒绝弱起、不规则小节或多拍号；小节表来自
  `parsed.timeline()`，intro/body repeat/outro 都按真实小节时长拼接。
- body repeat 会复制源曲的 tempo/key/time 事件到每个重复段；`tempo_changes.musicxml`
  两次 body repeat 的时长为 36.0 s（修复前为 38.0 s）。
- `Measure.duration`、`Measure.time_signature` 与 `ScoreTimeline.bars` 一致；
  `SongScore.timeline()` 可直接回读。
- `texture` 模式仍要求全曲等长小节（旋律/乐句织体按固定小节索引），非均匀谱请用
  `block` / `arpeggio` / `bass_chord`。

## 限制

- `segment_service` 已改用 `ScoreTimeline` 的真实小节窗口计算
  `start_beat/end_beat/play_from_beat`，段落保存在独立 `playback_segments` 表，
  不随 score revision 变化。
- MIDI 合成器的变速是「整体 tempo 缩放」，不是逐段 tempo 编辑。
- `texture` 对非均匀小节的完整支持留到 P1 编曲层。
