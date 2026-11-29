import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SyntheticEvent } from "react";
import { Midi } from "@tonejs/midi";
import * as Tone from "tone";
import type { Arrangement, PlaybackSegment } from "./api";
import {
  barToBeat as timelineBarToBeat,
  beatToBar,
  beatToSeconds,
  scaleTimeline,
  secondsToBeat,
  timelineFromPayload,
  type Timeline,
} from "./timeline";

type NoteEvent = {
  midi: number;
  beat: number;
  beats: number;
  velocity: number;
};

type LyricLine = { bar: number; text: string; confidence?: number; line?: number };

type Props = {
  arrangement: Arrangement;
  barBeats: number;
  totalBars: number;
  timeline?: Timeline;
  introBars?: number;
  sections: { name: string; start_bar: number; end_bar: number }[];
  segments?: PlaybackSegment[];
  lyrics?: LyricLine[];
};

const SECTION_TEXT: Record<string, string> = {
  intro: "前奏",
  body: "主体",
  outro: "尾奏",
  song: "整首",
};

export default function Playback({
  arrangement,
  barBeats,
  totalBars,
  timeline: timelineProp,
  introBars = 0,
  sections,
  segments = [],
  lyrics = [],
}: Props) {
  const timeline = useMemo(
    () =>
      timelineFromPayload(timelineProp, {
        totalBars,
        barBeats,
        bpm: arrangement.tempo || 100,
      }),
    [timelineProp, totalBars, barBeats, arrangement.tempo],
  );
  const [bpm, setBpm] = useState(arrangement.tempo || 100);
  const [playing, setPlaying] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [audioReady, setAudioReady] = useState(false);
  const [source, setSource] = useState<"wav" | "synth">(arrangement.wav_asset_id ? "wav" : "synth");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [positionBeat, setPositionBeat] = useState(0);
  const [loopEnabled, setLoopEnabled] = useState(false);
  const [loopStartBar, setLoopStartBar] = useState(1);
  const [loopEndBar, setLoopEndBar] = useState(Math.max(1, totalBars));
  const [jumpBar, setJumpBar] = useState("1");
  const [nextSegmentId, setNextSegmentId] = useState("");
  const [queuedSegmentName, setQueuedSegmentName] = useState<string | null>(null);
  const [lyricSegue, setLyricSegue] = useState(true);
  const secondsTimeline = useMemo(
    () =>
      source === "wav"
        ? timeline
        : scaleTimeline(timeline, bpm / Math.max(1, arrangement.tempo || 100)),
    [source, timeline, bpm, arrangement.tempo],
  );

  const notesRef = useRef<NoteEvent[]>([]);
  const synthRef = useRef<Tone.PolySynth | null>(null);
  const audioARef = useRef<HTMLAudioElement | null>(null);
  const audioBRef = useRef<HTMLAudioElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const fadeRef = useRef<number | null>(null);
  const fadePairRef = useRef<{ current: HTMLAudioElement; spare: HTMLAudioElement } | null>(null);
  const fadeTokenRef = useRef(0);
  const queuedRef = useRef<PlaybackSegment | null>(null);
  const queuedAtBeatRef = useRef<number | null>(null);
  const queuedTargetBeatRef = useRef<number | null>(null);
  const audioStartRef = useRef(0);
  const baseBeatRef = useRef(0);
  const endBeatRef = useRef(0);
  const frameRef = useRef<number | null>(null);
  const loopRef = useRef({ enabled: loopEnabled, startBar: loopStartBar, endBar: loopEndBar });
  const lyricSegueRef = useRef(true);

  useEffect(() => {
    lyricSegueRef.current = lyricSegue;
  }, [lyricSegue]);

  useEffect(() => {
    loopRef.current = { enabled: loopEnabled, startBar: loopStartBar, endBar: loopEndBar };
  }, [loopEnabled, loopStartBar, loopEndBar]);

  useEffect(() => {
    setBpm(arrangement.tempo || 100);
    setLoopEndBar(Math.max(1, totalBars));
    setLoopStartBar(1);
    setLoopEnabled(false);
    setPositionBeat(0);
    setSource(arrangement.wav_asset_id ? "wav" : "synth");
    setAudioReady(false);
    setNextSegmentId("");
    setQueuedSegmentName(null);
    queuedRef.current = null;
    queuedAtBeatRef.current = null;
    queuedTargetBeatRef.current = null;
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
    fadeTokenRef.current += 1;
    if (fadeRef.current !== null) {
      cancelAnimationFrame(fadeRef.current);
      fadeRef.current = null;
    }
    fadePairRef.current = null;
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

  const barToBeat = useCallback(
    (bar: number) => timelineBarToBeat(timeline, bar),
    [timeline],
  );
  // Segment annotations are stored in source-score bars. The rendered
  // arrangement prepends an intro, so playback coordinates add that offset.
  const segmentOffsetBeats =
    introBars > 0 && introBars < timeline.bars.length
      ? timeline.bars[introBars].start_beat
      : introBars > 0
        ? timeline.total_beats
        : 0;

  const melodyEndForBar = useCallback(
    (bar: number) => {
      const start = barToBeat(bar);
      const end =
        bar < timeline.bars.length
          ? timeline.bars[bar].start_beat
          : start + (timeline.bars[bar - 1]?.duration ?? barBeats);
      let latest = 0;
      for (const note of notesRef.current) {
        if (note.velocity < 0.58) continue;
        if (note.beat >= end - 1e-6) continue;
        if (note.beat + note.beats <= start + 1e-6) continue;
        latest = Math.max(latest, note.beat + note.beats);
      }
      return latest > start + 1e-6 ? latest : end;
    },
    [barBeats, barToBeat, timeline],
  );

  // A lyric sentence ends at punctuation.  OCR often splits one line across
  // several systems, so punctuation, not the OCR box, defines the sentence.
  const lyricPhraseEnd = useCallback(
    (fromBeat: number): number | null => {
      if (!lyricSegueRef.current || lyrics.length === 0) return null;
      const endBeats: { startBeat: number; endBeat: number }[] = [];
      let buffer = "";
      let startBar = lyrics[0].bar;
      for (const line of lyrics) {
        const parts = String(line.text).split(/(?<=[，,。.！!？?；;：:])/);
        for (const part of parts) {
          if (!part) continue;
          if (!buffer) startBar = line.bar;
          buffer += part;
          if (/[，,。.！!？?；;：:]\s*$/.test(part)) {
            const endBar = line.bar + introBars;
            endBeats.push({
              startBeat: barToBeat(startBar + introBars),
              endBeat: melodyEndForBar(endBar),
            });
            buffer = "";
          }
        }
      }
      if (buffer.trim()) {
        const endBar = lyrics[lyrics.length - 1].bar + introBars;
        endBeats.push({
          startBeat: barToBeat(startBar + introBars),
          endBeat: melodyEndForBar(endBar),
        });
      }
      const current = endBeats
        .filter((item) => fromBeat >= item.startBeat - 1e-6 && fromBeat <= item.endBeat + 1e-6)
        .sort((a, b) => b.endBeat - a.endBeat)[0];
      return current ? current.endBeat : null;
    },
    [barToBeat, introBars, lyrics, melodyEndForBar],
  );

  const segueSlot = useCallback(
    (segment: PlaybackSegment, fromBeat: number) => {
      const offset = Math.max(0, segment.start_offset_beats);
      const sentenceEnd = lyricPhraseEnd(fromBeat);
      let atBeat: number;
      if (sentenceEnd !== null) {
        // Wait until the lyric sentence (including a sustained final syllable)
        // has finished, then fit the pickup at the same beat of that bar.
        const sentenceBar = beatToBar(timeline, sentenceEnd);
        const sentenceBarStart = sentenceBar.startBeat;
        atBeat = sentenceBarStart + offset;
        if (atBeat < sentenceEnd - 1e-6) atBeat += timeline.bars[sentenceBar.bar - 1].duration;
        if (atBeat < fromBeat - 1e-6) atBeat += timeline.bars[sentenceBar.bar - 1].duration;
        if (offset > 0 && atBeat - fromBeat < 0.12) {
          atBeat += timeline.bars[sentenceBar.bar - 1].duration;
        }
      } else {
        const currentBar = beatToBar(timeline, fromBeat);
        const barStart = currentBar.startBeat;
        const barDuration = timeline.bars[currentBar.bar - 1].duration;
        atBeat = barStart + offset;
        // A pickup must start before its downbeat. If its bar position has already
        // passed (or is too close to prepare), shift the whole figure one bar later
        // so the target downbeat still lands on a barline.
        if (atBeat < fromBeat - 1e-6 || (offset > 0 && atBeat - fromBeat < 0.12)) {
          atBeat += barDuration;
        }
        // Fast mode: protect the current bar, but not a sentence crossing bars.
        const barEnd = barStart + barDuration;
        const melodyAfter = notesRef.current.some(
          (note) =>
            note.velocity >= 0.58 &&
            note.beat < barEnd - 1e-6 &&
            note.beat + note.beats > atBeat + 0.05,
        );
        if (offset > 0 && atBeat < barEnd - 1e-6 && melodyAfter) {
          atBeat += barDuration;
        }
      }
      return { atBeat, targetBeat: segment.start_beat + segmentOffsetBeats };
    },
    [lyricPhraseEnd, segmentOffsetBeats, timeline],
  );

  const toggleLyricSegue = (checked: boolean) => {
    lyricSegueRef.current = checked;
    setLyricSegue(checked);
    const queued = queuedRef.current;
    if (!queued || !playing) return;
    const now = currentBeat();
    const { atBeat, targetBeat } = segueSlot(queued, now);
    if (atBeat > now + 0.05) {
      queuedAtBeatRef.current = atBeat;
      queuedTargetBeatRef.current = targetBeat;
    }
  };

  const currentBeat = useCallback(() => {
    if (!playing) return positionBeat;
    if (source === "wav") {
      const audio = audioRef.current;
      return audio ? secondsToBeat(timeline, audio.currentTime) : positionBeat;
    }
    const seconds = Math.max(0, Tone.now() - audioStartRef.current);
    const startSeconds = beatToSeconds(secondsTimeline, baseBeatRef.current);
    return secondsToBeat(secondsTimeline, startSeconds + seconds);
  }, [playing, positionBeat, source, secondsTimeline, timeline]);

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

  const cancelFade = useCallback(() => {
    fadeTokenRef.current += 1;
    if (fadeRef.current !== null) {
      cancelAnimationFrame(fadeRef.current);
      fadeRef.current = null;
    }
    const pair = fadePairRef.current;
    if (pair) {
      pair.current.volume = 1;
      pair.spare.volume = 0;
      fadePairRef.current = null;
    }
  }, []);

  const stopAudio = useCallback((reset = true) => {
    cancelFade();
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

  const clearQueuedSegue = useCallback(() => {
    queuedRef.current = null;
    queuedAtBeatRef.current = null;
    queuedTargetBeatRef.current = null;
    setQueuedSegmentName(null);
  }, []);

  const stop = useCallback(
    (reset = true) => {
      clearQueuedSegue();
      if (source === "wav") {
        stopAudio(reset);
        return;
      }
      stopScheduler();
      setPlaying(false);
      if (reset) setPositionBeat(0);
    },
    [clearQueuedSegue, source, stopAudio, stopScheduler],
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
      const endBeat = insideLoop ? loopEndBeat : timeline.total_beats;

      const audioStart = Tone.now() + 0.12;
      const fromSeconds = beatToSeconds(secondsTimeline, fromBeat);
      notesRef.current.forEach((note) => {
        if (note.beat < fromBeat - 1e-6 || note.beat >= endBeat - 1e-6) return;
        const noteStart = beatToSeconds(secondsTimeline, note.beat);
        const noteEnd = beatToSeconds(secondsTimeline, note.beat + note.beats);
        const when = audioStart + noteStart - fromSeconds;
        synth.triggerAttackRelease(
          Tone.Frequency(note.midi, "midi").toFrequency(),
          Math.max((noteEnd - noteStart) * 0.92, 0.06),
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
        const startSeconds = beatToSeconds(secondsTimeline, baseBeatRef.current);
        const beat = secondsToBeat(secondsTimeline, startSeconds + seconds);
        setPositionBeat(Math.min(beat, endBeatRef.current));
        const queuedAt = queuedAtBeatRef.current;
        if (queuedRef.current && queuedAt !== null && beat >= queuedAt - 1e-6) {
          launchQueuedSegue();
          return;
        }
        if (beat >= endBeatRef.current) {
          if (queuedRef.current) {
            launchQueuedSegue();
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
    [barToBeat, stopScheduler, timeline],
  );

  const seekAudio = (beat: number) => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.currentTime = Math.max(0, beatToSeconds(timeline, beat));
    setPositionBeat(Math.max(0, beat));
  };

  const crossfadeAudio = (beat: number, fadeMs = 550) => {
    const current = audioRef.current;
    const spare = current === audioARef.current ? audioBRef.current : audioARef.current;
    if (!current || !spare) {
      seekAudio(beat);
      return;
    }
    cancelFade();
    const targetTime = Math.max(0, beatToSeconds(timeline, beat));
    spare.pause();
    spare.currentTime = targetTime;
    // Keep the incoming downbeat/pickup audible immediately; the old section
    // fades out underneath it instead of making the new phrase start quiet.
    spare.volume = 0.25;
    fadePairRef.current = { current, spare };
    const token = fadeTokenRef.current;
    setPositionBeat(beat);
    const started = performance.now();
    const fade = () => {
      const progress = Math.min(1, (performance.now() - started) / fadeMs);
      spare.volume = Math.min(1, 0.25 + progress * 3);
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
      fadePairRef.current = null;
      fadeRef.current = null;
      setPositionBeat(beat);
    };
    void spare.play().then(() => {
      if (token !== fadeTokenRef.current) return;
      fadeRef.current = requestAnimationFrame(fade);
    }).catch(() => {
      if (token !== fadeTokenRef.current) return;
      fadePairRef.current = null;
      seekAudio(beat);
      setPlaying(false);
    });
    setPlaying(true);
  };

  const startSegue = (segment: PlaybackSegment) => {
    const { atBeat, targetBeat } = segueSlot(segment, currentBeat());
    const startBar = segment.start_bar + introBars;
    let endBar = segment.end_bar + introBars;
    const atBar = beatToBar(timeline, atBeat).bar;
    const extendedLoop = atBeat >= barToBeat(endBar + 1) - 1e-6;
    if (extendedLoop) {
      // The pickup was delayed past the old loop end; let playback reach it.
      endBar = Math.max(endBar, atBar);
      setLoopEndBar(endBar);
    }
    const loop = { enabled: loopEnabled, startBar, endBar };
    setLoopStartBar(startBar);
    loopRef.current = loop;
    if (!playing) {
      if (source === "wav") seekAudio(targetBeat);
      else setPositionBeat(targetBeat);
      return;
    }
    queuedRef.current = segment;
    queuedAtBeatRef.current = atBeat;
    queuedTargetBeatRef.current = targetBeat;
    setQueuedSegmentName(segment.name);
    if (extendedLoop && loopEnabled && source === "synth") {
      // The scheduler had already stopped at the old loop end; extend it.
      scheduleFrom(currentBeat());
    }
    setNextSegmentId("");
  };

  const launchQueuedSegue = () => {
    const queued = queuedRef.current;
    if (!queued) return false;
    const targetBeat = queuedTargetBeatRef.current ?? queued.start_beat;
    queuedRef.current = null;
    queuedAtBeatRef.current = null;
    queuedTargetBeatRef.current = null;
    setQueuedSegmentName(null);
    const startBar = queued.start_bar + introBars;
    const endBar = queued.end_bar + introBars;
    setLoopStartBar(startBar);
    setLoopEndBar(endBar);
    loopRef.current = { enabled: loopEnabled, startBar, endBar };
    if (source === "wav") {
      crossfadeAudio(targetBeat, 350);
    } else if (playing) {
      scheduleFrom(targetBeat);
    } else {
      setPositionBeat(targetBeat);
    }
    return true;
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
    clearQueuedSegue();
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
    if (playing) {
      startSegue(segment);
      return;
    }
    queuedRef.current = null;
    queuedAtBeatRef.current = null;
    queuedTargetBeatRef.current = null;
    setQueuedSegmentName(null);
    const leadInBar = Math.max(1, segment.start_bar + introBars - segment.transition_bars);
    const endBar = segment.end_bar + introBars;
    const targetBeat = segment.play_from_beat + segmentOffsetBeats;
    setLoopStartBar(leadInBar);
    setLoopEndBar(endBar);
    loopRef.current = { enabled: loopEnabled, startBar: leadInBar, endBar };
    if (source === "wav") {
      seekAudio(targetBeat);
      return;
    }
    setPositionBeat(targetBeat);
  };

  const queueSegment = () => {
    const segment = segments[Number(nextSegmentId)];
    if (!segment) return;
    startSegue(segment);
  };

  const changeTempo = (value: number) => {
    if (source === "wav") return;
    const next = Math.min(220, Math.max(30, Math.round(value)));
    const beat = currentBeat();
    setBpm(next);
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
    const beat = secondsToBeat(timeline, audio.currentTime);
    setPositionBeat(beat);
    const queuedAt = queuedAtBeatRef.current;
    if (queuedRef.current && queuedAt !== null && beat >= queuedAt - 1e-6) {
      launchQueuedSegue();
      return;
    }
    const loop = loopRef.current;
    if (loop.enabled) {
      const startBeat = barToBeat(loop.startBar);
      const endBeat = barToBeat(loop.endBar + 1);
      if (beat >= endBeat - 1e-6) {
        if (queuedRef.current) {
          launchQueuedSegue();
        } else {
          crossfadeAudio(startBeat, 450);
        }
      }
    }
  };

  const handleAudioEnded = (event: SyntheticEvent<HTMLAudioElement>) => {
    const audio = event.currentTarget;
    const loop = loopRef.current;
    if (audio !== audioRef.current || fadeRef.current !== null) return;
    if (queuedRef.current) {
      launchQueuedSegue();
      return;
    }
    if (loop.enabled) {
      crossfadeAudio(barToBeat(loop.startBar), 450);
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

  const barPosition = useMemo(
    () => beatToBar(timeline, Math.min(positionBeat, timeline.total_beats)),
    [positionBeat, timeline],
  );
  const bar = barPosition.bar;
  const beatInBar = (barPosition.beatInBar + 1).toFixed(1);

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
        <label
          className="lyric-segue"
          title="开：等到当前歌词句（含最后一个字的延音）结束再落弱起；关：只保证当前小节完整。行进中可随时切换。"
        >
          <input
            type="checkbox"
            checked={lyricSegue}
            onChange={(event) => toggleLyricSegue(event.target.checked)}
          />
          按歌词句收尾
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
              title={`现场接段：谱面第 ${segment.start_bar} 小节${segment.start_offset_beats ? `第 ${segment.start_offset_beats} 拍弱起` : "强拍"}；成品第 ${segment.start_bar + introBars} 小节。有弱起时在当前小节对应拍位接，接不上则顺延一小节`}
            >
              {segment.name}（谱面 {segment.start_bar}
              {segment.start_offset_beats ? `+${segment.start_offset_beats}` : ""}–{segment.end_bar}）
              {introBars > 0 && <span className="muted"> / 成品 {segment.start_bar + introBars}</span>}
            </button>
          ))}
          <label className="segment-queue">
            接下一段
            <select value={nextSegmentId} onChange={(event) => setNextSegmentId(event.target.value)}>
              <option value="">选择预设段落…</option>
              {segments.map((segment, index) => (
                <option key={`${segment.name}-${index}`} value={index}>
                  {segment.name}
                </option>
              ))}
            </select>
            <button onClick={queueSegment} disabled={!nextSegmentId}>
              现在接
            </button>
            {queuedSegmentName && <span>准备接：{queuedSegmentName}</span>}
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
          ? "当前播放导出的 FluidSynth WAV，音色与下载文件一致，但不能实时变速；段落按钮按“下一拍位”现场接段；默认等到当前歌词句结束（含最后一个字的延音），也可切换为只保当前小节。需要边演边变速时切到 MIDI 合成。"
          : "MIDI 合成通过重新调度音符实现变速，不使用 playbackRate，因此音高保持不变；合成器不是钢琴采样，音色仅供节奏/音符预听。段落按钮同样按下一拍位接段。"}
      </p>
    </section>
  );
}
