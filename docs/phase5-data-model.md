# 阶段五 M5.0：数据模型与 API 设计

本文件是阶段五 Web 乐谱与伴奏工作台的 M5.0 设计基线。M5.0 只做数据模型、状态机、
版本链和 API 骨架，不实现上传、识别 worker、乐谱渲染或音频播放；这些分别落在
M5.1–M5.5。所有表结构以 SQLite 实现，路径默认为 `storage/app/midi.sqlite3`，
测试使用临时目录。

**实现状态（2026-11-14）**：M5.0 数据模型/API 骨架、M5.1 上传 + 后台识别、
M5.2 原图对照 + OSMD 工作台、M5.3 音符修正与修订链、M5.4 和弦编辑与伴奏重生
均已实现；M5.1 见提交 `a4da2c2`，M5.2 见提交 `feat: add M5.2 image/score workbench`，
M5.3 见提交 `feat: add M5.3 note corrections`，M5.4 见提交
`feat: add M5.4 chord editing and arrangement regeneration`。M5.5 播放/导出尚未实现。

## 1. 设计原则

1. **原始文件不可变**：上传图片、Audiveris 输出、每次 SongScore 修订、MIDI/WAV
   都作为独立资产保存，任何修改新增记录，不覆盖旧文件。
2. **版本链显式**：song → recognition_run → score_revision → chord_analysis →
   arrangement，每一层都记录上游 id，任何 MIDI/WAV 都能追溯到具体配置与引擎版本。
3. **过期可判定**：编辑乐谱或和弦后，旧的 chord_analysis / arrangement 不是删除，
   而是标记 `stale`，前端据此提示"需要重新生成"。
4. **状态不可伪装**：识别失败就是 `failed`，部分识别就是 `needs_review`，不允许
   用 exit code 0 或空结果冒充 `completed`。
5. **公共模型复用**：SongScore 序列化使用 `backend/storage/score_codec.py`，
   与 `backend/models/song_score.py` 单一来源，不另建并行结构。

## 2. 目录与文件

```
storage/app/
├── midi.sqlite3
└── assets/
    └── <song_id>/
        ├── original/<asset_id><ext>      原图 / PDF
        ├── prepared/<asset_id>.png       预处理后的页面
        ├── mxl/<asset_id>.mxl            Audiveris 输出
        ├── midi/<asset_id>.mid
        ├── audio/<asset_id>.wav
        └── reports/<asset_id>.json
```

资产文件名一律由服务端生成（`<asset_id><ext>`），不使用用户原始文件名拼路径。

## 3. 表结构

### songs

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | `song_<uuid12>` |
| title | TEXT | 用户标题，可为空 |
| status | TEXT | 见 §4 |
| latest_recognition_run_id | TEXT NULL | 最近一次识别 |
| latest_score_revision_id | TEXT NULL | 当前乐谱修订 |
| created_at / updated_at | TEXT | UTC ISO-8601 |

### assets

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | `asset_<uuid12>` |
| song_id | TEXT FK | |
| kind | TEXT | original / prepared / mxl / midi / wav / report |
| path | TEXT | 相对项目根或绝对路径 |
| content_type | TEXT | MIME |
| size_bytes | INTEGER | |
| sha256 | TEXT | 完整性校验 |
| meta_json | TEXT | 页数、尺寸等 |
| created_at | TEXT | |

### recognition_runs

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | `rec_<uuid12>` |
| song_id | TEXT FK | |
| source_asset_id | TEXT FK | 原图/PDF |
| engine / engine_version | TEXT | `audiveris` / `5.11.0` |
| status | TEXT | queued / processing / needs_review / completed / failed |
| grade | TEXT NULL | A/B/C/D |
| manual_review_required | INTEGER | 0/1 |
| statistics_json | TEXT | 音符/小节/声部统计 |
| quality_json | TEXT | 识别质量指标与缺失音符位置 |
| warnings_json / errors_json | TEXT | 原样保留，含小节/声部信息 |
| mxl_asset_id | TEXT NULL | 识别产生的 MusicXML |
| job_id | TEXT NULL | 后台任务 |
| started_at / finished_at | TEXT | |
| created_at | TEXT | |

### score_revisions

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | `rev_<uuid12>` |
| song_id | TEXT FK | |
| recognition_run_id | TEXT NULL | OMR 来源修订 |
| parent_revision_id | TEXT NULL | 手工编辑的上一个修订 |
| revision_no | INTEGER | 从 1 递增 |
| source | TEXT | omr / manual / import |
| is_current | INTEGER | 每个 song 至多一个 1 |
| score_json | TEXT | SongScore v2 规范 JSON |
| note_count / measure_count | INTEGER | 冗余统计，便于列表 |
| key_label | TEXT | 如 `C major` |
| validation_json | TEXT | validate() 结果 |
| created_at | TEXT | |

### chord_analyses

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | `chord_<uuid12>` |
| song_id | TEXT FK | |
| score_revision_id | TEXT FK | |
| source | TEXT | inferred / musicxml / manual |
| digest | TEXT | `ChordAnalysis.digest` |
| analysis_json | TEXT | 候选、锁定、调性片段 |
| status | TEXT | active / stale |
| created_at | TEXT | |

### arrangements

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | `arr_<uuid12>` |
| song_id | TEXT FK | |
| score_revision_id | TEXT FK | |
| chord_analysis_id | TEXT NULL | |
| config_json | TEXT | ArrangementConfig + 引擎参数 |
| pattern / tempo | TEXT / REAL | 冗余，便于列表 |
| midi_asset_id / wav_asset_id | TEXT NULL | |
| status | TEXT | queued / rendered / stale / failed |
| engine_version | TEXT | 生成时的引擎版本 |
| created_at | TEXT | |

### jobs

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | TEXT PK | `job_<uuid12>` |
| song_id | TEXT FK | |
| kind | TEXT | recognize / arrange |
| status | TEXT | queued / running / done / failed |
| payload_json | TEXT | 任务参数 |
| error | TEXT NULL | |
| created_at / updated_at | TEXT | |

### schema_meta

`version INTEGER`，当前为 1。初始化时写入；后续迁移按版本递增。

## 4. Song 状态机

```
uploaded → queued → processing → needs_review | completed → confirmed
                                        ↘ failed（终态，可重新识别）
```

| 状态 | 含义 | 允许操作 |
| --- | --- | --- |
| uploaded | 原图已保存 | 发起识别 |
| queued/processing | 后台识别中 | 轮询状态 |
| needs_review | 有可用乐谱但有警告或低分 | 查看/修正/直接生成伴奏 |
| completed | 识别通过（grade A） | 确认 |
| confirmed | 用户已确认乐谱 | 编辑产生新修订 |
| failed | 无可用乐谱 | 重新上传/重新识别 |

识别状态与评分独立保存：`status` 表示流程位置，`grade` 表示数据可信度。
`needs_review` 的 song 仍可生成伴奏，但 API 必须返回 `manual_review_required=true`。

## 5. 版本链与过期规则

```
song
 └─ recognition_run (engine, version, .mxl)
     └─ score_revision v1 (source=omr)
         └─ chord_analysis v1 (digest=D1)
             └─ arrangement v1 (score_rev=v1, chord=D1, midi/wav assets)

score_revision v2 (source=manual, parent=v1)
 ├─ chord_analysis v1 → stale
 └─ arrangement v1 → stale
```

规则：

1. 新建修订把同 song 的其他修订 `is_current=0`，并更新 `songs.latest_score_revision_id`。
2. 修订创建时，所有 `score_revision_id != 新修订` 的 chord_analyses / arrangements
   标记 `stale`。
3. 和弦分析结果变化（digest 不同）后，所有引用旧 digest 的 arrangement 标记 `stale`。
4. 仅修改速度/伴奏型而乐谱与和弦不变时，新增 arrangement，不新增 revision/analysis。
5. 返回 score/arrangement 时附带 `stale: bool` 与 `source_revision_no`，前端据此提示。

## 6. API（M5.0 骨架 + M5.1 预留）

| 方法 | 路径 | 说明 | 里程碑 |
| --- | --- | --- | --- |
| GET | `/api/v1/health` | 服务与 DB 版本 | M5.0 |
| POST | `/api/v1/songs` | `{title}` 创建歌曲 | M5.0 |
| GET | `/api/v1/songs` | 列表 | M5.0 |
| GET | `/api/v1/songs/{id}` | 详情 + 当前修订摘要 | M5.0 |
| GET | `/api/v1/songs/{id}/score` | 当前 SongScore JSON + 版本信息 | M5.0 |
| GET | `/api/v1/songs/{id}/revisions` | 修订列表 | M5.0 |
| POST | `/api/v1/songs/{id}/assets` | multipart 上传（M5.1） | M5.1 |
| POST | `/api/v1/songs/{id}/recognitions` | 入队识别，返回 run_id | M5.1 |
| GET | `/api/v1/recognitions/{run_id}` | 状态、评分、警告、统计 | M5.1 |
| GET | `/api/v1/songs/{id}/chords` | 当前和弦分析 | M5.4 |
| PATCH | `/api/v1/songs/{id}/chords` | 人工修正/锁定/拆分窗口 | M5.4 |
| POST | `/api/v1/songs/{id}/arrangements` | 生成 MIDI/WAV | M5.4 |
| GET | `/api/v1/arrangements/{id}/midi` | 下载 MIDI | M5.5 |
| GET | `/api/v1/arrangements/{id}/audio` | 下载 WAV | M5.5 |

请求/响应一律使用 Pydantic 模型；错误体为 `{"error": {"code": "...", "message": "..."}}`。
上传限制：单文件 ≤ 20 MB，PDF ≤ 6 页；文件名由服务端生成；子进程带超时。

## 7. 里程碑拆分

- **M5.0**（本文件）：表、仓储、版本链、health/songs/score/revisions API、测试。
- **M5.1**：multipart 上传、识别任务表 + 单线程 worker、状态轮询、score 读取；
  Audiveris 在 worker 内以子进程运行，API 路由不直接调用。
- **M5.2**：前端上传/对比页，展示 grade、逐小节问题、缺失声部；调用 M5.1 API。
- **M5.3**：乐谱修订 API（音高/时值/声部/调号拍号），新修订触发重新分析。
- **M5.4**：和弦分析/修正/锁定/拆分窗口，伴奏配置与重新生成。
- **M5.5**：播放器（Tone.js）、速度、循环、跳转、导出。

## 8. 本里程碑验收

1. 空库自动建表，重复初始化幂等。
2. 创建歌曲 → 写入 v1 修订 → 读取 score 与修订列表，JSON 往返等值。
3. 写入 v2 修订后：v1 不再是 current，旧 chord_analysis/arrangement 变 stale。
4. `GET /api/v1/songs/{id}/score` 无修订时返回 404 语义（不是 500）。
5. `python tools/check.py --render` 全绿，原有 204+ 测试不回归。

## 实现状态

- M5.0：已实现 `backend/storage/{db.py,score_codec.py}`、`backend/api/{app.py,routes.py,schemas.py}`、
  `backend/main.py`、`backend/tests/test_api_m5.py`。
- M5.1：已实现 `backend/services/{assets.py,recognition_service.py}` 与上传/识别/查询接口，
  `backend/tests/test_api_m5_recognition.py` 覆盖 `needs_review` 与失败路径。
- M5.2：已实现原图/OSMD 对照、A/B/C/D 分级、逐小节问题与警告展示。
- M5.3：已实现音符表修正与 `manual` revision 链，旧分析/伴奏自动 stale。
- M5.4：已实现和弦候选/锁定/恢复/窗口拆分、伴奏参数与 MIDI/WAV 重新生成。
- M5.5：已实现 Tone.js 播放条、变速、循环、跳转/段落按钮与导出下载。
- 未实现：账号、云存储、协作、实时演唱同步、SongScore→MusicXML 回写渲染。


## 第一版输入范围（M5.1）

| 输入 | 处理 | 用户可见结果 |
| --- | --- | --- |
| 清晰单行旋律、简单单谱表 | 直接识别 | A/B 级，必要时提示校对 |
| 清晰钢琴大谱表（双谱表） | 识别并校验 staff 数 | 缺低声部时 `staff_expectation` 警告，需人工核对 |
| 复杂多声部/多乐器总谱 | 允许上传，不承诺准确 | `needs_review`，提示逐声部检查 |
| 过短/稀疏的片段 | 允许上传 | 识别失败时提示"请上传完整乐谱" |
| 模糊、倾斜、强光照片 | 允许上传，仅做基础预处理 | 失败或低质量时提示重新拍摄 |

判定规则：图片 staff 数由 `estimate_staff_count` 估计；估计值大于识别结果实际 staff 数时，
必须返回 `needs_review`，不得显示为完成。平台不根据 Audiveris 退出码判定成功。
