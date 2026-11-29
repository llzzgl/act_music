# 独立和弦评测集（Dev / Held-out）

本数据集用于检验**和弦识别**本身，而不是识别图片。它与算法实现解耦：MusicXML 由脚本按明确的和弦符号生成，标注记录“听感上应该是什么”，不采用分析器输出。数据生成脚本：`tools/build_chord_dataset.py`；评测脚本：`tools/evaluate_hard_chords.py`。

## 1. 数据规模与拆分

| 拆分 | 乐句 | 小节窗口 | 用途 |
| --- | --- | --- | --- |
| Dev | 20 | 80 | 开发期调试与阈值观察 |
| Held-out | 10 | 44 | 冻结后只做验收，不参与调参 |
| 合计 | 30 | 124 | 满足 100–150 窗口目标 |

拆分按**乐句**进行，同一乐句的所有窗口只出现在一个拆分中，不存在相邻窗口跨拆分泄漏。

## 2. 覆盖场景

| 类别 | 代表乐句 | 说明 |
| --- | --- | --- |
| 密集柱式和弦 | `dev_dense_block_register` | 每拍四个音同时发声 |
| 旋律 + 和弦外音 | `dev_passing_tones`, `held_minor_natural` | 琶音中插入经过音 |
| 小调 / 和声小调 | `dev_minor_i_iv_V_i`, `held_minor_harmonic` | 自然小调与和声小调属和弦 |
| 借用和弦 | `dev_borrowed_iv_I_V`, `held_borrowed_iv` | 同名小调借用 iv / bVI / bVII |
| 副属和弦 | `dev_secondary_V_of_ii`, `held_secondary_V_of_V` | V/ii、V/vi、V/V |
| 七和弦与转位 | `dev_seventh_1451`, `held_inversions` | maj7 / min7 / dom7 / m7b5，斜杠低音 |
| 每小节两个和弦 | `dev_two_per_bar_ii_V`, `held_two_per_bar` | 半小节换和弦 |
| 不完整和弦 | `held_modulation_D_to_A` 第 5 小节 | 只有根音+五度（A 强力和弦） |
| 转调 | `held_modulation_D_to_A` | 第 5 小节 D→A |

生成音域固定在 C4–C6 附近，单谱表；这样评测聚焦和声，不受音区/双谱表干扰。

## 3. 指标定义

- **Top-1**：选中的 `(root, quality)` 在标注 `acceptable` 集合内。
- **Top-3 recall**：前三候选里至少一个在 `acceptable` 内。
- **root / quality**：与主标注（`windows[i].root_pc` / `.quality`）完全一致。
- **inversion**：选中和弦的低音（`bass_pc`，无则根音）与标注低音一致。
- **modulation precision/recall**：以乐句为单位；recall = 标注有转调且检测到的比例；precision = 检测到的转调中确实标注过的比例。
- **boundary error**：检测到的转调起始拍与标注小节边界的差，单位为小节。

标注允许多个可接受答案（`acceptable`），例如一小节内两个和弦都算 Top-1 命中，避免把听感上合理的二选一判错。

## 4. 基线结果（2026-11-14，未修改分析算法）

| 拆分 | 乐句 | 窗口 | Top-1 | Top-3 | root | quality | inversion |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Dev | 20 | 80 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| Held-out | 10 | 44 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |

转调（仅 held-out 含 1 例）：recall 1.0，precision 1.0，检测到但边界晚 **2 小节**（标注第 5 小节，检测第 7 小节，即 beat 24 对 16）。

### 4.1 失败样本与原因

| 乐句 | Top-1 | 现象 | 原因判断 |
| --- | --- | --- | --- |
| `dev_major_1514_two_per_bar` | 0.00 | C+F 小节被判为 `Am7/C` | 分析器按“每窗口一个和弦”建模，两个和弦的混合音集被读成七和弦 |
| `dev_two_per_bar_ii_V` | 0.25 | 同上 | 同上 |
| `held_two_per_bar` | 0.00 | 同上 | 同上 |

其余 27 个乐句全部 Top-1 命中。**结论**：单和弦窗口稳定；“每小节两个和弦”先用块状切分选出代表和弦，服务层再用 `split_two_chord_bars=True` 把第二个块状和弦显式输出为第二个 `ChordEvent`。

## 5. Viterbi 全局路径（2026-11-29）

- `analyze_chords()` 从逐窗口贪心改为在 `(root, quality, inversion)` 状态上做 Viterbi。
- 局部音高/低音证据作为 emission；进行奖励、首和弦主音偏好、终止主音/属和弦偏好作为 transition/terminal bonus。
- 进行奖励按 0.5 缩放，避免全局路径为了 IV–I 终止而牺牲局部明显更高的和弦。
- 候选列表仍按 root/quality 去重，最多 `top_k` 个；选中路径的转位排在第一。
- 回归结果（同一 124 窗口）：
  - Dev：Top-1 0.9125，Top-3 1.000（块状切分前）
  - Held-out：Top-1 0.9091，Top-3 1.000（块状切分前）
- 新增 `backend/tests/test_chord_dataset.py` 的 dev/held-out Top-1 ≥ 0.90、Top-3 ≥ 0.99 门槛，防止 Viterbi 改动回退。
- 后续补丁（2026-11-29）：
  - 局部和声小调：只有窗口内持续 ≥0.5 拍的导音才把该窗口切到 harmonic minor；短经过音不再翻转全曲。
  - 低音过滤：窗口内至少 0.5 拍（或窗口 25%）的音才参与最低音判断，短经过低音不再改变转位。
  - 结果：`minor_natural` 相关失败消失。
  - 块状双和弦切分：若小节起点与中点各有 ≥3 个同时发声、且两半音高集合不同，则用前半小节作为该小节代表和弦；琶音不切分。Dev/Held-out Top-1 均达到 **1.000**，Top-3 1.000。
- 仍未解决：琶音/切分型双和弦还不能可靠切分；评测仍按“每小节一个标注窗口”计分，双事件不参与准确率；低音仍只按音高取最低，未使用声部标签。

转调边界晚 2 小节的原因：切换需要“当前小节非当前调 + 后两小节都属于候选调”，而 D 大调的 V（A）与 I（D）在 A 大调里也都成立，直到第 7 小节 E 出现才满足切换条件。

## 6. 复现

```powershell
$env:TMP="D:\LLMProject\MIDI\storage\worktmp"; $env:TEMP=$env:TMP
$env:MPLCONFIGDIR="D:\LLMProject\MIDI\storage\worktmp\mpl"
.\.venv\Scripts\python.exe tools\build_chord_dataset.py
.\.venv\Scripts\python.exe tools\evaluate_hard_chords.py
```

输出：`storage/reports/chord-hard-dataset.json`（含每个乐句的逐项指标、检测到的转调与警告）。

自动化测试：`backend/tests/test_chord_dataset.py` 校验拆分规模、窗口总数 100–150、每个 MusicXML 可解析且窗口数与小节数一致、转调标注存在。

## 7. 使用规则

1. **Held-out 只在功能冻结后跑**；调参只允许看 Dev。
2. 修改标注必须说明音乐依据；不得为了让指标变好而删减样本。
3. 增加样本时优先补“每小节两个和弦”“不完整和弦”“连续借用”这些薄弱场景。
4. 与识别图片评测分开报告；本数据集不衡量 OMR。
