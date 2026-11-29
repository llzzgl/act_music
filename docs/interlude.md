# 间奏段（interlude）

## 目标

在主体重复结束、尾奏开始之前插入一段纯器乐间奏，避免每次重复后直接进入尾奏。

## 当前实现

- API/CLI/工作台新增 `interlude_bars`，默认 `0`。
- 只对基础伴奏型 `block` / `arpeggio` / `bass_chord` 生效；`texture` 暂不支持，会明确报错。
- 间奏使用通用 I–IV–V–I 和声模板，按真实 `ScoreTimeline` 小节时长生成，不复制主旋律。
- 段落顺序：`intro` → `body`（可重复）→ `interlude` → `outro`。
- `ArrangementConfig.interlude_bars` 记录配置；编曲摘要回显。
- `global_density` 对间奏回退为默认密度，暂不单独计算。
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
- `test_texture_rejects_interlude_until_it_is_implemented`：texture 明确拒绝。

## 限制

- 间奏不是由源谱动机发展而来，只是通用和声模板。
- 不支持间奏使用源谱材料、转调、渐强或独立织体。
- `texture` 需要后续扩展后才能支持间奏。
