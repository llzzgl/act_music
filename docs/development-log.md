# 开发日志

## 2026-11-12 — 第一阶段：Python 钢琴伴奏引擎 PoC

### 环境核查（先检查、后开发）

- 工作目录 `D:\LLMProject\MIDI`，初始只有 `AGENTS.md`，不是 Git 仓库。
- 系统没有可用的 Python：`py` 启动器缺失，`python.exe` 只有 Microsoft Store 占位符。
  实际使用 DSH 自带的 Python 3.12.14 创建 `backend\.venv`（`--without-pip --system-site-packages`）。
- 本机 pip 无法在沙箱临时目录写入：`PermissionError: [Errno 13] Permission denied: '*.whl.metadata'`。
  因此新增 `tools\bootstrap_wheels.py`，直接拉取 PyPI wheel 并解压到 site-packages，
  安装了 pretty_midi 0.2.11.post0、mido 1.3.3、pytest 9.2.0、PyYAML 6.0.3、numpy 2.5.4。
- 系统未安装 FluidSynth；下载 FluidSynth 2.6.2（Windows x64）到 `tools\fluidsynth\`，
  `--version` 验证支持 SF3、libsndfile 文件渲染。
- `pyfluidsynth` 可安装但导入失败（找不到原生库），改为调用 `fluidsynth.exe` 命令行。
- SoundFont 使用 MIT 许可的 `FluidR3Mono_GM.sf3`，放在 `assets\soundfonts\`。
- 过程记录：首次沙箱写入报 `SetNamedSecurityInfoW:5`，按 Windows 沙箱 ACL 诊断流程修复
  （报告在 `D:\LLMProject\MIDI-acl-recovery\`）。

### 代码

- `backend/models/song_score.py`：`SongScore`、`MusicNote`、`Chord`、`Measure`、
  `Section`、`Track`、`ArrangementConfig`、`TempoMark`、`TimeSignature`、
  `notes_by_measure`、`parse_progression`，以及完整性校验 `validate()`。
- `backend/music/theory.py`：音名/pitch class、C 大调音阶、三和弦、级数和弦、和弦解析。
- `backend/music/piano_arranger.py`：`block`、`arpeggio`、`bass_chord` 三种伴奏型与终止和弦。
- `backend/music/section_generator.py`：按调性生成 IV–V–I–V 前奏和 IV–V–I–I 尾奏。
- `backend/music/midi_generator.py`：pretty_midi 写入（两轨、480 PPQ、Tempo Map）与回读摘要。
- `backend/audio/audio_renderer.py`：查找 FluidSynth/SoundFont、CLI 渲染、峰值归一化、
  WAV 数据校验、时长校验。
- `backend/music/pipeline.py`：`PocConfig` → 16 小节 `SongScore` → MIDI → WAV。
- `backend/cli/main.py`：一条命令支持 `--pattern/--tempo/--key/--progression` 等参数。
- `backend/tests/`：7 个测试文件，共 83 个用例。

### 测试与问题修复

- 首次全量测试出现大量 `PermissionError`：pytest 的 `tmp_path` 在本机沙箱下创建
  的临时目录 ACL 会让后续进程无法枚举。改为 `storage/test-artifacts/` 自建目录
  （`conftest.py` 的 `work_dir` fixture），并关闭 pytest cacheprovider。
- 发现 `build_chords` 在末小节强制级数时会把非法级数覆盖掉而不报错；
  改为先校验所有级数（1..7），再生成和弦，测试恢复通过。
- 最终测试结果：`83 passed`（详见 `docs/test-report.md`）。
- 全流程生成：三种伴奏型 12.6 秒完成，MIDI 48.0 秒，WAV 50.887 秒、峰值 0.89、无削波。

### 文档

- 新增 `README.md`、`docs/architecture.md`、`docs/data-model.md`、`docs/test-report.md`、
  `docs/api.md`（说明第一阶段无 HTTP API）。
- 新增 `config/agent_models.yaml`、`config/runtime_models.yaml`、`.gitignore`、`.env.example`。

### 遗留

- 见 `docs/test-report.md` 的「未解决问题」小节：SoundFont 混响尾音、沙箱遗留临时目录、
  pip/ruff 不可用、小调与跨小节音符暂不支持。

## 2026-11-13 — 第二阶段：MusicXML 解析与统一音乐数据模型

### 环境

- 用 `tools/bootstrap_wheels.py` 安装 music21 10.5.2 及其依赖（chardet、joblib、
  jsonpickle、matplotlib、requests、urllib3、certifi 等）；第一次下载中断
  （`http.client.IncompleteRead`），补装 `urllib3 certifi idna charset-normalizer` 后可用。
- music21 解析时会写 `%TEMP%\music21` 缓存，沙箱拒绝：
  `PermissionError ... AppData\Local\Temp\dsh-*\music21\*.p.gz`。
  `TMP/TEMP` 指到 `storage\tmp` 反而让该目录 ACL 损坏（`icacls` 也拒绝访问），最终在
  `converter.parse` 前设置 `freezeThaw.environLocal["directoryScratch"]` 到
  `storage/worktmp/music21`，缓存写入仓库内。`environment.set()` 不可用，因为它会写
  `AppData\Roaming\music21-settings.xml`。

### 代码

- `backend/models/song_score.py` 重写为 v2：全局 `notes`、`Rest`、`Part`、
  `TieState`、`KeySignatureEvent`、`TimeSignatureEvent`、`Measure.source_measure_number`，
  `performance_notes()` 合并 Tie，`validate()` 支持弱起与跨小节音符。
- `backend/music/musicxml_parser.py`：music21 → `SongScore`，处理 PartStaff 合并、
  绝对拍位、声部、Tie、调号（含小调读取）、拍号、Tempo Map、默认值与 warnings。
- `backend/music/chord_analysis.py`：大调自然音阶和弦推断与评分；小调抛
  `UnsupportedHarmonyError("Unsupported harmony mode: minor key")`。
- `backend/music/theory.py`：新增 `parse_key_name`、`key_tonic_from_fifths`。
- `backend/music/midi_generator.py`：支持多速度（`_tick_scales`）、拍号与调号事件。
- `backend/music/pipeline.py`：`build_score_from_musicxml` / `generate_from_musicxml`，
  把解析结果加上前奏 / 尾奏并推断和弦后交给现有伴奏引擎。
- `backend/cli/main.py`：新增 `--musicxml`。
- `backend/tests/fixtures/musicxml/`：11 份人工校验样本（基础音阶、休止符/附点、
  升降号、3/4、6/8、大谱表、跨小节 Tie、小调、速度变化、弱起、三连音）。

### 测试

- 新增 `test_model_v2.py`、`test_musicxml_parser.py`、`test_chord_analysis.py`、
  `test_musicxml_integration.py`，共 33 个用例。
- 全量：`116 passed`；阶段一原有 83 个用例全部保持通过。
- 集成实测：`c_major_basic.musicxml`（2 小节）→ 10 小节伴奏（4 前奏 + 2 主歌 + 4 尾奏），
  推断和弦 `C G`；arpeggio 版 WAV 22.89 秒、peak 0.890、RMS 0.1356。
- 小调乐谱解析成功但编曲被拒绝；弱起乐谱解析成功但编曲明确报「不支持弱起/不规则小节」。

### 遗留

- 编曲暂不支持弱起、变拍号、小调；fixtures 已覆盖解析能力。
- 和弦推断仅大调自然音阶三和弦，未实现转位与人工校正接口。
- 多速度 MIDI 依赖 pretty_midi 私有字段，升级时需回归。

## 2026-11-13 —— 用 conda 管理 Python 环境（Miniforge）

### 环境

- 用户安装 Miniforge（`D:\miniforge3`，conda 26.9.4，仅 conda-forge 频道）。
- conda 默认写 `D:\miniforge3\envs`、`%USERPROFILE%` 和 `%TEMP%`，均被本机沙箱拒绝；
  因此 conda 调用统一设置 `HOME/USERPROFILE=.conda\home`、`LOCALAPPDATA=.conda\localappdata`、
  `CONDA_PKGS_DIRS=.conda\pkgs`、`TMP/TEMP=.conda\tmp`，环境建在前缀路径
  `.conda\envs\midi`（仓库内，已 gitignore）。
- 环境：Python 3.11.18。conda-forge 的 music21 只有 9.9.2、pretty_midi 只有 0.2.9，
  且没有 soundfile，因此这四个包改由 `tools/bootstrap_wheels.py` 从 PyPI 安装：
  music21 10.5.2、pretty_midi 0.2.11.post0、mido 1.3.3、soundfile 0.14.0。
- 本机 pip 仍因临时目录权限失败（`PermissionError ... .whl.metadata`），继续使用
  bootstrap 脚本；脚本新增固定版本号与 ABI 选择（只选 cp311 / win_amd64 / none-any），
  避免再次把 cp312 的 numpy 装进 3.11 环境。
- 修复一次 conda 缓存损坏：旧的 bootstrap 曾用 cp312 numpy 覆盖 conda 包，导致
  `SafetyError ... numpy/version.pyi`；改用新 `CONDA_PKGS_DIRS` 并
  `conda install --force-reinstall numpy=2.4.6 contourpy` 后恢复。
- 删除阶段一遗留的 `backend\.venv`（273 MB，Python 3.12），避免与 conda 环境混用，
  也避免 `compileall` 把 3.12 语法带进 3.11 检查。
- 补充 `pyfluidsynth==1.4.0`（可选）：把 FluidSynth 的 `bin` 目录加入 `PATH` 后，
  导入、加载 SoundFont、`get_samples()` 均验证通过；渲染仍使用 CLI。

### 代码 / 配置

- 新增 `environment.yml`（conda-forge + pip 段），用于在正常机器上
  `conda env create -f environment.yml`。
- `backend/requirements.txt` 更新为 Python 3.11 验证版本：numpy 2.4.6、scipy 1.17.1、
  music21 10.5.2、pretty_midi 0.2.11.post0、mido 1.3.3、soundfile 0.14.0、
  PyYAML 6.0.3、pytest 9.2.0、ruff 0.17.5、httpx 0.28.1。
- 新增 `ruff.toml`（py311、line-length 100），修复 31 个 lint 告警后为 0。
- `.gitignore` 增加 `.conda/`。

### 测试

- conda 环境全量复跑：`116 passed`。
- `python -m compileall -q backend`：通过（删除旧 venv 后）。
- `ruff check backend tools`：0 findings。
- CLI 三种伴奏型重新渲染，数值与阶段一一致（WAV 50.887 s、peak 0.890、
  RMS 0.0843 / 0.1520 / 0.0935）；MusicXML 集成 arpeggio 仍为 22.89 s、RMS 0.1356。

### 遗留

- 沙箱内 conda 仍只能使用仓库内前缀环境；正常机器按 `environment.yml` 建 `midi` 环境即可。
- 后续阶段的 Web/OMR 依赖（fastapi、uvicorn、python-multipart、pydantic-settings、
  opencv-python-headless、pyfluidsynth）尚未安装，留到对应阶段再补。

## 2026-11-14 —— 第三阶段准备：依赖复现、MIDI 时间轴去私有 API、Tie 与和弦评测

### 依赖

- 新增 `pyproject.toml`（运行时 + `[dependency-groups] dev`）与 `.python-version=3.11`；
  `uv lock` 解析 44 个包并生成 `uv.lock`（提交），`uv sync` 从空目录创建 `.venv` 成功。
- 依赖文档拆成四类：`docs/dependencies.md`（运行时 / 开发 / 原生 FluidSynth + Audiveris /
  SoundFont 资源）；明确 `pyfluidsynth` 不等于原生 FluidSynth。
- `backend/requirements.txt` 只保留运行时依赖，新增 `backend/requirements-dev.txt`
  （pytest、ruff、httpx）。
- 新增统一检查入口 `tools/check.py`：ruff、compileall（排除 `.venv`/`.conda`）、pytest，
  `--render` 追加一次 MIDI → WAV。干净 uv 环境中 136 个用例通过，渲染数值与阶段一一致。

### 代码

- 新增 `backend/music/tempo_map.py`：`TempoMap` / `TempoSegment`，统一拍位 ↔ 秒 ↔ tick，
  同拍变速去重并 warning，`tempo_to_microseconds`。
- 新增 `backend/music/midi_timeline.py`：mido 写入 Type-1 MIDI，conductor 轨道负责
  set_tempo / 拍号 / 调号，每个声部一条轨道；`midi_generator.write_midi` 改为委托。
- `backend/models/song_score.py`：`performance_notes(warnings=None)` 增加断 Tie 诊断；
  `SongScore` 增加 `key_signature` / `tonal_center`。
- 新增 `backend/models/chord_event.py`：`ChordEvent` / `ChordCandidate` / `ChordAnalysis` /
  `ArrangementVersion` / `chord_digest`，支持人工修改锁定与旧渲染过期判定。
- `backend/music/chord_analysis.py`：新增 `analyze_chords`（Top-K 候选），
  `infer_chords` 返回首选和弦；小调仍明确拒绝。
- 新增 `backend/music/chord_evaluation.py`：标注集加载、Top-1/Top-3/根音/品质/转位指标。
- `backend/music/musicxml_parser.py`：删除手写 Tie 警告，改用 `performance_notes(warnings)`。

### 测试与数据

- 新增 `test_tempo_map.py`（6）、`test_ties.py`（7）、`test_chord_evaluation.py`（7），
  全量 136 passed；`ruff check backend tools` 0 findings。
- 新增和弦评测集 `backend/tests/fixtures/chords/{major,minor,expected}/`：
  C/F/G 大调三条进行 + A 小调对照 + 逐窗口人工标注 JSON。
- 三种参考 WAV 的人工试听**尚未执行**，在测试报告中保持“待人工”。

### 遗留

- 和弦推断未做转位、七和弦、借用和弦与转调；评测集只有 12 个简单窗口。
- 编曲仍拒绝小调、弱起、变拍号（解析层可读）。
- 人工试听待完成；`tools/check.py --render` 只能证明链路与数据有效。

## 2026-11-14 自动质量评价（三层评价体系）

- 背景：项目开发者不具备专业乐理判断能力，人工试听不能作为唯一验收手段。用户提出
  “自动化检测 + 普通人试听 + 少量专业抽检”三层评价体系，并写入 AGENTS.md 第十七章。
- 新增 `backend/evaluation/`：
  - `evaluation_report.py`：`CheckStatus` / `CheckResult` / `CheckSection` /
    `MusicEvaluationReport` / `evaluate_song` / `format_report`。
  - `score_validator.py`：音符时值、时间轴、小节绑定、轨道一致、段落、和弦、Tempo Map、事件。
  - `midi_validator.py`：Note On/Off 配对、tempo tick 与微秒、拍号/调号、通道/音色、文件长度。
  - `harmony_validator.py`：强拍和弦音比例、低音对齐、和弦覆盖、显示符号。
  - `arrangement_validator.py`：左右手音域、低音跳进、密度、双手同音、段落、型态音数。
  - `audio_validator.py`：解码、峰值、削波、DC、采样率、时长、静音、首尾空段、跳变。
- `pipeline.build_score` 现在写入 `key_signature_events` / `time_signature_events`，
  MIDI 调号不再缺失，结构检查中的 key/time 事件不再 SKIP。
- CLI 新增 `--report-dir`、`--no-evaluate`；每次生成后写
  `storage/reports/<song_id>-evaluation.json`，JSON 报告内嵌 `evaluation`，
  人类输出打印失败/警告数量与前 5 条提示。
- 关键原则：只有可证明的数据错误用 FAIL，音乐合理性问题用 WARN（风险提示），
  不生成笼统的音乐质量分数；`manual_review_required` 只是复核提示。
- 新增 `backend/tests/test_evaluation.py`（11 例）与
  `backend/tests/fixtures/audio_reference/README.md`；全量 147 passed，ruff 0。
- 用户已试听三份参考 WAV 并反馈无明显问题；专业抽检仍待安排，测试报告中
  “和声与编曲合理性”继续标注为待专业评估。
- AGENTS.md 新增第十七章“音乐质量评价机制”，原第十七/十八章顺延为第十八/十九章。

### 遗留

- 自动评价是规则启发式：阈值（音域、密度、低音跳进）需在更多真实乐谱上校准。
- 和声检查只能提示“强拍和弦音比例低”，不能判断经过音/挂留音是否合理。
- 专业抽检尚未执行；阶段三开始前应完成一次 5–10 份乐谱的集中抽检。





## 2026-11-14 第三阶段 P0：小调、转位与人工校正

### 目标

按第三阶段计划推进「和弦分析与交互编曲」的最小闭环：小调谱面可以分析、可以编曲；
候选和弦带转位信息；用户改和弦后可以重新编曲，并让旧 MIDI/WAV 明确过期。

### 和声理论

- `backend/music/theory.py` 增加自然小调与和声小调音阶、调内三和弦品质表、
  `normalize_mode` / `scale_steps` / `scale_pitch_classes` / `diatonic_triads`，
  `diatonic_chord` 与 `build_intro/outro` 支持 `mode` 参数。
- 新增 `chord_bass_pc` / `chord_symbol(..., inversion)` / `chord_pitches(..., inversion)`；
  斜杠和弦符号（如 `C/E`）与转位低音由同一处生成。
- `key_fifths(tonic, mode)` 为解析层补调号数量；小调按关系大调计算。

### 和弦分析

- `analysis_mode(score)`：大调、自然小调、和声小调（小调谱面出现升七级音即判和声小调）。
- `analyze_chords` 对七个级数的每个转位评分，按 root/quality 保留低音证据最好的转位，
  再输出不同和弦的 Top-K；`bass_pc`、`inversion`、斜杠 `symbol` 一并写入 `ChordEvent`。
- 低音匹配奖励 0.8，转位惩罚 0.35/转位。没有惩罚时 C/G 会压过 G（两者低音都是 G），
  加入惩罚后 c_major_basic 恢复 C/F/G/C，而 c_over_e 仍能识别 C/E。
- `infer_chords` 行为不变，仍返回首选和弦，供现有编曲路径使用。

### 人工校正与版本

- 新增 `backend/music/chord_editing.py`：`manual_edit`、`set_inversion`、`lock_event`、
  `unlock_event`、`restore_auto`、`merge_preserving_locks`、`new_arrangement_version`、
  `stale_versions`。
- `ChordAnalysis.digest` 复用 `chord_digest`；`ArrangementVersion.is_stale` 以摘要比较，
  改和弦后旧渲染结果不再被当成最新版本。
- `pipeline.build_score_from_analysis` 接受人工修改后的 `ChordAnalysis`，校验窗口数与
  小节数一致后重新编曲；`generate_from_musicxml(..., analysis=...)` 可直接渲染。

### 修复

- `audio_renderer.render_midi_to_wav`：FluidSynth 以自身 bin 目录为 cwd，相对路径会失败；
  现在 MIDI、SoundFont、WAV 三个路径都先 `resolve()`，相对路径渲染恢复正常。
- `harmony_validator` 的和弦符号检查只比较斜杠前的部分，避免 C/E 被误报。
- `_INVERSION_PENALTY` 修正「低音相同即选错根音」的回归。

### 数据与测试

- 新增 fixtures：`musicxml/c_over_e.musicxml`、`chords/minor/a_minor_progression.musicxml`
  及标注 `chords/expected/a_minor_progression.json`。
- 新增 `test_chord_editing.py`（8 例）；扩展 `test_theory`（+7）、`test_sections`（+3）、
  `test_chord_analysis`（小调/转位）、`test_chord_evaluation`（和声小调属和弦）、
  `test_musicxml_integration`（小调编曲、人工改和弦重编）。
- 全量 `pytest`：166 passed；`ruff check backend tools`：0 findings。

### 实际渲染验证

- A 小调 Arpeggio：12 小节 / 28.8 s，WAV 31.649 s，peak 0.89，RMS 0.1206，clipping 0。
- 人工把 C 大调主歌首小节改成 Am 后重新编曲：body 变为 Am–F–G–C，
  WAV 31.695 s，peak 0.89，RMS 0.0855；旧版本被 `stale_versions` 判为过期。

### 遗留

- 七和弦、挂留/增和弦、借用和弦与转调尚未实现（P1/P2）。
- 转位选择仍只依赖低音与固定惩罚，缺少声部进行与旋律冲突的评分。
- 专业试听尚未执行；自动评价只能给出风险提示。

## 2026-11-14 阶段三 P1：七和弦与转位

### 动机

P0 只覆盖三和弦；真实流行/爵士风格的谱面经常出现 maj7、min7、属七与半减七，
且低音转位决定听感。P1 在不引入生成模型的前提下，把候选集扩展到调内七和弦并
支持 0–3 转位，同时保证 P0 的三和弦结果不回归。

### 理论层

- `CHORD_INTERVALS` 增加 `m7b5 = (0, 3, 6, 10)`；`MODE_SEVENTH_QUALITIES` 定义
  大调、自然小调、和声小调的七和弦品质；和声小调 III+、vii°7 暂返回 `None`。
- 新增 `diatonic_seventh` / `diatonic_sevenths`；和弦解析正则与后缀表支持
  `Cmaj7`、`G7`、`Dm7`、`Bm7b5`，`m7b5` 必须先于 `m7` 匹配。
- `chord_symbol(..., inversion)` 输出斜杠低音（`G7/B`），`chord_pitches` 返回转位后的
  排序音高。

### 分析层

- 候选集 = 七个级数的三和弦 + 支持七和弦，按级数打标；每个 root/quality 取低音证据
  支持的最佳转位，再统一排序。
- 由于七和弦多一个音，容易被经过音“误触发”（`a_minor` 曾判成 Dm7/A），加入
  `_SEVENTH_PENALTY=0.9`、第二转位额外 `0.7`、半减七 `0.1` 惩罚；低音匹配奖励提高到
  1.0，使转位证据优先于旋律重音。参数经多组试算后固定，保证 `c_major_progression`
  仍为 C/F/G/C、`a_minor` 为 Am/Em。
- 已验证：`c_major7_progression` → Cmaj7/Dm7/G7/Cmaj7；`g7_first_inversion` →
  G7/B → G7；`c_major_basic` → C/G。

### 编曲与评价

- 七和弦柱式每小节右手 4 音、左手 1 音，固定“每小节 7 个音”的评价规则会误报；
  `arrangement_validator._check_pattern_shape` 改为按和弦音数推导期望值
  （block `tones*2+1`、bass_chord `tones*2+2`、arpeggio 9）。
- 实测：`c_major7_progression` block 12 小节（前奏 F G C G，主体 Cmaj7 Dm7 G7 Cmaj7，
  尾奏 F G C C），90 个 MIDI 音，WAV 31.695 s、peak 0.89、RMS 0.0772，评价
  37 pass / 0 warn / 0 fail / 1 skip。

### 测试与数据集

- 新增 `c_major7_progression.musicxml`、`g7_first_inversion.musicxml` 及对应标注；
  评测集 6 条、22 个窗口，Top-1/Top-3/root/quality/inversion 均为 1.00（样本仍偏简单）。
- `test_theory` +4、`test_chord_analysis` +2；全套 `pytest` 172 passed，
  `ruff check backend tools` 0 findings，compileall 通过。

### 遗留

- 借用和弦、转调、增/挂留和弦（P2）未实现；七和弦目前只有调内品质。
- 转位选择仍以低音证据为主，缺少声部进行与不协和解决的约束。
- 专业人工抽查尚未执行。

## 2026-11-14 阶段三 P2：挂留 / 增三 / 借用和弦 / 转调

### 动机

P0/P1 的和弦模型只处理“单一调性 + 调内和弦”。真实乐谱里经常出现 `Csus4`、`Caug`、
同名大小调借用（C 大调中的 Fm）以及整段转调；如果这些一律按调内和弦解释，低音与和弦
会明显错位。P2 在不引入模型的前提下，把候选池扩展到这些和声，并把“调性”从单一标签
升级为可分段的时间线。

### 调性检测

- 新增 `backend/music/key_analysis.py`：按小节统计音级时长直方图，用自然音阶覆盖率
  + 主音强调（0.08）作为 `key_fit`；相关系数方案被放弃，因为单和弦分解小节会让每个
  小节都“像自己的调”。
- 转调用动态规划：状态为 24 个大小调，切换成本 0.12，起始调与谱面写调不同罚 0.6；
  只有当前小节对旧调出现非自然音、且后两小节都支持新调时才允许切换；短于两小节的
  段落并入相邻段。这样借用和弦不会触发转调。
- 新增 `KeySegment`（`start_beat`/`duration`/`tonic`/`mode`/`score`），`ChordAnalysis`
  增加 `key_segments` 与 `modulations`；转调写入 `"modulation to X at beat N"` 警告。
- 调试中修正：`IndexError`（回填时先写后 append）、把候选调从属调 D 纠正为终止低音
  所属的 G（允许 0.15 的拟合差容差，以终止低音作为更强证据）。

### 和声候选

- 理论层增加 `sus2=(0,2,7)`、`sus4=(0,5,7)` 与 `aug=(0,4,8)`；解析支持 `Csus4` / `Gsus2` /
  `Caug`，`chord_symbol` 与转位音高沿用 P1 规则。
- 候选池 = 调内三和弦 + 调内七和弦 + 同名大小调借用和弦（0.8 惩罚）+ 各级属七离调
  （1.0）+ 主/属挂留（0.4）+ 主/中音增三（0.4）；每个 root/quality 仍取最佳转位。
- 已验证：`c_major_borrowed` → C / Fm / G / C 且无转调；`c_sus` → Csus4 / C / Gsus4 / G；
  `c_to_g` → C F G C G C D G，调性段 C 0–24 拍、G 24–32 拍。

### 编曲与评价

- 转调谱面经 `build_score_from_analysis` 正常编曲：16 小节（前奏 4 + 主体 8 + 尾奏 4），
  MIDI 110 音 / 38.4 s，WAV 41.30 s（含约 2.7 s 混响尾）、peak 0.89、RMS 0.0968；
  自动评价 37 pass / 0 warn / 0 fail / 1 skip。
- 评测集加入 `c_major_borrowed`、`c_sus` 两条标注，共 8 条、30 个窗口，五项指标仍为 1.00
  （样本仍偏简单，不能代表真实精度）。

### 测试

- 新增 `backend/tests/test_key_analysis.py` 8 项；`test_theory` +1（sus/aug 解析与音高）、
  `test_chord_analysis` +3（借用、挂留、转调）。
- 全套 `pytest` 184 passed；`ruff check backend tools` 0 findings。

### 遗留

- 转调规则偏保守：段落结束在属和弦、或新调没有明显导音时可能不触发；需要更难的标注集。
- 借用和弦只取同名大小调，未处理那不勒斯、增六等；增三只放在主/中音。
- 专业人工抽查尚未执行。

## 2026-11-14 阶段四首块：五线谱图片识别 PoC

- 环境：Audiveris 5.11.0（AGPL-3.0）解包到 `tools/audiveris/`（MSI 安装服务在沙箱内不可用，
  改用 lessmsi 解包）；LilyPond 2.24.4 用于把人工核对的 MusicXML 排成测试图片。
- 新增 `backend/omr/`：`image_preprocessor`（方向/灰度/放大/倾斜/裁切/PDF 拆页）、
  `audiveris_engine`（独立 JVM CLI、日志、`.mxl` 定位）、`recognition`
  （`ScoreRecognitionResult` 统一适配器，复用 `musicxml_parser`）、
  `quality`（与参考 MusicXML 逐音对比 recall / onset / duration / 调性 / 拍号）。
- 新增 10 张图片测试集与 `manifest.json`；6 张识别成功，4 张稀疏谱例返回
  `No system found`，作为已知限制记录，未修改参考真值。
- 新增 `generate_from_image` 与 CLI `--image` / `--reference`；识别结果为 `partial` 时
  仍可生成伴奏，并保留 `.mxl`、预处理图、日志、引擎版本与警告。
- 末小节修补：OMR 丢掉尾部休止时按拍号补齐名义小节长度（`final_bar_repaired`）。
- 验证：`c_major_basic` 端到端 10 小节 / 86 音符 / WAV 20.9 s / 评价 37 pass 0 warn；
  `pytest` 192 passed；`ruff check backend tools` 0 findings。
- 简谱识别只交付设计文档 `docs/jianpu-recognition-design.md`，未实现。
- 未完成：更难的 20–30 条和弦/转调评测集；Audiveris AGPL 商业化合规评估；
  识别结果人工校正界面。


## 2026-11-14 阶段四点一：识别质量分级与独立和弦评测集

**背景**：阶段四 PoC 的 `c_major_basic` 有 7/8 音匹配（recall 0.875），但自动评价仍是
0 warning、`manual_review_required=false`，容易把“识别有偏差”误当成“可以放心生成”。

**完成内容**：

1. 新增 `backend/evaluation/recognition_validator.py`：把识别状态、音符证据、结构有效性、
   谱表覆盖、recall / precision / onset / duration、调号与拍号接入统一评价报告；
   分级 A（直接生成）/ B（需复核）/ C（先校正）/ D（重新上传），
   `manual_review_required = grade != "A"`。
2. `MusicEvaluationReport` 增加 `recognition` section 与 `recognition_grade`；
   `evaluate_song(..., recognition=...)` 自动汇总。CLI 的图片报告输出 `grade` /
   `recognition_checks` / `manual_review_required`。
3. 大谱表低音丢失归因：`tools/diagnose_grand_staff.py` 证明 Audiveris 输出的 `.mxl`
   只有 6 个高音谱表音、没有 `<staves>` 与低音内容；本项目解析器对参考 MusicXML
   仍能解析 8 个音并保留 staff 1/2。结论为 OMR 阶段丢失，未改声部合并逻辑。
4. 稀疏谱例受控实验：`tools/omr_experiments.py` 对 4 张失败图片各做 5 个变体
   （原图、2× 放大、紧裁切、谱表带裁切、灰度+1° 纠偏），20/20 仍为 `No system found`，
   判定为 Audiveris 5.11.0 引擎限制，不继续叠加图像增强。
5. 独立和弦 Dev/Held-out 数据集：`tools/build_chord_dataset.py` 生成 20 + 10 个乐句、
   124 个窗口（柱式、琶音、经过音、小调/和声小调、借用、副属、七和弦、转位、
   每小节两个和弦、不完整和弦、转调），按乐句拆分；`tools/evaluate_hard_chords.py`
   输出 Top-1 / Top-3 / root / quality / inversion 与转调 precision / recall / 边界误差。
   基线：Dev Top-1 0.912、Held-out 0.909、Top-3 1.000；转调 recall 1.0、precision 1.0、
   边界晚 2 小节；每小节两个和弦是主要失败场景。**未修改和弦算法**。
6. 文档：`docs/omr.md` 增加识别质量表、分级、大谱表归因与实验结论；
   新增 `docs/chord-hard-dataset.md`、`docs/web-workbench-architecture.md`；
   README、api、data-model、test-report 同步。

**测试**：`pytest` 204 passed；`ruff check backend tools` 0；`tools/check.py --render` 通过。
图片端到端：10 小节、86 音符、WAV 4,038,700 B；识别等级 B、5 warning、需人工复核。

**未解决**：每小节两个和弦需要窗口切分；转调边界保守；OMR 稀疏谱例与低音丢失属引擎限制；
识别校正 UI 在阶段五实现。

## 2026-11-14 阶段五 M5.0 / M5.1：数据模型、上传与后台识别

- 新增 `backend/storage/`（SQLite schema、`Store`、`SongScore` codec v2）、
  `backend/api/`（FastAPI 应用与 `/api/v1` 路由）、`backend/main.py`。
- 新增 `backend/services/`：原图按内容哈希落盘（`storage/app/assets/<song>/original/`），
  单 worker 线程执行 Audiveris，状态机 `uploaded → queued → processing →
  needs_review/completed/failed`；识别结果生成 OMR revision，A 级才 `completed`。
- 识别前增加图像 staff 数估计：图片疑似双谱表而识别结果只有一个 staff 时，
  `recognition_validator` 产生 `staff_expectation` WARN，强制人工复核。
- 依赖：fastapi 0.162.7、starlette 1.10.0、pydantic 2.14.3、uvicorn 0.54.0、
  python-multipart、pydantic-settings；测试客户端使用 `httpx2`（starlette 1.10 要求）。
- 全量测试 216 passed；ruff、compileall 通过。

## 2026-11-14 阶段五 M5.2：Web 乐谱工作台（原图 + OSMD 对照）

- 后端新增 `GET /assets/{asset_id}/file`、`GET /songs/{song_id}/score/musicxml`，
  `SongDetail.latest_recognition` 返回分级/警告/逐小节问题；`recognition_runs`
  增加 `issues_json`（含 `measure_duration` / `empty_measure` / `missing_staff`）。
- `app.py` 静态挂载 `frontend/dist` 到 `/app/`，默认数据库路径修正为工作区
  `storage/app/midi.sqlite3`（此前误落到 `backend/storage/app`）。
- 前端新建 `frontend/`：React 19 + TypeScript + Vite 7 + OpenSheetMusicDisplay；
  拖拽/选择图片 → 创建歌曲 → 上传 → 后台识别轮询 → 原图与 OSMD 乐谱并排展示，
  显示 A/B/C/D 分级、逐小节问题、警告与错误。
- 构建：`tsc --noEmit` 通过；`vite build` 生成 `dist/assets/index-B87NuXm5.js`
  (1,458,019 B) 与 `index-s_ZZhn7t.css` (3,218 B)。沙箱禁止 Node 管道 spawn，
  安装需 `npm install --ignore-scripts`，构建需一次 `danger-full-access`。
- 端到端冒烟 `tools/smoke_m52.py`：`needs_review` / grade B / manual true /
  `measure_duration` / MusicXML 5,933 字符 / `/app/` 200。
- 全量测试 216 passed，ruff 0，compileall 通过。
- 未完成：Edge headless 在沙箱内无法创建 profile（ACL / mojo 拒绝访问），
  OSMD 的实际视觉效果尚未截图确认，需在普通桌面环境补做。


## 2026-11-14 阶段五 M5.3：音符修正与修订链

- 新增 `backend/services/score_edit.py`：`apply_score_edit()` 校验小节网格不变、
  刷新拍号、重建 measure 音符映射并 `validate()`，保存为 `manual` 修订
  （parent 指向原修订，旧和弦分析/伴奏标记 stale）。
- 新增 `PATCH /api/v1/songs/{song_id}/score`（`ScorePatch` / `ScorePatchResponse`），
  返回新修订与 validation；非法编辑返回 400。
- 前端新增音符修正表：音高/开始拍/时值/声部/谱表可改，可增删音符并填写修订说明；
  保存后刷新修订号。
- 修复前端构建挂载路径：`vite.config.ts` 增加 `base: "/app/"`，此前 HTML 引用
  `/assets/...` 会在 `/app/` 下 404；重建后 JS/CSS 均返回 200。
- 新增 `backend/tests/test_api_m5_edit.py`（4 例）；全量 220 passed，ruff 0。
- 冒烟（真实服务）：识别 grade B / manual true，编辑后 revision 2（manual），
  音高 62；页面 `/app/` 200，静态资源 200。
- 限制：OSMD 仍渲染原始识别 MusicXML，修正后重绘需要 SongScore→MusicXML 导出器；
  小节网格编辑暂未开放。

## 2026-11-14 阶段五 M5.4：和弦编辑与伴奏重生成

- 后端新增 `backend/services/chord_service.py`：加载/重算和弦分析、人工改根音/性质/转位、
  锁定、恢复单窗口/全部、按拍位拆分窗口，以及按当前修订生成 MIDI + WAV 伴奏。
- `build_score_from_analysis` 支持任意数量、任意起始拍的和弦窗口（检查首尾相接并覆盖
  整首 `total_beats`），因此一小节可以拆成多个和弦；伴奏小节数由窗口总时长推导。
- 新接口：`GET /songs/{id}/chords`、`POST /chords/recompute`、`PATCH /chords/{index}`、
  `POST /chords/{index}/split`、`POST /chords/{index}/restore`、`POST /chords/restore-all`、
  `POST /songs/{id}/arrangements`、`GET /arrangements/{id}`、`GET /arrangements/{id}/midi|audio`。
- 人工编辑即锁定并写入新分析行；旧分析仍保留，旧 `arrangements` 标记 `stale`。
  MIDI/WAV 资产记录 arrangement / song / revision / analysis / engine_version。
- 修复 Audiveris 末小节缺拍导致伴奏不可用：识别服务在写 revision 前按拍号补齐，
  同时保留 `measure_duration` 并新增 `final_bar_repaired` 提示，不静默修正。
- 前端工作台新增“和弦与伴奏”面板：候选一键替换、恢复自动、按拍位拆分、伴奏型/速度/
  前奏/尾奏选择、生成并下载 MIDI/WAV；`vite build` 产物 `index-BJ9-o24L.js` / `index-XJtmqxMl.css`。
- 验证：`pytest` 228 passed；`ruff check backend tools` 0；`compileall` 通过；
  `tools/smoke_m54.py` 实测改和弦 → 拆分 → 生成 100 BPM block 伴奏（WAV 1,361,964 B）→
  再改和弦后旧伴奏 `stale`。
- 已知限制：OSMD 仍显示原始 OMR MusicXML（缺 SongScore→MusicXML 导出器）；拆分交互
  仍是输入拍位；播放与段落控制在 M5.5。

## 2026-11-14 M5.5 播放与导出

- 新增 `frontend/src/Playback.tsx`：Tone.js `PolySynth` 读取伴奏 MIDI，支持播放/暂停、
  停止、40–200 BPM 变速不变调、按小节循环、跳转、段落按钮、MIDI/WAV 下载。
- `arrangement_out.score` 增加 `bar_beats` 与 `sections`（过滤空段落），前端据此映射小节。
- 新增 `frontend/verify_midi.mjs`：用 `@tonejs/midi` 解析生成的 MIDI，确认
  ppq 480 / tempo 100 / 2 tracks / 19 notes / beats 0–8。
- 验证：`pytest` 228 passed；ruff、compileall、tsc 通过；构建产物
  `index-DoeC2huW.js` 1,741.73 kB / `index-BhOlY0ox.css` 6.76 kB。
- 未解决：浏览器真实播放需人工确认；OSMD 仍显示原始 OMR MusicXML。

## 2026-11-16 — macOS 环境接续（换机后基线验证）

本机环境：macOS 26.5 / Apple Silicon（arm64）/ Miniforge conda 26.9.4 / Homebrew 7.0.13。
迁移包自带的 Git 索引为空，先执行一次 `git reset` 重建索引（不改工作区），`git status` 恢复干净。

### 环境

- Python：`conda env create -f environment.yml` 创建 `midi` 环境（Python 3.11.18），
  再 `python -m pip install -r backend/requirements-dev.txt` 补齐 FastAPI / uvicorn /
  pydantic-settings / httpx2。`numpy 2.4.6`、`scipy 1.17.1`、`music21 10.5.2`、
  `fastapi 0.162.7`、`pytest 9.2.0`、`ruff 0.17.5` 与 pyproject 声明一致。
- FluidSynth：`brew install fluid-synth` → 2.6.2（`/opt/homebrew/bin/fluidsynth`），
  配合随包提供的 `assets/soundfonts/FluidR3Mono_GM.sf3` 可直接渲染。
- Audiveris：官方 `Audiveris-5.11.0-macosx-arm64.dmg`（85 MB，AGPL-3.0）解包后放到
  `tools/audiveris/`（`app/` + `runtime/Contents/Home/bin/java`，已被 `.gitignore` 忽略），
  `find_audiveris_root()` 直接识别；`audiveris_version()` 返回 5.11.0。
- Node：`brew install node@22` → 22.23.5 / npm 10.9.9；`npm ci` + `npm run build`
  复现与提交一致的产物（`index-DoeC2huW.js` / `index-BhOlY0ox.css`）。

### 跨平台测试修正

- `backend/tests/test_audio.py`：FluidSynth 可执行文件断言原本硬编码
  `fluidsynth.exe`，改为同时接受 `fluidsynth`（macOS/Linux）与 `fluidsynth.exe`。
- `backend/tests/test_api_m5_recognition.py`：两个依赖 Audiveris 的 API 用例原先在缺少
  引擎时直接失败，改为与 `test_omr.py` 一致的 `_require_audiveris()` → `pytest.skip`；
  引擎存在时仍执行真实识别链路。

### 实测基线

- `python tools/check.py`：ruff=ok、compileall=ok、pytest=ok（228 passed，无 skip，
  包括 6 个 Audiveris 真实识别用例）。
- `python -m backend.cli.main --pattern arpeggio --json`：MIDI 1.3 KB、WAV 8.6 MB，
  50.881 s / 44.1 kHz / 16-bit / 立体声，峰值 0.890、RMS 0.1520，与 Windows 基线一致。
- `uvicorn backend.main:app --port 8000`：`/api/v1/health` 返回
  `{"status":"ok","schema_version":1}`，`/app/` 与 `/docs` 均 200，静态资源 200。
- Audiveris 单张识别：`c_major_basic-p1.png` → `.mxl`，exit 0，约 8.1 s。

### 未验证

- 浏览器真实播放与 OSMD 视觉结果仍需人工在桌面浏览器确认（本会话没有可交互音频环境）。
- `docs/listening-checklist.md` 的专业试听未执行。

## 2026-11-16 M6.1：SongScore → MusicXML 导出器

### 背景

阶段五遗留：音符修正后 OSMD 仍渲染识别原稿，修正结果只存在于表格与 revision 数据。
`SongScore` 可以完整描述时间轴，但缺少反向导出；用户也无法下载修正后的谱面。

### 代码

- 新增 `backend/music/musicxml_export.py`：`export_musicxml(score)` /
  `write_musicxml(score, path)`，返回 `MusicXMLExportResult`（xml、warnings、
  part/measure/note 计数）。
  - 跨小节音符按小节拆成 Tie 链；已有 Tie 保留首/末语义。
  - 每个 `Part` 按 `staff_ids` 生成 `PartStaff`，`StaffGroup(symbol="brace")` 合并
    大谱表；同谱表多声部生成 `Voice`，同声部重叠自动拆到额外声部并给 warning。
  - 同拍位同时值音符合并为和弦；空隙与空小节用休止符补齐，小节长度严格取
    `measure.duration`，因此弱起小节不会被补成整小节。
  - 调号按 fifths 拼写、拍号与速度写入小节；按调内音阶做等音拼写
    （E♭ 大调写 E♭/B♭，调外音保持升号）。
  - 使用 `GeneralObjectExporter(makeNotation=False)` 输出 MusicXML 4.0，避免
    music21 自动把弱起小节补满；part id 改写为 `SongScore` 的 id，导出确定性。
- `backend/api/routes.py`：`GET /songs/{id}/score/musicxml` 增加
  `source=recognition|revision`（默认 recognition，保持旧行为）与 `download=true`；
  响应头 `X-Score-Revision` / `X-Score-Source` / `X-Export-Warnings`。
- 前端 `api.ts` 增加 `getMusicXml(songId, source)` 与 `musicXmlDownloadUrl`；
  `App.tsx` 在加载与保存后按修订来源选择接口，手工修订后用导出结果重绘 OSMD，
  并在乐谱面板提供“下载 MusicXML”。
- 新增 `docs/musicxml-export.md`，更新 `docs/api.md`、`README.md`。

### 测试

- 新增 `backend/tests/test_musicxml_export.py`（31 例）：
  12 份 MusicXML 样本往返（音符/拍位/时值/谱表/Tie/小节/事件/part 结构）、
  跨小节拆 Tie、同谱表双声部、重叠声部降级、小节内调号前移、
  缺失 Part 推导、空乐谱、确定性、UTF-8、复杂时值拆分、HTTP 导出/人工修订/下载/404。
- 全量：`python tools/check.py` → ruff=ok、compileall=ok、**259 passed**。
- 前端：`tsc --noEmit && vite build` 通过，产物 `index-BXBNaxZ7.js`（1,742.13 kB）。
- 真实服务端到端：上传 `c_major_basic-p1.png` → 识别 B → 修订 1 `omr` 导出
  4,457 字节 → 把首音 60 改成 62 → 修订 2 `manual` → 导出报 `X-Score-Revision: 2`，
  重新解析后音高为 62，4/4 两小节结构不变；`/app/` 引用新构建产物且均 200。
- `tools/smoke_m54.py`（和弦编辑、拆分、伴奏生成、stale）仍通过。

### 限制

- 不导出力度、发音法、踏板、歌词与排版；以 MIDI/WAV 为准。
- 小节内调号/拍号变更会前移到下一小节线并计入导出 warning。
- 单谱表 part id 经 music21 重新读入后可能变为 `<part-name>`；不影响音符与时间轴。
- 调外音统一升号拼写，不还原原始等音写法。


## 2026-11-17 — M6.2 简谱图片识别（实验性）

- 目标：让规范印刷版单旋律简谱图片可以直接产出 `SongScore`，复用和弦分析 / 伴奏 /
  MIDI / WAV 链路，而不是另建一套播放系统。
- 版面分析：OpenCV Otsu 二值化 + 连通域；用高而窄的小节线聚类出 7 行谱；数字、
  八度点、附点、下划线、延音线分别按几何规则归类；缺失首尾小节线时按图片边界补齐。
- 数字识别：RapidOCR rec-only（4× 放大、白边填充），OCR 只负责字符标签；3/6 采用
  数字中段左边缘凹口特征纠错（`notch>=2 -> 3`，否则 `6`），修复了 OCR 稳定把 3 读成 8
  的问题。字体模板匹配实测相关性仅 0.09–0.20，已放弃。
- 时值/音高：`base=1/2**underlines`，附点 ×1.5，每个 `-` 加 `base`；延音线归属同小节
  左侧最近音符；八度点可叠加 ±2；`1=A` 按自然大调映射，默认 `base_octave=3`。
- 集成：`generate_from_jianpu`、CLI `--jianpu/--base-octave`、API `kind="jianpu"`、
  工作台识别类型选择；识别结果写入 revision（`source="omr"`），可继续人工校对。
- 参考图实测：42 小节 / 162 音符 / A major / 4/4 / 80 BPM；伴奏 50 小节、446 MIDI
  音符、WAV 152.841 s、峰值 0.890、RMS 0.1416。4/6 闭孔数量特征修正了第 4 行 m3 末尾“6 被读成 4”的 OCR 错误。
- 测试：`backend/tests/test_jianpu.py` 10 个常规用例 + 1 个真实图 opt-in；全套 270 个测试通过，ruff/compileall 通过。
- 依赖：opencv-python-headless 5.0.0.93、Pillow 13.0.0、rapidocr-onnxruntime 1.4.4、
  onnxruntime 1.32.0。
- 限制：仅印刷版、单旋律、大调；拍号缺失默认 4/4；`base_octave` 需按音域调整；
  3/4/6 等易混字符仍可能错，必须在工作台人工校对。

### 修复：简谱识别后工作台 MusicXML 404

- 现象：简谱识别完成（`mxl_asset_id=null`）后，工作台仍按五线谱路径请求
  `GET /score/musicxml?source=recognition`，返回 404，页面显示“无法读取乐谱 MusicXML (404)”。
- 修复：前端对 `engine="rule_based_jianpu"` 改用 `source=revision`，由现有
  SongScore → MusicXML 导出器生成只读五线谱预览；标题标注“简谱识别结果（五线谱预览）”。
- 验证：上述接口返回 200、39,646 字节 MusicXML，music21 可解析出 1 个 part / 162 个音符；
  `npm run build` 通过，产物包含“五线谱预览”文案。

## 2026-11-17 — M6.3 谱面和弦预填 + 主体重复 / 歌曲曲式

### 背景

M6.2 的伴奏和声来自单旋律推断，与参考曲谱面上方的印刷和弦（`A → E/A → D/A → Dm/A`、
`F#m → C#m → Bm → E` 等）冲突；同时 42 小节单遍只有约 2 分 33 秒，而原唱约 5 分 34 秒，
前奏/尾奏还是通用的 IV–V–I–V。P0 解决“和声不对”，P1 解决“长度/曲式不像”。

### P0：谱面和弦 OCR 与预填

- `backend/omr/jianpu_recognition.py`：新增 `read_line_boxes`、`PrintedChord`、
  `_normalize_chord_text`、`_chord_tokens`、`_fix_chord_key`、`_bar_for_x`、
  `extract_printed_chords`、`_apply_printed_chords`。
- 和弦行裁剪为数字上方 1.55×小节线高到 0.18×；1×、2× 与加高 1× 三次检测；
  按小节 + x 邻近合并候选，用置信度 + 调性内和弦品质打分选优；合并标签（`CmF#m`）
  拆分；`Fm→F#m`、`Cm→C#m`、`E/G→E/G#` 按调内音补回 OCR 丢失的 `#`。
- 每个小节最多 3 个和弦；单个填满小节，多个等分。系统首小节漏识别时复制下一小节
  和弦（低置信度 + warning）；整行漏检时对单小节做 rec-only 兜底。
- 输出 `metadata["chord_grid"]`（完整 42 小节）与 `chord_warnings`；漏识别小节用
  `analyze_chords` 的推断结果补齐，`source="inferred"`，不静默伪造谱面结果。
- `ChordSource.PRINTED`；`backend/services/chord_service.py` 的 `analysis_from_score`
  把网格作为首次 `GET /chords` 的分析（DB source `"printed"`）；`restore-all` 回到该网格，
  `recompute` 仍强制按旋律重新推断。

### 人工修正

- `backend/music/theory.py` 新增 `parse_chord_symbol`，支持 `A`、`F#m`、`D/A`、`E/G#`；
  和弦音作低音时换算真实转位，非和弦音低音保留 `bass_pc` 与显示符号。
- `backend/music/chord_editing.py` 新增 `manual_symbol`；`ChordEditRequest.symbol`
  接入 `PATCH /chords/{index}`；工作台和弦名改为可编辑输入框，回车/失焦提交。

### P1：主体重复与歌曲自身前奏/尾奏

- `build_score_from_analysis(..., body_repeats=1, song_sections=False)`；重复主体和弦并
  平移拍位，sections 为 `intro / body / body_2 / ... / outro`。
- `song_sections=True` 时前奏复制歌曲开头和弦、尾奏复制结尾并把最后一小节强制回主和弦，
  不再使用通用 D–E–A–E。
- 简谱 CLI 默认 `--body-repeats 2` 与 `--song-sections`（可 `--no-song-sections` 关闭）；
  API/工作台同步暴露两个参数；MusicXML 路径默认仍是单遍、通用前奏/尾奏。

### 测试与实测

- 新增/扩展 `test_api_m5_chords.py`、`test_musicxml_integration.py`、`test_jianpu.py`：
  谱面网格预填、`symbol` 修改（`E/G#` → root 4 / bass 8 / inversion 1）、`restore-all`、
  `body_repeats=2 + song_sections` 的 12 小节结构、参考图 43 个和弦窗口。
- 全量：274 collected，默认 273 passed + 1 skipped；设置 `JIANPU_REFERENCE_IMAGE` 后
  12 个简谱用例全通过；ruff/compileall/pytest 全绿。
- 参考曲端到端：识别 42 小节 / 162 音符 / 43 和弦窗口；伴奏 4 + 42×2 + 4 = 92 小节，
  842 MIDI 音符，WAV 278.841 s、44.1 kHz 立体声、峰值 0.890、RMS 0.1507；
  `storage/audio/jianpu-980c1b9e2b-arpeggio.wav`。
- API 实测：`source="printed"`、43 窗口；`PATCH .../chords/26 {"symbol":"E/G#"}` 成功；
  `body_repeats=2,song_sections=true` 返回 92 小节、842 音符、276 s。

### 限制

- 谱面和弦 OCR 仍是实验能力，单字母标签与上标 `#` 会漏检/误检；只作为可编辑预填，
  不能当作已确认的最终和声。
- 2 遍主体来自参考录音的结构估计，不是通用曲式识别；其他歌曲需按实际录音调整。
- 评估报告仍提示 `E/A` 非和弦低音（谱面如此记写）与 2 个小节分解和弦音符数偏多。


## 2026-11-21 — M6.4 编排分析计划（Phase A）

### 背景

参考曲已经能按谱面和弦和 2 遍主体生成 92 小节伴奏，但织体仍是固定 8 分音符分解，
旋律不参与输出，力度/音区/密度几乎不变。用户提出把“织体密度、乐理分析、情感填充”
纳入编排；先做分析层，避免直接改渲染导致不可解释。

### 实现

- `backend/models/arrangement_plan.py`：`AnalyzedChord`、`PhrasePlan`、
  `ArrangementPlan`，均带基础校验与 `as_dict()`。
- `backend/music/phrase_analysis.py`：`build_arrangement_plan` 以固定
  `phrase_bars` 切句；和弦优先取人工分析、`SongScore.chords`、最后才推断。
  罗马数字含转位与非和弦斜线低音；终止式分 PAC/IAC/plagal/HC/deceptive/tonic/none；
  张力由和弦品质、调外根音、转位、低音、时值、旋律非和弦音和音区合成；
  密度用拱形 + 张力给出 HD/VD，并映射到 `hymn`/`ballad_arpeggio`/`pop_wide`/
  `outro_sustain`。
- `backend/music/pipeline.py`：新增 `plan_from_jianpu`、`plan_from_musicxml`，
  复用识别/解析与和弦来源，不写 MIDI/WAV。
- `backend/cli/main.py`：新增 `--plan`、`--phrase-bars`；人类可读表格与 JSON 两种输出。

### 参考曲

42 小节、43 个谱面和弦窗口、11 个 4 小节乐句；开头 `I → V/A → IV64 → iv64`，
最后 `V → I` 判 `PAC`；建议 HD 1.0–2.0、VD 2–3、尾句 `outro_sustain`。

### 测试

`backend/tests/test_arrangement_plan.py` 8 个用例 + `test_cli.py` 的 `--plan`
用例；参考简谱测试增加 42 小节/11 乐句/PAC 断言。默认全套 283 passed + 1 skipped，
设置 `JIANPU_REFERENCE_IMAGE` 后简谱真实图用例通过。

### 限制

固定小节乐句、启发式终止式/张力；尚未把计划用于实际织体渲染，也未实现
`ExpressionPlan`/情感曲线、旋律引导轨、踏板和力度人性化。

### M6.4 修正：简谱跨小节连音

参考简谱的 `i - - - | i` 等位置用连音线连接，而识别器逐小节解析，导致同一个
跨小节延音被拆成两个重新起音的 note。新增 `_merge_tied_notes`：当一个填满整小节
的音与下一小节线处同音高、同起音位置相接时合并为一个长音；只合并整小节长音，
避免误合并重复八分音符和同小节内的长→短重复。参考图因此由 162 个音符变为 159 个
（3 个跨小节连音）。试听脚本另对不同音高的相邻旋律音做 0.04 拍 legato 重叠，
重复同音不延长，避免把断奏重复音粘在一起。

验证：默认全套 283 passed + 1 skipped（284 collected），设置
`JIANPU_REFERENCE_IMAGE` 后简谱用例 13 passed；试听 v2 为 50 小节、514 个音符
（159 旋律 + 355 伴奏），WAV 152.712 s，RMS 0.0982。

### M6.5 修正：带延音弧的跨小节连音

试听 v2 在约 45 秒处仍有重新起音。定位到第 11→12 小节的 `5 | 5 - -`：
前一小节末尾是八分音符 `5`，下一小节开头是附点二分音符 `5`，两者由弧线连接，
但前一音只占 0.5 拍，不满足 M6.4 的“整小节长音”条件，因此没有被合并。

新增 `_has_tie_arc`：在小节线附近、数字上方窄带内查找横跨小节线的细长弧线
连通域；只有检测到弧线时，才把“前一小节最后一个音 + 后一小节第一个同音高音”
合并。解析器在逐小节构建 note 时记录候选位置，统一交给 `_merge_tied_notes`
处理。参考图共识别 8 处跨小节延音（原 162 → 154 个音符），包括 45 秒处的
第 11→12 小节。

试听 v3 为 50 小节、509 个音符（154 旋律 + 355 伴奏），WAV 152.712 s，
RMS 0.0970；45 秒处的前一音从 44.625 s 持续到 47.25 s，不再在 45.0 s
重新起音。验证：默认全套 284 passed + 1 skipped（285 collected），
设置 `JIANPU_REFERENCE_IMAGE` 后简谱用例 14 passed。


## 2026-11-23 — M6.6 texture 编曲型（乐句织体 + 旋律引导）

- 新增 `backend/music/texture_arranger.py`，把 M6.4 的 `ArrangementPlan` 用于实际
  生成：右手保留识别旋律，左手按乐句 `suggested_texture`/HD/VD/张力在
  `hymn`、`ballad_arpeggio`、`pop_wide`、`outro_sustain` 间切换。
- `ArrangementConfig` 允许 `pattern="texture"`；`build_score_from_analysis` 分支
  生成 texture 音符；CLI `--pattern texture`、API `pattern`、工作台下拉框同步。
  默认三种伴奏型不变，`--pattern all` 仍只包含它们。
- 参考曲 92 小节（4 前奏 + 42×2 主体 + 4 尾奏），817 音符（308 旋律 +
  509 左手伴奏），198 处不同音高 legato；MIDI 275.941 s，WAV 278.718 s、
  44.1 kHz 立体声、峰值 0.890、RMS 0.0965、削波 0。
- 测试新增 MusicXML texture 集成、API texture、CLI texture 用例；全量
  288 collected / 287 passed + 1 skipped，参考简谱 14 passed。
- 文档 `docs/texture-arrangement.md`；限制：模板化左手、无踏板/渐强/rubato、
  乐句固定 4 小节。

## 2026-11-23 — M6.7 表情层、旋律引导与演奏段落

- 新增 `backend/music/expression.py`：从 `ArrangementPlan` 生成乐句级力度、发音法、
  CC64 踏板和终止加花；`Track.control_changes` 与 MIDI 写入/回读同步扩展。
- `texture` 新增 `expression` 与 `melody_mode`；`guide` 只在乐句开头/终止/段落头
  放旋律，其余右手改为和弦/琶音，避免从头到尾都由旋律占满右手。
- 新增用户段落 `metadata["segments"]` 与 `GET/PUT /songs/{id}/segments`；每段支持
  小节内弱起、0–2 小节过渡，播放器从过渡小节开始调度。
- 工作台增加旋律模式、表情开关、段落标注面板和段落跳转按钮；CLI 增加
  `--no-expression`、`--melody-mode`。
- 参考曲 guide 版：92 小节、943 音符（118 旋律 + 316 右手织体 + 509 左手），
  189 CC64；MIDI 275.984 s，WAV 278.763 s、RMS 0.0881、削波 0。
- 测试新增 `test_phase_c.py` 6 例；全量 294 collected / 293 passed + 1 skipped，
  `tools/check.py --render` 通过。
- 文档 `docs/phase-c-expression.md`；API、数据模型、README、HANDOVER、测试报告同步。

## 2026-11-23 — M6.8 情绪预设与速度建议

- 新增 `backend/music/emotion.py`：`neutral/passionate/solemn/reverent/joyful` 五个预设，
  每个预设包含推荐速度、织体密度偏移、声部数偏移、力度偏移、发音和踏板策略。
- `ArrangementConfig` 增加 `emotion`，`ExpressionPlan` 增加 `emotion`；
  `build_score_from_analysis` 统一解析速度（显式 > 情绪推荐 > 乐谱速度），
  并把情绪传给 `texture_arranger` 与通用伴奏型的力度。
- CLI 新增 `--emotion`；API `ArrangeRequest` 新增 `emotion`；
  前端编排面板增加情绪下拉框和推荐速度提示。
- 参考简谱（`storage/worktmp/jianpu/ref.jpg`，92 小节，2 遍主体）：
  `--pattern texture --emotion reverent` 使用 60 BPM；guide 版 973 音符
  （406 右手 + 567 左手）、189 个 CC64，WAV 370.743 s、RMS 0.0711；
  显式 `--tempo` 可覆盖推荐值。
- 修复伴奏低音重复音重叠：`texture_arranger._add` 会裁剪/跳过同音高重叠，
  避免 `SongScore.validate()` 报 `pitch ... is retriggered`。
- 测试：300 collected；目标用例与全量测试通过；文档新增本页。

## 2026-11-23 — M6.9 伴奏 A/B 对比与尾音裁剪

- 新增 `GET /songs/{id}/arrangements`，按创建时间倒序返回最近 50 个伴奏版本；
  渲染时把 `score_summary` 持久化到 `config`，历史版本无需重新生成即可播放。
- `ArrangeRequest` 增加 `trim_tail`；`audio_renderer.trim_wav_tail` 在归一化后按
  `score.duration_seconds` 截断，并加 80 ms 淡出；CLI 增加 `--trim-tail`。
- 工作台新增版本 A/B 对比面板，生成面板增加“裁剪混响尾音”开关；A/B 采用顺序
  切换试听，避免两个 Tone.js 合成器同时发声。
- 参考曲验证：A = reverent 60 BPM，92 小节、368.0 s；B = joyful 112 BPM，
  92 小节、197.143 s，裁剪后 WAV 与乐谱时长一致（峰值 0.890、RMS 0.1114）。
- 测试：304 collected / 303 passed + 1 skipped；新增 WAV 裁剪单测与伴奏历史 API 测试。
- 文档 `docs/player-ab-tail.md`；API、README、HANDOVER、测试报告同步更新。

### M6.9 修正：自动识别与 guide 伴奏平衡

- 工作台上传默认改为“自动识别”：先走 Audiveris，未得到谱表时自动回退到简谱；
  `RecognitionStartRequest.kind` 增加 `auto`，完成后把实际引擎写回识别记录。
  显式选“五线谱”失败时，错误信息会提示改选简谱。
- 实测上传参考简谱（`kind=auto`）：自动回退后 `completed/A`、
  `rule_based_jianpu 0.1.0`、42 小节/154 音符、43 个和弦窗口。
- guide 模式右手伴奏降为背景层：音高超过 MIDI 72 时下移八度，和弦块每小节最多
  一次，琶音最多 4 音/小节，力度限制 44–70；加花限制 50–66。欢乐/112 BPM 版本
  右手音符从 520 降到 328，整体 RMS 从 0.1114 降到 0.1021。
- 新增 `test_recognition_auto.py` 2 例（回退、成功不回退），全量 304 collected /
  303 passed + 1 skipped。

## 2026-11-24 — M6.11 平滑切换、歌词参考与简谱视图

- WAV 播放器改为双 `<audio>` 缓冲：段落接段 350 ms、循环回跳 450 ms 交叉淡化，
  避免单元素 `currentTime` seek 的断点；MIDI 分支保留实时变速。
- 现场接段按下一拍位对齐：目标有弱起时在当前小节同一拍位接，强拍落到下一小节线；
  接不上顺延一小节；不再整体提前 1–2 小节。
- MIDI 预听合成从三角波改为较柔和的 FM 音色并降低音量，UI 明确标注
  “非钢琴采样”；正式音色仍以 FluidSynth WAV 为准。
- 简谱识别新增 `extract_lyrics`：按系统裁剪数字下方歌词行，过滤 CJK 文本，
  按 x 坐标映射到全局小节，写入 `SongScore.metadata["lyrics"]`；参考图 18 条。
- 工作台段落面板显示歌词参考，可一键设为段落起点/终点；乐谱面板增加
  “五线谱 / 简谱”标签，简谱视图由 `SongScore` 近似重排（级数、八度点、
  时值横线/下划线、小节线、歌词），并随音符修正刷新。
- 新增 `test_extract_lyrics_maps_text_to_global_bars`；参考图测试断言 18 条歌词。
- 验证：305 collected / 304 passed + 1 skipped；参考简谱 15 passed；
  `tools/check.py --render` ruff/compileall/pytest/render 全通过；
  `npm run build` 通过（`index-D9KCHveu.js` / `index-HlSn2EGI.css`）。
- 限制：歌词 OCR 仍可能错字、只按行映射到小节；简谱视图是近似排版，不是
  正式制谱；WAV 交叉淡化固定 350 ms（循环 450 ms）。

## 2026-11-24 — M6.12 段落谱面坐标与 guide 起音修正

- `Playback` 新增 `introBars`：段落按钮/接段/暂停试听都把谱面小节加上成品
  前奏偏移，谱面第 8 小节在 4 小节前奏的成品中落到第 12 小节。
- 段落按钮同时显示谱面/成品小节，标注面板说明小节号按识别谱面。
- `texture` guide 模式在段落起点补入跨小节长音在当前小节的剩余时值，修复
  “段落开头只有伴奏、旋律晚一小节才出现”的问题。
- 验证：305 collected / 304 passed + 1 skipped；参考简谱 15 passed；
  `npm run build` 通过（`index-BKnuCmhV.js` / `index-HlSn2EGI.css`）。

## 2026-11-26 — M6.13 顺序播放、收句与段落入口

- 播放器“循环”默认关闭；选择段落只作为入口，之后按曲谱顺序继续到成品尾奏。
- 接段时若当前小节弱起拍位之后仍有高力度旋律，自动把弱起顺延一小节，优先保证
  当前段最后一句完整；目标强拍仍落在小节线。
- `npm run build` 通过（`index-sOX8RfCp.js` / `index-HlSn2EGI.css`）。


## 2026-11-26 — M6.14 按歌词句收尾

- 播放器新增“按歌词句收尾”开关（默认开）。接段时按歌词标点找到当前句，等到句末
  最后一个字的旋律音（含延音）结束后再落目标弱起，目标强拍落在小节线。
- 开关在播放过程中可随时切换；关闭时退回“只保当前小节”的快速逻辑。
- 歌词 OCR 片段增加 `line` 系统行号，便于后续按行组织；前端句边界仍以标点和
  旋律结束拍为准，避免把跨系统的同一句拆开。
- `npm run build` 通过（`index-DNUfbmEw.js` / `index-HlSn2EGI.css`）。

## 2026-11-29 — M6.15 统一时间轴

- 后端新增 `ScoreTimeline.from_score()`：直接按 `measures` 的真实起点/时值建小节表，
  支持弱起、变拍和多段 tempo；`bar_to_beat`/`beat_to_bar`/`seconds_to_beat` 成为
  唯一换算入口。arrangement 摘要带 `timeline` DTO。
- 前端新增 `frontend/src/timeline.ts`；`Playback.tsx` 的 WAV 当前拍位、MIDI 调度、
  跳转、循环、接段和歌词句尾全部改用时间轴，删除固定 `barBeats`/单一 BPM 算术。
- Tone.js 合成器变速用 `scaleTimeline()` 缩放 tempo；WAV 保持 FluidSynth 固化速度。
- 测试 311 collected / 310 passed + 1 skipped；新增 `test_timeline.py` 6 例和
  arrangement API timeline 断言。
- 前端构建 `index-FrzAsrF5.js` / `index-HlSn2EGI.css`。
- 未完成：编曲器仍拒绝弱起/变拍（P0-2）；段落存储仍按固定 `bar_beats`（P0-3）。

## 2026-11-29 P0-2：编曲器接入真实小节时间轴

- `build_score_from_analysis` 改用 `parsed.timeline()`；intro/body repeat/outro
  按真实 `Measure.duration` 拼接，移除单一拍号/满小节限制。
- `_arrangement_bars`、`_generic_section`、`_measures_from_bars`、`_copy_events`
  支持弱起、不规则小节和多拍号；body repeat 复制 tempo/key/time 事件。
- `tempo_changes.musicxml` 两次 body repeat 的总时长从 38.0 s 修正为 36.0 s。
- 新增 `meter_changes.musicxml` 4/4→3/4 fixture 和重复 tempo 回归测试；
  旧的“弱起不支持”测试改为验证弱起被保留。
- 限制：`texture` 仍要求全曲等长小节；P0-3 继续处理段落绝对拍位与播放控制器。


## 2026-11-29 全局编曲计划

- 新增 `backend/music/global_plan.py`，构建成品坐标 section/phrase 计划。
- 基础 pattern 接入全局力度弧线；计划写入 metadata 和 API 摘要。
- 新增 `backend/tests/test_global_plan.py` 3 个测试。

## M6.15 动机前奏/尾奏

- `texture` 新增 `motif_sections`：前奏/尾奏引用源谱开头/结尾最多 2 小节。
- 尾音归主音；动机裁剪到段落边界；默认关闭，保持旧行为。
- API/CLI/工作台接入；新增 `docs/motif-sections.md` 与集成测试。
- 测试 325 collected / 324 passed + 1 skipped。

## M6.18 全局密度伴奏

- 基础 `block`/`arpeggio` 新增 `global_density`，按 GlobalSection 密度减少音型。
- API/CLI/UI 接入；默认关闭；texture 忽略。
- 高密度段扩展：arpeggio 16 分、block 四次、bass_chord 每拍；新增三种 pattern 测试。
- 测试 329 collected / 328 passed + 1 skipped。

## M6.19 间奏段

- 基础 `block`/`arpeggio`/`bass_chord` 新增 `interlude_bars`，在 body 与 outro 之间生成 I–IV–V–I 间奏。
- API/CLI/UI 接入；`texture` 明确拒绝。
- 测试 331 collected / 330 passed + 1 skipped。

## M6.20 间奏纳入全局计划

- `build_global_plan(..., interlude_bars)` 增加 `interlude` 段、真实小节/拍位与密度 1.2；`section_at_beat` 供力度弧线使用。
- 测试 332 collected / 331 passed + 1 skipped。

## M6.21 texture 非均匀小节

- `arrange_texture` 使用成品 `bar_windows` 与源谱 `ScoreTimeline`，支持弱起、变拍和不规则小节。
- 测试 333 collected / 332 passed + 1 skipped。

## M6.22 和弦置信度

- Viterbi 候选 margin 映射为 0.01–0.99 置信度；API/UI 展示。
- 评测新增 mean confidence、Brier、ECE；dev/held-out Brier 0.010/0.011。
- 测试 333 collected / 332 passed + 1 skipped。

## M6.23 TransitionPlan

- 抽出 `planTransition` 纯函数与 7 个 Node 测试；Playback 的接段只执行计划。
- 新增 immediate/bar/phrase/auto 策略与界面选择；bar 模式保护当前小节未结束旋律。

## M6.24 双和弦事件

- 块状双和弦小节输出两个 ChordEvent（服务层 `split_two_chord_bars=True`）；第二和弦用局部候选/低音/进行上下文选出。
- 测试 334 collected / 333 passed + 1 skipped。

## M6.25 间奏材料选择

- 由乐句张力/密度选择间奏动机，记录 `interlude_source`；无候选回退结尾。
- 间奏动机做同音高避让，texture 输出前修复同音高重叠。
- 测试 336 collected / 335 passed + 1 skipped。

## M6.26 动机展开

- `develop_motif` 支持上行/下行模进、越界裁剪；texture 增加 `interlude_development`。
- 测试 337 collected / 336 passed + 1 skipped。

## M6.27 尾奏调式与踏板修正

- song-section 尾奏按调式选择主和弦品质，小调不再强制大三。
- CC64 在新和弦前释放，避免同拍 off/on。
- 测试 337 collected / 336 passed + 1 skipped。

## M6.28 低音声部过滤

- 和弦低音优先取左手 `voice=1`；单声部旋律谱回退全窗口。
- 测试 338 collected / 337 passed + 1 skipped。

## M6.29 编曲计划展示

- 工作台展示全局编曲计划的段落/小节/密度/织体，类型定义与 CSS 同步。
- 全量 338 collected / 337 passed + 1 skipped；前端 build 通过。

## M6.30 基础 pattern 踏板

- 基础伴奏型共享 CC64 踏板事件；关闭 expression 时不写 CC。
- 测试 339 collected / 338 passed + 1 skipped。

## M6.31 基础 pattern 乐句表情

- 基础伴奏型按 `GlobalArrangementPlan` 的源乐句映射应用 dynamic/articulation。
- 测试 340 collected / 339 passed + 1 skipped。

## M6.32 乐句级计划展示

- `GlobalPhrase` 增加张力；工作台展示乐句终止式/张力。
- 全量 340 collected / 339 passed + 1 skipped；前端 build 通过。

## M6.33 间奏展开控件

- 间奏展开 `quote|sequence` 接入 API/服务/工作台，并在 config/score 回显。
- 全量 340 collected / 339 passed + 1 skipped；前端 build 通过。

## M6.34 调内模进音程

- 间奏 sequence 使用调内三度移调，补 `sequence_interval` 测试。
- 全量 341 collected / 340 passed + 1 skipped。
