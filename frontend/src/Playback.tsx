import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  const [loadError, setLoadError] = useState<string | null>(null);
  const [positionBeat, setPositionBeat] = useState(0);
  const [loopEnabled, setLoopEnabled] = useState(true);
  const [loopStartBar, setLoopStartBar] = useState(1);
  const [loopEndBar, setLoopEndBar] = useState(Math.max(1, totalBars));
  const [jumpBar, setJumpBar] = useState("1");

  const notesRef = useRef<NoteEvent[]>([]);
  const synthRef = useRef<Tone.PolySynth | null>(null);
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
  }, [arrangement.id, arrangement.tempo, totalBars]);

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
    const seconds = Math.max(0, Tone.now() - audioStartRef.current);
    return baseBeatRef.current + seconds * (bpmRef.current / 60);
  }, [playing, positionBeat]);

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

  const stop = useCallback(
    (reset = true) => {
      stopScheduler();
      setPlaying(false);
      if (reset) setPositionBeat(0);
    },
    [stopScheduler],
  );

  const scheduleFrom = useCallback(
    (startBeat: number) => {
      stopScheduler();
      const synth = new Tone.PolySynth(Tone.Synth, {
        oscillator: { type: "triangle" },
        envelope: { attack: 0.004, decay: 0.22, sustain: 0.18, release: 0.55 },
      }).toDestination();
      synth.volume.value = -9;
      synthRef.current = synth;

      const loop = loopRef.current;
      const fromBeat = loop.enabled
        ? Math.min(Math.max(startBeat, barToBeat(loop.startBar)), barToBeat(loop.endBar + 1))
        : Math.max(0, startBeat);
      const endBeat = loop.enabled
        ? Math.max(barToBeat(loop.endBar + 1), fromBeat + barBeats)
        : totalBars * barBeats;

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
        if (beat >= endBeatRef.current) {
          if (loopRef.current.enabled) {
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

  const togglePlay = async () => {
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
    if (playing) {
      scheduleFrom(beat);
    } else {
      setPositionBeat(beat);
    }
  };

  const playSegment = (segment: PlaybackSegment) => {
    const leadInBar = Math.max(1, segment.start_bar - segment.transition_bars);
    setLoopStartBar(leadInBar);
    setLoopEndBar(segment.end_bar);
    loopRef.current = { enabled: loopEnabled, startBar: leadInBar, endBar: segment.end_bar };
    if (playing) {
      scheduleFrom(segment.play_from_beat);
    } else {
      setPositionBeat(segment.play_from_beat);
    }
  };

  const changeTempo = (value: number) => {
    const next = Math.min(220, Math.max(30, Math.round(value)));
    const beat = currentBeat();
    setBpm(next);
    bpmRef.current = next;
    if (playing) scheduleFrom(beat);
  };

  useEffect(() => () => stopScheduler(), [stopScheduler]);

  const bar = useMemo(() => Math.floor(positionBeat / barBeats) + 1, [positionBeat, barBeats]);
  const beatInBar = ((positionBeat % barBeats) + 1).toFixed(1);

  return (
    <section className="panel playback">
      <div className="panel-title">
        <h2>播放与导出</h2>
        <span className="muted">Tone.js 预览（合成音色）；导出 WAV 使用 FluidSynth 音源</span>
      </div>
      {loadError && <div className="banner error">{loadError}</div>}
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
        变速通过重新调度音符实现，不使用 playbackRate，因此音高保持不变；暂停、停止、跳转和循环
        边界都会释放全部发声，避免残留音符。
      </p>
    </section>
  );
}
