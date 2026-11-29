# 测试报告（阶段一 PoC + 阶段二 MusicXML + 阶段三 + 阶段四图片识别）

- 阶段一：2026-11-12；阶段二：2026-11-13；阶段三：2026-11-14；阶段四：2026-11-14
- 执行环境：Windows x64；Python 3.11.18（conda 环境 `.conda\envs\midi` 与 uv 环境 `.venv`，
  由 `environment.yml` / `pyproject.toml` 管理）
- 依赖版本：pretty_midi 0.2.11.post0、mido 1.3.3、numpy 2.4.6、scipy 1.17.1、
  soundfile 0.14.0、pytest 9.2.0、PyYAML 6.0.3、music21 10.5.2、ruff 0.17.5、uv 0.13.8
- 音频环境：FluidSynth 2.6.2（`tools\fluidsynth\...\bin\fluidsynth.exe`）、
  FluidR3Mono_GM.sf3（23,712,790 字节，MIT）

## 1. 自动化测试（2026-11-14，uv 干净环境）

```powershell
python tools/check.py
```

实际输出（最后一次执行）：

```
All checks passed!
........................................................................ [ 52%]
................................................................         [100%]

[ruff] ok
[compileall] ok
[pytest] ok
```

共 220 个用例。按文件分布（`pytest --collect-only -q` 汇总）：

| 测试文件 | 用例数 | 覆盖内容 |
| --- | --- | --- |
| test_theory.py | 37 | 音名/八度、大小调音阶、C/F/G/Am 和弦音、和弦符号解析、级数和弦、自然/和声小调、转位与低音、调号数量、非法输入 |
| test_arranger.py | 15 | 三种伴奏型的起始拍、时值、音区、力度、3/4 拍适配、终止和弦、同音高不重叠 |
| test_sections.py | 11 | 前奏/尾奏级数、不同调性、0 小节、6/8、非法参数 |
| test_model_v2.py | 10 | 音符归属字段、TieState、跨小节音符、小节连续性、拍号上限、Tie 合并、跨小节分桶 |
| test_musicxml_parser.py | 12 | 11 份 fixtures：基础音阶、休止符/附点、升降号、3/4、6/8、大谱表、跨小节 Tie、小调、速度变化、弱起、三连音、缺失文件 |
| test_chord_analysis.py | 11 | C 大调音阶→C/G、调内候选、自然小调分析、C/E 转位识别、调性解析、级数罗马数字 |
| test_chord_evaluation.py | 7 | 标注集完整性、五项指标 1.00、Top-K 排序、可接受替代答案、窗口数不匹配、和声小调属和弦、miss 输出 |
| test_musicxml_integration.py | 7 | 前奏/主歌/尾奏包装、速度变化移位、小调编曲、弱起拒绝、人工改和弦重编、MIDI 落盘、多速度 MIDI 回读 |
| test_tempo_map.py | 6 | 变速点规范化、同拍去重、拍/秒/tick 换算、微秒值、插曲后速度点移位与 MIDI 回读 |
| test_ties.py | 7 | START→STOP、START→CONTINUE→STOP、无 Tie 不合并、换音高警告、跨声部不合并、时间断档、未闭合 Tie |
| test_midi.py | 5 | pretty_midi 回读、mido 独立解析、轨道/通道、音符一一对应、速度与时长、目录创建 |
| test_audio.py | 9 | FluidSynth/SoundFont 存在性、WAV 头与 PCM 数据、静音/截断拒绝、归一化峰值 |
| test_pipeline.py | 16 | 16 小节结构、段落边界、力度分层、和弦进行、终止和弦、3/4 拍、无前奏/尾奏、MIDI 输出 |
| test_cli.py | 4 | CLI JSON 报告（三种伴奏型）、单伴奏型 + 96 BPM、人类可读输出、非法和弦报错 |
| test_evaluation.py | 17 | 干净 POC 报告无 FAIL、JSON 序列化、时间轴断裂 FAIL、未配对 MIDI FAIL、速度不匹配 FAIL、错误和弦 WARN、左手越界 WARN、WAV 正常/削波/静音/过短、人工复核标记、识别质量 A/B/C/D 分级与缺谱表提示 |
| test_chord_editing.py | 8 | 人工改根音/品质、转位切换、锁定/解锁、恢复自动、保留锁定的重新分析、窗口数不匹配、编排版本过期、越界索引 |
| test_key_analysis.py | 8 | 音级直方图、自然音阶覆盖率、主音强调、调性检测（含写调优先）、借用和弦不转调、转调分段边界 |
| test_omr.py | 8 | 图片预处理（页数/放大/非法类型/空白页）、Audiveris 识别干净单谱表、与人工参考的音符/拍位/调性对比、缺失与多余音、图片→MIDI 集成与末小节补齐 |
| test_chord_dataset.py | 6 | Dev/Held-out 规模（20+10 乐句）、窗口总数 100–150、每份 MusicXML 可解析且窗口数=小节数、转调短语标注存在 |

阶段一原有 83 个用例在模型 v2 改造后全部保持通过（`test_theory` / `test_arranger` /
`test_sections` / `test_midi` / `test_audio` / `test_pipeline` / `test_cli`）。

## 2. 静态检查

```powershell
python tools/check.py --skip-tests
# 等价于：
python -m compileall -q backend tools
ruff check backend tools
```

结果：`compileall` 通过（排除 `.venv`、`.conda`、`__pycache__`）；`ruff` 0.17.5
全部通过（0 findings；配置见根目录 `ruff.toml`）。`tools/check.py` 是统一入口，
也用于干净环境验收。

## 3. MusicXML 解析验证（人工校验 fixtures）

fixtures 位于 `backend/tests/fixtures/musicxml/`，每份只验证一种或几种音乐特征。
`tools/check_parse.py` 打印每份样本的调号、速度、拍号、小节与逐小节音符，人工核对结果：

| 样本 | 验证点 | 实测 |
| --- | --- | --- |
| c_major_basic | 基础音高/绝对拍位 | C 大调 2 小节，C4–C5 八个四分音符，起点 0–7 |
| rests_dotted | 休止符、附点 | E4 时值 3；休止 4.0+2 与 6.0+1；G4 起点 7、A4 起点 7.5 |
| accidentals | 调号与临时记号 | G 大调，MIDI 67,69,71,72 \| 74,78,77,79（F# 与还原 F） |
| time_3_4 | 3/4 拍 | 小节长 3.0，第二小节起点 3.0 |
| time_6_8 | 6/8 拍 | 小节长 3.0，第二小节起点 3.0 |
| grand_staff | 多谱表 | 合并为 1 个 Part("P1","Piano",(1,2))，8 个音符分属 staff 1/2 |
| tie_across_bar | 跨小节 Tie | 2 个记谱音符合并为 1 个 8 拍发声音符 |
| a_minor | 小调读取 | 解析成功，key "A minor"、tonic 9、mode "minor"，无 error |
| tempo_changes | Tempo Map | `[(0,120),(4,60)]` |
| pickup | 弱起 | 内部小节 1 时长 1.0、原始编号 0；小节 2 起点 1.0 且时长 4.0 |
| triplets | 三连音 | 前三个音时值 0.333333，起点 0 / 0.333333 / 0.666667 |

## 4. MusicXML → 伴奏 → MIDI/WAV 集成

```powershell
python -m backend.cli.main `
    --musicxml backend\tests\fixtures\musicxml\c_major_basic.musicxml --pattern all --no-render
```

结果：2 小节主歌推断为 `C G`，加 4 小节前奏、4 小节尾奏，共 10 小节 / 20 秒。

| 伴奏型 | 右手音符 | 左手音符 | MIDI 音符 | 时长 |
| --- | --- | --- | --- | --- |
| block | 57 | 11 | 68 | 20.0 s |
| arpeggio | 75 | 11 | 86 | 20.0 s |
| bass_chord | 57 | 20 | 77 | 20.0 s |

渲染验证（arpeggio，含 FluidSynth）：

```powershell
python -m backend.cli.main `
    --musicxml backend\tests\fixtures\musicxml\c_major_basic.musicxml --pattern arpeggio
```

- WAV：22.89 秒、44,100 Hz、16-bit 立体声、peak 0.890、RMS 0.1356，无削波。
- MIDI：2 个乐器轨道（right_hand / left_hand）、480 PPQ、120 BPM。
- `tempo_changes.musicxml` 集成后 Tempo Map 变为 `[(0,120),(20,60)]`，回读 MIDI 得到
  两个速度标记（10.0 s 处切到 60 BPM），测试已断言。
- 小调乐谱可以直接解析并编曲：`--musicxml a_minor_progression.musicxml` 生成 12 小节 /
  28.8 s，WAV 31.649 s，无解析警告。
- 弱起样本：解析成功；编曲时报
  `pickup or irregular measures are not supported by the arranger yet`，退出码 1。

## 5. 阶段一生成结果（保留）

```powershell
python -m backend.cli.main --json
```

| 伴奏型 | 右手音符 | 左手音符 | MIDI 时长 | WAV 时长 | WAV 峰值 | WAV RMS | 削波比例 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| block | 93 | 17 | 48.0 s | 50.887 s | 0.890 | 0.0843 | 0.0 |
| arpeggio | 123 | 17 | 48.0 s | 50.887 s | 0.890 | 0.1520 | 0.0 |
| bass_chord | 93 | 32 | 48.0 s | 50.887 s | 0.890 | 0.0935 | 0.0 |

MIDI 为 type 1、480 PPQ、80 BPM；WAV 比 MIDI 长 2.887 秒，是 SoundFont 混响尾音。

## 6. 第二阶段验收标准对照（用户 m00524）

| 验收项 | 结果 | 证据 |
| --- | --- | --- |
| 基础解析 | 通过 | 11 份人工校验 fixtures，解析错误为 0 |
| 音高 | 通过 | 逐音符 MIDI pitch 断言（含升降号） |
| 时值 | 通过 | 附点、休止、三连音、跨小节时值断言 |
| 绝对拍位 | 通过 | 多小节、多声部、弱起样本的起点断言 |
| 多声部 | 通过 | Part / Staff / Voice 字段与大谱表合并断言 |
| 跨小节 | 通过 | Tie 合并为单个 8 拍音符；跨小节普通音符不截断 |
| 调号 | 通过 | 大调 G/C 与小调 A 均正确读取 |
| 拍号 | 通过 | 3/4、6/8 的小节长度与起点 |
| Tempo Map | 通过 | 解析 `[(0,120),(4,60)]`，集成后移位并写入 MIDI |
| 回归测试 | 通过 | 阶段一 83 个用例全部通过 |
| 集成测试 | 通过 | MusicXML → SongScore → 伴奏 → MIDI → WAV |
| 异常处理 | 通过 | 缺失文件、无法解析、小调编曲、弱起编曲均有明确错误/警告 |

## 7. 第三阶段准备验收（2026-11-14）

### 7.1 干净环境重建（uv）

从空目录执行 `uv lock` + `uv sync`：解析 44 个包，创建 `.venv` 并安装成功；
Python 3.11.18、music21 10.5.2、pretty_midi 0.2.11.post0、mido 1.3.3、
soundfile 0.14.0（libsndfile 1.2.2）。在该环境中 184 个测试全部通过。

`python tools/check.py --render` 追加一次真实的 MIDI → WAV：

```
[render] python -m backend.cli.main --pattern arpeggio --json
[render] ok
```

结果：16 小节 / 64 拍 / 48.0 s；MIDI 2 轨、480 PPQ、80 BPM；WAV 50.887 s、
44.1 kHz、peak 0.890、RMS 0.1520、clipping 0。与阶段一基线一致。

结论：**依赖复现验收通过**（uv 路径）。conda 与离线 wheel 路径保留为备选。

### 7.2 MIDI Tempo Map

- `set_tempo` 由 mido 写入，拍位经 `TempoMap` 换算为 tick，不再使用 pretty_midi
  私有字段；`grep` 结果仅剩文档字符串说明。
- `tempo_changes.musicxml`（4 拍处 120→60 BPM）解析为 `[(0,120),(4,60)]`，
  插入 4 小节前奏后移位为 `[(0,120),(20,60)]`，写出的 `set_tempo` tick 为
  `[0, 9600]`，pretty_midi 回读时间为 `[0.0, 10.0]`。
- 同拍重复变速点保留后一个并产生 warning；负数拍位/非法 BPM 被拒绝。

### 7.3 Tie 边界

| 场景 | 结果 |
| --- | --- |
| C4 START → C4 STOP | 合并为 1 个音符，时值 2 拍 |
| START → CONTINUE → STOP | 合并为 1 个音符，时值 3 拍 |
| C4 → C4 无 Tie | 保持 2 个音符 |
| C4 START → D4 STOP | 不合并，2 个音符 + 两条 warning |
| 同音高不同声部 | 不合并 + warning |
| 时间不连续 | 不合并 + warning |
| 只有 START | 保留原音符 + warning |

### 7.4 和弦评测集

| 数据集 | 小节 | Top-1 | Top-3 | 根音 | 品质 | 转位 |
| --- | --- | --- | --- | --- | --- | --- |
| c_major_progression | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| f_major_progression | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| g_major_cadence | 4 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

数据集 8 条、30 个窗口，覆盖七和弦、转位、借用与挂留，但仍以分解进行为主，只能防回归，
不能代表真实精度。

### 7.5 人工试听

项目开发者已于 2026-11-14 试听三份参考 WAV，主观感受未发现明显问题（旋律/节奏/连贯性）。

仍需完成的是**专业抽检**：请一位懂钢琴或伴奏的人对和弦、低音进行、声部安排做一次集中评估。在此之前，"和声与编曲合理性"不作为已通过项。

- `storage/audio/poc-block-C-80bpm.wav`
- `storage/audio/poc-arpeggio-C-80bpm.wav`
- `storage/audio/poc-bass_chord-C-80bpm.wav`

可逐项填写的表格见 [listening-checklist.md](listening-checklist.md)。

### 7.6 自动质量评价报告（2026-11-14）

新增 `backend/evaluation/`，CLI 每次生成后自动写出
`storage/reports/<song_id>-evaluation.json`。以 arpeggio POC（`--no-render`）为例：

```
26 pass / 0 warn / 0 fail / 4 skip，manual_review_required = false
```

实际渲染（`tools/check.py --render`）时：

```
37 pass / 0 warn / 0 fail / 1 skip，manual_review_required = false
```

- 结构：音符时间轴、小节连续、MIDI 绑定、轨道一致、段落覆盖、和弦时间轴、Tempo Map 全部通过；
  无 key/time 事件、无休止符时对应检查显式 SKIP，而不是静默通过。
- MIDI：140 个 Note On/Off 配对、tick 级 Tempo 对齐、轨道/通道/音色、文件长度均通过。
- 和声：50/50 强拍音为和弦音，低音与和弦根音一致（风险提示指标）。
- 编曲：左手 [36,57] / 右手 [60,81]、低音跳进 ≤12 半音、密度 2.25 音/拍、9 音/小节分解型。
- 音频：`--no-render` 时显式 SKIP；实际渲染时执行解码、削波、静音、DC、时长检查。
  FluidSynth 混响会产生约 2–3 秒尾部，`audio_edges` 允许 4 秒以内尾音，
  只有更长的异常尾部或明显延迟起音才给 WARN。

测试覆盖了故意破坏的样本（时间轴断裂、未配对 Note On、速度不一致、错误和弦、左手越界、
削波/静音/过短 WAV），确认报告会给出 FAIL 或 WARN，而不是一律通过。

## 8. 阶段三 P0：小调 / 转位 / 人工校正（2026-11-14）

| 验收点 | 实际执行 | 结果 |
| --- | --- | --- |
| 自然小调 / 和声小调三和弦 | `diatonic_chord(9, degree, mode=...)` | A 自然小调 Am/Bdim/C/Dm/Em/F/G；和声小调出现 E 大三与 G#dim |
| 小调 MusicXML 编曲 | `--musicxml a_minor_progression.musicxml --pattern arpeggio` | 12 小节 / 28.8 s，WAV 31.649 s、peak 0.89、RMS 0.1206，无解析警告 |
| 转位识别 | `c_over_e.musicxml` | 选中 C/E（root 0，bass 4，inversion 1） |
| 人工改和弦 | `manual_edit` + `build_score_from_analysis` + FluidSynth | 主歌首小节改为 Am，MIDI/WAV 重新生成成功；旧版本按 digest 判为过期 |
| 锁定与恢复 | `test_chord_editing.py` 8 项 | 全部通过 |

和弦评测集扩充为 8 条（含 A 小调 i–iv–V–i、Cmaj7/Dm7/G7、G7/B、借用 Fm、Csus4/Gsus4）、30 个窗口，五项指标均为 1.00；
数据集仍然偏简单，不能据此宣称实用精度。

### P1：七和弦与转位（2026-11-14）

| 验收点 | 实际执行 | 结果 |
| --- | --- | --- |
| 七和弦识别 | `c_major7_progression.musicxml` | Cmaj7 / Dm7 / G7 / Cmaj7，四项品质全部正确 |
| 七和弦转位 | `g7_first_inversion.musicxml` | 第一小节 G7/B（bass 11，inversion 1），第二小节 G7 |
| 三和弦优先级 | 原 C/F/G/C 与 A 小调数据集 | 七音未出现时仍选三和弦，无回归 |
| 七和弦编曲 | `--musicxml c_major7_progression.musicxml --pattern block` | 12 小节，MIDI 90 音，WAV 31.695 s、peak 0.89、RMS 0.0772，评价 37 pass / 0 warn |


### P2：挂留 / 增三 / 借用和弦 / 转调（2026-11-14）

| 验收点 | 实际执行 | 结果 |
| --- | --- | --- |
| 挂留和弦 | `suspended/c_sus.musicxml` | Csus4 / C / Gsus4 / G，无转调警告 |
| 增三和弦 | `parse_chord("Caug")`、`CHORD_INTERVALS` | Caug 可解析并按主/中音生成候选 |
| 借用和弦 | `borrowed/c_major_borrowed.musicxml` | C / Fm / G / C，`key_segments == ()`，未被误判为转调 |
| 转调分段 | `modulation/c_to_g.musicxml` | 段落 C 0–24 拍、G 24–32 拍；警告 `modulation to G major at beat 24` |
| 转调编曲与评价 | `--musicxml c_to_g.musicxml --pattern block` | 16 小节，110 音，WAV 41.30 s（38.40 s 乐谱 + 混响尾），评价 37 pass / 0 warn / 0 fail |

转调检测基于按小节的调性动态规划，需要连续两小节自然音支撑；因此单小节借用和弦不会被当作转调，
而真正的转调会以第一个非自然音所在小节为边界。该规则对“段落结束在属和弦”的进行可能偏保守，
属于后续需要更难标注集校准的部分。

## 9. 阶段四：五线谱图片识别（2026-11-14）

### 9.1 环境

| 组件 | 版本 / 位置 |
| --- | --- |
| Audiveris | 5.11.0，`tools\audiveris\`（windowsConsole 包，内置 JRE；AGPL-3.0） |
| 调用方式 | 独立 `java -cp app/* Audiveris -batch -export` 子进程 |
| 排版工具 | LilyPond 2.24.4（`tools\lilypond\`），仅用于生成测试图片 |
| 图片渲染 | pypdfium2 5.15.2，300 dpi |
| 许可证 | Audiveris AGPL-3.0，PoC 不修改源码 |

### 9.2 测试图片集

`backend/tests/fixtures/score_images/` 共 10 张 PNG，参考真值为
`backend/tests/fixtures/musicxml/` 中人工核对的 MusicXML（不是 Audiveris 输出）。

| 图片 | 识别结果 | 备注 |
| --- | --- | --- |
| `c_major_basic-p1.png` | ✅ partial | 8 个音高全对；末尾三个四分音符被量化成 2/3 拍 |
| `rests_dotted-p1.png` | ✅ partial | 附点与休止符 |
| `accidentals-p1.png` | ✅ partial | 升号 / 还原号 |
| `time_6_8-p1.png` | ✅ partial | 6/8 |
| `triplets-p1.png` | ✅ partial | 三连音 |
| `grand_staff-p1.png` | ✅ partial | 大谱表合并为单 Part，低音 2 音遗漏（8→6） |
| `a_minor-p1.png` | ❌ failed | `No system found` |
| `time_3_4-p1.png` | ❌ failed | `No system found` |
| `tie_across_bar-p1.png` | ❌ failed | `No system found` |
| `c_over_e-p1.png` | ❌ failed | `No system found` |

失败集中在 2–5 个音的稀疏谱例；同样的 a 小调内容复制成 4 小节后可识别，已记录为
Audiveris 的 system 检测限制，未通过修改参考真值来掩盖。

### 9.3 识别质量（与人工参考对比）

| 图片 | 匹配/参考 | note_recall | onset_accuracy | duration_accuracy | 调性 | 拍号 |
| --- | --- | --- | --- | --- | --- | --- |
| `c_major_basic` | 7/8 | 0.875 | 0.875 | 0.875 | ✅ | ✅ |
| `grand_staff` | 6/8 | 0.750 | 0.750 | 0.750 | ✅ | ✅ |

容差 0.35 拍，仅用于对比指标，不参与编曲。

### 9.4 端到端

```powershell
python -m backend.cli.main --image backend\tests\fixtures\score_images\c_major_basic-p1.png ^
    --reference backend\tests\fixtures\musicxml\c_major_basic.musicxml --pattern arpeggio
```

实测：

- SongScore：10 小节（4 前奏 + 2 主体 + 4 尾奏）、40 拍、20.0 s；
- 和弦：`F G C G C G F G C C`；
- MIDI：2 轨、86 音符、20.00 s；
- WAV：4,038,700 字节、44.1 kHz、峰值 0.890；
- 识别质量：`note_recall = 0.875`、onset / duration 0.875、调性与拍号一致，等级 **B**；
- 自动评价：31 pass / 5 warn / 0 fail / 2 skip，`manual_review_required = true`；
- `final_bar_repaired = true`（Audiveris 丢掉第二小节尾部 1 拍休止）。

### 9.5 阶段四验收对照

| 验收点 | 实际执行 | 结果 |
| --- | --- | --- |
| 标准五线谱图片 → MusicXML | `c_major_basic-p1.png` → `.mxl` | ✅ 通过 |
| 复用现有 MusicXML 解析 | `musicxml_parser.parse_musicxml` | ✅ 未复制解析逻辑 |
| SongScore → 伴奏 → MIDI | `generate_from_image` | ✅ 86 音符 |
| 渲染 WAV | FluidSynth CLI | ✅ 20.9 s、peak 0.890 |
| 与人工参考对比 | `compare_with_reference` | ✅ recall 0.875 |
| 输出质量报告 | `storage/reports/...-evaluation.json` | ✅ B 级、5 warning、需人工复核 |
| 失败可定位 | `No system found` + 日志 | ✅ 4 例，未伪装成功 |

### 9.6 阶段四点一：识别质量分级与硬和弦集

| 验收点 | 证据 | 结果 |
| --- | --- | --- |
| OMR 质量进入统一报告 | `recognition_validator.assess_recognition` + `evaluate_song(recognition=...)` | ✅ 6 个 section |
| 0.875 recall 不再“零警告” | `c_major_basic` → B 级、5 warning、`manual_review_required=true` | ✅ |
| 低质量触发校正 | `test_evaluation.py`：recall 0.5 → C/FAIL；失败 → D | ✅ |
| 大谱表低音丢失归因 | `tools/diagnose_grand_staff.py`：Audiveris `.mxl` 只有 6 个高音音、无低音谱表 | ✅ OMR 阶段，非解析器 |
| 4 张失败图受控实验 | `tools/omr_experiments.py`：4×5 变体全部 `No system found` | ✅ 引擎限制 |
| 硬和弦 Dev/Held-out | 20 + 10 乐句、124 窗口、按乐句拆分 | ✅ |
| 和弦基线 | Dev Top-1 0.912；Held-out 0.909；Top-3 1.000；转调 recall/precision 1.0、边界晚 2 小节 | ✅ 已记录 |
| 不改算法 | 仅新增数据与评测；`chord_analysis.py` 未改动 | ✅ |

## 10. 未解决问题与技术风险

1. **编曲范围受限**：弱起/不规则小节、同曲中途变拍号仍不支持；大调、自然小调、和声小调
   均可解析并编曲，遇到不支持结构时集成层会明确报错。
2. **和弦推断仍有边界**：覆盖三和弦、sus2/sus4、aug、maj7/min7/dom7/m7b5、同名大小调借用
   与按小节转调；转调规则保守，人工校正已提供 API，尚无 UI。硬评测集暴露
   “每小节两个和弦”按单窗口建模会整体判错，需要后续引入窗口切分。
3. **MIDI 时间轴为自研实现**：pretty_midi 私有 API 已移除，改为 mido + `tempo_map`；
   新风险是自研 tick 换算与 mido 版本兼容，需持续用 `tempo_changes` 回读测试覆盖。
4. **WAV 尾部混响约 2–3 秒**：刻意保留；若需要精确对齐，后续增加可配置裁剪。
5. **pytest 临时目录受限**：继续使用 `storage/test-artifacts/`；沙箱遗留的
   `.pytest_tmp`、`.tmp`、`pytest-cache-files-*` 无法删除，已在 `.gitignore` 排除。
6. **沙箱内 pip 仍不可用**：pip 的临时解包目录被权限策略拒绝，依赖通过
   `tools/bootstrap_wheels.py` 安装；在正常（非沙箱）机器上 `environment.yml` /
   `pip install -r backend/requirements.txt` 可正常使用。
7. **pyfluidsynth 仅在 DLL 可见时可用**：把 FluidSynth 的 `bin` 目录加入 `PATH` 后，
   `import fluidsynth`、加载 SoundFont、`get_samples()` 均已验证通过；音频渲染仍走
   CLI，避免运行时依赖 DLL 搜索路径。
8. **专业抽检未完成**：项目开发者已试听三份参考 WAV 并未发现明显问题；和弦、低音进行、
   声部安排是否专业合理，仍需一位懂钢琴/编曲的人做一次集中抽检。
9. **OMR 边界**：6/10 图片产出 MusicXML、5/10 可形成 SongScore；短小稀疏谱例
   `No system found` 经 20 次变体实验仍无改善，归类为引擎限制；大谱表低音丢失在
   Audiveris 导出阶段，需等引擎升级或换 OMR 才能根治。
10. **识别校正编辑未实现**：M5.2 提供原图/乐谱对照与 A/B/C/D 分级，尚不能在页面上
    修改音符或和弦（M5.3 / M5.4）；当前修改仍通过 JSON/MusicXML 完成。

## 10. 阶段五 M5.0 / M5.1（2026-11-14）

| 测试文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| `test_api_m5.py` | 6 | codec 往返、健康检查、歌曲、revision、陈旧标记、job |
| `test_api_m5_recognition.py` | 3 | 上传 → 后台识别 → `needs_review`（grade B / manual true）；坏图 `failed` 且无 revision；不支持类型 400 |
| `test_omr.py`（新增 3 例） | 11 | 图像 staff 数估计、grand-staff 缺低声部必须人工复核、CLI JSON 保留 grade/warnings |

全量：**220 passed**；`ruff check backend tools` 0；`compileall` 通过。

验收点：warning 链路 `ScoreRecognitionResult → recognition_validator →
MusicEvaluationReport → evaluation JSON → API` 均有断言；`c_major_basic` 仍为
grade B，不会被改写为 A。

## 11. 阶段五 M5.2（2026-11-14）

### 11.1 自动化测试

`test_api_m5_recognition.py` 的 3 个用例已扩展到 M5.2 接口：识别完成后
`GET /songs/{id}` 的 `latest_recognition.grade == "B"`、`manual_review_required` 为真、
`issues` 含 `measure_duration`；`GET /assets/{id}/file` 返回 `image/*`；
`GET /songs/{id}/score/musicxml` 返回含 `<score-partwise` 的文本。

全量：**220 passed**；`ruff check backend tools` 0；`compileall` 通过。

### 11.2 前端构建

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `tsc --noEmit` | 通过 |
| 生产构建 | `vite build` | 通过：`index-B87NuXm5.js` 1,458,019 B、`index-s_ZZhn7t.css` 3,218 B，5.45 s |

说明：本沙箱禁止 Node 以管道方式 spawn 子进程，`npm install` 需要
`--ignore-scripts`，`vite build` 的 esbuild 需要一次 `danger-full-access` 才能完成；
这是环境限制，不是前端代码错误。

### 11.3 端到端冒烟（真实服务）

`tools/smoke_m52.py` 对 `127.0.0.1:8000` 执行完整用户流程：

| 项目 | 实际结果 |
| --- | --- |
| 识别状态 | `needs_review` |
| 分级 | `B`，`manual_review_required=true` |
| 逐小节问题 | `["measure_duration"]` |
| 警告 | 无调号（按 C 大调）、无速度（按 120 BPM） |
| MusicXML | 5,933 字符，`<?xml version="1.0" encoding="UTF-8"?>` 开头 |
| 歌曲详情 | `latest_recognition.grade == "B"` |
| 工作台页面 | `GET /app/` → 200（SPA 外壳） |

### 11.4 未完成的验证

Edge headless 截图在当前沙箱不可用（`Failed to grant sandbox access ... 拒绝访问 0x5`、
`Lock file can not be created`、mojo `platform_channel` 检查失败），因此
**OSMD 实际渲染效果尚未被浏览器截图确认**；已验证的是类型检查、构建产物、
MusicXML 接口与页面 HTTP 200。视觉验收需在无沙箱的桌面环境补做。

## 12. 阶段五 M5.3 音符修正（2026-11-14）

### 12.1 自动化测试

| 测试文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| `test_api_m5_edit.py` | 4 | 保存修订（`manual`、parent、note_count 不变、pitch 62、OMR 修订保留 pitch 60、旧分析/伴奏 stale）；音符越界 400；改拍号 400；改小节网格 400 |

全量：**220 passed**；`ruff check backend tools` 0；`compileall` 通过。

### 12.2 前端构建

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `tsc --noEmit` | 通过 |
| 生产构建 | `vite build`（`base="/app/"`） | 通过：`index-Cp0mIWW-.js` 1,462,152 B、`index-BHtFN4Ok.css` 4,405 B，6.13 s |

修正：M5.2 构建的 HTML 引用 `/assets/...`，而页面挂在 `/app/`，真实浏览器会 404；
本次在 `vite.config.ts` 增加 `base: "/app/"` 后，`dist/index.html` 引用
`/app/assets/...`，服务器实测 JS/CSS 均返回 200。

### 12.3 端到端冒烟（真实服务）

`tools/smoke_m52.py` 增加编辑步骤后的实际结果：

| 项目 | 实际结果 |
| --- | --- |
| 识别状态 / 分级 | `needs_review` / `B`，`manual_review_required=true` |
| 逐小节问题 | `["measure_duration"]` |
| MusicXML | 5,933 字符 |
| 工作台页面 | `GET /app/` → 200 |
| 保存修正 | revision 2、`source=manual` |
| 编辑后音高 | 62（C4→D4） |

### 12.4 已知限制

- OSMD 仍渲染原始识别 MusicXML；修正只体现在音符表与新修订中。重新渲染需要
  SongScore→MusicXML 导出器，留待后续。
- 小节网格（小节数量/起始拍/时长）与拍号事件暂不允许编辑，避免与时间轴不一致。
- 浏览器内的可视化验收仍受沙箱限制，未做截图。

## 13. 阶段五 M5.4 和弦编辑与伴奏（2026-11-14）

### 13.1 自动化测试

| 测试文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| `test_api_m5_chords.py` | 7 | 自动窗口与候选排序；改 Am 并锁定、restore-all 回到 C；按 2.0 拆成 3 窗口、0.1 被拒；单窗口恢复；非法性质/转位 400；block 伴奏 ready（tempo 100、2 小节、MIDI `audio/midi`），改和弦后 `stale`；arpeggio 渲染 WAV |
| `test_api_m5_recognition.py` | +1 | 末小节 3 拍 → 补齐为 4 拍、`final_bar_repaired` issue、和弦窗口覆盖 8 拍、伴奏 `total_beats=8` |

全量：**228 passed**；`ruff check backend tools` 0；`compileall` 通过。

### 13.2 前端构建

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `tsc --noEmit` | 通过 |
| 生产构建 | `vite build`（`base="/app/"`） | 通过：`index-BJ9-o24L.js` 1,467,440 B、`index-XJtmqxMl.css` 5,550 B，7.11 s |

构建仍需一次 `danger-full-access`（esbuild 子进程 `spawn` 在沙箱内 EPERM），
与应用代码无关。

### 13.3 端到端冒烟（`tools/smoke_m54.py`，真实 uvicorn）

| 步骤 | 实际结果 |
| --- | --- |
| 识别 | `needs_review` / grade B / `manual_review_required=true` |
| 自动和弦 | `["C","G"]`；C 候选 `C 2.8 / Dm7 2.1 / Fmaj7 2.1` |
| 人工改和弦 | 窗口 0 → `Am`，`source=manual`、锁定 |
| 拆分 2.0 拍 | `[(0.0,2.0),(2.0,2.0),(4.0,4.0)]` |
| 生成伴奏 | `ready / block / 100 BPM / 2 bars / 8 beats / 4.8 s / 19 notes` |
| 下载 | MIDI 200 `audio/midi` 255 B；WAV 200 `audio/wav` 1,361,964 B |
| 改和弦后 | 原伴奏 `stale` |

### 13.4 已修复问题

- `build_score_from_analysis` 原先要求“和弦窗口数 == 小节数”，拆分后无法伴奏；
  改为检查窗口首尾相接、覆盖 `parsed.total_beats`，body 位移使用窗口自身
  `start_beat`，支持一小节多个和弦。
- Audiveris 输出末小节 3 拍（trailing rest 丢失）会让伴奏构建报
  `"pickup or irregular measures are not supported"`；识别服务现在存储前按拍号补齐，
  并保留 `measure_duration` + 新增 `final_bar_repaired` 提示。
- `ChordEditRequest.index` 曾为必填导致 422（路径已带 index），改为 `default=0`。

### 13.5 已知限制

- OSMD 仍显示原始 OMR MusicXML，编辑后的乐谱没有重新渲染（缺 SongScore→MusicXML）。
- 拆分窗口目前只能按拍位手动输入，没有拖拽/点击小节线交互。
- 伴奏生成是同步请求，FluidSynth 渲染约 1–3 秒；M5.5 再做播放与任务化导出。

## 14. M5.5：播放与导出（2026-11-14）

### 14.1 自动化检查

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 全量测试 | `python -m pytest -q` | **228 passed** |
| 统一检查 | `python tools/check.py` | ruff=ok, compileall=ok, pytest=ok |
| 前端类型 | `tsc --noEmit` | 通过 |
| 生产构建 | `vite build`（`base="/app/"`） | 通过：`index-DoeC2huW.js` 1,741.73 kB、`index-BhOlY0ox.css` 6.76 kB |

构建仍需一次 `danger-full-access`（esbuild 子进程 `spawn` 在沙箱内 EPERM），与应用代码无关。

### 14.2 MIDI 解析校验

`frontend/verify_midi.mjs` 用 `@tonejs/midi` 直接解析后端生成的伴奏 MIDI（Node 22）：

| 项目 | 实际结果 |
| --- | --- |
| ppq | 480 |
| tempo | 100 BPM（tick 0） |
| tracks / notes | 2 / 19 |
| 拍位范围 | 0.00 → 8.00 |
| 首音 | MIDI 69，beat 0.00 |

这与 `ArrangementOut.score` 的 `total_beats=8.0`、`bar_beats=4.0` 一致，说明前端的
`ticks/ppq` 换算与后端时间轴一致。

### 14.3 播放行为（代码审查 + 数据校验，未做浏览器听测）

- 变速：重新计算 `secondsPerBeat` 并从当前拍重新调度，不使用 `playbackRate`，音高不变。
- 循环：`requestAnimationFrame` 检测右边界，到 `loopEndBar + 1` 后从 `loopStartBar` 重新调度。
- 停止 / 暂停 / 跳转 / 重新调度前都 `releaseAll()` + `dispose()`，避免残留音符。
- `arrangement_out.score` 新增 `bar_beats` 与 `sections`（过滤空段落），前端据此做小节映射
  与段落按钮；`test_api_m5_chords.py` 断言 `bar_beats == 4.0` 且段落为 `["body"]`。
- 局限：沙箱内无法启动带音频的浏览器（Edge headless 也被进程沙箱 ACL 拦截），
  真实听感、自动播放策略与 OSMD 视觉结果需人工在浏览器确认；修正后的乐谱仍不在
  OSMD 中重绘，需要 SongScore→MusicXML 导出器。

## 15. macOS 环境基线（2026-11-16）

换机后的第一次完整验证，用于确认迁移包在新平台可复现阶段五状态。

### 15.1 环境

| 组件 | 版本 | 来源 |
| --- | --- | --- |
| macOS / 架构 | 26.5 / arm64 | 本机 |
| conda | 26.9.4 | Miniforge `~/miniforge3` |
| Python | 3.11.18 | `conda activate midi`（`environment.yml`） |
| FluidSynth | 2.6.2 | Homebrew `/opt/homebrew/bin/fluidsynth` |
| Audiveris | 5.11.0 macOS arm64 | 官方 dmg 解包到 `tools/audiveris/` |
| Node / npm | 22.23.5 / 10.9.9 | Homebrew `node@22` |
| SoundFont | FluidR3Mono_GM.sf3 | 随包 `assets/soundfonts/` |

### 15.2 检查结果

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 静态检查 | `python tools/check.py` | ruff=ok, compileall=ok |
| 全量测试 | `python -m pytest -q` | 228 passed，0 failed，0 skipped |
| POC 渲染 | `python -m backend.cli.main --pattern arpeggio --json` | MIDI 1.3 KB / WAV 8.6 MB |
| WAV 数值 | `soundfile` 读取 | 50.881 s、44.1 kHz、PCM_16、2 声道、峰值 0.890、RMS 0.1520 |
| 健康检查 | `curl /api/v1/health` | `{"status":"ok","schema_version":1}` |
| 工作台 | `curl /app/`、`/docs` | 200 / 200，JS 与 CSS 均 200 |
| Audiveris | `find_audiveris_root()` + `run_batch()` | 版本 5.11.0，`c_major_basic-p1.png` → `.mxl`，exit 0，8.1 s |

OMR 相关用例在本机实际执行（不是 skip）：`test_omr.py` 5 例 +
`test_api_m5_recognition.py` 中 2 例依赖引擎的用例。

### 15.3 跨平台修正

| 文件 | 修改 | 原因 |
| --- | --- | --- |
| `backend/tests/test_audio.py` | 可执行文件名接受 `fluidsynth` 与 `fluidsynth.exe` | 原断言只在 Windows 成立 |
| `backend/tests/test_api_m5_recognition.py` | 引擎缺失时 `pytest.skip` | 与 `test_omr.py` 约定一致，避免无 Audiveris 的机器误报失败 |

### 15.4 未验证项

- 浏览器内的实际听感、Tone.js 自动播放策略与 OSMD 渲染效果仍需人工确认。
- 修正后的乐谱仍显示原始 OMR MusicXML（等待 SongScore→MusicXML 导出器）。

## 16. M6.1：SongScore → MusicXML 导出（2026-11-16）

### 16.1 自动化

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 全量测试 | `python tools/check.py` | ruff=ok, compileall=ok, **259 passed** |
| 新增导出测试 | `python -m pytest backend/tests/test_musicxml_export.py -q` | 31 passed |
| 前端类型/构建 | `npm run build` | `tsc --noEmit` 通过；`index-BXBNaxZ7.js` 1,742.13 kB、`index-BhOlY0ox.css` 6.76 kB |

12 份人工校验样本的往返结果（导出 → 重新解析）：

| 样本 | 音符/Tie | 小节 | part/staff | 调号/拍号/Tempo |
| --- | --- | --- | --- | --- |
| c_major_basic / a_minor | 一致 | 一致 | 一致 | 一致 |
| grand_staff | 一致 | 一致 | 1 part / 2 staff | 一致 |
| pickup | 一致 | 1 拍弱起保持 1 拍 | 一致 | 一致 |
| tie_across_bar | 一致 | 一致 | 一致 | 一致 |
| triplets / time_3_4 / time_6_8 | 一致 | 一致 | 一致 | 一致 |
| tempo_changes（拍 4 变 60） | 一致 | 一致 | 一致 | 一致 |
| accidentals（G 大调） | 一致 | 一致 | 一致 | 一致 |
| rests_dotted / c_over_e | 一致 | 一致 | 一致 | 一致 |

### 16.2 边界行为

| 场景 | 实际结果 |
| --- | --- |
| 音符跨小节（2.0 拍起，时值 6） | 拆成 START + STOP，重新解析后时值仍为 6 |
| 同谱表两个声部 | 重新解析 voice_id 仍为 1 / 2 |
| 同声部音符重叠 | 第二个音写入额外声部，导出 warnings 记录 |
| 小节内调号变更（拍 2） | 前移到下一小节线（拍 4），warning 计数 1 |
| 缺失 Part 记录 | 派生出 P1/Piano 并 warning |
| 无小节乐谱 | `ValueError` |
| 复杂时值（0.75 / 1.25 / 1.5 / 2.5 / 3.25） | 拆成带 Tie 的简单时值，重新解析后总时值不变 |
| 重复导出 | XML 字节一致 |

### 16.3 真实服务端到端

| 步骤 | 结果 |
| --- | --- |
| 上传 `c_major_basic-p1.png` 并识别 | `needs_review` / grade B |
| `source=revision`（修订 1，omr） | 200，4,457 字节，`X-Score-Revision: 1` |
| 修改首音 60 → 62 并保存 | 修订 2，`source=manual` |
| 再次 `source=revision` | `X-Score-Revision: 2`；重新解析音高 62；两小节 4/4 不变 |
| `/app/` 与新 JS/CSS | 200 / 200 / 200 |

### 16.4 未覆盖

- OSMD 在浏览器中的实际视觉结果仍需人工确认（本会话无交互式浏览器）。
- 力度、发音法、踏板、歌词、排版不进入导出；以 MIDI/WAV 与原始 OMR MusicXML 为准。


## M6.2 简谱识别（2026-11-17）

执行环境：macOS 26.5 arm64，conda `midi`（Python 3.11.18），OpenCV 5.0.0.93，
RapidOCR 1.4.4 / onnxruntime 1.32.0，FluidSynth 2.6.2。

### 自动化

```bash
python tools/check.py
# ruff=ok, compileall=ok, pytest=ok
# 270 tests collected, 1 skipped（简谱真实图测试默认跳过）
```

`backend/tests/test_jianpu.py` 覆盖：时值（四分/附点/八分/十六分/延音）、A 大调
音高映射（base 3）、延音线与末小节补齐、八度点（±2）、休止、超拍裁剪、头部解析、
缺失开头小节线；`JIANPU_REFERENCE_IMAGE=...` 时额外验证 42 小节/154 音符/首音 64,69。

### 参考图端到端

```bash
PYTHONPATH=storage/worktmp/pylibs python -m backend.cli.main \
  --jianpu storage/worktmp/jianpu/ref.jpg --pattern arpeggio --base-octave 3 --json
```

| 项目 | 实际结果 |
| --- | --- |
| 识别状态 | ok，engine=rule_based_jianpu，42 小节，154 音符 |
| 调性/拍号/速度 | A major / 4/4 / 80 BPM |
| 伴奏 | 50 小节（4+42+4），446 MIDI 音符 |
| MIDI | storage/midi/jianpu-980c1b9e2b-arpeggio.mid |
| WAV | 152.841 s，44.1 kHz，立体声，峰值 0.890，RMS 0.1416，削波 0 |
| 字符纠错 | 第 4 行第 3 小节末尾 `6` 曾被读成 `4`，已由闭孔数量特征修正 |
| 警告 | 头部漏识别 `4/4`；第 24、42 小节末音补齐到 4 拍 |

### API / 工作台

`POST /api/v1/songs/{id}/recognitions` 携带 `{"kind":"jianpu"}` 时：
- `engine=rule_based_jianpu`，`mxl_asset_id=null`；
- 生成 revision（`source="omr"`，154 音符），grade A，状态 completed；
- 工作台可选择“简谱（数字谱图片）”，后续校对/和弦/伴奏流程与五线谱一致。

### 结论

简谱链路已能真实跑通，但不是“免校对”：参考图中的 4/6 混淆已修正，但拍号/八度基准
需要人工确认。验收时应以 `docs/jianpu.md` 的逐行人工核对结果为准，不能只看 MIDI/WAV
是否生成。

## M6.3 谱面和弦预填 + 主体重复 / 歌曲曲式（2026-11-17）

执行环境：macOS 26.5 arm64，conda `midi`（Python 3.11.18），OpenCV 5.0.0.93，
RapidOCR 1.4.4 / onnxruntime 1.32.0，FluidSynth 2.6.2，Node 22。

### 自动化

```bash
python tools/check.py
# ruff=ok, compileall=ok, pytest=ok
# 274 tests collected, 273 passed, 1 skipped（简谱真实图测试默认跳过）

JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py -q
# 14 passed
```

新增/扩展覆盖：

- 谱面和弦文本归一化、合并标签拆分、`Fm→F#m` / `Cm→C#m` 调性纠错；
- `GET /chords` 使用 `metadata["chord_grid"]` 预填，`source="printed"`；
- `PATCH /chords/{index}` 的 `symbol`（`E/G#`：root 4 / bass 8 / inversion 1 / manual）；
- `restore-all` 回到谱面网格；
- `POST /arrangements` 的 `body_repeats=2` + `song_sections=true`（12 小节，
  `intro/body/body_2/outro`，尾奏末和弦回主和弦）；
- 参考图 43 个和弦窗口、第 14 小节 `C#m` + `F#m`。

### API 端到端

| 步骤 | 实际结果 |
| --- | --- |
| 创建歌曲 + 上传参考图 + `kind=jianpu` | run completed，42 小节 / 154 音符 |
| `GET /songs/{id}/chords` | `source="printed"`，43 窗口，首窗口 `A` @ beat 0 |
| `PATCH /chords/26 {"symbol":"E/G#"}` | 200，root 4 / bass 8 / inversion 1 / manual |
| `POST /arrangements`（2 遍主体 + 歌曲曲式） | 92 小节 / 842 音符 / 276 s；sections 1–4 / 5–46 / 47–88 / 89–92 |

### 音频

```bash
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern arpeggio --base-octave 3 --json
```

| 项目 | 实际结果 |
| --- | --- |
| 识别 | 42 小节，154 音符，A major / 4/4 / 80 BPM，43 和弦窗口 |
| 伴奏 | 92 小节（4 + 42×2 + 4），842 MIDI 音符 |
| MIDI | `storage/midi/jianpu-980c1b9e2b-arpeggio.mid` |
| WAV | 278.841 s，44.1 kHz 立体声，峰值 0.890，RMS 0.1507，削波 0 |
| 警告 | 头部漏识别 `4/4`；第 24、42 小节末音补齐；第 25 小节谱面和弦漏识别按 `A` 预填 |

评估报告 `storage/reports/jianpu-980c1b9e2b-arpeggio-evaluation.json`：
结构/MIDI/音频检查通过；和声检查提示 5 处 `E/A` 低音不在 E 和弦内（谱面即如此记写），
编曲检查提示 2 个小节分解和弦 18 个音（预期 9），`manual_review_required=true`。
这些是风险提示，不是数据错误。

### 结论

P0/P1 全链路已跑通：谱面和弦可预填、可人工修正，伴奏长度/曲式接近原唱，而不是
42 小节单遍。谱面和弦 OCR 仍是实验能力，必须在工作台确认漏检/低置信度项。


## M6.4 编排分析计划（Phase A）

### 自动化

```bash
python -m pytest backend/tests
# 284 passed, 1 skipped

JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py
# 14 passed
```

新增 `backend/tests/test_arrangement_plan.py`（8 个）：罗马数字/功能、`V/A` 斜线低音、
PAC/IAC/HC、密度拱形/JSON、MusicXML 推断和弦、空谱拒绝；`test_cli.py` 增加
`--plan` JSON 用例；参考简谱测试增加 42 小节/11 乐句/PAC 断言。

### 参考曲计划

```bash
python -m backend.cli.main --jianpu storage/worktmp/jianpu/ref.jpg --plan --json \
  > storage/worktmp/arrangement_plan.json
```

| 项目 | 结果 |
| --- | --- |
| 全曲 | 42 小节，A major，4/4，80 BPM |
| 乐句 | 11 个 4 小节乐句（最后一组 2 小节） |
| 和弦 | 43 个谱面窗口；开头 `I → V/A → IV64 → iv64` |
| 终止 | 最后两小节 `V → I` 判 `PAC`；第 13–16、21–24 小节判 `HC` |
| 密度 | HD 1.0–2.0，VD 2–3，尾句 `outro_sustain` |
| 警告 | 6 个乐句未检测到终止式；识别警告保留在计划中 |

### 结论

Phase A 只做分析，MIDI/WAV 与 M6.3 一致（未重新渲染）。乐句边界目前固定，
终止式/张力是启发式；这些结果用于复核“应该怎样编”，还不是最终织体。

## M6.5 跨小节延音弧修正

### 自动化

```bash
python -m pytest backend/tests
# 284 passed, 1 skipped（285 collected）

JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py
# 14 passed
```

新增 `_has_tie_arc`（小节线附近细长弧线检测）与
`test_merge_tied_notes_uses_detected_arc_for_partial_bar`；参考图断言更新为
42 小节 / 154 音符 / 8 处跨小节延音。

### 试听

| 项目 | 结果 |
| --- | --- |
| 文件 | `storage/audio/jianpu-980c1b9e2b-texture-preview-v3.wav` / `.mid` |
| 结构 | 50 小节，509 音符（154 旋律 + 355 伴奏），99 处不同音高 legato |
| WAV | 152.712 s，44.1 kHz 立体声，峰值 0.890，RMS 0.0970，削波 0 |
| 45 秒处 | 跨小节长音从 44.625 s 持续到 47.25 s，不再在 45.0 s 重新起音 |

结论：同音高延音弧按一个音处理；不同音高弧线仍是两个音，但做 legato 连接。


## M6.6 texture 乐句织体

### 自动化

```bash
python -m pytest
# 287 passed, 1 skipped（288 collected）

JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py
# 14 passed
```

新增 `test_texture_pattern_keeps_melody_and_phrase_plan`（MusicXML）、
`test_texture_pattern_via_api`、`test_texture_pattern_for_musicxml`（CLI）。

### 参考曲渲染

| 项目 | 结果 |
| --- | --- |
| 结构 | 92 小节（4 前奏 + 42×2 主体 + 4 尾奏），276.0 秒 |
| 音符 | 817（右手旋律 308；左手伴奏 509） |
| legato | 198 处不同音高相邻旋律 |
| 文件 | `storage/audio/jianpu-980c1b9e2b-texture.wav` / `.mid` |
| MIDI | 275.941 秒，817 音符 |
| WAV | 278.718 秒，44.1 kHz 立体声，峰值 0.890，RMS 0.0965，削波 0 |

结论：`texture` 已把“旋律引导 + 乐句织体”接入产品链路；听感仍需人工确认，
尤其左手密度、旋律与伴奏平衡、前奏/尾奏衔接。

## M6.7 表情层、旋律引导与演奏段落

### 自动化测试

```bash
python -m pytest backend/tests -o addopts='' -q
# 293 passed, 1 skipped（294 collected）
python tools/check.py --render
# ruff=ok, compileall=ok, pytest=ok, render=ok
```

新增 `backend/tests/test_phase_c.py`：

- 表情计划确定性、力度范围、`at_beat`；
- texture 表情生成 CC64，并写入/回读 MIDI；
- 关闭表情后无 CC；
- `_guide_bars` 包含乐句头/终止/段落头；
- 段落 PUT/GET 的弱起、过渡、lead-in 计算和非法拍位 400；
- 伴奏返回 `expression`/`melody_mode`/`segments`。

### 参考曲渲染（texture + guide）

| 项目 | 结果 |
| --- | --- |
| 结构 | 92 小节（4 前奏 + 42×2 主体 + 4 尾奏） |
| 音符 | 943（右手 434 = 118 旋律 + 316 织体；左手 509） |
| 踏板 | 189 个 CC64 |
| MIDI | `storage/midi/jianpu-980c1b9e2b-texture.mid`，275.984 s |
| WAV | `storage/audio/jianpu-980c1b9e2b-texture.wav`，278.763 s |
| 音频 | 44.1 kHz 立体声、峰值 0.890、RMS 0.0881、削波 0 |

结论：Phase C 已把乐句表情、引导旋律和用户段落接入产品链路；`throughout` 仍是
默认旋律模式，`block`/`arpeggio`/`bass_chord` 默认行为未变。听感、踏板密度和
段落跳转仍需人工试听确认。

## M6.8 情绪预设与速度建议

执行：

```bash
pytest -q backend/tests/test_emotion.py
pytest -q backend/tests/test_cli.py::test_emotion_recommends_tempo_and_explicit_tempo_wins
python tools/check.py
```

结果：情绪/速度目标用例全部通过；全量 300 collected，299 passed + 1 skipped。
参考简谱 `--pattern texture --melody-mode guide --emotion reverent` 输出 92 小节、60 BPM、
973 音符（406 右手 + 567 左手）、189 个 CC64，MIDI 367.979 秒；WAV 370.743 秒、
峰值 0.890、RMS 0.0711、削波 0。CLI 单元测试用 2 小节 fixture 验证显式 100 BPM 覆盖
（10 小节、24 秒）。

限制：推荐速度是规则常量；情绪不改变旋律和和弦；尚无 rubato/半踏板。

## M6.9 伴奏 A/B 对比与尾音裁剪

执行：

```bash
pytest -q backend/tests/test_audio.py::test_trim_wav_tail_keeps_duration_and_fades
pytest -q backend/tests/test_api_m5_chords.py::test_arrangement_history_and_tail_trim
python tools/check.py --render
```

结果：WAV 裁剪单测和伴奏历史 API 测试通过；全量 304 collected，303 passed + 1 skipped。

参考简谱（92 小节）两个版本：

| 版本 | 情绪/速度 | 时长 | 说明 |
| --- | --- | ---: | --- |
| A | reverent / 60 BPM | 368.0 s 乐谱，WAV 未裁剪 | 保留 FluidSynth 混响尾音 |
| B | joyful / 112 BPM | 197.143 s | `trim_tail=true`，WAV 与乐谱时长一致 |

B 的 WAV 峰值 0.890、RMS 0.1114、削波 0；A/B 列表接口按创建时间倒序返回，
历史版本带 `score_summary`。限制：A/B 为顺序试听；裁剪点固定在乐谱结束处；
历史列表最多 50 条。

### M6.9 修正验证

- 自动识别：通过生产 API 上传参考简谱并指定 `kind=auto`；Audiveris 未得到谱表后
  自动回退，最终 `status=completed`、`grade=A`、引擎 `rule_based_jianpu 0.1.0`，
  42 小节/154 音符/43 个和弦窗口，warnings 首条为“已自动改用简谱识别”。
- 伴奏平衡：joyful/112 BPM、guide、2 遍主体；右手 328 音符（118 旋律 + 210 织体），
  左手 619 音符，WAV 197.143 秒、峰值 0.890、RMS 0.1021、削波 0。
- 测试新增 `test_recognition_auto.py` 2 例；全量 304 collected / 303 passed + 1 skipped。

## M6.11 平滑切换、歌词参考与简谱视图（2026-11-24）

### 自动化

```bash
python tools/check.py --render
# ruff=ok, compileall=ok, pytest=ok, render=ok
# 305 collected, 304 passed, 1 skipped

JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py -q
# 15 passed
```

新增 `test_extract_lyrics_maps_text_to_global_bars`；参考图测试增加
`len(score.metadata["lyrics"]) == 18`、首条为第 8 小节“有敬”。

### 前端

`npm run build` 通过；产物 `frontend/dist/assets/index-BKnuCmhV.js`
（1,763.39 kB）与 `index-HlSn2EGI.css`（11.07 kB）。

### 参考图歌词

| 小节 | 文本 | 置信度 |
| --- | --- | --- |
| 8 | 有敬 | 1.000 |
| 9 | 拜的声音发出， | 0.994 |
| 11 | 从最高的山到海洋深处 | 1.000 |
| 22 | 新的眼界新的异象，新的故事新的方向. | 0.950 |

OCR 仍有错字（如“称来”），只作段落参考。歌词按行映射到小节，不逐字对齐。

### 人工确认项

- 试听 WAV 段落接段的 350 ms 交叉淡化与弱起对齐是否自然；
- MIDI FM 合成是否仍明显“电子味”；
- 简谱视图的八度点、下划线和歌词位置是否易读；
- 在真实歌曲上歌词 OCR 的错字率是否可接受。


## M6.12 段落谱面坐标与 guide 起音修正（2026-11-24）

### 自动化

```bash
python -m pytest -q
# 305 collected, 304 passed, 1 skipped

JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py -q
# 15 passed

cd frontend && npm run build
# 通过；index-BKnuCmhV.js / index-HlSn2EGI.css
```

### 验证点

- 谱面第 8 小节 + 4 小节前奏 → 成品第 12 小节；段落按钮显示“谱面 8 / 成品 12”。
- guide 模式跨小节长音在段落起点从当前小节补入剩余时值，参考歌曲成品第 12
  小节正拍已有旋律（pitch 69），不再等到第 13 小节。
- 重新生成 `song_3018678e8fb3` 的 texture/passionate/guide 伴奏后，MIDI 右
  手第 12 小节有 3 个音，第 13 小节 6 个音。


## M6.13 顺序播放、收句与段落入口（2026-11-26）

### 前端

```bash
cd frontend && npm run build
# 通过；index-sOX8RfCp.js / index-HlSn2EGI.css
```

### 行为检查

- “循环”默认不勾选；选择段落从入口开始，结束后继续按曲谱顺序播放并进入尾奏。
- 有弱起的目标段若当前小节弱起拍位之后仍有旋律，接段顺延一小节，当前最后一句
  不被切断；目标强拍仍落在小节线。
- 后端无改动，沿用 305 collected / 304 passed + 1 skipped。


## M6.14 按歌词句收尾（2026-11-26）

### 后端

- `extract_lyrics` 输出增加 `line` 系统行号；`test_extract_lyrics_maps_text_to_global_bars`
  同步断言。
- `pytest backend/tests/test_jianpu.py -q` 通过（14 passed + 1 skipped）。

### 前端

```bash
cd frontend && npm run build
# 通过；index-DNUfbmEw.js / index-HlSn2EGI.css
```

### 行为检查

- “按歌词句收尾”默认开启，播放中可切换。
- 有歌词时，接段等到当前歌词句最后一个字的旋律（含延音）结束后再落弱起。
- 关闭或无歌词时，退回保当前小节快速接段。

## M6.15 统一时间轴（2026-11-29）

### 后端

```bash
python -m pytest --tb=no
# 310 passed, 1 skipped in 26.18s
```

- 新增 `backend/tests/test_timeline.py` 6 例：等长小节、barline 归属、弱起、
  4/4→3/4、多段 tempo 往返、SongScore helpers、DTO JSON。
- `test_api_m5_chords.py` 断言 arrangement 摘要的 `timeline.bars` 起点和
  `total_beats`。

### 前端

```bash
cd frontend && npm run build
# 通过；index-FrzAsrF5.js 1,767.65 kB / index-HlSn2EGI.css 11.07 kB
```

### 未覆盖

- 编曲器非均匀小节、段落存储的绝对拍位重算尚未实现（P0-2/P0-3）。

## M6.16 P0-2 编曲器时间轴（2026-11-29）

```bash
python -m pytest --tb=no
# 313 collected / 312 passed + 1 skipped
python tools/check.py --render
# ruff=ok, compileall=ok, pytest=ok, render=ok
```

- 编曲器改用 `ScoreTimeline` 的小节窗口，删除「单一拍号 + 每小节满拍」校验；
  新增 `pickup.musicxml` 编曲测试、`meter_changes.musicxml` 4/4→3/4 测试。
- body repeat 会复制 tempo/key/time 事件；`tempo_changes.musicxml` 两次重复的
  总时长为 36.0 s（修复前 38.0 s），tempo map 为
  `[(0,120),(20,60),(24,120),(28,60)]`。
- 旧测试 `test_pickup_measures_are_reported_as_unsupported` 改为
  `test_pickup_measures_are_preserved`，断言 10 小节、首小节 1 拍、后续 4 拍。
- 限制：`texture` 仍要求全曲等长小节；段落存储的绝对拍位重算仍待 P0-3。

## P0-3 段落独立存储与时间轴坐标

- 新增 `playback_segments(song_id, segments_json, updated_at)`；`PUT /segments`
  不再创建 `manual` score revision，旧伴奏不会因标注变化而 stale。
- `normalize_segments` 使用 `ScoreTimeline` 的实际小节窗口：弱起小节按 1 拍解析，
  `start_offset_beats < 起始小节实际时长`，`play_from_beat` 取目标段前 N 小节起点。
- `render_arrangement` 从 `playback_segments` 注入段落后再编曲；旧
  `metadata["segments"]` 作为兼容回退。
- 前端 `Playback` 在 `stop()`/`seekToBar()` 时清除排队接段，避免停止/跳转后执行
  过期队列。
- 结果：324 collected / 323 passed + 1 skipped；`tools/check.py` 通过。


## GlobalArrangementPlan

- `backend/tests/test_global_plan.py`：section/phrase 覆盖、力度范围与 intro/body 差异、编曲 metadata。
- 全量 324 collected / 323 passed + 1 skipped。

## M6.15 动机前奏/尾奏

- 新增 `test_texture_motif_quotes_source_in_intro_and_outro`。
- 2 小节前奏 + 2 小节尾奏引用 16 个动机音符，尾音为主音，score validate 通过。
- 全量 325 collected / 324 passed + 1 skipped；ruff/compileall 通过。

## M6.18 全局密度伴奏

- 新增 `test_global_density_thins_low_density_accompaniment`：开启后音符数减少且 validate 通过。
- 全量 329 collected / 328 passed + 1 skipped；新增 `test_high_density_expands_the_pattern`（三种 pattern）。

## M6.19 间奏段

- 新增 `test_interlude_bars_are_inserted_before_the_outro`、`test_texture_rejects_interlude_until_it_is_implemented`。
- 全量 331 collected / 330 passed + 1 skipped。

## M6.20 间奏全局计划

- 新增 `test_global_plan_includes_the_instrumental_interlude`。
- 全量 332 collected / 331 passed + 1 skipped。

## M6.21 texture 非均匀小节

- 新增 `test_texture_supports_pickup_and_meter_changes`。
- 全量 333 collected / 332 passed + 1 skipped。

## M6.22 和弦置信度

- 新增 `confidence` 断言与 Brier/ECE 范围检查。
- dev 80 窗口 / held-out 44 窗口 Top-1 1.000；Brier 0.010/0.011，ECE 0.095/0.102。
- 全量 333 collected / 332 passed + 1 skipped。

## M6.24 双和弦事件

- 新增双和弦显式事件测试；全量 334 collected / 333 passed + 1 skipped。

## M6.25 间奏材料选择

- 新增 `test_select_interlude_phrase_prefers_tension_but_skips_the_final_phrase`、`test_motif_notes_can_start_from_a_selected_source_bar`。
- 手动验证参考曲间奏选择 bar 5（phrase 2）；全量 336 collected / 335 passed + 1 skipped。

## M6.26 动机展开

- 新增 `test_develop_motif_repeats_as_a_sequence_and_clips_to_room`：两次上行模进、边界裁剪、无空间时保持原样。
- 全量 337 collected / 336 passed + 1 skipped。

## M6.27 尾奏调式与踏板修正

- `test_minor_key_is_arranged_in_minor_mode` 增加尾奏 `Am` 断言。
- `test_texture_expression_writes_sustain_pedal_to_left_track` 增加同拍 CC64 唯一值断言。
- 全量 337 collected / 336 passed + 1 skipped。

## M6.28 低音声部过滤

- 新增 `test_bass_prefers_left_hand_voice_when_present`。
- 全量 338 collected / 337 passed + 1 skipped。

## M6.29 编曲计划展示

- 前端 `npm run build` 通过；后端 338 collected / 337 passed + 1 skipped。
- 计划面板为纯展示，旧伴奏缺少 `global_plan` 时自动隐藏。

## M6.30 基础 pattern 踏板

- 新增 `test_basic_pattern_expression_writes_pedal_too`：block 有 CC64，关闭 expression 后为空。
- 全量 339 collected / 338 passed + 1 skipped。

## M6.31 基础 pattern 乐句表情

- 新增 `test_basic_pattern_expression_applies_phrase_dynamics`：expression 开关会改变 block 的力度。
- 全量 340 collected / 339 passed + 1 skipped。

## M6.32 乐句级计划展示

- `test_global_plan` 增加乐句张力范围断言。
- 前端 build 通过；后端 340 collected / 339 passed + 1 skipped。

## M6.33 间奏展开控件

- API 测试断言 `interlude_development=sequence` 回显；前端 build 通过。
- 全量 340 collected / 339 passed + 1 skipped。

## M6.34 调内模进音程

- 新增 `test_sequence_interval_uses_a_diatonic_third`。
- 全量 341 collected / 340 passed + 1 skipped。
