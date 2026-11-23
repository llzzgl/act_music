# 情绪预设与速度建议（M6.8）

## 目标

同一份乐谱可以因为演唱场景不同而使用不同的速度和织体。M6.8 增加一层可选的“情绪预设”：

- 选择一个情绪，系统给出推荐速度；
- 情绪同时影响织体密度、右手音区/发音、踏板和力度；
- 用户显式填写的速度始终优先；留空时才使用情绪推荐速度；
- 情绪不改变识别出的旋律、和弦和曲式，只改变“怎么弹”。

## 预设

| 情绪 | 推荐速度 | 织体倾向 | 力度偏移 | 发音 | 踏板 |
| --- | ---: | --- | ---: | --- | --- |
| 中性 `neutral` | 乐谱速度 | 保持原计划 | 0 | 乐句决定 | 乐句决定 |
| 激情 `passionate` | 100 | 更宽、更密的 `pop_wide` | +0.10 | legato | 开 |
| 庄重 `solemn` | 72 | 柱式 `hymn` | +0.02 | normal | 开 |
| 肃穆 `reverent` | 60 | 更稀疏的 `hymn` | -0.12 | legato | 开 |
| 欢乐 `joyful` | 112 | 分解 `ballad_arpeggio` | +0.08 | staccato | 关 |

实现位于 `backend/music/emotion.py`。`apply_emotion(plan)` 会按预设的 `hd_offset` / `vd_offset` 调整每个乐句的建议密度和声部数，并限制在合法范围（HD 0.5–3.0，VD 1–4）。

## 速度优先级

```text
显式 tempo > 情绪推荐速度 > 乐谱/识别速度
```

- 命令行/API 传入 `tempo`：完全按用户速度，`tempo_source="explicit"`；
- 选择非中性情绪且 `tempo` 留空：使用推荐速度，`tempo_source="emotion"`；
- 中性情绪且 `tempo` 留空：使用乐谱速度，`tempo_source="source"`。

返回的 `config` / `score.metadata` 会带 `emotion`、`emotion_label`、`recommended_tempo`、`tempo_source`，前端据此显示“留空使用 60 BPM”。

## 与织体/表情的关系

- `pattern="texture"`：情绪参与 `ArrangementPlan` 的密度与纹理选择，并影响 `ExpressionPlan` 的力度、发音和踏板；`guide` 模式仍只在乐句/段落起点插入旋律。
- `pattern="block|arpeggio|bass_chord"`：仍使用通用伴奏型，但速度与整体力度会按情绪调整；不会凭空生成旋律或乐句织体。
- 踏板通过 MIDI CC64 写入左手轨；`joyful` 的 staccato 预设不写踏板。

## CLI

```bash
python -m backend.cli.main --jianpu score.jpg \
  --pattern texture --melody-mode guide --emotion reverent --no-render

# 显式速度覆盖推荐速度
python -m backend.cli.main --jianpu score.jpg \
  --pattern texture --emotion reverent --tempo 84
```

## API

`POST /api/v1/songs/{id}/arrangements` 的请求体：

```json
{
  "pattern": "texture",
  "melody_mode": "guide",
  "expression": true,
  "emotion": "reverent",
  "tempo": null
}
```

`emotion` 取值 `neutral|passionate|solemn|reverent|joyful`。`tempo=null` 表示使用推荐速度。

## 前端

编排面板新增“情绪”下拉框，选项显示推荐速度；速度输入框留空时显示“留空使用 60 BPM”。用户填写速度后，情绪只影响织体和表情，不再改变速度。

## 试听示例

参考简谱（92 小节）使用：

```bash
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern texture --melody-mode guide --emotion reverent \
  --midi-dir storage/worktmp/emotion-midi --wav-dir storage/worktmp/emotion-wav
```

输出 60 BPM、368 秒乐谱时间；MIDI 973 音符（406 右手 + 567 左手）、189 个 CC64；
WAV 370.743 s、44.1 kHz 立体声、峰值 0.890、RMS 0.0711、削波 0。
示例文件：`storage/audio/jianpu-980c1b9e2b-texture-reverent.wav`。

## 测试

```bash
pytest -q backend/tests/test_emotion.py
pytest -q backend/tests/test_cli.py::test_emotion_recommends_tempo_and_explicit_tempo_wins
```

覆盖：预设目录/推荐速度、密度偏移、表情差异、速度优先级、API 回显与显式速度覆盖。

## 限制

- 推荐速度是固定规则值，不会根据旋律密度、歌词或音频自动分析；
- 情绪是“演奏表情”预设，不做情感识别；
- 不包含 rubato/渐慢/半踏板；这些仍属于后续表现力扩展。
