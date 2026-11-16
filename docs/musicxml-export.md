# SongScore → MusicXML 导出器（M6.1）

## 1. 为什么需要它

识别得到的 MusicXML（Audiveris `.mxl`）是不可变资产，保留连音线、歌词、排版等
`SongScore` 不建模的信息。用户在“音符校对”里修改音符后，OSMD 仍显示旧的原稿，
修正结果只存在于表格和 revision 数据中——这是阶段五遗留的最大闭环缺口。

M6.1 增加反向转换：把当前 `SongScore` 重新渲染成 MusicXML 4.0，让工作台可以

- 在 OSMD 中显示修正后的乐谱；
- 下载 `.musicxml` 交给 MuseScore / Finale / Dorico 继续编辑；
- 让“识别原稿 vs 修正结果”保持为两份数据，而不是互相覆盖。

识别原稿接口保持默认行为（`source=recognition`），不会因导出器而丢失 OMR 信息。

## 2. 接口

```
GET /api/v1/songs/{song_id}/score/musicxml?source=revision[&download=true]
```

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `source` | `recognition` | `recognition` 返回 OMR `.mxl`；`revision` 从当前修订导出 |
| `download` | `false` | `true` 时加 `Content-Disposition: attachment` |

响应头：`X-Score-Revision`、`X-Score-Source`（`omr|manual`）、导出时的
`X-Export-Warnings`（风险提示条数）。

## 3. 实现

`backend/music/musicxml_export.py`：

1. **取当前音符**：`score.all_notes`（解析结果优先，否则用 tracks 的伴奏音符）。
2. **按小节切分**：跨小节音符拆成小节内片段，首片 `tie=start`、中间 `continue`、
   末片 `stop`；已有 Tie 在首/末片段保留原语义。
3. **声部与谱表**：每个 `Part` 按 `staff_ids` 生成一个 `music21.PartStaff`，
   用 `layout.StaffGroup(symbol="brace")` 合并为大谱表；同一谱表内的 `voice_id`
   生成 `Voice`，重叠的音符再拆到额外声部并记录 warning。
4. **和弦与休止符**：同一拍位同时值的一组音合并为 `Chord`；空隙和空小节用
   `Rest` 补齐，小节长度严格取 `SongScore` 的 `measure.duration`（支持弱起小节）。
5. **事件**：调号（优先按 fifths 拼写）、拍号写入小节 `<attributes>`；速度写入
   `MetronomeMark`（MusicXML 会生成 `<direction>` + `<sound tempo>`）。
6. **音名拼写**：MIDI 音高本身不含拼写。导出器按当前调的音阶把调内音写成
   E♭/B♭ 等正确拼写，调外音保持升号拼写（例如 E♭ 大调里的 F♯）。
7. **music21 导出**：`GeneralObjectExporter(makeNotation=False)` 写出 MusicXML 4.0；
   关闭 `makeNotation` 是为了避免 music21 把弱起小节自动补成整小节。
8. **ID 归一**：把 music21 生成的哈希 part id 改写回 `SongScore` 的 part id，
   保证同一份数据重复导出字节一致。

## 4. 往返验证

`backend/tests/test_musicxml_export.py` 覆盖 12 份人工校验过的 MusicXML 样本：
`c_major_basic` / `a_minor` / `grand_staff` / `pickup` / `tie_across_bar` /
`triplets` / `time_3_4` / `time_6_8` / `tempo_changes` / `accidentals` /
`rests_dotted` / `c_over_e`。断言导出后再解析：

- 音符（音高 / 绝对拍位 / 时值 / 谱表 / Tie）完全一致；
- 小节起点与时长一致；
- part 与 staff 结构一致（大谱表仍为 1 个 part、2 个 staff）；
- 调号、拍号、Tempo Map 事件一致。

另有合成用例：跨小节音符拆 Tie、复杂时值拆分（0.75 / 1.25 / 1.5 / 2.5 / 3.25）、
同谱表双声部、同声部重叠降级、小节内调号变更、缺失 Part 推导、空乐谱拒绝、
重复导出确定性、UTF-8 标题，以及 HTTP 接口（`source=revision`、人工修订反映、
下载头、404）。

## 5. 已知限制

- **不导出**：力度、发音法（跳音/重音）、踏板、歌词、连谱号细节、页面排版。
  这些信息在 `SongScore` 中不存在，性能相关请以 MIDI/WAV 为准。
- **小节内调号/拍号变更**：music21 不会可靠写出中途 `<attributes>`，导出器会把
  事件移到下一条小节线并计入 `X-Export-Warnings`。实际乐谱的调号/拍号变更几乎
  都发生在小节线上。
- **单谱表 part id**：music21 重新读入时可能把 `part_id` 规范化为 `<part-name>`；
  不影响音符、谱表与时间轴。
- **拼写**：调外音统一用升号拼写，不还原原始乐谱的等音写法。
- 导出器只处理 `SongScore` 能表达的常规记谱；装饰音、无小节乐谱、复节奏等仍不支持。
