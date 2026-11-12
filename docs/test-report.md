# 第一阶段测试报告

- 执行日期：2026-11-12
- 执行环境：Windows x64；Python 3.12.14（`backend\.venv`）
- 依赖版本：pretty_midi 0.2.11.post0、mido 1.3.3、numpy 2.5.4、pytest 9.2.0、
  PyYAML 6.0.3
- 音频环境：FluidSynth 2.6.2（`tools\fluidsynth\...\bin\fluidsynth.exe`）、
  FluidR3Mono_GM.sf3（23,712,790 字节，MIT）

## 1. 自动化测试

```powershell
backend\.venv\Scripts\python.exe -m pytest
```

实际输出（最后一次执行）：

```
........................................................................ [ 86%]
...........                                                              [100%]
83 passed in 7.07s
```

按文件分布（`pytest --collect-only -q`）：

| 测试文件 | 用例数 | 覆盖内容 |
| --- | --- | --- |
| test_theory.py | 26 | 音名/八度、C 与 G 大调音阶、C/F/G/Am 和弦音、和弦符号解析、级数和弦、非法输入 |
| test_arranger.py | 15 | 三种伴奏型的起始拍、时值、音区、力度、3/4 拍适配、终止和弦、同音高不重叠 |
| test_sections.py | 8 | 前奏/尾奏级数、不同调性、0 小节、6/8、非法参数 |
| test_midi.py | 5 | pretty_midi 回读、mido 独立解析、轨道/通道、音符一一对应、速度与时长、目录创建 |
| test_audio.py | 9 | FluidSynth/SoundFont 存在性、WAV 头与 PCM 数据、静音/截断拒绝、归一化峰值 |
| test_pipeline.py | 16 | 16 小节结构、段落边界、力度分层、和弦进行、终止和弦、3/4 拍、无前奏/尾奏、MIDI 输出 |
| test_cli.py | 4 | CLI JSON 报告（三种伴奏型）、单伴奏型 + 96 BPM、人类可读输出、非法和弦报错 |

## 2. 静态检查

```powershell
backend\.venv\Scripts\python.exe -m compileall -q backend
```

结果：通过（无语法/导入期错误）。`ruff` 未执行：沙箱内 pip 不可用，且未额外安装
ruff（不影响验收，但列为本阶段未完成项）。

## 3. 端到端生成与渲染

```powershell
backend\.venv\Scripts\python.exe -m backend.cli.main --json
```

结果：三种伴奏型全部生成并渲染成功，墙钟耗时 12,631 ms（含三次 FluidSynth 启动）。
生成物：

| 伴奏型 | 右手音符 | 左手音符 | MIDI 时长 | WAV 时长 | WAV 峰值 | WAV RMS | 削波比例 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| block | 93 | 17 | 48.0 s | 50.887 s | 0.890 | 0.0843 | 0.0 |
| arpeggio | 123 | 17 | 48.0 s | 50.887 s | 0.890 | 0.1520 | 0.0 |
| bass_chord | 93 | 32 | 48.0 s | 50.887 s | 0.890 | 0.0935 | 0.0 |

MIDI 检查（pretty_midi 回读）：

- 格式：type 1，2 个乐器轨道（`right_hand`、`left_hand`），program 0，非鼓轨。
- 分辨率 480 PPQ；速度 80 BPM；时长 48.0 秒（16 小节 × 4 拍）。
- 音域：block / bass_chord 36–76，arpeggio 36–81；左右手音域不交叉到同一八度。
- mido 独立解析确认：note_on 与 note_off 数量与 `SongScore` 音符一致，
  通道 0 / 1 分离。

WAV 检查（`wave` + numpy 读取 PCM）：

- 44,100 Hz、16-bit、立体声、2,244,096 帧，文件 8,976,428 字节。
- 峰值 0.890（归一化目标 0.89），RMS 0.0843–0.1520，无削波。
- WAV 比 MIDI 长 2.887 秒，是 SoundFont 混响尾音；渲染管线只要求 WAV 不短于
  理论时长，因此符合预期。
- 音高、时值、力度由 `test_midi.py` 与 `test_arranger.py` 断言，不是只看文件是否存在。

## 4. 验收标准对照（AGENTS.md 15.4）

| 验收项 | 结果 | 证据 |
| --- | --- | --- |
| 一条 Python 命令完成生成 + 渲染 | 通过 | `python -m backend.cli.main` 一次生成三份 MIDI/WAV |
| MIDI 可正常读取 | 通过 | pretty_midi 与 mido 双重回读测试 |
| MIDI 包含前奏、主体、尾奏 | 通过 | 16 小节，段落 1–4 / 5–12 / 13–16，测试断言段落与和弦 |
| 左右手声部可区分 | 通过 | 两个轨道、通道 0/1、声部 0/1 |
| 三种伴奏模式均可生成 | 通过 | block / arpeggio / bass_chord 各有测试与输出文件 |
| WAV 含有效音频、可播放 | 通过（数据验证） | 标准 PCM 44.1 kHz 立体声，时长/峰值/RMS 正常；未做人工试听 |
| 自动化测试通过 | 通过 | 83 passed |
| README 与执行说明 | 通过 | `README.md`、`docs/architecture.md` |

## 5. 未解决问题与技术风险

1. **WAV 尾部多出约 2.9 秒**：SoundFont 混响导致，属正常现象；如果后续要求
   精确对齐，需要在渲染后裁剪到 `score.duration_seconds`。
2. **pytest 临时目录受限**：本机沙箱下 pytest 自建临时目录的 ACL 会导致后续进程
   访问被拒，测试改用 `storage/test-artifacts/`。第一次失败尝试遗留的
   `.pytest_tmp`、`pytest-cache-files-*`、`.tmp` 目录当前无法删除（已被 `.gitignore`
   排除），不影响功能。
3. **pip 与 ruff 不可用**：沙箱内 pip 写临时文件被拒绝；依赖通过
   `tools/bootstrap_wheels.py` 安装。静态检查只做了 `compileall`。
4. **pyfluidsynth 不可用**：原生库加载失败，已改用 CLI；Python API 路线未验证。
5. **乐理范围有限**：只支持大调与 7 种和弦性质；小调明确报错。
6. **不支持跨小节音符**：`notes_by_measure` 会拒绝跨小节时值，后续解析真实旋律前
   需要扩展。
7. **单一速度**：数据结构支持 Tempo Map，MIDI 写入也能写多个速度标记，但 CLI
   尚未提供变速输入，未做变速渲染测试。
8. **未做人工试听**：音频质量通过 PCM 数据与时长验证，未在播放器中人工确认听感。
