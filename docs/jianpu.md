# 简谱图片识别（实验性）

状态：**M6.2 实验性实现**。只支持规范印刷版、单旋律简谱；输出统一 `SongScore`，
再走现有和弦分析 → 钢琴伴奏 → MIDI/WAV 链路。手写谱、多声部简谱、任意排版艺术字
不在本阶段范围内。

## 1. 识别链路

```
简谱图片
 → OpenCV 版面分析（小节线 → 谱行 → 数字/附点/减时线/延音线）
 → RapidOCR 数字识别（只做字符级，可选依赖）
 → 3/6 结构特征纠错（数字中段左边缘凹口）
 → 确定性时值/音高解析（首调、1=X、八度点、附点、下划线、延音线）
 → SongScore（单声部、单谱表）
 → 和弦分析 → 伴奏 → MIDI → FluidSynth WAV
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
```

- `--base-octave`：首调 `1` 所在的八度，默认 `3`（`1=A3`，高八度点 `1=A4`）。
  简谱的八度基准本身有歧义，必须允许覆盖。
- `--key` / `--tempo` / `--time-signature` 可覆盖图片头部识别结果；不传时优先使用
  图片中的 `1=X`、`♩=...`、`4/4`。
- `--pattern` 支持 `block` / `arpeggio` / `bass_chord` / `all`。

## 4. Web API

上传后启动识别时指定 `kind`：

```http
POST /api/v1/songs/{song_id}/recognitions
Content-Type: application/json

{"asset_id": "...", "kind": "jianpu"}
```

`kind` 缺省为 `staff`（Audiveris 五线谱）。简谱识别完成后：
- `engine = "rule_based_jianpu"`；
- 不产生 `.mxl` 资产（`mxl_asset_id = null`），因为简谱直接构造 `SongScore`；
- 结构化乐谱仍写入 revision（`source="omr"`），可在工作台校对、编辑和弦、生成伴奏；
- 工作台不请求 `source=recognition` 的 MusicXML（简谱没有 `.mxl`），而是用
  `source=revision` 把 `SongScore` 重排成五线谱预览；下载与编辑后刷新也走 revision；
- `warnings` 包含缺调号/拍号、末小节补齐、时值裁剪等提示。

工作台上传区提供“五线谱 / 简谱（数字谱图片）”选择。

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
| 识别音符 | 162（与人工逐音核对的数量一致） |
| 调性 / 拍号 / 速度 | A major / 4/4 / 80 BPM |
| 伴奏 | 4 小节前奏 + 42 小节主体 + 4 小节尾奏，共 50 小节 |
| MIDI | 446 个音符，`storage/midi/jianpu-980c1b9e2b-arpeggio.mid` |
| WAV | 152.841 s，44.1 kHz，峰值 0.890，RMS 0.1416，削波 0 |
| 字符纠错 | 第 4 行 m3 末尾 `6` 曾被 OCR 读成 `4`；加入 4/6 闭孔数量特征后已修正 |
| 已知警告 | 头部漏识别 `4/4`（按 4/4 处理）；第 24、42 小节末音被补齐到 4 拍 |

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

限制：

- 只支持**大调** `1=X`；小调（如 `1=A` 但以 `6` 为主音）会明确报错，避免静默算错。
- 拍号缺失时默认 `4/4`；每小节时值不足/超出会补齐或裁剪并 warning，不静默改音符。
- 单旋律、单谱表；多声部简谱、歌词逐字对齐、装饰音不在范围内。
- 字体、字号、扫描质量差异会影响 OCR；3/6 这类同形字依靠结构特征纠错，仍可能出错。
- `base_octave` 没有唯一正确答案，产品中应让用户可调或根据旋律音域自动建议。

## 7. 测试

```bash
conda activate midi
python -m pytest backend/tests/test_jianpu.py -q
```

- 纯解析器测试：时值规则、A 大调音高映射、延音线、附点、八度点、休止、超拍裁剪、
  头部解析、缺失开头小节线、4/6 闭孔纠错。
- 真实图片测试默认跳过；设置 `JIANPU_REFERENCE_IMAGE` 后执行：

```bash
JIANPU_REFERENCE_IMAGE=storage/worktmp/jianpu/ref.jpg \
  python -m pytest backend/tests/test_jianpu.py -q
```

参考图测试断言 42 小节、162 音符、首音 `E4`（64）与高八度 `1=A4`（69）。

## 8. 后续工作

1. 为 3/4、6/8 等拍号做头部/小节时值联合推断。
2. 用更多字体与扫描样本校准 3/6/4/9 等易混字符，并输出低置信度清单。
3. 支持小调与临时升降号（`#`/`b` 前缀）。
4. 把歌词行与简谱行建立粗略对齐，供工作台逐字校对。
5. 在识别结果上提供“按小节试听/逐音对比”的校正界面。
