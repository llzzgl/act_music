# 架构说明（阶段一 PoC + 阶段二 MusicXML + 阶段四图片识别）

## 1. 范围

- 阶段一：可独立运行的 Python 音乐引擎。人工给定调性、速度和弦进行，生成带前奏 /
  尾奏的钢琴伴奏 MIDI，并调用 FluidSynth 渲染 WAV。
- 阶段二：用 music21 解析 MusicXML，转换为统一的 `SongScore v2`，推断和弦后直接交给
  阶段一的伴奏引擎。只处理结构化乐谱数据，不做图片识别。

没有 HTTP 服务、前端、图片识别和 AI 模型调用。

## 2. 数据流

路径 A（阶段一，人工和弦）：

```
PocConfig（调性 / 速度 / 进行 / 段落小节数 / 伴奏型）
   │
   ├─ theory.py            音名 → pitch class、音阶、三和弦、级数和弦
   ├─ section_generator.py 前奏、尾奏和弦（按调性取级数）
   ├─ piano_arranger.py    每个和弦 → 左右手 MusicNote 列表
   ├─ SongScore            统一数据模型 + validate()
   ├─ midi_generator.py    两个轨道写入 .mid，并回读检查
   └─ audio_renderer.py    fluidsynth CLI → .wav，归一化 + 波形校验
```

路径 B（阶段二，MusicXML）：

```
score.musicxml
   │
   ├─ musicxml_parser.py   music21 → 全局音符 / 休止符 / 小节 / 事件
   ├─ chord_analysis.py    按小节窗口推断大调自然音阶和弦
   └─ pipeline.py          build_score_from_musicxml()
                           = 解析结果 + 前奏 / 尾奏 + 三种伴奏型
                            → write_midi → render_midi_to_wav
```

CLI `backend.cli.main` 把两条路径都串起来，一次处理
`block / arpeggio / bass_chord` 三种伴奏型（或指定的单个伴奏型）。

## 3. 模块职责与接口

| 模块 | 职责 | 主要接口 |
| --- | --- | --- |
| `backend/models/song_score.py` | 全项目唯一音乐数据结构 | `SongScore`、`MusicNote`、`Rest`、`Part`、`Chord`、`Measure`、`Section`、`Track`、`KeySignatureEvent`、`TimeSignatureEvent`、`TieState`、`SongScore.validate()`、`performance_notes()` |
| `backend/models/chord_event.py` | 和弦事件 / 候选 / 人工校正 / 编排版本 | `ChordEvent`、`ChordCandidate`、`ChordAnalysis`、`ArrangementVersion`、`chord_digest` |
| `backend/music/theory.py` | 乐理计算 | `pitch_class`、`midi_pitch`、`major_scale`、`diatonic_chord`、`parse_chord`、`parse_key_name`、`key_tonic_from_fifths` |
| `backend/music/section_generator.py` | 规则前奏/尾奏 | `build_intro`、`build_outro` |
| `backend/music/piano_arranger.py` | 三种伴奏型 | `arrange_chord`、`arrange_progression`、`arrange_final_chord`、`split_by_hand` |
| `backend/music/chord_analysis.py` | 大调自然音阶和弦推断 | `analyze_chords`、`infer_chords`、`resolve_key`、`diatonic_candidates`、`score_candidate`、`roman_numeral` |
| `backend/music/chord_evaluation.py` | 标注集评测 | `evaluate_annotation`、`evaluate_dataset`、`format_evaluations` |
| `backend/music/musicxml_parser.py` | MusicXML → `SongScore` | `parse_musicxml`、`MusicXMLParseResult`、`ParseStatistics` |
| `backend/music/tempo_map.py` | 拍位 ↔ 秒 ↔ tick | `TempoMap`、`TempoSegment`、`beat_to_tick`、`tempo_to_microseconds` |
| `backend/music/midi_timeline.py` | mido 文件写入 | `build_midi`、`write_midi`、`key_name` |
| `backend/music/midi_generator.py` | MIDI 写入/检查 | `write_midi(score, path)`、`inspect_midi(path)` |
| `backend/audio/audio_renderer.py` | 原生渲染与音频校验 | `render_midi_to_wav`、`inspect_wav`、`find_fluidsynth`、`find_soundfont` |
| `backend/music/pipeline.py` | 编排 | `PocConfig`、`build_score`、`generate`、`build_score_from_musicxml`、`generate_from_musicxml`、`summarize` |
| `backend/cli/main.py` | 一条命令入口 | `python -m backend.cli.main`（`--musicxml` 切换路径 B） |

模块之间只通过 `SongScore` 及其数据类通信；伴奏模块不直接写 MIDI，MIDI 模块不关心
伴奏型，解析模块不关心编曲。

## 4. 核心算法

### 4.1 音高与基础和弦

- 音名到 pitch class：`C=0 … B=11`，支持 `#` 与 `b`。
- `midi_pitch(root_pc, octave)` 采用 C4 = 60，即 `(octave + 1) * 12 + pc`。
- C 大调音阶为半音步长 `(0,2,4,5,7,9,11)`，C4–C5 得到 `60,62,64,65,67,69,71,72`。
- 和弦音程：大三 `(0,4,7)`、小三 `(0,3,7)`、减 `(0,3,6)`、增 `(0,4,8)`、
  属七 `(0,4,7,10)`、大七 `(0,4,7,11)`、小七 `(0,3,7,10)`。
- 调号主音由五度数换算：大调 `(7*fifths) % 12`，小调 `(7*fifths + 9) % 12`。

### 4.2 伴奏型

所有节奏位置都按 `chord.duration`（该和弦占的拍数）比例计算，因此 3/4、6/8 不会
写死成 4/4。每个音的发声时值乘以 0.9，留出释放间隙。

| 伴奏型 | 右手 | 左手 |
| --- | --- | --- |
| `block` | 第 0、1/2 小节处弹和弦，时值 = 半小节 × 0.9 | 全小节根音 |
| `arpeggio` | 每小节 8 个八分音符，音型 `根音-三音-五音-八度`，每 4 个音重音一次 | 全小节根音 |
| `bass_chord` | 第 1/4、3/4 小节处弹和弦，时值 = 1/4 小节 × 0.9 | 第 0、1/2 小节处弹根音，时值 = 半小节 × 0.9 |

力度：右手 `velocity × 段落系数`，左手为右手的 0.85；分解和弦每 4 个音再乘 1.05。
段落系数：前奏 0.7、主歌 1.0、尾奏 0.85。

终止和弦 `arrange_final_chord`：右手整小节完整和弦，左手同时弹八度 2 的低根音与
八度 3 的根音。

### 4.3 前奏与尾奏

按调性级数生成，而不是复制主歌进行：

- 前奏：IV–V–I–V，最后一小节强制为 V，悬置到主歌第一小节解决。
- 尾奏：IV–V–I–I，最后一小节为 I，并由终止和弦写法延长。

`build_chords` 先校验所有级数在 1..7，再按小节数循环，最后强制末小节为指定级数。

### 4.4 MusicXML 解析

1. 在 `converter.parse` 之前把 `freezeThaw.environLocal["directoryScratch"]` 指向
   `storage/worktmp/music21`，否则 music21 会尝试写系统临时目录并被沙箱拒绝。
2. 大谱表在 music21 中是两个 `PartStaff`（`P1-Staff1` / `P1-Staff2`），解析器按
   `-StaffN` 后缀合并成一个 `Part("P1", "Piano", (1, 2))`，并保留每个音符的谱表号。
3. 小节取自第一个 part，`start_beat = measure.getOffsetInHierarchy(score)`，
   `duration = measure.duration.quarterLength`，原始编号写入 `source_measure_number`。
   小节之间允许不同长度（弱起）。
4. 音符 / 休止符遍历 `part.recurse().notesAndRests`，绝对拍位用
   `getOffsetInHierarchy(score)`，时值用 `duration.quarterLength`；和弦展开成多个
   `MusicNote`，装饰音跳过并记录 warning。
5. 声部归属：`getContextByClass(stream.Voice)`；谱表 1 → 右手，谱表 2 → 左手。
6. 调号：MusicXML 带 `<mode>` 时 music21 给出 `key.Key`（有 `.mode`），否则只给
   `KeySignature`（无 `.mode`，按大调处理）。不能用 `asKey()` 判断小调。
7. 拍号 / 速度事件去重后写入 `time_signature_events` / `tempo_map`；缺失或不是从 0 拍
   开始时，补 4/4、C 大调、120 BPM，并记录 warning。
8. 解析结果先过 `SongScore.validate()`；失败时错误写入 `errors`，`song_score` 置为
   `None`。小调乐谱不算错误。

### 4.5 和弦推断、调性分段与人工校正（`key_analysis` / `chord_analysis` / `chord_editing`）

- 先做调性分段：`key_analysis.detect_key_segments` 按小节统计音级时长，以自然音阶覆盖率
  + 主音强调（0.08）打分，用动态规划求最省切换成本的调性序列；切换必须由当前小节对旧调的
  非自然音触发、且后两小节都支持新调，因此单小节借用和弦不会被误判为转调。
- 以每个小节为一个窗口；`analyze_chords` 的候选池 = 调内七个三和弦 + 七个七和弦
  （`maj7` / `min7` / `dom7` / `m7b5`）+ 同名大小调借用和弦（惩罚 0.8）
  + 各级属七离调（惩罚 1.0）+ 主/属挂留（惩罚 0.4）+ 主/中音增三（惩罚 0.4）。
  同一 root/quality 只保留低音证据最好的转位，再取 Top-K（默认 3 个不同和弦）。
- 支持三种和声模式：大调、自然小调、和声小调；小调谱面出现升七级音时按和声小调处理，
  使 V 级成为属功能大三和弦。
- 评分 = 和弦音覆盖率 − 非和弦音惩罚（0.6/音） + 强拍匹配（1.6）
  + 低音与转位低音一致奖励（1.0） − 转位惩罚（0.35/转位）
  − 七和弦复杂度惩罚（0.9，第二转位再加 0.7） − 半减七惩罚（0.1）
  + 进行奖励（V–I 1.5、IV–I 1.2、ii–V 1.0 等） + 首小节主和弦奖励（0.4）
  + 终止奖励（末小节 I 1.5、V 0.5） − 减三和弦惩罚（0.2）。
- 评分是启发式排序，不是概率；同分时按（分数, −级数, −转位）稳定排序。
- 转调结果写入 `ChordAnalysis.key_segments`（`KeySegment`），并产生
  `"modulation to X at beat N"` 警告；无转调时 `key_segments` 为空。
- `chord_editing` 支持人工改根音/品质/转位、锁定、恢复自动结果，并用
  `merge_preserving_locks` 在重新分析时保留用户决定；`ChordAnalysis.digest` 与
  `ArrangementVersion.is_stale` 保证改和弦后旧 MIDI/WAV 不再被当作最新版本。

## 4.6 MIDI 生成（mido + 自研时间轴）

MIDI 写入拆成三层，避免依赖 pretty_midi 的私有 API：

1. `tempo_map.TempoMap`：保存按拍位排序的 `TempoMark`，提供
   `beat_to_seconds` / `seconds_to_beat` / `beat_to_tick` / `tick_to_beat`；
   同一拍位重复的变速点保留后一个并给出 warning；`tempo_to_microseconds(bpm)` 生成
   `set_tempo` 的微秒值。
2. `midi_timeline`：把绝对 tick 事件按优先级排成 delta-time 序列
   （`set_tempo` → `time_signature` → `key_signature` → `track_name` →
   `program_change` → `note_off` → `note_on` → `end_of_track`）。
   - conductor 轨道：变速、拍号、调号事件；
   - 每个 `Track` 一条音符轨道：`track_name`、`program_change`、note on/off，
     结束 tick 至少为起始 +1。
   - `build_midi(score, ppq=480)` 写入 Type-1 文件，轨道通道号等于轨道索引（最多 16 轨）。
3. `midi_generator.write_midi(score, path)` 只做校验与委托；`inspect_midi` 用
   pretty_midi 的公开读取接口回读音高、时长、轨道与 `tempo_changes`，供测试比对。

拍位一律先经 `TempoMap` 转 tick，再按 delta 写出；因此多段变速、变速点插值、
弱起与跨小节音符都不再依赖库内部状态。

### 4.8 和弦评测（`chord_evaluation`）

- 标注文件（`backend/tests/fixtures/chords/expected/*.json`）由人工填写：
  每个窗口的 `start_beat` / `duration` / `root_pc` / `quality` / `bass_pc`，
  以及允许的 `acceptable` 候选集合（处理有歧义的旋律）。
- `evaluate()` 对齐窗口数量与起始拍，计算 Top-1、Top-3 召回、根音、品质、转位五项
  准确率，并输出可读的 miss 列表。
- 指标只用于回归与横向比较；数据集规模小，不能当作产品精度承诺。

### 4.7 WAV 渲染与校验

- `fluidsynth -ni -g <gain> -r 44100 -F out.wav soundfont midi`，`cwd` 设为 exe 目录
  以加载同目录 DLL。
- 渲染后做峰值归一化（目标 0.89），int16 PCM 按整数增益缩放；增益在 0.99–1.01
  之间时跳过。
- `inspect_wav` 检查：文件存在、大于 44 字节头、16-bit、帧数非零、峰值大于 0.001；
  返回时长、峰值、RMS、削波比例。
- `verify_expected_duration` 保证 WAV 不短于乐谱理论时长（容差 0.5–1.0 s）。
  SoundFont 混响会让 WAV 长于 MIDI，这是允许的。

### 4.9 自动质量评价（`backend/evaluation/`）

- 六组独立 validator，均返回 `CheckResult`（`pass` / `warn` / `fail` / `skip`）：
  - `score_validator`：音符时值、时间轴、小节绑定、轨道一致、段落、和弦、Tempo Map、事件。
  - `midi_validator`：Note On/Off 配对、tempo tick 与微秒、拍号/调号、通道与音色、文件长度。
  - `harmony_validator`：强拍和弦音比例、低音与和弦根音、和弦覆盖、显示符号。
  - `arrangement_validator`：左右手音域、低音跳进、音符密度、双手同音、段落、型态音数。
  - `audio_validator`：解码、峰值、削波、DC、采样率、时长、静音比例、首尾空白、跳变。
  - `recognition_validator`：识别状态、是否有音符、结构有效性、谱表覆盖、与参考的
    recall / precision / onset / duration、调号/拍号一致性；输出 A/B/C/D 等级。
- 只有可证明的数据错误用 `FAIL`；音乐合理性问题一律用 `WARN`，避免把经过音、邻音、
  挂留音误判为错误。`manual_review_required` 只表示"建议人工看一下"。
- 识别质量不再按 Audiveris 退出码判断：`c_major_basic` 有 7/8 音匹配即判 B 级并
  要求人工复核；无参考时也会用状态、音符证据、结构和谱表覆盖做最低限度分级。
- `MusicEvaluationReport.as_dict()` 是稳定 JSON；CLI 每次生成后写
  `storage/reports/<song_id>-evaluation.json`，并可用 `--no-evaluate` 关闭。
- 不使用单一"音乐质量分数"；RMS、削波比例等只描述信号，不描述听感。

## 5. 关键设计决策

- **以全局时间轴组织音符**：跨小节延音、弱起、多声部偏移不再需要截断或伪造小节。
- **小节是窗口而不是容器**：音符只按起始拍归属小节，查询与 MIDI 写入都用绝对拍位。
- **解析与编曲解耦**：解析器接受小调，编曲器明确拒绝；错误信息稳定可测。
- **用 CLI 而不是 pyfluidsynth**：本机 pyfluidsynth 找不到原生库，`fluidsynth.exe`
  2.6.2 可稳定渲染，命令行也便于测试定位失败。
- **music21 scratch 目录固定在仓库内**：沙箱不允许写系统临时目录，且
  `environment.set()` 会写用户目录的 settings.xml（同样被拒）。
- **左右手分轨**：满足验收中「声部可区分」，方便后续前端单独静音/调整。
- **测试不使用 pytest 自带 tmp_path**：本机沙箱下 pytest 创建的临时目录会被加上
  仅当前进程可访问的 ACL；测试改用 `storage/test-artifacts/` 下自建目录。

## 6. 已知技术风险

- 编曲器暂不支持弱起 / 不规则小节、同曲中途变拍号；解析器可以读，但集成会明确报错。
- 和弦推断覆盖三和弦与 `maj7`/`min7`/`dom7`/`m7b5`、借用、离调与按小节转调；
  硬评测集显示“每小节两个和弦”需要窗口切分，当前单和弦窗口会整体判错。
- 基础和弦评测集只有 8 条简单进行（30 个窗口）；另设 30 乐句 / 124 窗口的
  Dev/Held-out 集，但样本仍偏合成，不能替代真实乐谱抽检。
- 项目开发者已试听三份参考伴奏并未发现明显问题；专业抽检（和弦、低音、声部）仍待完成。
  自动化检查只能证明数据与信号有效，不能证明音乐好听。
- 依赖复现有三条路径（uv / conda / 离线 wheel），路径越多越需要 `tools/check.py`
  在干净环境中持续回归。
- SoundFont 依赖音色质量；换 SF2/SF3 后响度由归一化兜底，但音色本身不受控。
- Windows 音频渲染依赖本地原生二进制，不具备跨平台可移植性（代码本身跨平台）。

## 7. 阶段四：五线谱图片识别链路

```
图片 / PDF
 → backend/omr/image_preprocessor.py   方向、灰度、放大、倾斜、内容裁切
 → backend/omr/audiveris_engine.py     独立 JVM 子进程（-batch -export）
 → .mxl
 → backend/music/musicxml_parser.py    复用现有解析，不复制 SongScore 逻辑
 → SongScore → chord_analysis → arrangement → MIDI → FluidSynth WAV
```

职责边界：

- `image_preprocessor` 只做图像处理，不产生音乐数据；原图与预处理图都保留。
- `audiveris_engine` 只负责调用外部程序、收集 `.mxl`/日志/退出码/耗时；
  失败抛出 `AudiverisError`，由适配器转成结构化错误。
- `recognition` 是唯一对外适配器，返回 `ScoreRecognitionResult`；它区分
  “OMR 失败”（没有 `.mxl`）与“解析失败”（有 `.mxl` 但 `SongScore` 无效）。
- `quality` 只做参考对比，不参与编曲；容差 0.35 拍用于吸收 Audiveris 的 1/3 拍量化。
- `pipeline.generate_from_image` 只负责串联与最后的 MIDI/WAV 产物。

关键决策：

1. Audiveris 以独立 CLI 运行，不修改其源码，也不把 Java 依赖引入 Python 进程。
2. OMR 常在最后一个不完整小节丢掉尾部休止，编曲前按拍号补齐名义长度；
   该修复只改变小节窗口，不移动任何音符，并写入 `final_bar_repaired`。
3. 图片测试集由人工核对的 MusicXML 经 LilyPond 排版生成，参考真值不是 Audiveris 输出。
4. 识别质量与“伴奏质量”分开报告：前者对比音符/拍位/调性，后者仍由
   `backend/evaluation` 的五组检查与人工试听负责。

阶段四风险：

- 稀疏短谱例会 `No system found`，当前 10 张图中 4 张属于此类；
- 大谱表合并为单 Part，低音声部可能漏音；
- Audiveris 的量化误差会进入 `SongScore`，不做猜测性修正；
- AGPL-3.0 合规评估尚未完成；
- 识别结果的人工校正编辑在 M5.3 实现（音符表 → 新 revision），M5.4 完成和弦编辑与伴奏重生。

## 8. 阶段五：Web 工作台层（M5.0–M5.5）

```
React + TypeScript + Vite + OSMD (frontend/)
        │  /api/v1
        ▼
FastAPI (backend/api: app.py / routes.py / schemas.py)
        │            │
        │            ├─ services/recognition_service.py  单 worker 线程 + jobs 表
        │            ├─ services/score_edit.py           修订校验 + 新 revision
        │            └─ services/chord_service.py         和弦窗口 / 拆分 / 伴奏生成
        ▼
Store (backend/storage/db.py) ── SQLite storage/app/midi.sqlite3
        │
        ├─ assets（原图 / .mxl / MIDI / WAV，内容寻址）
        ├─ recognition_runs（status / grade / issues / warnings）
        ├─ score_revisions（不可变 SongScore v2 快照，codec 编解码）
        ├─ chord_analyses / arrangements（编辑后标记 stale）
        └─ jobs（queued / running / done / failed）
```

关键边界：

1. 上传与识别分离：`POST /songs/{id}/assets` 只落盘；`POST /songs/{id}/recognitions`
   建 job + run 后立即返回 202；调用方轮询 `GET /recognitions/{run_id}`。
2. 识别在独立线程中用独立 `Store` 连接执行，WAL 允许 API 同时读；API 路由不直接调
   Audiveris，避免请求超时与进程状态泄漏。
3. 识别成功标准不是退出码：只有产生可解析 `SongScore` 才写 revision；grade A 为
   `completed`，B/C 为 `needs_review`，无乐谱为 `failed`。
4. `frontend/dist` 由 FastAPI 挂到 `/app/`，因此克隆后只需启动 uvicorn 即可打开工作台；
   前端开发模式走 Vite 代理。注意 `vite.config.ts` 的 `base` 必须是 `/app/`。
5. 人工修正不覆盖原修订：`PATCH /songs/{id}/score` 校验时间轴与音符一致性后写入新的
   `manual` 修订，parent 指向被编辑修订，并把旧 `chord_analyses` / `arrangements` 标记
   `stale`；OMR 修订保留用于对照与回退。
6. OSMD 当前渲染原始识别 MusicXML；修正后的乐谱重绘需要 SongScore→MusicXML 导出器。
   浏览器播放由 M5.5 的 `Playback.tsx` 负责：Vite 打包 Tone.js + `@tonejs/midi`，
   前端直接读取伴奏 MIDI 的 ticks/ppq 换算拍位，不依赖后端事件推送。
7. M5.4 的和弦窗口以“拍位 + 时长”建模，允许一小节拆成多个窗口；伴奏构建要求窗口
   首尾相接并覆盖整首修订（`build_score_from_analysis` 检查），拆分点两侧至少 0.25 拍。
8. 人工选择和弦即写入 `is_locked=true` 的新分析行；旧分析折行保留，旧 `arrangements`
   标记 `stale`。MIDI/WAV 资产记录 `arrangement_id / song_id / score_revision_id /
   chord_analysis_id / engine_version / created_at`，过期结果不会被当作最新伴奏。
9. Audiveris 末小节未写满时，识别服务在存储 revision 前按拍号补齐，并额外写入
   `final_bar_repaired` issue，同时保留原始 `measure_duration` 提示，避免静默修正。
10. 播放层不改 MIDI：变速通过重新计算 `secondsPerBeat` 并重新调度音符实现，
    不使用 `playbackRate`，因此音高不变；暂停、停止、跳转、循环重启前先
    `releaseAll()` + `dispose()` 掉当前 `PolySynth`，避免残留音符/踏板。
    鉴权、账号与实时演唱同步不在本阶段范围内。

