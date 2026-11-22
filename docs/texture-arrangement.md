# 乐句织体与旋律引导（M6.6）

## 状态

`texture` 是继 `block` / `arpeggio` / `bass_chord` 之后的第四种伴奏型，已接入
`build_score_from_analysis`、CLI、API 和工作台。它是 Phase B 的第一个产品化版本：
把 M6.4 的 `ArrangementPlan` 真正用于生成音符，而不是只输出分析。

默认的三种伴奏型保持原样；`texture` 需要显式选择。

## 它解决什么

旧分解和弦每个小节固定 8 个八分音符、左手每小节一个全音符根音，整首歌
没有旋律、没有乐句变化。`texture` 做了三件事：

1. **保留旋律**：把识别出的原始旋律放到右手，作为可听的 guide line，
   不再让伴奏完全遮住或替代旋律。
2. **按乐句换织体**：从 `ArrangementPlan` 读取每个乐句的 `suggested_texture`、
   `suggested_hd`、`suggested_vd` 和 `tension`，在 `hymn`（柱式）、
   `ballad_arpeggio`（分解）、`pop_wide`（宽音域）和 `outro_sustain`
   （尾奏持续）之间切换。
3. **让伴奏留在旋律下方**：左手只使用低音 + 中音区和弦音，和弦音最高约
   MIDI 55，给旋律留出音域；不同音高的相邻旋律音做 0.04 拍 legato 连接，
   同音高延音仍由识别阶段的 tie 合并处理。

## 使用

```bash
conda activate midi

# 简谱：识别 + 谱面和弦 + 乐句分析 + texture 编曲
python -m backend.cli.main \
  --jianpu storage/worktmp/jianpu/ref.jpg \
  --pattern texture --base-octave 3 --json

# MusicXML 同样可用
python -m backend.cli.main \
  --musicxml backend/tests/fixtures/musicxml/c_major_basic.musicxml \
  --pattern texture --no-render --json
```

API：

```json
POST /api/v1/songs/{id}/arrangements
{
  "pattern": "texture",
  "intro_bars": 4,
  "outro_bars": 4,
  "body_repeats": 2,
  "song_sections": true,
  "render_audio": true
}
```

工作台“伴奏型”下拉框中有“旋律引导 + 乐句织体”。

## 参考曲结果

以 `storage/worktmp/jianpu/ref.jpg`、A 大调、4/4、80 BPM、
4 小节前奏 + 42 小节主体 × 2 + 4 小节尾奏为例：

| 项目 | 结果 |
| --- | --- |
| 结构 | 92 小节，276.0 秒 |
| 音符 | 817（右手旋律 308 = 154 × 2；左手伴奏 509） |
| 乐句 | 11 个四小节乐句，重复两遍 |
| legato | 198 处不同音高相邻旋律 |
| MIDI | 817 个音符，275.941 秒 |
| WAV | 278.718 秒，44.1 kHz 立体声，峰值 0.890，RMS 0.0965，削波 0 |

输出：

- `storage/audio/jianpu-980c1b9e2b-texture.wav`
- `storage/midi/jianpu-980c1b9e2b-texture.mid`

## 限制

- `texture` 是规则织体，不是生成模型；音型仍来自少量模板。
- 左手只承担低音与中音区和弦，右手只放旋律；没有右手内声部或双手交替。
- 还没有踏板、渐强/渐弱、rubato 和终止式前的填充音；这些属于 Phase C。
- 乐句固定按 4 小节切分，缺少自动终止式/乐段检测；`ArrangementPlan` 的
  6 个“未检测到终止式”乐句会按默认 `ballad_arpeggio` 处理。
- 旋律来自识别结果，识别错误会原样进入 guide line；正式使用前仍应检查音符表。
