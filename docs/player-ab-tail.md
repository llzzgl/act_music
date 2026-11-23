# M6.9–M6.11 伴奏对比、尾音裁剪与试听导航

## 目标

工作台已经能生成多个伴奏版本，但此前只保留“当前一次”结果，无法快速比较不同
伴奏型、情绪、速度或旋律模式；WAV 又总是保留 FluidSynth 的混响尾音，导出长度
比乐谱长。M6.9 补上两个验收工具：

1. 保存并可回看同一首歌的最近 50 个伴奏版本；
2. 在工作台选择 A/B 两个版本切换试听；
3. 可选把 WAV 裁到乐谱时长，去掉混响尾音。

默认行为不变：不勾选裁尾时仍保留 FluidSynth 原始尾音。

## 伴奏历史

`POST /songs/{id}/arrangements` 在创建时把 `score_summary` 写入
`arrangements.config_json`：

```json
{
  "total_bars": 92,
  "total_beats": 331.43,
  "duration_seconds": 368.0,
  "bar_beats": 4.0,
  "note_count": 973,
  "sections": [{"name": "intro", "start_bar": 1, "end_bar": 4}],
  "segments": []
}
```

`GET /songs/{id}/arrangements` 返回 `ArrangementOut` 列表（最近优先）。响应顶层
`score` 直接复用该摘要，所以切换历史版本时不需要重新渲染或重新推断和弦。
旧版本如果没有摘要，仍会出现在列表里，但 `score` 为空；工作台会过滤掉这类版本，
避免播放器拿到 `total_bars=0`。

## A/B 对比

工作台在已有至少两个可播放版本时显示“版本 A/B 对比”面板：

- A/B 各选一个版本，按钮“试听 A / 试听 B”切换；
- 切换会停止当前播放并重新加载对应音频；
- 当前版本信息显示在面板下方（id、伴奏型、速度）。

A/B 是顺序比较，不叠加两个播放器；这样不会出现两个音频源同时发声或
踏板状态互相干扰。

## 试听源

播放器有两个明确的试听源，默认优先 WAV：

| 选项 | 音源 | 用途 | 限制 |
| --- | --- | --- | --- |
| WAV 原声（推荐） | 后端 FluidSynth + SoundFont 渲染的 `audio` 资源 | 与下载 WAV 完全一致，用来判断真实音色和伴奏平衡 | 不能实时变速；变速/弱起循环请切到 MIDI 合成 |
| MIDI 合成（可变速） | 浏览器 Tone.js `PolySynth` + 较柔和的 FM 音色 | 快速检查音符、节奏、段落、变速和循环 | 不是钢琴采样，音色与导出 WAV 不同 |

默认选 WAV 的前提是该伴奏有 `wav_asset_id`；如果历史版本没有渲染音频，则退回
MIDI 合成。WAV 分支按 `arrangement.tempo` 把播放秒数换算成拍位，并复用同一套
小节循环、跳转和段落按钮。

## 现场跳转与下一段排队

播放器同时支持 WAV 原声和 MIDI 合成两条路径，两者都可以跳转：

- “跳到”输入小节号，播放中立即跳到该小节；如果目标在循环范围外，会自动关闭
  循环，而不是把播放位置拉回循环起点。
- 预设段落按钮是“发射台”：点击后从该段落的 `play_from_beat` 开始，并把循环
  范围设为该段落的过渡起点到结束小节。
- “下一段”下拉框可把某个预设段落排队；播放到当前所在预设段落的结束拍时自动
  切到目标段落，从它的 1–2 小节过渡弱起进入；如果当前位置不属于任何预设段落，
  则在当前循环/全曲结束时切入。手动点段落按钮会取消已排队的目标。
- 段落的过渡长度仍来自 `transition_bars`（0–2）；它不是重新生成音频，而是从
  已经渲染好的段落起点提前播放。

WAV 段落切换使用两个 `<audio>` 元素做 550 ms 音量交叉淡化：当前段渐弱、目标段
从 `play_from_beat` 预加载并渐强，淡化结束后交换活动元素。循环回跳也走同一路径，
因此段落边界不再出现单元素 `currentTime` seek 造成的明显断点。浏览器若拒绝自动
播放目标元素，会退回普通 seek。MIDI 合成会重新调度音符，跳转更即时；需要边演边
变速时使用 MIDI 分支。

## 尾音裁剪

API 请求字段 `trim_tail`（默认 `false`），CLI 参数 `--trim-tail`：

```bash
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern texture --emotion joyful --trim-tail --json
```

渲染流程：

1. FluidSynth 渲染完整 WAV；
2. 峰值归一化；
3. `trim_wav_tail` 按 `score.duration_seconds` 截断；
4. 末尾 80 ms 线性淡出，避免硬切爆音；
5. 重新 `inspect_wav`，`verify_expected_duration` 仍要求不短于乐谱时长。

裁剪目标是“乐谱最后一个音符结束”而不是固定秒数，所以不同速度/段落会自动得到
对应长度。参考曲 joyful 112 BPM 版本：92 小节、乐谱 197.143 s，裁剪后 WAV 为
197.143 s；未裁剪的 reverent 60 BPM 版本保留 370.743 s 的混响尾音。

## 测试

- `backend/tests/test_audio.py::test_trim_wav_tail_keeps_duration_and_fades`
- `backend/tests/test_api_m5_chords.py::test_arrangement_history_and_tail_trim`
- 全量：305 collected / 304 passed + 1 skipped。

## 限制

- A/B 只比较已经生成好的版本；修改和弦/音符会让旧版本变成 `stale`，仍可试听但
  不代表当前分析。
- 裁剪不区分“混响尾音”和“最后一个音符的释放”，统一在乐谱时长处淡出；需要保留
  更长自然衰减时保持 `trim_tail=false`。
- 历史列表最多返回 50 条，不提供删除/重命名。
- WAV 交叉淡化是固定 550 ms；过渡小节本身太短或目标片段缺失时，仍可能听到轻微
  重叠/断点。
- MIDI 预览仍是浏览器合成音色，不能替代正式 WAV 的钢琴音色判断。

## 歌词参考与简谱标签（M6.11）

简谱识别会在数字行下方 OCR 歌词，按 x 坐标映射到全局小节，结果写入
`SongScore.metadata["lyrics"]`：

```json
{"bar": 9, "text": "拜的声音发出，", "confidence": 0.994}
```

参考图得到 18 条片段，覆盖第 8–42 小节；OCR 只作分段参考，字符可能有误。
工作台的“演奏段落标注”面板会在编辑框上方列出这些歌词，点“设为起点/终点”即可
把对应小节写入段落草稿；不需要自己数小节。

乐谱面板新增“五线谱 / 简谱”标签。简谱视图由当前 `SongScore` 近似重排：显示
级数、八度点、附点、时值横线/下划线、小节线和该小节歌词；它不替代原始图片，
但音符修正后会随修订刷新，便于确认旋律和歌词位置。
