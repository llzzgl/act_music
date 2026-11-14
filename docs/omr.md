# 五线谱图片识别（阶段四 OMR PoC）

本文件记录阶段四的最小可用识别链路：**图片 → 预处理 → Audiveris → MusicXML → SongScore → 和弦分析 → 伴奏 → MIDI/WAV**。

简谱识别不在本链路内，见 [`jianpu-recognition-design.md`](jianpu-recognition-design.md)。两者共用 `ScoreRecognitionResult` 接口，但不共用 OCR 引擎，也不混合识别。

## 1. 引擎与许可证

| 项目 | 值 |
| --- | --- |
| 引擎 | Audiveris 5.11.0（windowsConsole 发行包，内置 JRE） |
| 许可证 | AGPL-3.0 |
| 本机路径 | `tools/audiveris/`（`runtime/bin/java.exe` + `app/*.jar`，主 jar 为 `app/audiveris.jar`） |
| 调用方式 | 独立 CLI 子进程，不修改 Audiveris 源码 |
| 输入 | PNG / JPG / TIFF / BMP / WebP，或 PDF（由 `pypdfium2` 拆页） |
| 输出 | `.omr`（Audiveris 工程）与 `.mxl`（压缩 MusicXML） |

许可证合规：PoC 阶段只以独立命令行程序调用；商业化或以服务形式部署前必须进行 AGPL-3.0 合规评估（源码提供义务、分发方式、是否构成衍生作品）。

### 1.1 为什么是解压而不是安装

本机沙箱禁止访问 Windows Installer 服务：

```
msiexec /a Audiveris-5.11.0-windowsConsole-x86_64.msi
→ exit 1601，日志 "连接到服务器失败。错误: 0x80070005"
```

因此用 lessmsi 解包（`tools/lessmsi/lessmsi.exe`）：

```powershell
tools\lessmsi\lessmsi.exe x tools\downloads\Audiveris-5.11.0-windowsConsole-x86_64.msi "tools\audiveris\"
```

注意：lessmsi 的输出必须完整读完，不能管道到 `Select-Object -First N`，否则解包会中途终止；目标目录参数结尾的反斜杠不能省略。

### 1.2 命令行调用

`backend/omr/audiveris_engine.py` 实际执行的参数：

```
tools\audiveris\runtime\bin\java.exe
  -Djava.awt.headless=true
  -Djava.io.tmpdir=storage\worktmp\audiveris\tmp
  -cp tools\audiveris\app\*
  Audiveris -batch -export -output <outdir> <page.png>
```

环境约束：

- `APPDATA`、`LOCALAPPDATA` 指向 `storage/worktmp/audiveris/`；
- **不能伪造 `USERPROFILE`/`HOME`**：Java 的 `FileSystemView.getDefaultDirectory()` 会返回 null，Audiveris 在 `org.audiveris.omr.WellKnowns` 静态初始化时崩溃；
- `.omr` 保存会打印 `java.nio.file.ReadOnlyFileSystemException`，属于非致命警告（该环境下 zip 存储只读），`.mxl` 仍会生成。

## 2. 测试图片数据集

目录：`backend/tests/fixtures/score_images/`

图片由**手工编写并核对过的 MusicXML** 经 LilyPond 2.24.4 排版生成，参考真值始终是 `backend/tests/fixtures/musicxml/` 中的 MusicXML，**绝不是 Audiveris 的输出**：

| 图片 | 覆盖内容 | 参考文件 |
| --- | --- | --- |
| `c_major_basic-p1.png` | C 大调、4/4、单谱表、8 个四分音符 | `c_major_basic.musicxml` |
| `rests_dotted-p1.png` | 附点、休止符 | `rests_dotted.musicxml` |
| `accidentals-p1.png` | G 大调、升号、还原号 | `accidentals.musicxml` |
| `time_3_4-p1.png` | 3/4 拍 | `time_3_4.musicxml` |
| `time_6_8-p1.png` | 6/8 拍、附点四分音符 | `time_6_8.musicxml` |
| `grand_staff-p1.png` | 钢琴大谱表、双声部 | `grand_staff.musicxml` |
| `tie_across_bar-p1.png` | 跨小节连线 | `tie_across_bar.musicxml` |
| `a_minor-p1.png` | a 小调 | `a_minor.musicxml` |
| `triplets-p1.png` | 三连音 | `triplets.musicxml` |
| `c_over_e-p1.png` | 转位和弦（C/E） | `c_over_e.musicxml` |

`manifest.json` 记录 `image`、`reference`、`category`、`description`、`dpi`。

重新生成（需要 LilyPond 与 pypdfium2）：

```powershell
$env:PATH = "D:\LLMProject\MIDI\tools\lilypond\lilypond-2.24.4\bin;" + $env:PATH
python tools\engrave_fixtures.py
```

排版脚本会去掉 lilypond-book 的前导/纸张设置，改用紧凑页面（`staff-size 26`、`line-width 240mm`、无 tagline、终止小节线），但**不修改参考 MusicXML**。

## 3. 识别结果

| 图片 | 结果 | 说明 |
| --- | --- | --- |
| `c_major_basic` | ✅ 识别成功 | 8 个音高全部正确；末尾三个四分音符被写成 2/3 拍 |
| `rests_dotted` | ✅ 识别成功 | — |
| `accidentals` | ✅ 识别成功 | — |
| `time_6_8` | ✅ 识别成功 | — |
| `triplets` | ✅ 识别成功 | — |
| `grand_staff` | ✅ 识别成功 | 合并为单 Part；低音声部有遗漏（8→6 音） |
| `a_minor` | ❌ `No system found` | 音符过少，Audiveris 未建立谱系统 |
| `time_3_4` | ❌ `No system found` | 同上 |
| `tie_across_bar` | ❌ `No system found` | 同上 |
| `c_over_e` | ❌ `No system found` | 同上 |

失败原因已定位到 Audiveris 的 `PeakGraph.buildSystems`：`ClustersRetriever` 能找到 1 个五线谱簇（`sizes [5]`），但没有足够的符干/小节线峰值形成 system。对比实验（2 倍放大、RGB、二值化、白边、去标题、加粗五线、加终止小节线、加宽页宽、400 dpi）均无效；而把 a 小调小节复制成 4 小节后可以识别。**结论：短小、稀疏的谱例是当前 OMR 的已知限制**，不修改参考真值去迁就引擎。

## 4. 质量对比

`backend/omr/quality.py` 把识别结果与人工核对过的参考 MusicXML 逐音比较（二者都先做 tie 合并，取 `performance_notes()`）：

| 指标 | 定义 |
| --- | --- |
| `note_recall` | 匹配到的参考音数 / 参考音总数 |
| `onset_accuracy` | 起始拍误差 ≤ 0.35 拍的匹配音比例 |
| `duration_accuracy` | 时值误差 ≤ 0.35 拍的匹配音比例 |
| `key_match` | 调性（主音 + 大小调）是否一致 |
| `time_signature_match` | 拍号是否一致 |

匹配规则：同音高、起始拍最近，容差 0.35 拍（Audiveris 会把四分音符量化成 1/3 拍，容差过小会把正确的音判为缺失）。容差只用于**对比指标**，不参与乐谱生成。

实测：

| 图片 | 匹配/参考 | recall | onset | duration | 调性 |
| --- | --- | --- | --- | --- | --- |
| `c_major_basic` | 7/8 | 0.875 | 0.875 | 0.875 | 一致 |
| `grand_staff` | 6/8 | 0.750 | 0.750 | 0.750 | 一致 |

## 5. 端到端流程

`backend/music/pipeline.py::generate_from_image`：

1. `recognize_score()`：预处理图片 → 运行 Audiveris → 定位 `.mxl` → 复用 `backend/music/musicxml_parser.py` 解析为 `SongScore`；
2. OMR 常在最后一小节丢掉尾部休止，若最后一小节短于拍号，按名义小节长度补齐（`_extend_incomplete_final_bar`，不移动任何音符）；
3. `build_score_from_musicxml()`：和弦分析 → 前奏/主体/尾奏 → 左右手伴奏；
4. `write_midi()` → 可选 FluidSynth 渲染 → `verify_expected_duration()`。

`ScoreRecognitionResult` 保留每个中间产物（预处理页、`.mxl`、`.omr`、日志、耗时、引擎版本、警告），便于定位是 OMR 错还是解析错。

## 6. 命令

```powershell
# 只识别并生成 MIDI（不确定是否渲染）
python -m backend.cli.main --image backend\tests\fixtures\score_images\c_major_basic-p1.png ^
    --pattern arpeggio --no-render

# 识别 + 与人工参考对比 + 生成 MIDI/WAV
python -m backend.cli.main --image backend\tests\fixtures\score_images\c_major_basic-p1.png ^
    --reference backend\tests\fixtures\musicxml\c_major_basic.musicxml ^
    --pattern arpeggio --json
```

输出报告 `generator = "image-recognition"`，包含 `recognition`（状态、引擎版本、`.mxl`、警告）与 `recognition_quality`（仅当给出 `--reference`）。

## 7. 自动化测试

`backend/tests/test_omr.py`（8 个）：

- 预处理：页数、放大、拒绝不支持类型、拒绝空白页；
- 识别：干净单谱表图片可识别、8 个音符、`.mxl` 存在、引擎版本可读；
- 质量：与参考对比 recall ≥ 0.85、调性/拍号一致；缺失/多余音检测；
- 集成：`generate_from_image` 不渲染时输出 10 小节 MIDI，且 `final_bar_repaired = True`。

无 Audiveris 的机器上，识别类测试会 `pytest.skip`，预处理与质量单测仍会执行。

## 8. 已知限制

1. 稀疏短谱例（2–5 个音）会触发 `No system found`；见第 3 节。
2. 大谱表被合并为一个 Part，低音声部可能漏音；暂不做声部分离后处理。
3. Audiveris 会把时值量化到 1/3 拍，解析器忠实保留，不做“猜测性”量化。
4. 不做页面旋转校正之外的透视矫正；手机照片、低质量扫描尚未纳入。
5. `.omr` 在本环境只读，无法回写 Audiveris 工程。
6. 尚未评估 Audiveris 在商业/服务化场景下的 AGPL 合规方案。
