# 阶段五 Web 音乐工作台架构方案

状态：方案设计（未实现前端）。本文件只定义页面、接口、数据流和校正边界，作为后续开发与评审依据。

## 1. 目标与范围

最小可用纵向流程（vertical slice）：

```
上传图片 (JPG/PNG/PDF)
  → 后端识别 (Audiveris → MusicXML → SongScore)
  → 识别状态与质量分级
  → 原图 / 识别结果对照
  → 乐谱校正 (音符) + 和弦校正/锁定
  → 伴奏参数 (速度/模式/前奏/尾奏)
  → 生成 MIDI/WAV
  → 浏览器试听 / 下载
```

第一阶段**不做**：账号、云同步、多人协作、实时麦克风跟随、简谱识别、完整乐谱编辑器。

## 2. 页面结构

### 2.1 上传页 `/`

- 拖拽或选择 JPG/PNG/PDF（单文件，≤ 20 MB，PDF ≤ 6 页）。
- 显示文件名、页数、预处理缩略图。
- 点击“开始识别”，进入识别页。

### 2.2 识别结果页 `/songs/{song_id}/recognize`

三栏 + 底部：

| 区域 | 内容 |
| --- | --- |
| 左：原图 | 按页缩放/平移，高亮当前小节对应区域（坐标为后续能力，V1 可只做页码对照） |
| 中：识别乐谱 | OSMD 渲染 MusicXML；按质量报告突出显示可疑小节 |
| 右：检查面板 | 识别状态、A/B/C/D 等级、缺失/多余音列表、警告；按钮“进入校正” |
| 底：状态栏 | 识别耗时、引擎版本、中间产物路径、重新识别 |

直接展示 `MusicEvaluationReport.recognition_checks`，不显示单一“质量分”。

### 2.3 校正页 `/songs/{song_id}/correct`

| 区域 | 内容 |
| --- | --- |
| 左：原图 | 与识别结果同页对照 |
| 中：乐谱 | OSMD 显示 + 选中音符高亮；可疑小节描边 |
| 右：音符表单 | pitch（音名+八度+MIDI）、start_beat、duration、part/staff/voice、tie；添加/删除 |
| 右：和弦面板 | 当前小节候选和弦列表（Top-K + 分数条）、选择、锁定、恢复自动 |
| 底：键盘/试听 | 虚拟钢琴键盘显示选中音的键位；播放该音/该小节 |

校正对象是 **SongScore（JSON）**，不是 MusicXML 文本；修改后重新序列化给 OSMD 展示（后端提供 `/score` 渲染数据）。

### 2.4 伴奏配置页 `/songs/{song_id}/arrange`

- 速度（40–200 BPM）、拍号只读、调性只读。
- 模式：block / arpeggio / bass_chord。
- 前奏/尾奏小节数（0–8）。
- 生成按钮 → 任务状态 → MIDI/WAV 链接 + 试听。

### 2.5 播放条（全局组件）

播放/暂停、速度、当前小节、循环区间、跳转小节。V1 用 `<audio>` 播放 WAV 即可；阶段六再换 Tone.js 事件调度。

## 3. 后端接口（FastAPI）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/songs` | multipart 上传，返回 song_id、页数、预处理信息 |
| POST | `/api/v1/songs/{id}/recognize` | 异步识别；返回 status、grade、quality_report、warnings |
| GET | `/api/v1/songs/{id}/recognition` | 轮询识别状态/结果 |
| GET | `/api/v1/songs/{id}/score` | SongScore JSON（含 parts/staves/notes/rests/chords） |
| PATCH | `/api/v1/songs/{id}/score` | 批量音符修改（乐观锁 version） |
| GET | `/api/v1/songs/{id}/chords` | Top-K 候选 + 当前选择 + 锁定状态 |
| PATCH | `/api/v1/songs/{id}/chords` | 修改/锁定/恢复单个窗口 |
| POST | `/api/v1/songs/{id}/arrangements` | 生成伴奏（pattern/tempo/intro/outro） |
| GET | `/api/v1/arrangements/{id}` | 状态、MIDI/WAV 路径、是否 stale |
| GET | `/api/v1/arrangements/{id}/midi` / `/audio` | 下载 |

异步任务用后台任务 + SQLite 状态表；识别 30–120 s，接口立即返回 `202`。

## 4. 数据与状态

复用现有模型，不新建平行结构：

- `SongScore` v2：全局拍位、跨小节音符、parts/staves/voices、rests、ties、tempo/key/time events。
- `ScoreRecognitionResult`：status、statistics、quality_report、manual_review_required、grade。
- `ChordAnalysis` / `ChordEvent`：candidates、source、is_locked、digest。
- `ArrangementVersion`：`chords_digest` + MIDI/WAV，编辑和弦后 `is_stale` 为真。

SQLite 表（草案）：`songs`、`recognition_runs`、`scores`（JSON blob + version）、`chord_analyses`、`arrangements`、`assets`。

## 5. 校正能力边界

### V1 简易校正（自行实现）

- 修改音高、起始拍、时值、声部、连音标记。
- 添加/删除音符。
- 和弦：选择候选、手输 root/quality/bass、锁定、恢复自动。
- 点击音符 ↔ 乐谱高亮 ↔ 虚拟键盘 ↔ 试听。
- 所有修改写审计日志（时间、字段、旧值、新值）。

OSMD 只负责**展示**；编辑交互、命中测试和写回由前端 + 后端实现，不能假设 OSMD 提供编辑器。

### V2 复杂校正

- 大量节奏/符号错误时，提供“在 Audiveris 中打开 `.omr`”入口：下载 `.omr` + 原图，用户在本机 GUI 修正后重新上传 MusicXML。
- 不在 Web 内嵌 Audiveris 的编辑 GUI（AGPL 与工程复杂度）。

### 非专业用户模式

- 默认显示音名 + 八度 + 键盘位置，而不是只显示五线谱符号。
- 每个可疑小节给出“可能漏了低音”“这个音时值可能不对”等自然语言提示。
- 和弦用“听起来像 C 大调主和弦（C-E-G）”表达，同时保留专业符号。
- 提供 A/B 试听：修改前/修改后小节对比。

## 6. 前端技术

| 技术 | 用途 |
| --- | --- |
| React + TypeScript + Vite | 页面与构建 |
| OpenSheetMusicDisplay | MusicXML 展示（只读） |
| Tone.js / @tonejs/midi | 阶段六的浏览器播放（V1 可先用 audio 标签） |
| TanStack Query | 接口缓存与轮询 |
| FastAPI + SQLite | 后端与轻量存储 |

## 7. 质量与风险

1. **识别质量分级必须先于校正页**：否则用户不知道为什么要改。
2. 校正后的 `SongScore` 必须重新校验（`validate()`），不能把非法数据写进库。
3. 和弦编辑必须使已生成的伴奏失效（`ArrangementVersion.is_stale`），避免播放旧音频。
4. OSMD 对不完整/异常 MusicXML 容错有限，后端应先修复再渲染。
5. PDF 多页、手机照片属于后续能力，V1 以清晰扫描/截图为主。
6. Audiveris 以独立 JVM 子进程调用；AGPL-3.0 合规审查在对外提供服务前完成。

## 8. 里程碑

| 里程碑 | 内容 | 验收 |
| --- | --- | --- |
| M5.1 | 上传 + 识别 + 状态页 | 上传 c_major_basic，显示 grade/quality |
| M5.2 | 乐谱展示 + 音符校正 | 改一个音高，重新生成 MIDI 后音高变化 |
| M5.3 | 和弦候选 + 锁定 | 锁定 Am 后编曲使用 Am |
| M5.4 | 伴奏配置 + 下载 | 三种模式各生成一次 WAV |
| M5.5 | 播放条 | 播放/暂停/循环/跳转 |
