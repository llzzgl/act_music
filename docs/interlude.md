# 间奏段（interlude）

## 目标

在主体重复结束、尾奏开始之前插入一段纯器乐间奏，避免每次重复后直接进入尾奏。

## 当前实现

- API/CLI/工作台新增 `interlude_bars`，默认 `0`。
- 基础伴奏型使用通用和声模板；`texture` 额外引用源谱结尾最多 2 小节动机作为右手间奏材料，左手保持持续伴奏。
- 间奏使用通用 I–IV–V–I 和声模板，按真实 `ScoreTimeline` 小节时长生成，不复制主旋律。
- 段落顺序：`intro` → `body`（可重复）→ `interlude` → `outro`。
- `ArrangementConfig.interlude_bars` 记录配置；编曲摘要回显。
- `GlobalArrangementPlan` 将间奏作为独立 `interlude` 段，密度 `1.2`；`global_density` 对间奏使用 0.88 力度系数。
- 间奏段的速度/调号/拍号使用主体末尾的事件。

## 接口

```json
POST /api/v1/songs/{id}/arrangements
{"pattern":"arpeggio","interlude_bars":2,"intro_bars":4,"outro_bars":4}
```

```bash
python -m backend.cli.main --jianpu score.jpg --pattern arpeggio --interlude-bars 2
```

工作台“间奏”输入框。

## 测试

- `test_interlude_bars_are_inserted_before_the_outro`：段落顺序与小节编号，validate 通过。
- `test_texture_supports_an_instrumental_interlude`：texture 间奏段落与 validate。

## 限制

- 基础 pattern 的间奏仍是通用和声模板；`texture` 只是引用源谱结尾动机，没有展开/转调。
- 不支持间奏使用源谱材料、转调、渐强或独立织体。
- `texture` 的间奏动机固定取源谱结尾，尚未按段落选择材料。
