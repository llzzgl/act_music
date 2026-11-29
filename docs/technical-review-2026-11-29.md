# AI-Piano 技术审查报告与整改路线

- 审查日期：2026-11-29
- 基线提交：`cf4fc7f feat: end segment segue on lyric sentence`
- 审查仓库：<https://github.com/llzzgl/act_music>
- 审查方式：源码静态审查 + 现有测试/构建验证 + 针对性小样本实验
- 本轮范围：只审查、出报告、定路线；**没有修改业务代码**

## 0. 结论摘要

现有系统已经具备完整可用的“图片识别 → 乐谱 → 和弦 → 伴奏 → MIDI/WAV → 浏览器播放”链路，但随着功能迭代，时间轴、播放状态、接段和和弦/编曲逐渐形成了多套并行假设。当前问题不是某个孤立 Bug，而是**同一首曲子在不同模块里有不同的“拍位/小节/时间”定义**。

最高优先级结论：

1. 后端的 `TempoMap` 已经支持多段速度，但前端播放仍用“单一 BPM + 固定 barBeats”换算；两者没有共享时间轴 DTO。
2. 编曲器明确拒绝弱起、非均匀小节和多拍号，`notes_by_measure` 也假设每小节等长；这挡住了真实乐谱。
3. 曲式重复时，tempo/key 事件只平移一次、不按 repeat 复制；实测会把 36.0 s 的重复段播成 38.0 s。
4. 播放没有统一的 controller/状态机；停止/跳转不会清除已排队接段，交叉淡入淡出可能同时播放两个不同音乐位置。
5. 段落/歌词坐标没有唯一契约：谱面小节、成品小节、绝对拍位混用；歌词只有小节级文本，没有字/音节级对齐。
6. 和弦推断是逐窗口贪心，调式判断是全曲开关，低音取窗口最低音，窗口固定为“每小节一个”；这些会系统性地误判转位、离调、一小节两和弦。
7. 编曲计划只覆盖源曲的局部乐句，不覆盖 intro/repeats/outro；除 `texture` 外的模式绕过计划、表情和旋律模式，却仍在元数据里报告这些功能已启用。
8. 现有测试对若干缺陷做了“现状固化”，如果直接修正，测试会把正确行为报成回归。

建议按“先统一坐标，再统一状态，再改音乐算法”的顺序整改。不要先动和弦 Viterbi 或编曲风格，否则会在一套错误的时间轴上叠加更多逻辑。

## 1. 审查范围与基线

### 1.1 验证基线

- `pytest -q`：退出码 0；现有测试为 305 项收集、304 passed、1 skipped（本机 conda `midi` 环境）。
- `npm run build`：通过；产物 `index-DNUfbmEw.js` 1,765.17 kB、`index-HlSn2EGI.css` 11.07 kB。
- 工作区在审查开始时干净，`master` 与 `origin/master` 同步于 `cf4fc7f`。

### 1.2 已确认做得好的部分

这些是整改时必须保留、不要重写的资产：

- `backend/music/tempo_map.py` 的 `beat_to_seconds()` / `seconds_to_beat()` 已经是分段积分/反解，数学基础可用。
- `backend/music/midi_timeline.py` 已经能写多 tempo、多拍号、CC64，MIDI 内部使用绝对拍位。
- `SongScore.Measure` 已经有独立 `duration`，模型层具备表达弱起/不规则小节的能力。
- `ChordAnalysis` 的候选生成、转位候选、`key_analysis.detect_key_segments()` 的 DP 框架已经存在，可以在其上做 Viterbi，而不是推翻重来。
- `ArrangementPlan` / `PhrasePlan` / `ExpressionPlan` 已经提供了乐句、张力、密度、表情的中间表示，可以作为全局计划的一部分。
- 段落、歌词、简谱预览、A/B、WAV 试听等产品功能已经存在，整改要做“换底座”，不是“删功能”。

## 2. 当前架构与关键数据流

### 2.1 后端时间轴

- `TempoMap`：`backend/music/tempo_map.py:98-125` 支持按拍位分段积分与反解。
- `SongScore.beat_to_seconds()`：`backend/models/song_score.py:498-515` 使用 `tempo_map`。
- `SongScore.bar_beats`：`backend/models/song_score.py:490` 仍是 `self.time_signature.bar_beats`，即全曲一个固定值。
- 没有公共的 `bar_to_beat()` / `beat_to_bar()` / `seconds_to_beat()`；调用方各自用 `(bar-1)*bar_beats`。
- `Measure` 有独立 `duration`，但 `notes_by_measure()`（`:766-778`）仍按固定 `bar_beats` 切分。

### 2.2 前端播放

`frontend/src/Playback.tsx` 目前是“MIDI 事件 + 单个 WAV/MIDI 播放源 + 多个独立 state/ref”的结构：

- `:157` `barToBeat = (bar - 1) * barBeats`
- `:160` `segmentOffsetBeats = introBars * barBeats`
- `:269-277` `currentBeat()`：WAV 用 `audio.currentTime * bpm / 60`，MIDI 用 `Tone.now`
- `:346` `secondsPerBeat = 60 / bpmRef.current`
- `:344` 结束拍 `totalBars * barBeats`
- `:393-398` `seekAudio()` 用 `beat * 60 / bpm`
- `:400-441` `crossfadeAudio()` 用同一套单 BPM 换算
- `:142` MIDI 解析只读 `midi.header.tempos[0]`
- `:634-635` 小节/拍显示用固定 `barBeats`

`ArrangementOut.score`（`backend/services/chord_service.py:388-404`）只返回
`total_bars / total_beats / duration_seconds / bar_beats / sections / segments / expression / melody_mode`，
没有 `tempo_map`、`time_signature_events`、`measures`。前端因此无法按真实时间轴播放，只能假设单 BPM。

### 2.3 编曲与段落

- `build_score_from_analysis()` 在 `backend/music/pipeline.py:492-502` 拒绝多拍号和非 `bar_beats` 小节。
- intro/body/outro 的拍位用 `bar_beats` 计算；body 重复通过复制和弦窗口实现。
- 段落 `SongScore.sections` 要求从第 1 小节连续覆盖全曲；用户段落存在 `metadata["segments"]`，但 `normalize_segments` 的坐标语义与播放层不一致。
- `texture` 模式使用 `ArrangementPlan`/`ExpressionPlan`；`block`/`arpeggio`/`bass_chord` 不走这些逻辑。

## 3. 问题清单

严重度定义：
- **P0**：会直接导致时间轴错误、播放错位、真实乐谱无法处理，必须先修。
- **P1**：不会立刻崩溃，但会系统性产生错误音乐结果或让功能名不副实。
- **P2**：回归风险、可维护性、测试缺口、数据保真问题。

### P0-1. 前后端时间轴不一致，WAV/MIDI 不可能严格同步

**证据**
- 后端已有 `TempoMap` 分段映射，前端 `Playback.tsx` 全部使用固定 `bpm` 和 `barBeats`。
- `:142` MIDI 解析只取第一个 tempo；多 tempo MIDI 的后续变化被忽略。
- API 摘要不含时间轴，前端没有数据可用于正确换算。

**影响**
- 有速度变化的乐谱，WAV 的 `currentTime` 与 MIDI 的 `note.beat` 不再是同一坐标系。
- 段落入口、循环、跳转、歌词句末、A/B 对齐全部会随 tempo 变化漂移。
- 当前 `barToBeat` 在 4/4 以外的拍号也会错。

**根因**
时间轴逻辑被复制到前端，而不是由后端输出一份权威的 `ScoreTimeline`。

**整改**
- 后端新增 `ScoreTimeline`（或 `PerformanceTimeline`）DTO：
  - 每个小节的 `bar`、`start_beat`、`duration`、`beat_in_bar`、`is_pickup`；
  - `tempo_map`、`time_signature_events`；
  - `total_beats`、`duration_seconds`；
  - 方法 `bar_to_beat(bar, beat_in_bar=0)`、`beat_to_bar(beat)`、`beat_to_seconds()`、`seconds_to_beat()`。
- `ArrangementOut.score` 或独立 `GET /songs/{id}/timeline` 返回该 DTO；前端不再从 `bar_beats` 推。
- `TempoMap` 保持不变，作为 `ScoreTimeline` 的底层实现。
- `SongScore` 增加 `bar_to_beat`/`beat_to_bar` 公共方法，内部按 `measures` 而不是固定 `bar_beats`。

**验收**
- 同一份含 `120→60 BPM`、`4/4→3/4`、弱起、4 小节 intro、2 次 body repeat 的谱子：
  - 任意 `bar/beat` 在前后端得到相同 `absolute_beat`；
  - `beat_to_seconds` 与 MIDI 文件回读、WAV 实际时长误差 < 10 ms；
  - 跳转/循环/段落入口在 WAV 与 MIDI 上落在同一时刻。

### P0-2. 编曲器拒绝弱起/不规则小节/多拍号

**证据**
- `pipeline.py:492-502` 明确要求所有小节 `duration == bar_beats`，且只能有一个拍号。
- `body_bars = round(parsed.total_beats / bar_beats)`。
- `notes_by_measure()`（`song_score.py:766-778`）按固定 `bar_beats` 分桶。

**影响**
- 真实乐谱的弱起、变拍、散板、结尾不完整小节无法编曲。
- 即使识别正确，也会被编曲层拒绝或错位。

**整改**
- 编曲入口改为 `ScoreTimeline` + `measures`：
  - 小节定位用 `Measure.start_beat` / `duration`，不再用 `(bar-1)*bar_beats`；
  - 允许 intro/outro 采用独立拍号；
  - 对不支持的极端情况（如自由拍）给出明确警告并降级，而不是静默拒绝。
- `notes_by_measure` 改为按 `Measure.start_beat/end_beat` 分桶。
- 逐步支持 `time_signature_events`；先保证“读对/播对”，再做跨拍号编曲。

**验收**
- 3/4、6/8、弱起 1 拍、最后一小节 2 拍、4/4→3/4 的 fixture 都能生成合法 SongScore/MIDI/WAV。
- 小节数与 `measures` 一致，音符起止不跨错小节。

### P0-3. body repeat 时 tempo/key 事件不复制，时长错误

**证据**
- `pipeline.py:625-649` 只把 tempo/key 事件平移一次到 `body_start`，没有按 `body_repeats` 复制。
- `time_signature_events` 没有随 intro 平移（`:650-652`）。
- 实测 `tempo_changes.musicxml` + `body_repeats=2`、`intro_bars=4`：
  - `total_beats=48`；
  - `tempo_map=[(0,120),(20,60)]`；
  - 第二遍从 beat 24 开始，却继承 beat 20 的 60 BPM；
  - 实际 38.0 s，预期 36.0 s。

**影响**
- 所有带速度变化的歌曲，重复段速度错误、总时长错误。
- 段落/循环/接段的时间全部偏移。

**整改**
- 以“段窗口”构造时间轴：intro、body(repeat 1..n)、outro 各自复制自己的 tempo/key/time 事件。
- 事件平移量用 `window_start`，不是一次性 `body_start`。
- 明确“用户显式 tempo”与“情绪推荐 tempo”的优先级：
  - 显式 `tempo` 才允许覆盖全曲；
  - 情绪推荐只改默认起始速度，不静默删除谱面 tempo 变化（或至少给出警告并提供“保留谱面速度”选项）。

**验收**
- 上述 fixture 总时长 36.0 s；每个 repeat 的 tempo 事件数量与原 body 相同。
- 情绪选择不改变已有多段 tempo map，除非用户显式指定 tempo。

### P0-4. 播放没有统一 controller/状态机，队列和淡入淡出会残留

**证据**
- `Playback.tsx` 用多个独立 state/ref；没有 `idle/loading/playing/paused/seeking/transitioning/error` 状态。
- `stop()`（`:311-322`）不清 `queuedRef/queuedAtBeatRef`。
- `seekToBar()`（`:520-540`）不取消待执行接段。
- `crossfadeAudio()`（`:400-441`）在同一个音频 URL 的两个 `<audio>` 上以不同 `currentTime` 重叠播放；两个音量之和可超过 1；连续接段只取消 rAF，不取消/还原上一次音量；`play()` 失败回退 `seekAudio` 但没有错误态。
- MIDI `scheduleFrom()` 先 `releaseAll()`，没有按 TransitionPlan 保留/释放活动音符和踏板。

**影响**
- 停止后再次播放可能突然跳到旧目标段。
- 接段/循环/跳转交叉时可能双声部、和声冲突、音量突增。
- 失败时 UI 仍显示播放，实际无声。

**整改**
- 抽出 `PlaybackController`（纯 TS，可单测）：
  - 状态：`idle/loading/ready/playing/paused/seeking/transitioning/error`；
  - 唯一 `positionBeat`、`source`、`activeTransition`、`queue`；
  - 所有操作返回/触发明确事件，UI 只订阅。
- `stop()`/`seek()`/`switchSource()` 统一取消 queue、transition、rAF、audio fade。
- `TransitionPlan` 携带 `cancelToken`；新 transition 替换旧 transition 时先完成/取消并恢复音量。
- 交叉淡化使用等功率曲线，总增益 ≤ 1；只在同一音乐时间轴的目标位置重叠，不做“不同位置硬叠”。
- WAV 侧保留两个 deck，但必须由 controller 管理 deck 状态；MIDI 侧按 plan 处理 note-off/pedal。

**验收**
- 单测覆盖：播放中排队 → 停止 → 再播放，不会执行旧队列；连续两次接段只保留最后一次；`play()` 失败进入 error 并恢复 UI。
- 听感：接段无爆音、无两段和声同时轰鸣。

### P0-5. 段落/歌词坐标没有唯一契约

**证据**
- `metadata["segments"]` 存的是源谱小节；`normalize_segments` 却按成品 arrangement 的 `measures` 计算 `(start_bar-1)*bar_beats`（`segment_service.py:65-69`）。
- 前端再用 `introBars` 补偿，`Playback.tsx` 的 `startSegue()`/`launchQueuedSegue()` 分别加一次 `introBars`。
- 测试 `test_phase_c.py:145-169` 断言“源谱第 1 小节 → 成品 beat 0”，把源/成品坐标混在一起。
- 歌词只有 `{bar, text}`，没有字/音节级时间；`melodyEndForBar()` 取该小节内所有高力度旋律的最大结束拍，可能把下一句的音算进来。

**影响**
- 同一段落可能在 API、guide、播放器里对应三个不同位置。
- 歌词句末接段只能做到“近似句末”，不能保证最后一个字/延音完整。
- 段落修改会创建新的 score revision，无法独立于乐谱版本管理。

**整改**
- 定义唯一坐标系：**源谱坐标 + 绝对拍位**。
  - Segment 存 `source_start_bar`、`source_start_offset_beats`、`source_end_bar`、`transition_bars`；
  - 服务端提供 `arrangement_start_beat/end_beat`（已加 intro/repeat 偏移），前端不再自己加。
- 新增独立 `segments` 表（song_id + segment_id + revision-independent），API 返回两种坐标并标注语义；旧 metadata 做迁移兼容。
- 歌词升级为 `LyricSyllable {text, start_beat, end_beat, bar, line}`；OCR 阶段至少保留字符框 x/宽度，按音符时值做对齐；无法对齐时明确降级为“小节级歌词”。
- `TransitionPlan` 的 phrase 策略只使用对齐后的 syllable/phrase 边界。

**验收**
- 源谱第 8 小节在 4 小节 intro 后，API/guide/播放器全部指向成品第 12 小节；测试同时断言两种坐标。
- 段落 PUT 不创建新 score revision；修改乐谱后段落仍可复用。
- 歌词句末最后一个字的 MIDI note-off 不早于句末；有延音时完整保留。

### P1-1. 和弦推断是逐窗口贪心，不是全局最优

**证据**
- `chord_analysis.py:310-344` 按窗口选 `ranked[0]`，`:379` 把 `previous_degree` 设为已选和弦。
- `_context_bonus()`（`:126-146`）把进行奖励塞进局部评分，Viterbi 无法直接复用为 emission。
- 没有 `(chord, inversion, key/mode)` 状态转移。

**影响**
- 前面一个错误和弦会污染后面所有进行奖励；局部最优不等于全局最优。
- 转位只在候选内部按最低音扣分，不能跨窗口做低音线优化。

**整改**
- 拆分 `emission`（和弦音/强拍/持续时长/七音证据）与 `transition`（功能进行/终止/低音线/转位平滑）。
- Viterbi 状态：`(root_pc, quality, bass_pc, local_key, mode)`；先 top-K 候选，再 DP。
- 保留现有候选生成器与 `_bass_note` 作为特征，不重写。

**验收**
- dev/heldout 的 top-1 不低于当前 0.912/0.909；two-chords-per-bar 子集显著提升。
- 输出每和弦的 `confidence` 与 top-3 候选；锁定和弦作为硬约束参与 DP。

### P1-2. 调式判断全局化，局部调式/转调不正确

**证据**
- `analysis_mode()`（`:93-101`）只要全曲出现升导音就把整首判为 harmonic minor。
- 实验：B 小调加入一个经过 A#3，最后一个和弦从 F#m 变 F#。
- `detect_key_segments()` 只有 major/natural_minor 状态，没有 harmonic minor；相对大/小调切换受 `can_switch` 限制（`:188-195`）。
- 单段结果被丢弃（`:248`），写谱调性无法纠正。

**影响**
- 小调歌曲整体和声被拉向和声小调；关系大小调转调无法识别。
- `tonal_center` 直接采用写谱调，转调不更新。

**整改**
- 局部调式状态加入 `major/natural_minor/harmonic_minor`（后续可加 dorian/mixolydian）。
- 调式切换加“调号距离/共同音/终止式”先验，而不是全曲开关。
- 单段也返回，允许“写谱调性被数据纠正”；`tonal_center` 用局部 key 的加权结果。

**验收**
- 上述 B 小调经过音不改变最终和弦；C→Am 相对调片段返回两个 key segment；单段错误调号能被纠正。

### P1-3. 低音/转位识别过于简单

**证据**
- `_bass_note()`（`:119-123`）取窗口最低音，不看声部、时长、onset、力度。
- 实验：C 大调小节加入一个晚到的 G3 十六分音符，C 变成 C/G。
- 去重键 `(root_pc, quality)` 只保留一个转位，top-K 无法同时给 C/E 与 C/G。

**影响**
- 钢琴左手经过音、装饰音会伪造转位；低音线不连贯。
- 候选池缺少不同转位，无法做低音线优化。

**整改**
- 低音候选按“低音声部/最低持续音/强拍最低音”多特征评分，保留多个转位。
- 去重键改为 `(root_pc, quality, bass_pc)`；转位作为 DP 状态。
- 评估增加“低音正确率”，不只和弦符号。

### P1-4. 窗口固定，无法处理一小节两和弦/自由和声节奏

**证据**
- `chord_analysis.py:296-305` 默认每个 measure 一个窗口，或固定 `window_beats`。
- 隐藏集所有 top-1 失败都是 two-chords-per-bar；例如 `heldout_two_per_bar` 输出 `Bm7/Em7/Bm7/Dmaj7`，标签 `Bm/Em/Bm/D`。
- `chord_evaluation.py:111-129` 要求与标注窗口完全一一对应，adaptive window 会直接判错。

**影响**
- 流行/爵士/ hymns 的一小节两和弦无法识别；七和弦被过度选择。

**整改**
- 以 onset/和声变化/低音变化生成候选边界，再做“时间对齐的 DP”（允许 1–3 个窗口/小节）。
- 评估改为时间重叠 F1 + 边界容差，而不是严格窗口索引。
- 七和弦增加“结构性证据”（七音持续、解决、低音）而不是固定小惩罚。

### P1-5. 置信度、锁定和弦、评估链路不完整

**证据**
- `analyze_chords` 始终 `confidence=None`（`:375`）；`ChordCandidate` 没有 confidence。
- `is_locked` 不被分析使用，`merge_preserving_locks` 没有生产调用。
- 置信度没有校准/ECE/Brier。
- `load_dataset/evaluate_dataset` 只 glob 扁平 `*.json`，dev/heldout 实际没被 CI 评估。

**影响**
- UI 无法提示“哪里需要人工确认”；锁定和弦在重算时可能被覆盖。
- 算法改动没有可回归的质量门槛。

**整改**
- 用 dev 集做 logistic/isotonic 校准，输出 top-1/top-3 与 confidence。
- 锁定和弦作为 Viterbi 硬约束。
- 数据集加载支持 `dev/*.json`、`heldout/*.json`；CI 断言最低准确率，评估按时间重叠。

### P1-6. 编曲计划不是全局计划，基础模式绕过计划

**证据**
- `ArrangementPlan` 只从 `parsed` 构建，不含 intro/repeats/outro；没有持久化/API。
- `pipeline.py:555` 仅 `texture` 分支使用 plan/expression；`:571-597` 的 block/arpeggio/bass_chord 只调用 `arrange_progression`。
- 元数据仍写 `expression`/`melody_mode` 为启用（`:683-685`）。
- `suggested_vd` 计算但从未消费。

**影响**
- 用户切换模式后，表情、旋律引导、乐句密度突然失效，但界面显示已启用。
- 前奏/尾奏/重复段没有统一能量曲线，织体重复单调。

**整改**
- 先构建 `GlobalArrangementPlan`：intro/interlude/body repeats/outro + 每段 PhrasePlan + 全局能量/密度曲线 + melody policy + transition map。
- 所有模式共用同一 plan 和 expression renderer；模式只决定“音型生成器”。
- 持久化 plan 到 metadata/API，UI 可解释；`suggested_vd` 要么消费，要么删除。

### P1-7. 旋律选择、连音、踏板、尾奏和弦

**证据**
- `texture_arranger.py:323` 遍历 `parsed.notes`，`:358` 全部改 `VOICE_RIGHT`；左手/伴奏被当旋律。
- `phrase_analysis._melody_notes`（`:295-300`）同样用全部音符。
- 连音没有在编曲前合并；`performance_notes()` 只用于分析，MIDI 仍逐段 note-on/off。
- `_pedal_events` 每个和弦同一拍写 CC64=0 与 127，忽略 `PhraseExpression.pedal`；只挂到左手通道（`pipeline.py:602-611`）。
- `_song_outro`（`:406-432`）总是 `chord_symbol(tonic, "maj")`，小调歌曲以大三和弦结束。

**影响**
- 钢琴/人声+伴奏谱的伴奏被复制到右手，音区/密度错误；连音被重新起音；踏板可能完全无效或产生点击；小调尾奏色彩错误。

**整改**
- 定义 `MelodyPolicy`（part/staff/voice/最高声部/置信度），在解析后选一次，phrase/texture/arrangement 共用。
- 解析后先合并 tie chain，再进入分析/编曲；MIDI 只发一个持续音。
- 踏板事件按乐句/和弦边界生成，避免同拍 off/on；通过专用通道或双通道发送；消费 `PhraseExpression.pedal`。
- 尾奏按 `key_mode` 选择大/小三和弦；终止式用 V→i 或 V→I。

### P1-8. intro/outro/interlude 与曲式

**证据**
- 通用 intro/outro 固定级数 `(4,5,1,5)` / `(4,5,1,1)`（`section_generator.py:18-20`）。
- `song_sections=True` 只是复制首尾和弦窗口，没有动机发展。
- 没有 interlude 参数/生成器。

**影响**
- 前奏/尾奏与歌曲材料脱节；重复段之间没有间奏，现场感弱。

**整改**
- 以 `MotifCell`（旋律音程/节奏/和声色彩）从歌曲首尾提取动机，生成 intro/interlude/outro。
- 在 GlobalPlan 中定义 interlude 槽位（repeat 边界/段落边界）。
- 保留现有模板作为 fallback，不删除。

### P2-1. 编曲输出丢失 parts/rests，无法回写 MusicXML

`pipeline.py:667` 设置 `parts=()`；arrangement score 主要供播放，但如果后续要导出 MusicXML，会丢失原谱声部/休止结构。需要明确“播放专用 score”标记，或保留 parts/rests 的只读副本。

### P2-2. 小节/段落计数与音符丢弃

- PoC 路径用和弦数量推 `total_bars`（`:224`），section 边界也在 `:195-202`；未来 intro/outro 生成器若和弦数≠小节数会静默错位。
- `_add` 丢弃 `duration<=0.05` 或重复起始音符（`texture_arranger.py:96-105`），guide 模式把跨段长音移到段首强拍（`:341`），会改变原谱节奏。
- 这些需要显式 warning/统计，不能静默。

### P2-3. 测试固化缺陷、前端无自动化测试

- `test_musicxml_integration.py:126-127` 断言“所有源音符都是旋律”。
- `test_phase_c.py:62-71` 断言踏板只在左手。
- `test_phase_c.py:145-169` 断言源谱第 1 小节 = 成品 beat 0。
- `test_pipeline.py` 固化固定 intro/outro 和弦与精确音符数。
- 前端 `Playback`/`App` 没有组件/状态机测试；只有 `tsc` 和构建。

整改时必须**同步更新测试语义**，否则正确修复会被判回归。新增纯函数测试优先覆盖 timeline/transition/segment 坐标，再补组件测试。

## 4. 根因分析

1. **坐标不唯一**：源谱小节、成品小节、绝对拍位、秒，在 API/前端/编曲器之间靠约定而非类型保证。
2. **时间轴逻辑复制**：后端有 `TempoMap`，前端又写了一套单 BPM 换算；两者没有共享 DTO。
3. **播放状态散落**：没有 controller，queue/fade/seek/stop 是多个布尔和 ref 的组合，缺少不变量。
4. **算法局部化**：和弦贪心、编曲 plan 只看源曲局部、歌词只看小节，都是“局部信息足够”的假设。
5. **测试与实现耦合**：测试直接断言当前实现细节（左手踏板、全音符旋律、源小节=成品），缺少行为级验收。
6. **功能开关不统一**：emotion/expression/melody_mode 在不同模式/层有不同解释，元数据报告与真实行为不一致。

## 5. 分阶段整改路线

### 第 1 轮（本轮）：审查 + 报告

- 输出本报告与整改路线。
- 不修改业务代码、不改测试语义。
- 提交文档，保留 `cf4fc7f` 作为整改基线。

### 第 2 轮：P0-1/P0-2 统一时间轴

目标：先让“同一拍位”在后端、MIDI、WAV、前端完全一致。

1. 后端 `backend/music/timeline.py`：
   - `BarPosition`、`ScoreTimeline`；
   - `from_score()` 按 `measures` 构建，支持弱起/不规则/多拍号；
   - `bar_to_beat`、`beat_to_bar`、`beat_to_seconds`、`seconds_to_beat`；
   - 单元测试覆盖 4/4→3/4、6/8、弱起、intro、repeat。
2. `SongScore` 增加公共 `timeline()` / `bar_to_beat` / `beat_to_bar`；`notes_by_measure` 改为按 `Measure`。
3. API 向 arrangement/score 增加 `timeline` DTO。
4. 前端新增 `timeline.ts`，`Playback.tsx` 删除本地 `barBeats` 换算；MIDI 解析读取全部 tempo/time-signature。
5. 编曲器逐步接受非均匀小节：先读对/播对，再生成；不支持的极端情况显式 warning。

验收：
- `tempo_changes.musicxml` 重复段 36.0 s；WAV/MIDI 误差 < 10 ms；
- 弱起/3/4/6/8 fixture 全部通过；
- 播放位置/循环/段落入口在 WAV 与 MIDI 上同拍。

### 第 3 轮：P0-4/P0-5 播放控制器与接段

1. `PlaybackController` 状态机 + queue/transition 不变量；先写纯 TS 单测。
2. `TransitionPlan`：
   - `immediate`（当前拍立即切，适合用户手动跳转）；
   - `bar`（下一小节线，适合段落入口）；
   - `phrase`（歌词/乐句末，适合现场收句）。
3. 双 deck WAV 等功率交叉淡化；总增益 ≤1；同一时间轴目标位置；连续接段可取消/替换。
4. `stop/seek/switchSource` 统一清理 queue/fade/rAF；失败进入 error。
5. Segment 坐标改为服务端输出 `source_*` + `arrangement_*`；独立 segments 表（兼容 metadata 迁移）。
6. 歌词升级为 syllable 级；无对齐时明确降级。

验收：
- 现场场景：最后一句中示意，下一拍/下一小节接目标弱起；句末开关可随时切换；
- 停止后旧队列不执行；连续接段只保留最后一次；
- 段落修改不创建 score revision。

### 第 4 轮：P1-1~P1-5 和弦/调性

1. 拆分 emission/transition；Viterbi 状态 `(chord, inversion, key, mode)`。
2. 局部调式（major/natural/harmonic minor）；相对调切换先验。
3. 多转位候选 + 低音线评分。
4. 自适应窗口（onset/和声变化），评估改为时间重叠。
5. 置信度校准 + 锁定和弦硬约束。
6. 数据集支持 dev/heldout 子目录与准确率门槛。

验收：
- top-1 不低于 dev 0.912/heldout 0.909；two-per-bar 子集提升；
- B 小调经过 A# 不改变最终和弦；C→Am 相对调可分；
- 输出 confidence，UI 可提示人工确认。

### 第 5 轮：P1-6~P1-8 全局编曲

1. `GlobalArrangementPlan`：intro/interlude/body repeats/outro + phrase + energy + melody policy + transition map。
2. 共享 `MelodyPolicy` / tie 合并 / 表情渲染器；所有模式消费 plan。
3. emotion 统一 canonical resolver；tempo 规则明确（显式 > 推荐；保留多段 map）。
4. 踏板按乐句/和弦边界、双通道或专用通道；小调尾奏正确。
5. 动机式 intro/interlude/outro；保留模板 fallback。
6. 持久化 plan 到 metadata/API，UI 展示密度/旋律/表情。

验收：
- block/arpeggio/bass_chord/texture 都受 phrase/expression/emotion 影响；
- 小调歌曲尾奏为小三和弦；
- 连音只发一次 note-on；踏板无同拍 off/on；
- intro/outro 与歌曲动机相关，不再是固定级数。

### 第 6 轮：测试、文档、重构收尾

1. 更新固化缺陷的测试语义；新增 timeline/transition/segment 坐标测试。
2. 前端引入 Vitest（纯函数 + controller）；组件测试可后续补。
3. 文档：`docs/timeline.md`、`docs/playback-controller.md`、`docs/transition-plan.md`、`docs/chord-viterbi.md`、`docs/global-arrangement-plan.md`。
4. 性能：timeline 构建 O(bars+tempos)，Viterbi O(windows × candidates²)，避免每次播放重建。

## 6. 风险与迁移策略

- **不要一次性替换 `SongScore`**：先增加 `ScoreTimeline` 视图，旧字段保留；逐步迁移调用方。
- **API 兼容**：`score_summary` 继续保留，新增 `timeline` 字段；前端可先读新字段，缺失时回退旧逻辑，便于灰度。
- **Segment 迁移**：读取旧 `metadata["segments"]`，按 `source_bar` 迁移到新表；保留 `legacy_source_bar` 标记。
- **测试迁移**：先加新行为测试，再改旧断言；每个“固化缺陷”的测试改动都要在提交信息里说明。
- **音频风险**：交叉淡化只做时间轴正确后的等功率淡化；不要用不同音乐位置硬叠来“掩盖”接段。
- **和弦改动的回归风险**：Viterbi 会改变大量输出；用 dev/heldout 门槛和 top-3 回归，不依赖单个 fixture 的精确符号。

## 7. 本轮结论

- 系统功能完整，但底座存在“多套时间轴/状态/坐标”的结构性问题。
- 最先做的是 **ScoreTimeline + 前端 controller**，不是和弦算法；否则后续所有音乐改进都建立在漂移的拍位上。
- 第二轮建议只做 P0-1/P0-2，控制改动面，先让真实乐谱（弱起、变拍、多 tempo、重复）能正确播放，再进入接段与和弦。
- 现有测试中有 4 处直接固化缺陷，整改时必须同步更新；本轮不改测试，避免把“审查”变成“悄悄改行为”。

## 8. 下一步

等待确认后进入第 2 轮：

1. 新增 `backend/music/timeline.py` 与测试；
2. 让 `ArrangementOut` 返回 timeline；
3. 前端 `timeline.ts` + `Playback.tsx` 改用绝对拍位；
4. 用 `tempo_changes.musicxml`、弱起/3/4/6/8 fixture 做端到端验收；
5. 提交并报告架构差异、算法、测试与未解决问题。

## 实施进度

### 2026-11-29：P0-1 统一时间轴（已完成）

- 新增 `backend/music/timeline.py::ScoreTimeline`，按真实 `measures` 建立小节表，
  支持弱起、变拍、多段 tempo；`SongScore` 增加 `timeline()` 等便捷方法。
- arrangement 摘要返回 `timeline` DTO；前端新增 `frontend/src/timeline.ts`，
  `Playback.tsx` 的 WAV 当前拍位、MIDI 调度、跳转、循环、接段、歌词句尾改用
  统一时间轴。
- 测试 311 collected / 310 passed + 1 skipped。

### 2026-11-29：P0-2 编曲器时间轴（已完成）

- 编曲器改用 `ScoreTimeline` 的小节窗口，支持弱起、不规则小节、多拍号和
  body repeat 的 tempo/key/time 事件复制；`texture` 已改为使用真实小节窗口（2026-11-29 修复）。
- 测试 313 collected / 312 passed + 1 skipped。
- 下一步：P0-3 段落存储按时间轴重算绝对拍位，并引入 PlaybackController。

## P0-3 实施状态（2026-11-29）

- 段落已迁到独立 `playback_segments` 表，并用 `ScoreTimeline` 的真实小节窗口
  计算 `start_beat/end_beat/play_from_beat`；段落 PUT 不再创建 score revision。
- `frontend/src/playbackController.ts` 已接入 `idle/preparing/playing/paused/
  transitioning/error` 状态与待接段 cue；`stop()`/`seekToBar()` 清理 cue，
  WAV 交叉淡化失败进入 error 并停住旧 deck。
- 纯 TS 状态机测试：`cd frontend && npm run test:controller`。
- 下一步进入 P1：和弦 Viterbi/转位/局部调式与自适应窗口。


## P1-1 实施状态（2026-11-29）

- `analyze_chords()` 已改为 Viterbi：状态为 `(root, quality, inversion)`，局部音高/低音为
  emission，进行/首尾终止偏好为 transition/terminal；候选仍按 root/quality 去重。
- 进行奖励缩放 0.5，首和弦主音加成提高，避免全局路径为 IV–I 牺牲局部明显证据。
- Dev/Held-out 回归保持 Top-1 0.9125 / 0.9091、Top-3 1.000；新增数据集准确率门槛测试。
- 已完成局部和声小调、低音短经过音过滤、块状双和弦切分（取前半小节代表；dev/held-out Top-1 1.000）。
- 已补：块状双和弦在服务层输出两个 ChordEvent（`split_two_chord_bars=True`）。未完成：琶音/切分型双和弦检测；低音还未按声部过滤。
- 已补：song-section 尾奏按调式结尾（小调 `Am`，不再强制大三）；CC64 不再同拍 off/on。
- 已补：有左手声部时低音优先取 `voice=1`，不再让右手高音决定转位。
- 已补：基础 pattern 也写 CC64 踏板，并按源乐句 dynamic/articulation 调整力度与发音。
- P1 智能编曲第一步：新增 `GlobalArrangementPlan`（成品坐标 section/phrase），基础 pattern 接入全局力度弧线；motif 前奏/间奏/尾奏、基础 pattern 的密度/声部协调仍未完成。
