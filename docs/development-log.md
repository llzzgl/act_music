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

