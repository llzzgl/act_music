# AI-Piano 音乐段落接续引擎 — 第一阶段现有实现审查报告

> 审查日期：2026-11-29
> 审查范围：`frontend/src/Playback.tsx`、`frontend/src/api.ts`、`frontend/src/transitionPlan.ts`、`frontend/src/timeline.ts`、`frontend/src/playbackController.ts`、`frontend/src/App.tsx`、`docs/phase-c-expression.md`、`backend/models/song_score.py`、`backend/models/arrangement_plan.py`、`backend/music/tempo_map.py`、`backend/music/timeline.py`、`backend/music/expression.py`、`backend/music/pipeline.py`、`backend/services/segment_service.py`、`backend/services/chord_service.py`、`backend/api/routes.py`、`backend/api/schemas.py` 及相关前后端测试。

---

## 一、7 项核心语义与机制核查结论

### 1. `start_offset_beats` 的真实语义
- **定义位置**：`backend/api/schemas.py`（`PlaybackSegmentIn`）、`backend/services/segment_service.py`（`normalize_segments`）。
- **真实语义**：表示段落在其 `start_bar` 起始小节内部相对于该小节线（`start_beat = 0`）的**弱起偏移拍数**（单位：四分音符），校验约束为 `0 <= start_offset_beats < start_window.duration`。
- **现存问题**：目前完全依赖用户手工填写，后端和前端均未分析目标段落第一处真实旋律音符的进入拍位、伴奏预备拍（preroll）长度以及弱起与正拍（downbeat）的相对关系。

### 2. `start_beat`、`play_from_beat` 的计算方式
- **定义位置**：`backend/services/segment_service.py`（`normalize_segments`）。
- **计算公式**：
  - `start_beat = timeline.bars[start_bar - 1].start_beat + start_offset_beats`
  - `end_beat = timeline.bars[end_bar - 1].end_beat`
  - `lead_bar = max(1, start_bar - transition_bars)`
  - `play_from_beat = timeline.bars[lead_bar - 1].start_beat if transition_bars else start_beat`
- **坐标系隐患**：
  - `GET/PUT /songs/{id}/segments` 使用**源谱面（识别谱面）小节号与拍位**；
  - `chord_service.py:render_arrangement` 将 `segments` 传入 `normalize_segments(arrangement_score, ...)`，但 `arrangement_score` 前置了 `intro_bars`（且可能包含 `interlude_bars` 与 `body_repeats`），`normalize_segments` 仍直接用源谱面 `start_bar` 索引 `arrangement_score.timeline.bars`；
  - 前端 `Playback.tsx` 又额外叠加 `segmentOffsetBeats = timeline.bars[introBars].start_beat`（即 `segment.start_beat + segmentOffsetBeats`）。当源谱面第 1 小节是弱起小节而 `intro` 为完整 4 拍小节时，`arrangement_score.timeline.bars[start_bar - 1].start_beat + segmentOffsetBeats` 会产生偏移误差。

### 3. `transition_bars` 是否仅用于暂停试听的预备小节
- **结论**：**是的**。
- 在 `segment_service.py` 中，`transition_bars`（范围 `0..2`）仅用于计算 `play_from_beat`。
- 在 `Playback.tsx` 中，只有暂停状态点击段落按钮（`playSegment` 在 `!playing` 分支）时才使用 `play_from_beat + segmentOffsetBeats` 和 `leadInBar = max(1, segment.start_bar + introBars - segment.transition_bars)`；一旦处于播放状态（`playing === true`），`startSegue()` 完全忽略 `transition_bars`。
- 因此后续新增“钢琴间奏（bridge）”功能时，**不能直接复用 `transition_bars`**，必须新增独立的 `bridge_enabled` / `bridge_bars` 配置。

### 4. 当前歌词句结束位置如何计算
- **定义位置**：`frontend/src/Playback.tsx` 中的 `lyricPhraseEnd(fromBeat)` 与 `melodyEndForBar(bar)`。
- **实现方式**：
  1. 读取 `scoreDoc.metadata.lyrics`（由 `jianpu_recognition.py:extract_lyrics` 按 OCR 文本行与小节粗粒度提取，格式 `{bar, text, confidence, line}`）。
  2. 按标点符号 `[，,。.！!？?；;：:]` 拼接/切分句子，得到句首小节 `startBar` 与句末标点所在小节 `endBar = line.bar + introBars`。
  3. 调用 `melodyEndForBar(endBar)`，在 `endBar` 这一单个小节时间窗内，扫描 `notesRef.current` 中 `velocity >= 0.58` 的音符，取最大 `note.beat + note.beats`。
- **现存缺陷**：
  1. 无字词/音节级时间对齐（`LyricAlignment`），只能定位到整小节，句末若在本小节前半拍唱完、后半拍为伴奏加花或下一句弱起，会被推迟到小节末或伴奏音符结束。
  2. 跨小节延音线（Tie）或长音若跨过 `endBar` 结束，单小节扫描无法准确捕获完整时值结束点。
  3. 缺少人工乐句标记、`ArrangementPlan` 乐句/终止式信息及旋律休止检测的分级回退链。

### 5. 当前 MIDI 解析是否区分旋律轨和伴奏轨
- **结论**：**不区分**。
- `Playback.tsx` 第 147–156 行遍历 `midi.tracks` 时，将所有轨道的音符直接压平到同一个 `notesRef.current` 数组，丢弃了 `trackIndex`、`trackName`、`channel`、`hand` 和声部角色信息。
- `melodyEndForBar` 与 `segueSlot` 仅通过 `note.velocity < 0.58` 粗暴过滤伴奏音符。当伴奏在强拍、高张力乐句或 `passionate` 情绪下力度达到 `>= 0.58`（约 MIDI velocity 74），或 `guide` 模式下右手填充织体力度较高时，**左手伴奏或填充织体的结束会被误判为演唱旋律结束**。

### 6. WAV 与 MIDI 的时间映射是否消费完整 Tempo Map
- **后端**：`TempoMap`（`backend/music/tempo_map.py`）和 `ScoreTimeline`（`backend/music/timeline.py`）完整支持多段变速（`tempo_map`）、变拍号（`time_signature_events`）与弱起/不规则小节；`midi_timeline.py` 也会把全部 `set_tempo` 事件写入 conductor track。
- **前端**：
  1. **MIDI 合成播放**：`Playback.tsx` 使用后端下发的 `timeline`（经 `scaleTimeline` 缩放），但在加载 MIDI 后执行了 `setBpm(Math.round(headerTempo))`（四舍五入取整！），导致 `bpm / (arrangement.tempo || 100)` 产生非 1.0 的缩放因子（例如 72.5 BPM 被取整为 73 BPM，造成整体时间微偏）；同时若直接解析含多段 tempo 的 MIDI 而缺少后端 `timeline` 时，`@tonejs/midi` 的多段 `midi.header.tempos` 未被消费。
  2. **WAV 播放**：`audio.currentTime` 通过 `secondsToBeat(timeline, audio.currentTime)` 消费了 `timeline.tempo_map`，但依赖 `<audio>` 的 `onTimeUpdate` 事件（浏览器触发间隔通常为 150–250ms），且 `crossfadeAudio` 通过 `requestAnimationFrame` + 双 `<audio>` 并发播放实现 **350ms** 交叉淡化，存在以下问题：
     - 两个不同歌曲位置的完整音频在 350ms 内同时重叠发声；
     - 无法保证 WAV 入口误差 ≤ 50ms；
     - 缺乏 Web Audio API 精确时钟调度与过渡音频预缓冲机制。

### 7. 连续点击段落和待执行接段时的状态变化
- **提前篡改循环范围**：`startSegue()` 在接段尚未真正执行时，就立即调用 `setLoopStartBar(startBar)` 并改写 `loopRef.current`。若处于循环模式或等待句末期间，旧段尚未到达 `atBeat` 就可能提前触发错误的循环边界，且取消或改选后无法恢复原循环范围。
- **缺少请求版本隔离（`request_id` / `generation_id`）**：`PlaybackController` 仅维护单一 `cue`，没有 `request_id`，无法防止异步过渡规划/间奏准备或旧淡出回调在用户连续点击或取消后仍意外生效。
- **状态机过粗且无取消入口**：当前仅有 `idle | preparing | playing | paused | transitioning | error`，缺少 `request_pending`、`planning`、`preparing_bridge`、`waiting_source_end`、`playing_bridge`、`entering_target`、`playing_target`、`completed`、`cancelled`、`failed`，UI 也无“取消待接段”操作。
- **音源切换与暂停恢复**：`switchSource` 直接调用 `stop()` 清空所有状态与位置，无法在接段等待期保持位置与状态一致。

---

## 二、基线测试状态

- 前端测试（已运行通过）：
  - `npm run test:transition`：通过
  - `npm run test:controller`：通过
- 后端测试：需在项目 `midi` conda 环境（Python 3.11 + pytest 9.2.0）中运行 `python -m pytest`（当前沙盒终端未挂载用户个人目录下的 conda 路径）。

---

## 三、重构架构方向确认

基于上述审查，后续按以下阶段严格推进（不破坏现有功能）：
1. **统一时间轴与数据源增强**：在后端 `SongScore` / `pipeline.py` / `chord_service.py` 保留音符与轨道的声部角色元数据（`role` / `hand`），支持可选 `LyricAlignment` 与 `Tie` 延音完整时值计算，统一 `beat_to_seconds` / `seconds_to_beat` / `bar_to_beat` / `beat_to_bar`。
2. **独立 Musical Transition Engine（后端 + 前端同步契约）**：建立 `SourcePhraseEnd`、`TargetEntry`、`TransitionPlan`，实现 5 级优先级的旧段结束检测、目标弱起入口分析（同小节优先 / 下一小节顺延 / 不截断弱起）、`immediate` 与 `phrase_end` 策略。
3. **Transition Arrangement / Bridge Generator**：支持 `direct`、`1` / `2` / `4` 小节与 `auto` 钢琴间奏生成与预渲染（独立于 `transition_bars`）。
4. **Web Audio API 音频调度与状态机/UI 改造**：取消 350ms 双全曲重叠，改为“旧段释放/自然混响衰减 →（可选预缓冲间奏）→ 目标精准进入”，完善 11 态状态机与播放器 UI。
