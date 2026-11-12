# API 说明

第一阶段是纯 Python 音乐引擎 PoC，没有 HTTP 服务，因此没有对外 REST API。
`backend/cli/main.py` 提供命令行入口，计划中的 REST 接口（AGENTS.md 第八章）
从第六阶段 Web 集成开始实现，届时本文件会补充请求/响应、错误码和文件处理说明。

当前可用的程序化接口：

| 接口 | 说明 |
| --- | --- |
| `backend.music.pipeline.generate(config, render=True)` | 输入 `PocConfig`，输出 `ScoreBuildResult`（MIDI/WAV 路径） |
| `backend.music.pipeline.build_score(config)` | 只构建 `SongScore`，不落盘 |
| `backend.music.midi_generator.write_midi(score, path)` | `SongScore` → MIDI 文件 |
| `backend.audio.audio_renderer.render_midi_to_wav(...)` | MIDI → WAV（FluidSynth CLI） |
| `python -m backend.cli.main` | 一条命令完成生成与渲染 |
