# AI-Piano 音乐段落接续引擎技术设计文档

## 1. 整体架构（结束当前音乐 → 完成过渡 → 正确进入目标音乐）

本次重构将段落跳转从“前端单函数推算 + 350ms 双 `<audio>` 交叉淡化”升级为前后端协同的 **Musical Transition Engine**：

1. **统一时间轴（`ScoreTimeline` / `timeline.ts`）**：所有位置均采用绝对拍位（quarter notes），通过 `beat_to_seconds()`、`seconds_to_beat()`、`bar_to_beat()`、`beat_to_bar()` 消费完整多段 `tempo_map`、`time_signature_events` 与弱起/不规则小节。
2. **轨道与声部角色保留**：`MusicNote` 新增 `role`（`melody` / `guide_fill` / `accompaniment` / `intro` / `interlude` / `outro`）与 `source`，并持久化至 `score_codec.py`。前端 MIDI 解析保留 `trackIndex`、`trackName`、`channel`、`hand`、`role`，不再把所有轨道压平后仅按 `velocity >= 0.58` 猜旋律。
3. **独立决策模型（`backend/models/transition.py` & `frontend/src/transitionPlan.ts`）**：分离源段落坐标与目标段落坐标，明确输出 `SourcePhraseEnd`、`TargetEntry`、`TransitionPlan`、`BridgePlan`。
4. **Web Audio API 精确调度与零 350ms 重叠**：`Playback.tsx` 使用 `AudioContext` + `AudioBufferSourceNode` + `GainNode` 进行 WAV 与间奏预缓冲调度，取消 350ms 双全曲重叠，仅在切换瞬间做 15ms 防爆音微淡出/淡入。

---

## 2. 修改文件与数据模型清单

| 模块/文件 | 变更内容 |
| --- | --- |
| `docs/segue-engine-review-2026-11-29.md` | 第一阶段现有实现 7 项核心语义审查报告 |
| `backend/models/song_score.py` | `MusicNote` 新增 `role` 与 `source` 字段 |
| `backend/storage/score_codec.py` | 持久化/反序列化 `MusicNote.role` 与 `source` |
| `backend/music/texture_arranger.py` | 为旋律、引导填充、伴奏打上显式角色标签 |
| `backend/music/pipeline.py` | 为常规编曲前奏/主体/间奏/尾奏打上角色标签 |
| `backend/services/segment_service.py` | 补充成品坐标下的 `arrangement_start_beat` / `arrangement_end_beat` |
| `backend/services/chord_service.py` | 在编曲摘要中下发 `melody_spans`、`lyric_alignments`、`phrase_boundaries` |
| `backend/models/transition.py` | 新增 `LyricAlignment`、`SourcePhraseEnd`、`TargetEntry`、`BridgePlan`、`TransitionPlan` |
| `backend/music/transition_engine.py` | 新增 5 级优先级旧段结束检测、弱起入口分析与接段规划引擎 |
| `backend/music/bridge_generator.py` | 新增 1/2/4/auto 小节钢琴过渡间奏生成器 |
| `backend/api/schemas.py` & `routes.py` | 新增 `POST /api/v1/songs/{song_id}/transition-plan` |
| `frontend/src/api.ts` | 新增接段规划接口类型与调用函数 |
| `frontend/src/playbackController.ts` | 升级为 11 态状态机并引入 `requestId` / `generationId` 防旧请求误触发 |
| `frontend/src/transitionPlan.ts` | 同步实现分轨旋律提取、5 级优先级结束检测与弱起入口规划 |
| `frontend/src/Playback.tsx` & `styles.css` | Web Audio API 调度、新 UI 控制与状态栏展示 |
| `backend/tests/test_transition_engine.py` | 后端决策引擎、间奏生成与 API 单元测试 |
| `frontend/scripts/transition-plan.test.mjs` & `playback-controller.test.mjs` | 前端接段规划与 11 态状态机测试 |

---

## 3. 新增音乐决策算法说明

### 3.1 旧段结束检测（`detect_source_phrase_end`）
按以下 5 级优先级解析当前乐句结束位置，并通过 `SongScore.performance_notes()` 保留 `TieState` 延音完整时值，且严禁将左手伴奏误认为演唱旋律：
1. **`lyric_alignment`**：显式 `LyricAlignment` 字词音节与旋律音符对齐（遇到句末标点或当前句尾释放）。
2. **`manual_phrase`**：`score.metadata["phrase_boundaries"]` 中的人工乐句结束标记。
3. **`arrangement_plan`**：`ArrangementPlan` 的乐句边界与终止式（PAC/IAC/HC/deceptive）。
4. **`melody_rest`**：仅扫描旋律角色音符的休止间隙（≥ 0.5 拍）与长音自然释放。
5. **`measure_end`**：当前小节结束拍位兜底。

当第 1 级缺失而回退至 2–5 级时，自动记录 `degraded_reason` 并在播放器状态栏提示。

### 3.2 接段策略与目标弱起入口（`analyze_target_entry` & `plan_transition`）
- **`immediate`**：尽快接入，在下一可执行边界释放当前活动旋律音符，不强制等待整句歌词结束。
- **`phrase_end`**：等待当前歌词句及对应旋律延音完整结束后再执行过渡。
- **弱起入口**：明确区分 `bar_start_beat`、`pickup_offset_beats`、`vocal_entry_beat`、`accompaniment_preroll_beats`、`downbeat_beat`。优先在当前小节可行位置安排弱起；若当前小节空间不足以容纳完整预备拍或弱起，则自动顺延至下一小节对应拍位，绝不截断弱起音符、绝不从已过去位置开始、绝不与旧段旋律非预期重叠。

---

## 4. 新增过渡间奏算法说明（`backend/music/bridge_generator.py`）

- 支持 `direct`、`1`、`2`、`4` 小节与 `auto`（根据当前终止式自动选择 1 或 2 小节），**独立于既有 `transition_bars` 暂停试听字段**。
- 根据当前和弦、终止式、目标首和弦与目标调性构建平滑声部进行的纯钢琴伴奏和声（如 `IV/ii7 -> V7`），不插入与演唱冲突的完整主旋律。
- 若目标段落以弱起开始，间奏最后一小节自动在末尾留出呼吸空隙（`active_span`），保证弱起准确落入目标正拍前。
- 在当前尾句播放期间异步请求 `POST /songs/{id}/transition-plan` 预生成并解码缓冲间奏；若生成/加载未及时完成，自动安全降级为直接衔接并更新状态提示。

---

## 5. 播放器状态机与交互说明

- **11 态状态机**：`sequential` → `request_pending` → `planning` → `preparing_bridge` → `waiting_source_end` → `playing_bridge` → `entering_target` → `playing_target` → `completed` / `cancelled` / `failed`。
- **请求版本隔离**：每次发起接段请求或取消时递增 `generationId`，所有异步规划与回调均校验 `isCurrentGeneration()`，防止连续点击或取消后旧计划误触发。
- **循环保护**：`loopStartBar` / `loopEndBar` 仅在真正进入目标段落（`enterTargetNow`）时更新，不在排队等待阶段提前修改。
- **UI 控制**：提供“接段时机（尾句结束后 / 尽快接入）”、“过渡方式（直接衔接 / 自动插入间奏）”、“间奏长度（自动 / 1 / 2 / 4 小节）”、“取消待接段”按钮，以及实时展示待接目标、当前状态、目标弱起信息、间奏准备状态与降级提示。

---

## 6. 测试与未解决风险说明

### 6.1 本次已通过验证
- `frontend`: `npm run build`（`tsc --noEmit && vite build`）通过，零类型错误。
- `frontend`: `npm run test:transition` 与 `npm run test:controller` 全部通过（涵盖 11 态流转、连续点击覆盖、取消、弱起同小节/顺延、左手伴奏隔离、变拍号、间奏规划）。
- `backend`: 全部修改与新增 `.py` 文件通过 `python3 -m py_compile` 语法检查。

### 6.2 待实测与未解决风险
1. **后端完整 pytest 与浏览器真实试听**：当前沙盒环境未挂载用户本地 `midi` conda 环境（Python 3.11 + pytest 9.2.0 + FluidSynth），需在本地终端激活 `conda activate midi` 后执行 `python -m pytest` 跑通 `backend/tests/test_transition_engine.py` 及全量回归测试，并在真实浏览器中实测 WAV（≤ 50ms）/ MIDI（≤ 30ms）接段入口误差与混响听感。
2. **MIDI 合成器速度缩放与间奏对齐**：目前 MIDI 合成模式支持整体速度缩放，若歌曲含多段变速且用户手动调节滑块，仍以比例缩放方式作用于完整 `tempo_map`。
