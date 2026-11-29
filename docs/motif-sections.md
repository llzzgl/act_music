# 动机前奏与尾奏

## 目标

`texture` 伴奏型默认只在前奏/尾奏铺和弦。开启动机引用后，前奏与尾奏会引用源谱旋律的短动机，让整首伴奏以歌曲自己的材料开始和结束，而不是套用通用终止式。

## 行为

- `motif_sections=False`（默认）：行为与之前完全一致。
- `motif_sections=True`：
  - 前奏：取源谱开头 `min(2, intro_bars)` 个小节，平移到成品第 1 小节。
  - 尾奏：取源谱结尾 `min(2, outro_bars)` 个小节，对齐到成品结尾。
  - 尾奏最后一个音会移到最近的同名主音，保证终止稳定。
  - 动机只写入右手旋律轨，左手仍使用原有的前奏/尾奏织体。
- 动机音符被裁剪到前奏/尾奏边界内，不会侵入主体。

## 接口

API：

```json
POST /api/v1/songs/{id}/arrangements
{"pattern":"texture","motif_sections":true,"...":"..."}
```

CLI：

```bash
python -m backend.cli.main --jianpu score.jpg --pattern texture --motif-sections
```

工作台：伴奏型选择 `旋律引导 + 乐句织体` 后勾选“动机前奏/尾奏”。

## 响应

编曲摘要中的 `metadata["texture"]` 增加：

- `motif_notes`：动机音符数
- `motif_sections`：是否启用

全局 `metadata` 也记录 `motif_sections`。

## 测试

- `test_texture_motif_quotes_source_in_intro_and_outro`：`c_major_basic.musicxml`，2 小节前奏 + 2 小节尾奏，引用 16 个动机音符；尾音为主音；`SongScore.validate()` 通过。
- 默认关闭时，原有 texture 测试的音符数/旋律数保持不变。

## 限制

- 只支持 `texture` 模式；基础 block/arpeggio/bass_chord 没有右手旋律轨。
- 动机长度固定最多 2 小节，不做动机发展与模进。
- 尚未支持间奏（interlude）和按段落选择不同动机。

## 间奏材料选择

`select_interlude_phrase(plan, interlude_bars=...)` 从源谱乐句中选择间奏材料：

- 排除最后一个（尾奏）乐句；
- 优先张力高、旋律密度高的乐句；
- 最多取 2 小节，且不超过间奏长度；
- 找不到可用乐句时回退到源谱结尾。

`TextureArrangement.interlude_source` / `metadata["texture"]["interlude_source"]` 记录
`start_bar`、`bars`、`reason`、`phrase_index`、`tension`，便于 UI/日志解释。

## 动机展开

`develop_motif(notes, max_end=..., sequence_semitones=3)` 在间奏剩余空间内把选定动机
按原样重复并逐次移调，形成上行/下行模进；越过 `max_end` 的音符会裁剪，放不下则跳过。

`texture` 的 `interlude_development` 可选 `quote`（默认，原样引用）或 `sequence`（模进），
记录在 `interlude_source["development"]`。当前仅在内部 API 暴露，未加入工作台控件。


## 模进音程

- `sequence_interval(key_signature)`：大调 +4 半音、小调 +3 半音，保证移调后仍落在调内三度。
- 间奏 `interlude_development="sequence"` 未显式指定时使用该音程；不可解析调性回退 +3。
