# API 说明

当前阶段仍是纯 Python 音乐引擎，没有 HTTP 服务，因此没有对外 REST API。
`backend/cli/main.py` 提供命令行入口，计划中的 REST 接口（AGENTS.md 第八章）
从 Web 集成阶段开始实现，届时本文件会补充请求/响应、错误码和文件处理说明。

当前可用的程序化接口：

| 接口 | 说明 |
| --- | --- |
| `backend.music.pipeline.generate(config, render=True)` | 输入 `PocConfig`，输出 `ScoreBuildResult`（MIDI/WAV 路径） |
| `backend.music.pipeline.build_score(config)` | 只构建 `SongScore`，不落盘 |
| `backend.music.pipeline.build_score_from_musicxml(parsed, pattern=...)` | 解析结果 + 前奏/尾奏 + 和弦推断 → 可演奏 `SongScore` |
| `backend.music.pipeline.generate_from_musicxml(path, pattern=..., render=True)` | MusicXML → MIDI（→ WAV）一条龙 |
| `backend.music.musicxml_parser.parse_musicxml(path)` | MusicXML → `MusicXMLParseResult(song_score, warnings, errors, statistics)` |
| `backend.music.chord_analysis.infer_chords(score)` | 调性和弦推断（首选）；支持大调、自然/和声小调、挂留/增三/借用与转调 |
| `backend.music.chord_analysis.analyze_chords(score, top_k=3)` | 返回 `ChordAnalysis`，每个窗口带 Top-K `ChordCandidate` 与 `key_segments` |
| `backend.music.key_analysis.detect_key_segments(score)` | 按小节检测调性分段，返回 `KeySegment` 序列（无转调时为空） |
| `backend.music.key_analysis.detect_key(score)` | 整曲调性估计；写调在接近平局时优先 |
| `backend.models.chord_event.ChordEvent.manually_edited(**changes)` | 人工修改和弦并锁定（`source="manual"`）；`ArrangementVersion.is_stale()` 判断旧渲染是否过期 |
| `backend.music.chord_evaluation.evaluate_dataset(dir)` | 标注集评测（Top-1/Top-3/根音/品质/转位） |
| `backend.evaluation.evaluate_song(score, midi_path=..., wav_path=...)` | 运行结构/MIDI/和声/编曲/音频五组检查，返回 `MusicEvaluationReport` |
| `backend.evaluation.format_report(report)` | 把报告格式化为 CLI 可读文本 |
| `backend.music.tempo_map.TempoMap.from_marks(marks)` | 拍位 ↔ 秒 ↔ tick 换算，供 MIDI 写入与测试 |
| `backend.music.midi_generator.write_midi(score, path)` | `SongScore` → MIDI 文件（mido 写入，含 Tempo Map / 拍号 / 调号） |
| `backend.audio.audio_renderer.render_midi_to_wav(...)` | MIDI → WAV（FluidSynth CLI） |
| `backend.music.pipeline.generate_from_musicxml(path, pattern=..., render=True)` | MusicXML → MIDI（→ WAV）一条龙 |
| `python tools/check.py [--render]` | ruff + compileall + pytest（可选 MIDI→WAV 验收） |
| `python -m backend.cli.main [--musicxml PATH]` | 一条命令完成生成与渲染 |

命令行参数（阶段二新增）：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--musicxml PATH` | 无 | 解析该 MusicXML 并把推断结果交给伴奏引擎；省略时使用 `--progression` |
| `--pattern {all,block,arpeggio,bass_chord,texture}` | `all` | 伴奏型；`texture` 需要 `--jianpu`/`--musicxml`/`--image` |
| `--melody-mode {throughout,guide}` | `throughout` | `texture` 的旋律引导方式；`guide` 只在乐句/段落起点与终止处放旋律 |
| `--no-expression` | 关闭 | 关闭乐句力度、CC64 踏板和终止加花 |
| `--intro-bars N` / `--outro-bars N` | 4 / 4 | MusicXML 路径下加在解析结果前后的前奏/尾奏小节数 |
| `--no-render` | 关闭 | 只写 MIDI |
| `--report-dir DIR` | `storage/reports` | 自动质量评价报告的目录 |
| `--no-evaluate` | 关闭 | 跳过自动质量评价（只做生成/渲染） |
| `--json` | 关闭 | 输出机器可读报告（含解析 warnings 数量与 `evaluation` 对象） |

自动评价报告：

- 每次结果默认写 `storage/reports/<song_id>-evaluation.json`，并在 CLI JSON 的
  `results[i].evaluation` / `evaluation_path` 中返回。
- 报告结构见 [data-model.md](data-model.md) 第 8 节；`fail`/`warn` 都是风险提示，
  `manual_review_required` 只表示建议人工复核，不是合格结论。
- 没有渲染时音频组为 `skip`；没有 MIDI 时 MIDI 组为 `skip`。

错误约定：解析失败、编曲不支持（小调、弱起/不规则小节、变拍号）都会以
`error: ...` 写入 stderr 并返回退出码 1；命令行不会静默输出半成品。

## 图片识别（阶段四）

| 接口 | 说明 |
| --- | --- |
| `backend.omr.recognize_score(image, *, work_dir=None, timeout=240) -> ScoreRecognitionResult` | 预处理 → Audiveris → MusicXML → SongScore |
| `backend.omr.prepare_image(source, out_dir, *, dpi=300, max_pages=6) -> PreparedImage` | 图片/PDF 逐页预处理 |
| `backend.omr.run_batch(image, output_dir, *, timeout=240) -> AudiverisRun` | 调用 Audiveris CLI |
| `backend.omr.compare_with_reference(reference_musicxml, recognized) -> RecognitionQuality` | 与人工参考对比 |
| `backend.evaluation.assess_recognition(result) -> RecognitionAssessment` | 识别质量检查与 A/B/C/D 分级 |
| `backend.music.pipeline.generate_from_image(image, *, pattern, intro_bars, outro_bars, render=True, ..., reference=None)` | 图片 → 伴奏 → MIDI/WAV |
| `python -m backend.cli.main --image <path> [--reference <musicxml>]` | 命令行入口 |

`--image` 与 `--musicxml` 互斥。JSON 报告新增：

```json
{
  "generator": "image-recognition",
  "source": "D:\\...\\c_major_basic-p1.png",
  "recognition": {
    "status": "partial",
    "engine": "audiveris",
    "engine_version": "5.11.0",
    "mxl_path": "...",
    "grade": "B",
    "manual_review_required": true,
    "quality_report": {"note_recall": 0.875, "note_precision": 0.875, "onset_accuracy": 0.875,
                       "duration_accuracy": 0.875, "part_coverage": 1.0, "structural_validity": true}
  },
  "recognition_grade": "B",
  "results": []
}
```

`recognition_quality` 只在传入 `--reference` 时出现。即使没有参考，`recognition_status` /
`note_evidence` / `structural_validity` / `part_coverage` 仍会参与分级；
`manual_review_required = grade != "A"`，并写入 `MusicEvaluationReport.recognition_checks`。
分级只影响“是否需要人工校正”，不改变编曲算法本身。

## 阶段五 Workbench API（M5.0 / M5.1）

服务入口：`uvicorn backend.main:app --port 8000`，默认数据库 `storage/app/midi.sqlite3`
（可用环境变量 `MIDI_DB_PATH` 覆盖）。所有接口前缀 `/api/v1`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 返回 `{"status": "ok", "schema_version": 1}` |
| POST | `/songs` | 创建歌曲（`{"title": "..."}`），状态 `uploaded` |
| GET | `/songs?limit=50` | 歌曲列表 |
| GET | `/songs/{song_id}` | 歌曲详情 + 当前 revision 摘要 |
| GET | `/songs/{song_id}/score` | 当前 `SongScore`（codec v2）；无 revision 时 404 |
| GET | `/songs/{song_id}/revisions` | revision 历史 |
| POST | `/songs/{song_id}/assets` | multipart `file` 上传图片/PDF；201 返回 asset；超过 20 MB 或类型不支持返回 400 |
| POST | `/songs/{song_id}/recognitions` | 可选 `{"asset_id": "...", "kind": "staff"\|"jianpu"\|"auto"}`；202 返回 run（`status="queued"`） |
| GET | `/recognitions/{run_id}` | 轮询识别状态、grade、warnings、statistics、quality |

### M6.2 简谱识别与 M6.3 谱面和弦预填

`kind` 缺省为 `staff`（Audiveris 五线谱）；`kind="jianpu"` 时使用规则简谱识别器；`kind="auto"` 先试五线谱，未得到谱表时自动回退到简谱并在 `warnings` 中说明。工作台默认使用 `auto`。

```
POST /api/v1/songs/{song_id}/recognitions
{"asset_id": "...", "kind": "jianpu"}
```

返回的 run：`engine="rule_based_jianpu"`、`engine_version="0.1.0"`、`mxl_asset_id=null`；
识别结果仍写入 revision（`source="omr"`），后续音符校对、和弦编辑、伴奏生成与五线谱一致。
M6.3 起，简谱识别会同时 OCR 每行上方的印刷和弦符号，按小节生成完整和弦网格；
`GET /songs/{id}/chords` 首次调用直接保存 `source="printed"` 的分析，漏识别窗口用推断
和弦补齐并带 warning。工作台可输入任意和弦符号修正，再生成伴奏。
简谱没有 `mxl_asset_id`，客户端预览/下载应使用
`/songs/{id}/score/musicxml?source=revision`（从 `SongScore` 重排），不要请求
`source=recognition`。简谱识别只接受图片（不支持 PDF），只支持规范印刷版、单旋律、大调。
限制见 `docs/jianpu.md`。

### 识别状态机

`uploaded → queued → processing → needs_review | completed`，失败为 `failed`。
`needs_review` 表示 A/B/C/D 分级不是 A（`manual_review_required = grade != "A"`）；
只有没有可解析 `SongScore` 时才进入 `failed`，不会把失败写成成功。

### 错误格式

参数/业务错误统一 `{"error": {"code": "invalid_request", "message": "..."}}`，
资源不存在返回 404，上传内容问题返回 400。

### M5.2 对照查看接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/assets/{asset_id}/file` | 返回上传的原图/PDF（`FileResponse`） |
| GET | `/songs/{song_id}/score/musicxml` | 返回 MusicXML 文本：默认 `source=recognition`（解压 OMR `.mxl`），`source=revision` 从当前 `SongScore` 重新导出；`download=true` 加附件头 |
| GET | `/app/` | 构建后的 React 工作台（`frontend/dist` 静态挂载） |

`GET /songs/{song_id}` 的 `SongDetail` 新增 `latest_recognition`（与 `/recognitions/{run_id}`
同结构）。`RecognitionOut` 新增 `issues: [{measure, kind, message}]`：`measure_duration`
表示某小节时值与拍号不符，`empty_measure` 表示空小节，`missing_staff` 表示原图疑似多谱表
但识别结果缺声部。识别失败时 `status="failed"`、`issues` 仍保留可读原因。

### M5.3 音符修正接口

```
PATCH /api/v1/songs/{song_id}/score
{
  "score": { ...完整 SongScore 文档（codec 格式）... },
  "message": "修正第 2 小节低音"
}
```

返回 `{song_id, revision, validation}`：`revision` 是新建的 `manual` 修订（`revision_no`
递增，`parent_revision_id` 指向被编辑的修订），`validation` 记录修订说明与
`note_count_before/after`。

约束与错误：

- 只允许改音符、声部与调号/拍号事件；小节网格（数量、编号、起始拍、时长）暂不可改，
  否则 400 `"the measure grid cannot be edited yet..."`。
- 编辑后的 `SongScore` 会重新 `validate()`；非法时返回 400
  `"edited score is inconsistent: ..."`。
- 新修订会把旧的 `chord_analyses` / `arrangements` 标记为 `stale`，不会自动沿用旧分析。
- 原始识别修订（`source=omr`）不被覆盖，可用于对照与回退。

### M5.4 和弦编辑与伴奏接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/songs/{id}/chords` | 取得当前修订的和弦分析；有谱面网格时预填 `source="printed"`，否则即时推断并保存 |
| POST | `/songs/{id}/chords/recompute` | 强制按旋律重新推断（丢弃当前分析并新建一行） |
| PATCH | `/songs/{id}/chords/{index}` | 人工改根音 / 性质 / 转位 / 和弦符号，`is_locked=true` |
| POST | `/songs/{id}/chords/{index}/split` | 在 `at_beat` 处把一个窗口拆成两个 |
| POST | `/songs/{id}/chords/{index}/restore` | 恢复单个窗口为谱面预填或自动推断（拆分后的窗口会拒绝） |
| POST | `/songs/{id}/chords/restore-all` | 恢复整首为谱面预填；没有预填时重新推断，清空所有人工修改 |
| POST | `/songs/{id}/arrangements` | 按当前和弦与参数生成伴奏（MIDI，可选 WAV） |
| GET | `/songs/{id}/arrangements` | 按创建时间倒序列出最近 50 个伴奏版本（含 score summary） |
| GET | `/arrangements/{id}` | 读取伴奏状态、配置与文件资产 id |
| GET | `/arrangements/{id}/midi` | 下载 MIDI（`audio/midi`） |
| GET | `/arrangements/{id}/audio` | 下载 WAV（`audio/wav`） |

`ChordAnalysisOut`：

```json
{
  "analysis_id": "...", "song_id": "...", "revision_id": "...",
  "source": "inferred | printed | manual", "digest": "sha256...",
  "key_signature": "C major", "tonal_center": "C major",
  "warnings": [],
  "windows": [{
    "index": 0, "root_pc": 0, "quality": "maj", "symbol": "C",
    "start_beat": 0.0, "duration": 4.0, "bass_pc": 0, "inversion": 0,
    "source": "inferred", "is_locked": false, "confidence": 0.905,
    "candidates": [{"root_pc": 0, "quality": "maj", "score": 2.8, "symbol": "C", "inversion": 0}]
  }]
}
```

`PATCH` 请求体：`{root_pc?: 0-11, quality?: "maj|min|dim|aug|dom7|maj7|min7|m7b5|sus2|sus4", inversion?: 0-3, symbol?: "E/G#"}`。
`symbol` 与 `root_pc/quality/inversion` 二选一或同时给出；解析成功时以 `symbol` 为准，
支持 `A`、`F#m`、`D/A`、`E/G#` 等斜线和弦。转位超出和弦音数时返回 400
（例如 `"C has 3 chord tones; inversion 3 is not available"`）。拆分要求两侧都不少于
0.25 拍，否则 400。

`POST /songs/{id}/arrangements` 请求体：

```json
{
  "pattern": "arpeggio|block|bass_chord|texture",
  "tempo": 100,
  "intro_bars": 4,
  "outro_bars": 4,
  "body_repeats": 2,
  "song_sections": true,
  "expression": true,
  "melody_mode": "throughout",
  "emotion": "reverent",
  "trim_tail": false,
  "render_audio": true
}
```

`emotion` 为 `neutral|passionate|solemn|reverent|joyful`（默认 `neutral`）。非中性预设会推荐速度并调整织体/表情；`tempo` 显式传入时永远优先，`tempo=null` 时使用该情绪推荐速度。`expression` 缺省 true，控制力度/踏板/终止加花；`melody_mode` 为 `throughout`（全程旋律）或 `guide`（只在乐句/段落起点与终止处放旋律，其余右手
用和弦/琶音织体）；`motif_sections`（默认 false）仅在 `texture` 下生效，前奏/尾奏引用源谱开头/结尾最多 2 小节；`global_density`（默认 false）让基础 pattern 按段落密度减少音型音符；`interlude_bars`、`interlude_development`（`quote|sequence`）（默认 0）在主体后插入纯器乐间奏，仅基础 pattern 支持。`trim_tail` 缺省 false；为 true 时把 WAV 裁到乐谱时长（`duration_seconds`），并加
80 ms 淡出，去掉 FluidSynth 的混响尾音。`body_repeats` 缺省 1，重复主体和弦/音符；`song_sections` 缺省 false，为 true 时前奏取
歌曲开头和弦、尾奏取结尾和弦并把最后一小节强制回主和弦。简谱 CLI 默认开启 2 遍主体
与歌曲自身前奏/尾奏；MusicXML 路径保持旧默认。

返回 `ArrangementOut`：`status`（`ready|stale|failed`）、`config`（回显 `body_repeats`/`song_sections`/`expression`/`melody_mode`/`emotion`/`recommended_tempo`/`trim_tail`/`score_summary`）、`midi_asset_id`、
`wav_asset_id`、`score{total_bars,total_beats,duration_seconds,note_count,bar_beats,sections,segments,expression,melody_mode,timeline}`（`sections` 是分析段落，`segments` 是用户标注的跳转入口，`timeline` 是 `ScoreTimeline` DTO：`bars[]`、`tempo_map`、`time_signature_events`、`total_beats`、`duration_seconds`；旧安排可能没有，前端用等长小节兼容）。
生成使用当前修订和当前和弦分析；任何音符或和弦修改都会把旧伴奏标记为 `stale`，
需要重新生成，不会把过期音频当成最新结果。

识别阶段如果 Audiveris 输出的最后一个小节没有写满，服务端会按拍号补齐并在
`issues` 里记录 `final_bar_repaired`，同时保留原始的 `measure_duration` 提示，
避免“补齐后看起来完全正常”。

### M6.1 MusicXML 导出（修正后乐谱重绘）

```
GET /api/v1/songs/{song_id}/score/musicxml?source=revision[&download=true]
```

- `source=recognition`（默认）：返回 Audiveris 产生的原始 `.mxl`，保留连音线、歌词、
  排版等 `SongScore` 不建模的信息；当前修订没有识别资产时 404。
- `source=revision`：把当前修订的 `SongScore` 重新渲染为 MusicXML 4.0（partwise），
  用于在 OSMD 中显示人工修正后的乐谱，或直接下载 `.musicxml`。
- 响应头：`X-Score-Revision`（修订号）、`X-Score-Source`（`omr|manual`）；
  导出时另有 `X-Export-Warnings`（风险提示条数）。`download=true` 时附带
  `Content-Disposition: attachment; filename="<song_id>-r<修订号>.musicxml"`。
- 媒体类型：`application/vnd.recordare.musicxml+xml`。
- 错误：歌曲不存在 404；没有修订 404；`source=recognition` 且没有识别资产 404；
  当前乐谱无法导出（例如没有任何小节）422。

导出器保证：小节窗口、拍位、时值、声部/谱表、调号/拍号/速度事件、已有 Tie 均与
`SongScore` 一致；跨小节音符会被拆成带延音线的链。以下信息不写入 MusicXML：
力度、发音法、乐谱排版（应使用 MIDI/WAV 渲染结果）。小节内的调号/拍号变更会被
移动到下一条小节线并在 `X-Export-Warnings` 计数中提示；单谱表声部的 `part_id` 在
music21 重新读入时可能被规范化为 `<part-name>`。

### M6.7 演奏段落（segments）

```
GET /api/v1/songs/{song_id}/segments
PUT /api/v1/songs/{song_id}/segments
```

`PUT` 请求体：

```json
{
  "segments": [
    {
      "name": "副歌",
      "start_bar": 17,
      "start_offset_beats": 2,
      "end_bar": 24,
      "transition_bars": 1
    }
  ]
}
```

- `start_offset_beats` 是段落在起始小节内的弱起拍位，必须
  `0 <= offset < 该小节实际时长`（弱起小节只有 1 拍时上限就是 1）。
- `transition_bars` 为 0–2；播放时从目标段落前该数量的小节进入。
- 响应 `{"segments": [...], "revision": {...}}`，每个段落额外带计算出的
  `start_beat` / `end_beat` / `play_from_beat`；这些拍位基于
  `ScoreTimeline` 的真实小节窗口。
- 段落存储在独立的 `playback_segments` 表，**不会新增 score revision**，也不会
  使旧伴奏 stale；`revision` 只是当前乐谱修订的摘要。旧版本的
  `metadata["segments"]` 仍可读取，作为兼容回退。
- 错误：小节超出范围、`start_bar > end_bar`、弱起拍位超出小节、过渡不在 0–2，
  均返回 400。

## M6.6 `texture` 伴奏型

`POST /songs/{id}/arrangements` 的 `pattern` 新增 `texture`。该模式保留识别出的
旋律，并根据 `ArrangementPlan` 的乐句张力/密度建议切换左手织体；详见
[`docs/texture-arrangement.md`](texture-arrangement.md)。默认的 `block` /
`arpeggio` / `bass_chord` 行为不变。


## M6.9 伴奏历史与尾音裁剪

`GET /songs/{id}/arrangements` 返回 `ArrangementOut` 列表，最近的排在最前。每个
版本在 `config.score_summary` 中持久化 `timeline` / `total_bars` / `total_beats` /
`duration_seconds` / `bar_beats` / `sections` / `segments`，响应顶层的 `score`
直接复用该摘要，因此历史版本无需重新渲染即可在工作台播放。

`trim_tail=true` 时，渲染完成并归一化后调用 `trim_wav_tail`，目标长度是
`score.duration_seconds`；写入的 WAV 会比未裁剪版本短，最长不超过乐谱时长
（误差 1 帧），并保留 80 ms 淡出以避免硬切。默认 `false`，不改变既有导出。


### 编曲摘要中的 global_plan

`POST /songs/{id}/arrangements` 返回的 `score.global_plan` 是成品坐标的全局计划，含 `sections`、`phrases`、`density_curve`；`score.timeline` 提供真实小节/速度轴。
