import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SyntheticEvent } from "react";
import { Midi } from "@tonejs/midi";
import * as Tone from "tone";
import type { Arrangement, PlaybackSegment } from "./api";

type NoteEvent = {
  midi: number;
  beat: number;
  beats: number;
  velocity: number;
};

type Props = {
  arrangement: Arrangement;
  barBeats: number;
  totalBars: number;
  sections: { name: string; start_bar: number; end_bar: number }[];
  segments?: PlaybackSegment[];
};

const SECTION_TEXT: Record<string, string> = {
  intro: "前奏",
  body: "主体",
  outro: "尾奏",
  song: "整首",
};

export default function Playback({ arrangement, barBeats, totalBars, sections, segments = [] }: Props) {
  const [bpm, setBpm] = useState(arrangement.tempo || 100);
  const [playing, setPlaying] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [audioReady, setAudioReady] = useState(false);
  const [source, setSource] = useState<"wav" | "synth">(arrangement.wav_asset_id ? "wav" : "synth");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [positionBeat, setPositionBeat] = useState(0);
  const [loopEnabled, setLoopEnabled] = useState(true);
  const [loopStartBar, setLoopStartBar] = useState(1);
  const [loopEndBar, setLoopEndBar] = useState(Math.max(1, totalBars));
  const [jumpBar, setJumpBar] = useState("1");
  const [nextSegmentId, setNextSegmentId] = useState("");
  const [queuedSegmentName, setQueuedSegmentName] = useState<string | null>(null);

  const notesRef = useRef<NoteEvent[]>([]);
  const synthRef = useRef<Tone.PolySynth | null>(null);
  const audioARef = useRef<HTMLAudioElement | null>(null);
  const audioBRef = useRef<HTMLAudioElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const fadeRef = useRef<number | null>(null);
  const queuedRef = useRef<PlaybackSegment | null>(null);
  const queuedAtBeatRef = useRef<number | null>(null);
  const audioStartRef = useRef(0);
  const baseBeatRef = useRef(0);
  const endBeatRef = useRef(0);
  const bpmRef = useRef(bpm);
  const frameRef = useRef<number | null>(null);
  const loopRef = useRef({ enabled: loopEnabled, startBar: loopStartBar, endBar: loopEndBar });

  useEffect(() => {
    bpmRef.current = bpm;
  }, [bpm]);

  useEffect(() => {
    loopRef.current = { enabled: loopEnabled, startBar: loopStartBar, endBar: loopEndBar };
  }, [loopEnabled, loopStartBar, loopEndBar]);

  useEffect(() => {
    setBpm(arrangement.tempo || 100);
    setLoopEndBar(Math.max(1, totalBars));
    setLoopStartBar(1);
    setLoopEnabled(true);
    setPositionBeat(0);
    setSource(arrangement.wav_asset_id ? "wav" : "synth");
    setAudioReady(false);
    setNextSegmentId("");
    setQueuedSegmentName(null);
    queuedRef.current = null;
    queuedAtBeatRef.current = null;
    const audioA = audioARef.current;
    const audioB = audioBRef.current;
    for (const audio of [audioA, audioB]) {
      if (!audio) continue;
      audio.pause();
      audio.currentTime = 0;
      audio.volume = 1;
    }
    audioRef.current = audioA;
    if (audioB) audioB.volume = 0;
    if (fadeRef.current !== null) {
      cancelAnimationFrame(fadeRef.current);
      fadeRef.current = null;
    }
  }, [arrangement.id, arrangement.tempo, arrangement.wav_asset_id, totalBars]);

  useEffect(() => {
    let cancelled = false;
    setLoaded(false);
    setLoadError(null);
    notesRef.current = [];
    fetch(`/api/v1/arrangements/${arrangement.id}/midi`)
      .then((response) => {
        if (!response.ok) throw new Error(`MIDI 下载失败（${response.status}）`);
        return response.arrayBuffer();
      })
      .then((buffer) => {
        if (cancelled) return;
        const midi = new Midi(buffer);
        const ppq = midi.header.ppq || 480;
        const events: NoteEvent[] = [];
        midi.tracks.forEach((track) => {
          track.notes.forEach((note) => {
            events.push({
              midi: note.midi,
              beat: note.ticks / ppq,
              beats: Math.max(note.durationTicks / ppq, 0.05),
              velocity: note.velocity,
            });
          });
        });
        events.sort((a, b) => a.beat - b.beat);
        notesRef.current = events;
        const headerTempo = midi.header.tempos[0]?.bpm;
        if (headerTempo) {
          setBpm(Math.round(headerTempo));
          bpmRef.current = headerTempo;
        }
        setLoaded(true);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setLoadError(cause instanceof Error ? cause.message : String(cause));
      });
    return () => {
      cancelled = true;
    };
  }, [arrangement.id]);

  const barToBeat = useCallback((bar: number) => (bar - 1) * barBeats, [barBeats]);

  const currentBeat = useCallback(() => {
    if (!playing) return positionBeat;
    if (source === "wav") {
      const audio = audioRef.current;
      return audio ? (audio.currentTime * bpmRef.current) / 60 : positionBeat;
    }
    const seconds = Math.max(0, Tone.now() - audioStartRef.current);
    return baseBeatRef.current + seconds * (bpmRef.current / 60);
  }, [playing, positionBeat, source]);

  const stopScheduler = useCallback(() => {
    if (frameRef.current !== null) {
      cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    }
    const synth = synthRef.current;
    synthRef.current = null;
    if (synth) {
      synth.releaseAll();
      synth.dispose();
    }
  }, []);

  const stopAudio = useCallback((reset = true) => {
    if (fadeRef.current !== null) {
      cancelAnimationFrame(fadeRef.current);
      fadeRef.current = null;
    }
    for (const audio of [audioARef.current, audioBRef.current]) {
      if (!audio) continue;
      audio.pause();
      if (reset) audio.currentTime = 0;
      audio.volume = 1;
    }
    if (reset) {
      audioRef.current = audioARef.current;
      if (audioBRef.current) audioBRef.current.volume = 0;
    }
    setPlaying(false);
    if (reset) setPositionBeat(0);
  }, []);

  const stop = useCallback(
    (reset = true) => {
      if (source === "wav") {
        stopAudio(reset);
        return;
      }
      stopScheduler();
      setPlaying(false);
      if (reset) setPositionBeat(0);
    },
    [source, stopAudio, stopScheduler],
  );

  const scheduleFrom = useCallback(
    (startBeat: number) => {
      stopScheduler();
      const synth = new Tone.PolySynth(Tone.FMSynth, {
        harmonicity: 2.01,
        modulationIndex: 1.6,
        oscillator: { type: "sine" },
        envelope: { attack: 0.002, decay: 0.85, sustain: 0.08, release: 1.0 },
        modulation: { type: "sine" },
        modulationEnvelope: { attack: 0.002, decay: 0.28, sustain: 0.03, release: 0.5 },
      }).toDestination();
      synth.volume.value = -12;
      synthRef.current = synth;

      const loop = loopRef.current;
      const fromBeat = Math.max(0, startBeat);
      const loopStartBeat = barToBeat(loop.startBar);
      const loopEndBeat = barToBeat(loop.endBar + 1);
      const insideLoop =
        loop.enabled && fromBeat >= loopStartBeat - 1e-6 && fromBeat < loopEndBeat - 1e-6;
      const endBeat = insideLoop ? loopEndBeat : totalBars * barBeats;

      const secondsPerBeat = 60 / bpmRef.current;
      const audioStart = Tone.now() + 0.12;
      notesRef.current.forEach((note) => {
        if (note.beat < fromBeat - 1e-6 || note.beat >= endBeat - 1e-6) return;
        const when = audioStart + (note.beat - fromBeat) * secondsPerBeat;
        synth.triggerAttackRelease(
          Tone.Frequency(note.midi, "midi").toFrequency(),
          Math.max(note.beats * secondsPerBeat * 0.92, 0.06),
          when,
          Math.min(1, Math.max(0.05, note.velocity)),
        );
      });

      audioStartRef.current = audioStart;
      baseBeatRef.current = fromBeat;
      endBeatRef.current = endBeat;
      setPositionBeat(fromBeat);
      setPlaying(true);

      const tick = () => {
        const seconds = Math.max(0, Tone.now() - audioStartRef.current);
        const beat = baseBeatRef.current + seconds * (bpmRef.current / 60);
        setPositionBeat(Math.min(beat, endBeatRef.current));
        const queuedAt = queuedAtBeatRef.current;
        if (queuedRef.current && queuedAt !== null && beat >= queuedAt - 1e-6) {
          const queued = queuedRef.current;
          queuedRef.current = null;
          queuedAtBeatRef.current = null;
          setQueuedSegmentName(null);
          const leadInBar = Math.max(1, queued.start_bar - queued.transition_bars);
          setLoopStartBar(leadInBar);
          setLoopEndBar(queued.end_bar);
          loopRef.current = { enabled: true, startBar: leadInBar, endBar: queued.end_bar };
          scheduleFrom(queued.play_from_beat);
          return;
        }
        if (beat >= endBeatRef.current) {
          const queued = queuedRef.current;
          if (queued) {
            queuedRef.current = null;
            setQueuedSegmentName(null);
            const leadInBar = Math.max(1, queued.start_bar - queued.transition_bars);
            setLoopStartBar(leadInBar);
            setLoopEndBar(queued.end_bar);
            loopRef.current = { enabled: true, startBar: leadInBar, endBar: queued.end_bar };
            scheduleFrom(queued.play_from_beat);
          } else if (loopRef.current.enabled) {
            scheduleFrom(barToBeat(loopRef.current.startBar));
          } else {
            stopScheduler();
            setPlaying(false);
            setPositionBeat(0);
          }
          return;
        }
        frameRef.current = requestAnimationFrame(tick);
      };
      frameRef.current = requestAnimationFrame(tick);
    },
    [barToBeat, barBeats, stopScheduler, totalBars],
  );

  const seekAudio = (beat: number) => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.currentTime = Math.max(0, (beat * 60) / bpmRef.current);
    setPositionBeat(Math.max(0, beat));
  };

  const crossfadeAudio = (beat: number) => {
    const current = audioRef.current;
    const spare = current === audioARef.current ? audioBRef.current : audioARef.current;
    if (!current || !spare) {
      seekAudio(beat);
      return;
    }
    if (fadeRef.current !== null) {
      cancelAnimationFrame(fadeRef.current);
      fadeRef.current = null;
    }
    const targetTime = Math.max(0, (beat * 60) / bpmRef.current);
    spare.pause();
    spare.currentTime = targetTime;
    spare.volume = 0;
    setPositionBeat(beat);
    const started = performance.now();
    const fade = () => {
      const progress = Math.min(1, (performance.now() - started) / 550);
      spare.volume = progress;
      current.volume = 1 - progress;
      if (progress < 1) {
        fadeRef.current = requestAnimationFrame(fade);
        return;
      }
      current.pause();
      current.currentTime = 0;
      current.volume = 1;
      spare.volume = 1;
      audioRef.current = spare;
      fadeRef.current = null;
      setPositionBeat(beat);
    };
    void spare.play().then(() => {
      fadeRef.current = requestAnimationFrame(fade);
    }).catch(() => {
      seekAudio(beat);
    });
    setPlaying(true);
  };

  const togglePlay = async () => {
    if (source === "wav") {
      const audio = audioRef.current;
      if (!audio || !audioReady) return;
      if (playing) {
        stopAudio(false);
        return;
      }
      await audio.play();
      setPlaying(true);
      return;
    }
    if (!loaded) return;
    if (playing) {
      const beat = currentBeat();
      stopScheduler();
      setPlaying(false);
      setPositionBeat(beat);
      return;
    }
    await Tone.start();
    scheduleFrom(positionBeat);
  };

  const seekToBar = (bar: number) => {
    const beat = barToBeat(Math.min(Math.max(bar, 1), totalBars));
    const loop = loopRef.current;
    if (loop.enabled) {
      const loopStartBeat = barToBeat(loop.startBar);
      const loopEndBeat = barToBeat(loop.endBar + 1);
      if (beat < loopStartBeat - 1e-6 || beat >= loopEndBeat - 1e-6) {
        setLoopEnabled(false);
        loopRef.current = { ...loop, enabled: false };
      }
    }
    if (source === "wav") {
      seekAudio(beat);
      return;
    }
    if (playing) {
      scheduleFrom(beat);
    } else {
      setPositionBeat(beat);
    }
  };

  const playSegment = (segment: PlaybackSegment) => {
    queuedRef.current = null;
    queuedAtBeatRef.current = null;
    setQueuedSegmentName(null);
    const leadInBar = Math.max(1, segment.start_bar - segment.transition_bars);
    setLoopStartBar(leadInBar);
    setLoopEndBar(segment.end_bar);
    loopRef.current = { enabled: loopEnabled, startBar: leadInBar, endBar: segment.end_bar };
    if (source === "wav") {
      if (playing) {
        crossfadeAudio(segment.play_from_beat);
      } else {
        seekAudio(segment.play_from_beat);
      }
      return;
    }
    if (playing) {
      scheduleFrom(segment.play_from_beat);
    } else {
      setPositionBeat(segment.play_from_beat);
    }
  };

  const queueSegment = () => {
    const segment = segments[Number(nextSegmentId)];
    if (!segment) return;
    const beat = currentBeat();
    const current = segments.find(
      (item) => beat >= item.start_beat - 1e-6 && beat < item.end_beat - 1e-6,
    );
    queuedRef.current = segment;
    queuedAtBeatRef.current = current
      ? current.end_beat
      : loopRef.current.enabled
        ? barToBeat(loopRef.current.endBar + 1)
        : totalBars * barBeats;
    setQueuedSegmentName(segment.name);
    setNextSegmentId("");
  };

  const changeTempo = (value: number) => {
    if (source === "wav") return;
    const next = Math.min(220, Math.max(30, Math.round(value)));
    const beat = currentBeat();
    setBpm(next);
    bpmRef.current = next;
    if (playing) scheduleFrom(beat);
  };

  const switchSource = (next: "wav" | "synth") => {
    if (next === source) return;
    stop();
    setSource(next);
  };

  const handleAudioTime = (event: SyntheticEvent<HTMLAudioElement>) => {
    const audio = event.currentTarget;
    if (audio !== audioRef.current || fadeRef.current !== null) return;
    const beat = (audio.currentTime * bpmRef.current) / 60;
    setPositionBeat(beat);
    const queuedAt = queuedAtBeatRef.current;
    if (queuedRef.current && queuedAt !== null && beat >= queuedAt - 1e-6) {
      const queued = queuedRef.current;
      queuedRef.current = null;
      queuedAtBeatRef.current = null;
      setQueuedSegmentName(null);
      const leadInBar = Math.max(1, queued.start_bar - queued.transition_bars);
      setLoopStartBar(leadInBar);
      setLoopEndBar(queued.end_bar);
      loopRef.current = { enabled: true, startBar: leadInBar, endBar: queued.end_bar };
      crossfadeAudio(queued.play_from_beat);
      return;
    }
    const loop = loopRef.current;
    if (loop.enabled) {
      const startBeat = barToBeat(loop.startBar);
      const endBeat = barToBeat(loop.endBar + 1);
      if (beat >= endBeat - 1e-6) {
        const queued = queuedRef.current;
        if (queued) {
          queuedRef.current = null;
          setQueuedSegmentName(null);
          const leadInBar = Math.max(1, queued.start_bar - queued.transition_bars);
          setLoopStartBar(leadInBar);
          setLoopEndBar(queued.end_bar);
          loopRef.current = { enabled: true, startBar: leadInBar, endBar: queued.end_bar };
          crossfadeAudio(queued.play_from_beat);
        } else {
          crossfadeAudio(startBeat);
        }
      }
    }
  };

  const handleAudioEnded = (event: SyntheticEvent<HTMLAudioElement>) => {
    const audio = event.currentTarget;
    const loop = loopRef.current;
    if (audio !== audioRef.current || fadeRef.current !== null) return;
    const queued = queuedRef.current;
    if (queued) {
      queuedRef.current = null;
      setQueuedSegmentName(null);
      const leadInBar = Math.max(1, queued.start_bar - queued.transition_bars);
      setLoopStartBar(leadInBar);
      setLoopEndBar(queued.end_bar);
      loopRef.current = { enabled: true, startBar: leadInBar, endBar: queued.end_bar };
      crossfadeAudio(queued.play_from_beat);
      return;
    }
    if (loop.enabled) {
      crossfadeAudio(barToBeat(loop.startBar));
      return;
    }
    setPlaying(false);
    setPositionBeat(0);
    audio.currentTime = 0;
  };

  useEffect(
    () => () => {
      stopScheduler();
      audioRef.current?.pause();
    },
    [stopScheduler],
  );

  const bar = useMemo(() => Math.floor(positionBeat / barBeats) + 1, [positionBeat, barBeats]);
  const beatInBar = ((positionBeat % barBeats) + 1).toFixed(1);

  return (
    <section className="panel playback">
      <div className="panel-title">
        <h2>播放与导出</h2>
        <span className="muted">
          {source === "wav" ? "FluidSynth 渲染音频，与导出 WAV 完全一致" : "Tone.js MIDI 合成，仅用于变速/段落预听"}
        </span>
      </div>
      {arrangement.wav_asset_id && (
        <>
          <audio
            ref={audioARef}
            src={`/api/v1/arrangements/${arrangement.id}/audio`}
            preload="auto"
            onCanPlay={() => setAudioReady(true)}
            onTimeUpdate={handleAudioTime}
            onEnded={handleAudioEnded}
            onError={() => setLoadError("WAV 试听加载失败")}
          />
          <audio
            ref={audioBRef}
            src={`/api/v1/arrangements/${arrangement.id}/audio`}
            preload="auto"
            onCanPlay={() => setAudioReady(true)}
            onTimeUpdate={handleAudioTime}
            onEnded={handleAudioEnded}
            onError={() => setLoadError("WAV 试听加载失败")}
          />
        </>
      )}
      {loadError && (source === "synth" || loadError.includes("WAV")) && (
        <div className="banner error">{loadError}</div>
      )}
      <div className="preview-source">
        <button
          className={source === "wav" ? "active" : ""}
          disabled={!arrangement.wav_asset_id}
          onClick={() => switchSource("wav")}
        >
          WAV 原声（推荐）
        </button>
        <button
          className={source === "synth" ? "active" : ""}
          onClick={() => switchSource("synth")}
        >
          MIDI 合成（可变速，非钢琴采样）
        </button>
      </div>
      <div className="playback-bar">
        <button className="primary" onClick={() => void togglePlay()} disabled={!loaded}>
          {playing ? "暂停" : "播放"}
        </button>
        <button onClick={() => stop()} disabled={!loaded}>
          停止
        </button>
        <div className="playback-position">
          第 <b>{bar}</b> / {totalBars} 小节 · 第 {beatInBar} 拍
        </div>
        <label>
          速度
          <input
            type="range"
            min={40}
            max={200}
            step={1}
            value={bpm}
            disabled={source === "wav"}
            onChange={(event) => changeTempo(Number(event.target.value))}
          />
          <span className="bpm">{bpm} BPM</span>
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={loopEnabled}
            onChange={(event) => setLoopEnabled(event.target.checked)}
          />
          循环
        </label>
        <label>
          从
          <input
            type="number"
            min={1}
            max={totalBars}
            value={loopStartBar}
            onChange={(event) => setLoopStartBar(Number(event.target.value))}
          />
        </label>
        <label>
          到
          <input
            type="number"
            min={1}
            max={totalBars}
            value={loopEndBar}
            onChange={(event) => setLoopEndBar(Number(event.target.value))}
          />
          小节
        </label>
        <label>
          跳到
          <input
            type="number"
            min={1}
            max={totalBars}
            value={jumpBar}
            onChange={(event) => setJumpBar(event.target.value)}
          />
          <button className="link" onClick={() => seekToBar(Number(jumpBar) || 1)}>
            跳转
          </button>
        </label>
      </div>
      {segments.length > 0 && (
        <div className="playback-segments">
          {segments.map((segment, index) => (
            <button
              key={`${segment.name}-${segment.start_bar}-${index}`}
              onClick={() => playSegment(segment)}
              title={`从第 ${segment.start_bar} 小节${segment.start_offset_beats ? `第 ${segment.start_offset_beats} 拍` : ""}开始，提前 ${segment.transition_bars} 小节进入`}
            >
              {segment.name}（{segment.start_bar}
              {segment.start_offset_beats ? `+${segment.start_offset_beats}` : ""}–{segment.end_bar}）
            </button>
          ))}
          <label className="segment-queue">
            下一段
            <select value={nextSegmentId} onChange={(event) => setNextSegmentId(event.target.value)}>
              <option value="">选择预设段落…</option>
              {segments.map((segment, index) => (
                <option key={`${segment.name}-${index}`} value={index}>
                  {segment.name}
                </option>
              ))}
            </select>
            <button onClick={queueSegment} disabled={!nextSegmentId}>
              排队
            </button>
            {queuedSegmentName && <span>已排队：{queuedSegmentName}</span>}
          </label>
        </div>
      )}
      {sections.length > 0 && (
        <div className="playback-sections">
          {sections.map((section) => (
            <button key={`${section.name}-${section.start_bar}`} onClick={() => seekToBar(section.start_bar)}>
              {SECTION_TEXT[section.name] ?? section.name}（{section.start_bar}–{section.end_bar}）
            </button>
          ))}
        </div>
      )}
      <div className="playback-exports">
        <a className="download" href={`/api/v1/arrangements/${arrangement.id}/midi`}>
          下载 MIDI
        </a>
        {arrangement.wav_asset_id && (
          <a className="download" href={`/api/v1/arrangements/${arrangement.id}/audio`}>
            下载 WAV
          </a>
        )}
        <span className="muted">
          伴奏 {arrangement.id} · {arrangement.status} · {arrangement.score.total_bars} 小节
        </span>
      </div>
      <p className="hint">
        {source === "wav"
          ? "当前播放导出的 FluidSynth WAV，音色与下载文件一致，但不能实时变速；需要变速或按拍循环时切到 MIDI 合成。"
          : "MIDI 合成通过重新调度音符实现变速，不使用 playbackRate，因此音高保持不变；合成器不是钢琴采样，音色仅供节奏/音符预听。"}
      </p>
    </section>
  );
}
