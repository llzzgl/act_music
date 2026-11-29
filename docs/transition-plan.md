# TransitionPlan（接段计划）

## 目标

把“什么时候接下一段”从 `Playback.tsx` 里的临时判断，抽成可测试的纯函数：

```ts
planTransition(input) -> {
  strategy,          // immediate | bar | phrase
  atBeat,            // 当前时间轴上开始播放目标的拍位
  targetBeat,        // 目标段自身的起始拍
  protectUntilBeat?, // 当前乐句最后一个音
  reason
}
```

## 策略

- `immediate`：立即从当前拍位切到目标段。
- `bar`：把目标弱起放在当前/下一小节的同一拍位；如果该拍位已过或没有准备时间，就顺延一小节。若当前小节还有高力度旋律未结束，则保护到该音结束后的下一小节。
- `phrase`：等当前歌词句（按中文标点聚合，含最后一个字的延音）结束，再把弱起放到句末所在小节的同一拍位；放不下就顺延一小节。没有歌词时回退到 `bar`。
- `auto`：有歌词句用 `phrase`，否则用 `bar`；界面“按歌词句收尾”关闭时强制 `bar`。

## 界面

播放器新增“接段”下拉：自动 / 立即 / 下一小节 / 句末。默认自动，保持原有现场听感；行进中切换只影响之后排队的接段。

## 测试

`frontend/scripts/transition-plan.test.mjs` 覆盖 immediate、下一小节、弱起顺延、句末、无歌词回退、旋律保护、auto。运行：

```bash
cd frontend
npm run test:transition
```
