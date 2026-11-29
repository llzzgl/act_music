# 全局密度与伴奏织体

## 目标

基础伴奏型（`block` / `arpeggio` / `bass_chord`）原先对每个小节使用固定音型，前奏、主歌和尾奏的密度完全一样。全局密度让这些 pattern 读取 `GlobalArrangementPlan` 的段落密度，在低密度段减少音符，在高密度段保留完整音型。

## 行为

`global_density=False`（默认）保持旧音型不变。

`global_density=True`：

- 按每个和弦起点所在的小节查找 `GlobalSection.density`。
- `arpeggio`：密度 `< 1.35` 时每拍一个音；`1.35–2.2` 为 8 分音符；`>=2.2` 为 16 分音符。
- `block`：密度 `< 1.05` 时每小节一次；`1.05–2.2` 两次；`>=2.2` 四次。
- `bass_chord`：密度 `>= 2.2` 时右手和弦改为每拍一次。
- 左手的低音保持原有进行，不因密度被删减。
- `texture` 已有自己的乐句织体，忽略该开关。

## 接口

API：

```json
POST /api/v1/songs/{id}/arrangements
{"pattern":"arpeggio","global_density":true,"...":"..."}
```

CLI：

```bash
python -m backend.cli.main --jianpu score.jpg --pattern arpeggio --global-density
```

工作台：勾选“按段落密度增减伴奏”。

## 响应

编曲摘要 `config` / `score` 回显 `global_density`；`metadata["global_density"]` 记录开关。

## 测试

- `test_global_density_thins_low_density_accompaniment`：同一首 2 小节旋律，开启后音符数减少，乐谱仍通过 `validate()`。
- 默认关闭时，原有 pattern 测试保持不变。

## 限制

- 高密度段通过增加音型密度实现，仍未增加八度叠置或独立内声部。
- `bass_chord` 未接入密度。
- 密度来自平均乐句 HD，尚未按小节内的旋律密度实时变化。
