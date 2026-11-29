# Phase C：表情层、旋律引导与演奏段落

Phase C 在 `texture` 织体之上增加三件事：**表情计划**、**可选的旋律引导**、
**用户标注的演奏段落**。它仍是确定性规则，不训练模型，也不改变默认的
`block` / `arpeggio` / `bass_chord` 行为。

## 1. 表情计划（expression plan）

`backend/music/expression.py` 从 `ArrangementPlan` 为每个乐句生成
`PhraseExpression`：

| 字段 | 含义 |
| --- | --- |
| `dynamic` | 0–1 的相对力度；随乐句拱形、张力、终止式变化 |
| `articulation` | `legato` / `normal` / `staccato` |
| `pedal` | 是否在本乐句使用延音踏板 |
| `fill` | 终止前的短加花：`arpeggio` / `scale` / `none` |
| `fill_beats` | 加花长度，最多 1.5 拍 |

规则要点：

- 力度 `clamp(0.43 + 0.30*arch + 0.28*tension)`；PAC 略抬、全曲最后乐句收一点。
- 短促的 `hymn` 织体用断奏；高张力半终止/阻碍终止保持正常；其余连奏。
- `pop_wide` 或张力很高时关踏板，避免低音区糊成一片。
- 终止式（HC/IAC/PAC）前若右手有空隙，插入短琶音或音阶加花；最后乐句不追加。

渲染时：

- 右手旋律力度围绕 `dynamic_velocity(94, dynamic)`，保留原有重音。
- 左手伴奏力度按 `0.82 + 0.3*dynamic` 缩放，保持旋律突出。
- 踏板写成 MIDI CC64（`control=64`，`0` 关 / `127` 开），存放在
  `Track.control_changes`，`score_codec` 会持久化，`inspect_midi` 会回读。

## 2. 旋律引导模式

`ArrangementConfig.melody_mode`：

- `throughout`（默认）：所有识别旋律都放在右手，等同 M6.6 的 texture 行为。
- `guide`：只在以下位置放旋律，其余小节由右手和弦/琶音织体填充：
  - 每个乐句开头；
  - 终止式所在小节；
  - 用户标注段落的头两个小节。

`guide` 的目标是“提示旋律但不从头到尾抢戏”。右手织体沿用乐句的
`hymn` / `ballad_arpeggio` / `pop_wide` / `outro_sustain`，音区低于旋律。
不同音高的相邻旋律音仍做 0.04 拍 legato 重叠；同音高不合并（延音线已在
识别阶段处理）。

## 3. 演奏段落（playback segments）

用户段落和 `SongScore.sections` 是两种东西：

- `sections` 是分析/伴奏结构，必须连续覆盖全曲，供 OSMD 和伴奏段落使用。
- `segments` 是用户标注的“可跳转入口”，允许弱起、允许重叠、不要求覆盖全曲。

存储位置：`SongScore.metadata["segments"]`，每个条目：

```json
{
  "name": "副歌",
  "start_bar": 17,
  "start_offset_beats": 2,
  "end_bar": 24,
  "transition_bars": 1,
  "start_beat": 64.0,
  "end_beat": 96.0,
  "play_from_beat": 60.0
}
```

- `start_offset_beats` 是段落在起始小节内的弱起拍位，
  `0 <= offset < 起始小节实际时长`；弱起/变拍按 `ScoreTimeline` 解析。
- `transition_bars` 为 0–2；用于从暂停状态试听时提前进入。现场接段不再整体提前：
  有弱起时在当前小节同一拍位接弱起，来不及则顺延到下一小节，目标强拍落在小节线。
- `start_beat` / `end_beat` / `play_from_beat` 由服务端计算，前端只读，均使用
  **识别谱面坐标**；成品含前奏时，播放器按 `config.intro_bars` 加偏移后再定位。
- `PUT /songs/{id}/segments` 只更新独立的 `playback_segments`，不创建 score
  revision，也不使旧伴奏 stale；修改乐谱后段落仍可复用。

工作台：

- “演奏段落标注”面板可填名称、起始小节、弱起拍位、结束小节、过渡小节，添加/删除；
- 播放器顶部出现段落按钮；播放中点击按“下一拍位”现场接段，有弱起则在当前小节
  对应拍位接，接不上则顺延一小节；暂停时从 `play_from_beat` 试听。
- 若当前正在播放，会重新调度；暂停时只移动播放头。

## 4. CLI / API

CLI 新增：

```bash
python -m backend.cli.main --jianpu song.jpg \
  --pattern texture --melody-mode guide \
  --body-repeats 2 --json

# 关闭力度/踏板/加花，回到 M6.6 的固定力度
python -m backend.cli.main --jianpu song.jpg --pattern texture --no-expression --json
```

API：

- `POST /songs/{id}/arrangements` 支持 `"expression": true|false` 和
  `"melody_mode": "throughout"|"guide"`。
- `GET /songs/{id}/segments`、`PUT /songs/{id}/segments`，请求体
  `{"segments": [{name, start_bar, end_bar, start_offset_beats, transition_bars}]}`。
- 伴奏返回的 `score` 同时带有 `segments`、`expression`、`melody_mode`。

## 5. 参考结果

参考简谱（A 大调、42 小节、2 遍主体、4 小节前奏/尾奏）以
`--pattern texture --melody-mode guide` 生成：

- 92 小节，943 个音符；
- 右手 434（118 旋律 + 316 引导织体），左手 509；
- 189 个 CC64 踏板事件；
- MIDI 275.984 s，WAV 278.763 s、44.1 kHz 立体声、峰值 0.890、RMS 0.0881、
  削波 0。

## 6. 限制

- 表情是乐句级规则，不是演奏家模型；没有 rubato、渐快/渐慢或真实踏板半踏。
- `guide` 的插入点是规则（乐句头、终止、段落头），不分析歌词/换气。
- 段落跳转以拍位为准，不处理跨段落的延音音符截断；播放器会在跳转时释放所有
  正在发声的音符。
- 段落的 `PUT` 会新增修订；如果只想改标注、不想让伴奏变 stale，后续可拆成
  独立的 annotations 表。
