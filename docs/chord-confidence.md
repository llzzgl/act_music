# 和弦置信度

## 现状

`ChordEvent.confidence` 由 Viterbi 选出和弦与第二候选的得分差（margin）映射得到：

- margin 越大，置信度越高，封顶 0.99；
- 平局/接近时约 0.4–0.5；
- 该值是**启发式置信度**，不是统计校准后的后验概率。

公式：`1 / (1 + exp(-(2.5 * margin - 0.05)))`，再截断到 `[0.01, 0.99]`。

## 评测

`backend/music/chord_evaluation.py` 额外输出：

- `mean_confidence`
- `brier`
- `ece`（10 个等宽桶）

当前 dev / held-out 数据的汇总：

| 数据集 | 窗口 | Top-1 | mean conf | Brier | ECE |
| --- | ---: | ---: | ---: | ---: | ---: |
| dev | 80 | 1.000 | 0.905 | 0.010 | 0.095 |
| held-out | 44 | 1.000 | 0.898 | 0.011 | 0.102 |

两份集合目前都被完全正确分类，因此 ECE 主要反映“置信度略低于 1”，不能证明真实曲目上也校准良好。后续需要更难的标注集再拟合。

## API/UI

`GET /songs/{id}/chords` 的每个窗口新增 `confidence`；工作台在“状态”列显示百分比（人工编辑不显示）。
