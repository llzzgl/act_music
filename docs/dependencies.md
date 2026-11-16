# 依赖清单（四类）

本项目把依赖分成四类分别管理。只有第一类由 conda / requirements 自动安装，
其余三类必须单独核对版本。

## 1. Python 运行依赖

声明文件：`backend/requirements.txt`
conda 环境：`environment.yml`（Python 3.11.18）

| 包 | 版本 | 用途 |
| --- | --- | --- |
| numpy | 2.4.6 | WAV 采样检查、峰值归一化 |
| scipy | 1.17.1 | 后续信号处理（当前未直接调用） |
| music21 | 10.5.2 | MusicXML 解析、调号/拍号/速度对象 |
| pretty_midi | 0.2.11.post0 | MIDI 读取与测试回读 |
| mido | 1.3.3 | MIDI 文件级事件的写入与独立校验 |
| soundfile | 0.14.0 | 音频文件元数据（libsndfile 1.2.2） |
| PyYAML | 6.0.3 | 读取 `config/*.yaml` |

## 2. Python 开发依赖

声明文件：`backend/requirements-dev.txt`

| 包 | 版本 | 用途 |
| --- | --- | --- |
| pytest | 9.2.0 | 自动化测试 |
| ruff | 0.17.5 | 静态检查（也可 `uv tool install ruff` 独立安装） |
| httpx | 0.28.1 | 后续 FastAPI 接口测试预留 |

## 3. 原生软件依赖（不由 pip 管理）

| 软件 | 已验证版本 | 安装/定位方式 |
| --- | --- | --- |
| FluidSynth | 2.6.2 (Windows x64, cpp11 build) | `tools/fluidsynth/fluidsynth-v2.6.2-win10-x64-cpp11/bin/fluidsynth.exe`；或 PATH / `FLUIDSYNTH_PATH` |
| libfluidsynth | 3.x（随 FluidSynth 包） | 同目录 `libfluidsynth-3.dll` |
| Audiveris | 5.11.0（阶段四） | 官方安装包，AGPL-3.0，需单独评估许可 |
| Node.js | 22.23.5（阶段五） | 22 LTS |
| Tesseract / OCR | 未安装（阶段四） | 简谱 OCR 预留 |

macOS 迁移时改用 Homebrew 版本（详细步骤见 `HANDOVER.md` 第 5 节）：

```bash
brew install python@3.11 node@22 fluid-synth
brew install lilypond          # 可选：仅重新生成 score_images 时需要
export AUDIVERIS_HOME="/Applications/Audiveris.app/Contents"   # 可选
```

原生依赖不是“装了 Python 包就算完成”：FluidSynth 必须能执行 `--version`，
Audiveris 必须能产出 `.mxl`，否则只能跑不含渲染/识别的测试。

验证命令：

```powershell
fluidsynth --version
# FluidSynth runtime version 2.6.2 ...
# Support for SF3 files: yes
# Audio to file rendering: yes / libsndfile: yes
```

`pyfluidsynth` 是 **Python 绑定**，与 FluidSynth 原生程序不是同一项依赖：
原生程序可用不代表 Python 绑定可导入（需要 `libfluidsynth` DLL 在搜索路径）。
本项目的渲染走 CLI；绑定仅在把 `bin` 目录加入 `PATH` 后用于进程内合成。

## 4. 音频资源（SoundFont）

| 资源 | 版本/大小 | 来源 | 许可证 |
| --- | --- | --- | --- |
| FluidR3Mono_GM.sf3 | 23,712,790 bytes | https://raw.githubusercontent.com/musescore/MuseScore/main/share/sound/FluidR3Mono_GM.sf3 | MIT（MuseScore 分发） |
| 本地路径 | `assets/soundfonts/FluidR3Mono_GM.sf3` | 可由 `SOUNDFONT_PATH` 覆盖 | — |

SoundFont 体积较大，不提交到 Git；`assets/soundfonts/.gitkeep` 保留目录占位。
换用其他 SF2/SF3 时，音频响度由渲染后的峰值归一化兜底，但音色本身需要人工试听确认。

## 复现检查顺序

```text
environment.yml / requirements*.txt
        ↓
全新环境（conda create 或 uv sync）
        ↓
FluidSynth CLI --version
        ↓
SoundFont 文件存在且可加载
        ↓
python tools/check.py --render（ruff + compileall + pytest + MIDI→WAV）
```

## uv 工作流（推荐）

`pyproject.toml` 是最完整的依赖声明，`backend/requirements*.txt` 保留给 conda / 离线场景，
两者使用同一组版本号。`uv.lock` 必须提交，保证多机一致。

```powershell
# 首次：解析并锁定（需要网络）
$env:UV_CACHE_DIR = ".uv-cache"
uv lock

# 按锁文件创建 / 同步 .venv（干净环境重建）
$env:TMP = ".uv-tmp"; $env:TEMP = ".uv-tmp"
uv sync

# 统一检查（ruff + compileall + pytest）
python tools\check.py

# 追加一次真实的 MIDI → WAV 渲染验收
python tools\check.py --render
```

已验证：`uv lock` 解析 44 个包，`uv sync` 从空目录创建 `.venv` 并安装成功；
在该干净环境中 136 个测试全部通过，且 `tools/check.py --render` 能渲染出 WAV。
`uv` 二进制位于 `tools/uv/uv.exe`（可由官方 release 重新下载），`tools/uv/` 与
`.uv-cache/`、`.uv-tmp/` 均不提交。ruff 也可通过 `uv tool install ruff` 独立安装。

沙箱中若 pip 不可用，可回退到 `tools/bootstrap_wheels.py`（见 README）；它只解压与当前
解释器 ABI 匹配的 wheel，并跳过已安装依赖。

## 阶段依赖边界

阶段 1–2 只需要上表第一、二类依赖。阶段五 Web 工作台增加了 FastAPI、uvicorn、
python-multipart、pydantic-settings；M6.2 简谱识别增加了 OpenCV、Pillow、
RapidOCR/onnxruntime；阶段四增加 Audiveris；工作台前端需要 Node.js / Tone.js。
这些依赖现在都在 `backend/requirements.txt`、`environment.yml` 与 `pyproject.toml`
中声明，并在 macOS `midi` 环境中实际验证。
