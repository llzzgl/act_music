# 简谱图片识别（实验性）

状态：**M6.11 实验性实现**。只支持规范印刷版、单旋律简谱；输出统一 `SongScore`，
再走现有和弦分析 → 钢琴伴奏 → MIDI/WAV 链路。M6.3 增加谱面和弦预填、任意和弦符号
人工修正，以及主体重复与歌曲自身前奏/尾奏；M6.11 增加歌词行 OCR 与工作台简谱视图。
手写谱、多声部简谱、任意排版艺术字不在本阶段范围内。

## 1. 识别链路

```
简谱图片
 → OpenCV 版面分析（小节线 → 谱行 → 数字/附点/减时线/延音线）
 → RapidOCR 数字识别（只做字符级，可选依赖）
 → 3/6 结构特征纠错（数字中段左边缘凹口）
 → 确定性时值/音高解析（首调、1=X、八度点、附点、下划线、延音线）
 → SongScore（单声部、单谱表）
 → 谱面和弦行 OCR + 调性感知纠错 + 小节映射 → 完整和弦网格
 → 伴奏（可重复主体、歌曲自身前奏/尾奏）→ MIDI → FluidSynth WAV
```

实现位置：`backend/omr/jianpu_recognition.py`。入口：

```python
recognize_jianpu(
    image,
    *,
    work_dir=None,
    reader=None,
    title=None,
    key=None,
    tempo=None,
    time_signature=None,
    base_octave=3,
) -> ScoreRecognitionResult
```

识别结果在 `SongScore.metadata["chord_grid"]` 中带一份完整的、按小节对齐的和弦网格：
每个窗口记录 `symbol/root_pc/quality/bass_pc/inversion/source/confidence`。谱面漏识别或
低置信度的窗口用旋律推断和弦补齐，`source="inferred"`，并写入 warning；谱面识别到的
窗口 `source="printed"`。工作台首次打开和弦面板时直接使用这份网格，而不是重新推断。

`source_type="jianpu"`，`engine="rule_based_jianpu"`。识别失败返回 `FAILED`，
不会用空乐谱冒充成功。

## 2. 环境与依赖

```bash
conda activate midi
python -m pip install -r backend/requirements-dev.txt
```

新增依赖：

| 包 | 版本 | 用途 |
| --- | --- | --- |
| opencv-python-headless | 5.0.0.93 | 图像预处理、连通域、版面分析 |
| Pillow | 13.0.0 | 图片读取（既有 OMR 预处理也使用） |
| rapidocr-onnxruntime | 1.4.4 | 印刷数字识别（CPU、离线） |
| onnxruntime | 1.32.0 | RapidOCR 推理运行时 |

RapidOCR 自带 PP-OCR 检测/识别模型（约 15 MB），不访问网络。OCR 只用于数字标签；
版面、时值、音高、小节切分全部是确定性规则，便于测试和人工核对。

若未安装 RapidOCR，可传入自定义 `reader`（实现 `DigitReader.read(mask) -> (label, confidence)`），
或直接使用 `JianpuParser` 处理已切分的字符。

## 3. 命令行

```bash
# 识别 + 生成柱式/分解/低音加和弦伴奏，并渲染 WAV
python -m backend.cli.main \
  --jianpu path/to/jianpu.jpg \
  --pattern arpeggio \
  --base-octave 3 \
  --json

# 只识别、不渲染，先检查结构化结果
python -m backend.cli.main --jianpu path/to/jianpu.jpg --no-render --no-evaluate --json

# 只走一遍主体（默认 2 遍），或关闭“歌曲自身前奏/尾奏”
python -m backend.cli.main --jianpu path/to/jianpu.jpg --body-repeats 1 --no-song-sections
```

- `--base-octave`：首调 `1` 所在的八度，默认 `3`（`1=A3`，高八度点 `1=A4`）。
  简谱的八度基准本身有歧义，必须允许覆盖。
- `--key` / `--tempo` / `--time-signature` 可覆盖图片头部识别结果；不传时优先使用
  图片中的 `1=X`、`♩=...`、`4/4`。
- `--pattern` 支持 `block` / `arpeggio` / `bass_chord` / `texture` / `all`；`texture` 保留旋律并按乐句切换织体。
- `--body-repeats`：主体重复遍数，简谱默认 `2`（与参考录音约两遍主体一致），`1` 为单遍。
- `--no-song-sections`：关闭“用歌曲自身开头/结尾和弦”的前奏/尾奏，回到通用模板；
  简谱默认开启，尾奏最后一小节强制回到主和弦。

## 4. Web API

上传后启动识别时指定 `kind`（`auto` 会先试五线谱，失败时自动回退简谱）：

```http
POST /api/v1/songs/{song_id}/recognitions
Content-Type: application/json

{"asset_id": "...", "kind": "jianpu"}
```

`kind` 缺省为 `staff`（Audiveris 五线谱）；API 也接受 `auto`。简谱识别完成后：
- `engine = "rule_based_jianpu"`；
- 不产生 `.mxl` 资产（`mxl_asset_id = null`），因为简谱直接构造 `SongScore`；
- 结构化乐谱仍写入 revision（`source="omr"`），可在工作台校对、编辑和弦、生成伴奏；
- 工作台不请求 `source=recognition` 的 MusicXML（简谱没有 `.mxl`），而是用
  `source=revision` 把 `SongScore` 重排成五线谱预览；下载与编辑后刷新也走 revision；
- `warnings` 包含缺调号/拍号、末小节补齐、时值裁剪、谱面和弦漏识别/低置信度等提示；
- `GET /songs/{id}/chords` 直接返回 `source="printed"` 的预填网格；
- `PATCH /songs/{id}/chords/{index}` 除 `root_pc/quality/inversion` 外支持 `symbol`
  （如 `E/G#`、`D/A`），用于修正 OCR 错字，修改后 `source="manual"` 并锁定；
- `POST /songs/{id}/arrangements` 支持 `body_repeats` 与 `song_sections`。

工作台上传区默认“自动识别（推荐）”，也可手动选“五线谱 / 简谱（数字谱图片）”；
和弦表的和弦名可直接输入并回车
修正；简谱模式下额外显示“主体重复”和“用歌曲自身前奏/尾奏”。

## 5. 参考图实测（2026-11-17）

参考图：手机截图 1224×2720，`1=A`、`4/4`、`♩=80`，7 行简谱，含歌词与和弦标记。

```bash
PYTHONPATH=storage/worktmp/pylibs python -m backend.cli.main \
  --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern arpeggio --base-octave 3 --json
```

结果：

| 指标 | 结果 |
| --- | --- |
| 识别小节 | 42 |
| 识别音符 | 154（8 个跨小节连音合并，原 162） |
| 调性 / 拍号 / 速度 | A major / 4/4 / 80 BPM |
| 谱面和弦 | 43 个窗口（第 14 小节 `C#m`/`F#m` 各 2 拍）；`source="printed"` |
| 伴奏（默认） | 4 小节前奏 + 42×2 小节主体 + 4 小节尾奏，共 92 小节 / 276 s |
| MIDI | 842 个音符，`storage/midi/jianpu-980c1b9e2b-arpeggio.mid` |
| WAV | 278.841 s（含混响尾音），44.1 kHz，峰值 0.890，RMS 0.1507，削波 0 |
| 字符纠错 | 第 4 行 m3 末尾 `6` 曾被 OCR 读成 `4`；加入 4/6 闭孔数量特征后已修正 |
| 和弦纠错 | `Fm→F#m`、`Cm→C#m`、`E/G→E/G#` 等按 A 大调补回被 OCR 丢掉的 `#`；合并标签 `CmF#m` 拆开 |
| 已知警告 | 头部漏识别 `4/4`（按 4/4 处理）；第 24、42 小节末音补齐到 4 拍；第 25 小节谱面和弦漏识别，按后一小节 `A` 预填（低置信度，可人工修正） |

逐行人工核对（`i` 表示高八度的 `1`）：

```
5 - - i | 2 - 3 - | i - - - | i - - - | 5 - i 3 | 2 - 5 - | i - - - | i - - 5 4
3. 3 3 4 5 5 | 5 - - 6 7 | i i i i i 7 6 5 | 5 - - 5 5 | 6 i i i 6
5 6 3 - | 2 1 2 3 5 3 | 5 - - 5 4 | 3. 3 3 4 5 5 | 5 - - 6 7
i i i i i 7 6 5 | 5 - - 5 5 | 6 i i i 6 | 5 - - 5 5 | 6 i i i 3 | 2 - - -
2. 5 5 i 2 i | 3 - - 3 | 2. 2 3 2 i | i. i 2 i | 5 - - 5 5 | 6 4 4 4 4
3 3 2 i. i | 3 2 2 i 2 3 | 2. 5 5 i 2 i | 3 - - 3 | 2 - 2 3 2 i
i. i 2 i | 5 - - 5 5 | 6 4 4 4 4 | 3 3 2 i. i | 3 2 2 i 2 i | 2 - 2 2 | i - -
```

## 6. 规则与边界

| 记号 | 处理 |
| --- | --- |
| `1`–`7` | 首调级数，按 `1=X` 映射到自然大调音阶 |
| 数字上方 / 下方点 | ±1 八度，可叠加到 ±2 |
| `0` | 休止符 |
| 数字后 `-` | 每个延长 1 拍（基础时值按当前下划线层数） |
| 数字后 `.` | 附点，时值 ×1.5 |
| 一条 / 两条下划线 | 八分 / 十六分音符（0.5 / 0.25 拍） |
| 小节线 | 切分小节；缺失开头/结尾小节线时按图片边界补齐 |
| 连音线、反复、力度记号 | 暂不展开，记录 warning |
| 谱面和弦行 | OCR → 调性感知纠错 → 映射到小节；一个窗口最多 3 个和弦，多个时等分该小节 |
| 漏识别/含糊和弦 | 用旋律推断补齐并 warning；工作台可直接输入任意和弦符号修正 |
| 歌词行 OCR | 数字行下方按系统裁剪，CJK 文本映射到全局小节，写入 `metadata["lyrics"]`；参考图 18 条片段（如第 8 小节“有敬”、第 9 小节“拜的声音发出，”） |

限制：

- 只支持**大调** `1=X`；小调（如 `1=A` 但以 `6` 为主音）会明确报错，避免静默算错。
- 拍号缺失时默认 `4/4`；每小节时值不足/超出会补齐或裁剪并 warning，不静默改音符。
- 单旋律、单谱表；多声部简谱、歌词逐字对齐、装饰音不在范围内。歌词 OCR 只作段落参考，字符可能出错。
- 字体、字号、扫描质量差异会影响 OCR；3/6 这类同形字依靠结构特征纠错，仍可能出错。
- `base_octave` 没有唯一正确答案，产品中应让用户可调或根据旋律音域自动建议。
- 谱面和弦 OCR 仍是实验能力：单字母标签、上标 `#`、合并标签会漏检/误检；系统只把
  “完整网格”作为预填，漏识别项有 warning，必须在工作台确认后再作为最终伴奏依据。
- 主体重复默认 2 遍来自参考录音的结构估计，不是通用的曲式识别；其他歌曲应按实际
  录音/谱面调整 `body_repeats`。

## 7. 测试

```bash
conda activate midi
python -m pytest backend/tests/test_jianpu.py -q
```

- 纯解析器测试：时值规则、A 大调音高映射、延音线、附点、八度点、休止、超拍裁剪、
  头部解析、缺失开头小节线、4/6 闭孔纠错、谱面和弦文本归一化/合并标签拆分。
- API 测试：`kind` 契约、`source="printed"` 预填、`symbol` 人工修正（含 `E/G#` 转位）、
  `restore-all` 回到谱面网格、`body_repeats=2 + song_sections` 的 12 小节结构。
- 真实图片测试默认跳过；设置 `JIANPU_REFERENCE_IMAGE` 后执行：

```bash
JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py -q
```

参考图测试断言 42 小节、154 音符（8 个跨小节连音合并）、43 个和弦窗口、18 条歌词片段、首音 `E4`（64）与高八度 `1=A4`（69）。

## 8. 后续工作

1. 为 3/4、6/8 等拍号做头部/小节时值联合推断。
2. 用更多字体与扫描样本校准 3/6/4/9 等易混字符，并输出低置信度清单。
   谱面和弦 OCR 同样需要更多调性/字体样本，尤其是单字母 `A/G/E` 与上标 `#`。
3. 支持小调与临时升降号（`#`/`b` 前缀）。
4. 歌词 OCR 仍按行映射到小节，尚未逐字对齐；后续可加入逐字时间轴与人工校正。
5. 在识别结果上提供“按小节试听/逐音对比”的校正界面。
