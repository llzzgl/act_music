import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { Midi } from "@tonejs/midi";
import * as Tone from "tone";
import { createTransitionPlan, type Arrangement, type PlaybackSegment } from "./api";
import {
  PlaybackController,
  type BridgeNotePayload,
  type PlaybackState,
  type SegueCue,
} from "./playbackController";
import {
  planTransition,
  type BridgeLengthChoice,
  type TrackNoteEvent,
  type TransitionStrategy,
} from "./transitionPlan";
import {
  barToBeat as timelineBarToBeat,
  beatToBar,
  beatToSeconds,
  scaleTimeline,
  secondsToBeat,
  timelineFromPayload,
  type Timeline,
} from "./timeline";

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
  onPositionChange?: (pos: { arrangementBar: number; beatInBar: number; playing: boolean }) => void;
  onDeleteArrangement?: () => void;
  deletingArrangement?: boolean;
};

const SECTION_TEXT: Record<string, string> = {
  intro: "前奏",
  body: "主体",
  outro: "尾奏",
  song: "整首",
};

const STATE_LABEL: Record<PlaybackState, string> = {
  sequential: "顺序播放",
  request_pending: "待处理请求",
  planning: "规划接段中",
  preparing_bridge: "准备间奏中",
  waiting_source_end: "等待当前尾句结束",
  playing_bridge: "播放钢琴间奏",
  entering_target: "进入目标段落",
  playing_target: "目标段落播放中",
  completed: "播放完成",
  cancelled: "已取消接段",
  failed: "接段失败",
};

const BRIDGE_STATUS_LABEL = {
  none: "直接衔接（无间奏）",
  preparing: "正在生成/预缓冲间奏…",
  ready: "间奏已预缓冲就绪",
  fallback: "间奏降级为安全直连",
  failed: "间奏加载失败",
} as const;

const MICRO_FADE_SEC = 0.015; // 15ms anti-click fade only; zero 350ms content overlap

const SALAMANDER_BASE_URL = `${import.meta.env.BASE_URL}piano-samples/salamander/`;
const SALAMANDER_SAMPLE_MAP: Record<string, string> = {
  A0: "A0.wav",
  C1: "C1.wav",
  "D#1": "Ds1.wav",
  "F#1": "Fs1.wav",
  A1: "A1.wav",
  C2: "C2.wav",
  "D#2": "Ds2.wav",
  "F#2": "Fs2.wav",
  A2: "A2.wav",
  C3: "C3.wav",
  "D#3": "Ds3.wav",
  "F#3": "Fs3.wav",
  A3: "A3.wav",
  C4: "C4.wav",
  "D#4": "Ds4.wav",
  "F#4": "Fs4.wav",
  A4: "A4.wav",
  C5: "C5.wav",
  "D#5": "Ds5.wav",
  "F#5": "Fs5.wav",
  A5: "A5.wav",
  C6: "C6.wav",
  "D#6": "Ds6.wav",
  "F#6": "Fs6.wav",
  A6: "A6.wav",
  C7: "C7.wav",
  "D#7": "Ds7.wav",
  "F#7": "Fs7.wav",
  A7: "A7.wav",
  C8: "C8.wav",
};

type SynthPreset = "grand" | "warm" | "bright" | "epiano";
type PedalEvent = { beat: number; down: boolean };

export default function Playback({
  arrangement,
  barBeats,
  totalBars,
  timeline: timelineProp,
  introBars = 0,
  sections,
  segments = [],
  lyrics = [],
  onPositionChange,
  onDeleteArrangement,
  deletingArrangement = false,
}: Props) {
  const [midiTempoMap, setMidiTempoMap] = useState<{ beat: number; bpm: number }[]>([]);
  const baseTimeline = useMemo(() => {
    const tl = timelineFromPayload(timelineProp, {
      totalBars,
      barBeats,
      bpm: arrangement.tempo || 100,
    });
    if (!timelineProp && midiTempoMap.length > 0) {
      return { ...tl, tempo_map: midiTempoMap };
    }
    return tl;
  }, [timelineProp, totalBars, barBeats, arrangement.tempo, midiTempoMap]);

  const controllerRef = useRef<PlaybackController | null>(null);
  if (controllerRef.current === null) controllerRef.current = new PlaybackController();
  const controller = controllerRef.current;
  const playback = useSyncExternalStore(
    controller.subscribe,
    controller.getSnapshot,
    controller.getSnapshot,
  );

  const playing = playback.phase === "playing" || playback.phase === "transitioning";
  const [bpm, setBpm] = useState(arrangement.tempo || 100);
  const [loaded, setLoaded] = useState(false);
  const [audioReady, setAudioReady] = useState(false);
  const [source, setSource] = useState<"wav" | "synth">(arrangement.wav_asset_id ? "wav" : "synth");
  const [synthPreset, setSynthPreset] = useState<SynthPreset>("grand");
  const [samplerReady, setSamplerReady] = useState(false);
  const [samplerError, setSamplerError] = useState<string | null>(null);
  const [ritActive, setRitActive] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [positionBeat, setPositionBeat] = useState(0);

  // User transition controls (Section 11)
  const [segueTiming, setSegueTiming] = useState<TransitionStrategy>("phrase_end");
  const [bridgeMode, setBridgeMode] = useState<"direct" | "bridge">("direct");
  const [bridgeLength, setBridgeLength] = useState<Exclude<BridgeLengthChoice, "direct">>("auto");
  const effectiveBridgeChoice: BridgeLengthChoice =
    bridgeMode === "direct" ? "direct" : bridgeLength;

  const [loopEnabled, setLoopEnabled] = useState(false);
  const [loopStartBar, setLoopStartBar] = useState(1);
  const [loopEndBar, setLoopEndBar] = useState(Math.max(1, totalBars));
  const [jumpBar, setJumpBar] = useState("1");
  const [nextSegmentId, setNextSegmentId] = useState("");
  const [vampActive, setVampActive] = useState(false);
  const [vampPreparing, setVampPreparing] = useState(false);
  const vampActiveRef = useRef(false);
  const vampPayloadRef = useRef<{
    audioBuffer: AudioBuffer | null;
    notes: BridgeNotePayload[];
    durationBeats: number;
  } | null>(null);
  const vampStartTimeRef = useRef(0);
  const vampLoopTimerRef = useRef<number | null>(null);
  const vampExitTimerRef = useRef<number | null>(null);

  const bpmRef = useRef(bpm);
  const ritTimerRef = useRef<number | null>(null);
  const ritRestoreBpmRef = useRef<number | null>(null);

  const timelineForBpm = useCallback(
    (targetBpm: number) =>
      scaleTimeline(baseTimeline, targetBpm / Math.max(1, arrangement.tempo || 100)),
    [baseTimeline, arrangement.tempo],
  );

  const secondsTimeline = useMemo(
    () => (source === "wav" ? baseTimeline : timelineForBpm(bpm)),
    [source, baseTimeline, bpm, timelineForBpm],
  );

  const notesRef = useRef<TrackNoteEvent[]>([]);
  const pedalEventsRef = useRef<PedalEvent[]>([]);
  const synthRef = useRef<Tone.PolySynth | null>(null);
  const bridgeSynthRef = useRef<Tone.PolySynth | null>(null);
  const samplerRef = useRef<Tone.Sampler | null>(null);
  const samplerReverbRef = useRef<Tone.Reverb | null>(null);

  // Web Audio API refs for glitch-free, zero-350ms-overlap WAV & bridge playback
  const audioCtxRef = useRef<AudioContext | null>(null);
  const wavBufferRef = useRef<AudioBuffer | null>(null);
  const wavSourceRef = useRef<AudioBufferSourceNode | null>(null);
  const wavGainRef = useRef<GainNode | null>(null);
  const bridgeSourceRef = useRef<AudioBufferSourceNode | null>(null);
  const bridgeGainRef = useRef<GainNode | null>(null);
  const wavCtxStartRef = useRef(0);
  const wavOffsetSecRef = useRef(0);

  const audioStartRef = useRef(0);
  const baseBeatRef = useRef(0);
  const endBeatRef = useRef(0);
  const frameRef = useRef<number | null>(null);
  const bridgeTimerRef = useRef<number | null>(null);
  const loopRef = useRef({ enabled: loopEnabled, startBar: loopStartBar, endBar: loopEndBar });
  const sourceRef = useRef(source);
  const playingRef = useRef(playing);

  useEffect(() => {
    sourceRef.current = source;
  }, [source]);

  useEffect(() => {
    playingRef.current = playing;
  }, [playing]);

  useEffect(() => {
    loopRef.current = { enabled: loopEnabled, startBar: loopStartBar, endBar: loopEndBar };
  }, [loopEnabled, loopStartBar, loopEndBar]);

  const ensureAudioContext = useCallback(async () => {
    if (audioCtxRef.current === null) {
      const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      audioCtxRef.current = new Ctx();
    }
    if (audioCtxRef.current.state === "suspended") {
      await audioCtxRef.current.resume();
    }
    return audioCtxRef.current;
  }, []);

  const stopWebAudioNodes = useCallback((fadeSec = MICRO_FADE_SEC) => {
    const ctx = audioCtxRef.current;
    const stopNode = (
      nodeRef: { current: AudioBufferSourceNode | null },
      gainRef: { current: GainNode | null },
    ) => {
      const node = nodeRef.current;
      const gain = gainRef.current;
      nodeRef.current = null;
      gainRef.current = null;
      if (!node) return;
      try {
        if (ctx && gain && fadeSec > 0) {
          const now = ctx.currentTime;
          gain.gain.cancelScheduledValues(now);
          gain.gain.setValueAtTime(gain.gain.value, now);
          gain.gain.linearRampToValueAtTime(0, now + fadeSec);
          node.stop(now + fadeSec + 0.005);
        } else {
          node.stop();
        }
      } catch {
        /* node already stopped */
      }
    };
    stopNode(wavSourceRef, wavGainRef);
    stopNode(bridgeSourceRef, bridgeGainRef);
    if (bridgeTimerRef.current !== null) {
      window.clearTimeout(bridgeTimerRef.current);
      bridgeTimerRef.current = null;
    }
    if (vampLoopTimerRef.current !== null) {
      window.clearTimeout(vampLoopTimerRef.current);
      vampLoopTimerRef.current = null;
    }
    if (vampExitTimerRef.current !== null) {
      window.clearTimeout(vampExitTimerRef.current);
      vampExitTimerRef.current = null;
    }
    vampActiveRef.current = false;
    setVampActive(false);
  }, []);

  const stopRitardando = useCallback(() => {
    if (ritTimerRef.current !== null) {
      window.clearInterval(ritTimerRef.current);
      ritTimerRef.current = null;
    }
    setRitActive(false);
  }, []);

  const ensureSampler = useCallback(() => {
    if (samplerRef.current) return samplerRef.current;
    const reverb = new Tone.Reverb({ decay: 1.4, wet: 0.14 }).toDestination();
    samplerReverbRef.current = reverb;
    const sampler = new Tone.Sampler({
      urls: SALAMANDER_SAMPLE_MAP,
      baseUrl: SALAMANDER_BASE_URL,
      release: 1.25,
      volume: -4,
      onload: () => {
        setSamplerReady(true);
        setSamplerError(null);
      },
      onerror: (err) => {
        setSamplerReady(false);
        setSamplerError(err ? String(err) : "真钢采样加载失败，已回退至合成音色");
      },
    }).connect(reverb);
    samplerRef.current = sampler;
    return sampler;
  }, []);

  useEffect(() => {
    ensureSampler();
  }, [ensureSampler]);

  const stopScheduler = useCallback((releaseSampler = true) => {
    if (frameRef.current !== null) {
      cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    }
    const transport = Tone.getTransport();
    transport.stop();
    transport.cancel();
    if (releaseSampler && samplerRef.current) {
      samplerRef.current.releaseAll();
    }
    const synth = synthRef.current;
    synthRef.current = null;
    if (synth) {
      synth.releaseAll();
      synth.dispose();
    }
    const bSynth = bridgeSynthRef.current;
    bridgeSynthRef.current = null;
    if (bSynth) {
      bSynth.releaseAll();
      bSynth.dispose();
    }
  }, []);

  // Reset on arrangement change
  useEffect(() => {
    const initialBpm = arrangement.tempo || 100;
    bpmRef.current = initialBpm;
    ritRestoreBpmRef.current = null;
    stopRitardando();
    setBpm(initialBpm);
    setLoopEndBar(Math.max(1, totalBars));
    setLoopStartBar(1);
    setLoopEnabled(false);
    setPositionBeat(0);
    setSource(arrangement.wav_asset_id ? "wav" : "synth");
    setAudioReady(false);
    setNextSegmentId("");
    wavBufferRef.current = null;
    stopWebAudioNodes(0);
    stopScheduler();
    controller.reset();
  }, [arrangement.id, arrangement.tempo, arrangement.wav_asset_id, totalBars, controller, stopRitardando, stopScheduler, stopWebAudioNodes]);

  // Load MIDI with full track/hand/role metadata and full TempoMap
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
        const events: TrackNoteEvent[] = [];
        const pedals: PedalEvent[] = [];
        midi.tracks.forEach((track, trackIndex) => {
          const trackName = track.name || "";
          const isLeft =
            trackName.toLowerCase().includes("left") ||
            track.channel === 1 ||
            trackIndex === 1;
          const hand: "right" | "left" = isLeft ? "left" : "right";
          track.notes.forEach((note) => {
            events.push({
              midi: note.midi,
              beat: note.ticks / ppq,
              beats: Math.max(note.durationTicks / ppq, 0.05),
              velocity: note.velocity,
              trackIndex,
              trackName,
              channel: track.channel,
              hand,
              role: isLeft ? "accompaniment" : "unknown",
              source: "midi",
            });
          });
          const cc64 = track.controlChanges[64];
          if (Array.isArray(cc64)) {
            cc64.forEach((cc) => {
              pedals.push({ beat: cc.ticks / ppq, down: cc.value >= 0.5 });
            });
          }
        });
        events.sort((a, b) => a.beat - b.beat);
        pedals.sort((a, b) => a.beat - b.beat);
        notesRef.current = events;
        pedalEventsRef.current = pedals;

        const tempos = midi.header.tempos
          .map((t) => ({ beat: t.ticks / ppq, bpm: t.bpm }))
          .filter((t) => t.bpm > 0);
        if (tempos.length > 0) {
          setMidiTempoMap(tempos);
          // Preserve exact float tempo rather than rounding
          const exactBpm = Number(tempos[0].bpm.toFixed(2));
          bpmRef.current = exactBpm;
          setBpm(exactBpm);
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

  // Load & decode WAV into Web Audio AudioBuffer for sample-accurate scheduling
  useEffect(() => {
    if (!arrangement.wav_asset_id) {
      wavBufferRef.current = null;
      setAudioReady(false);
      return;
    }
    let cancelled = false;
    setAudioReady(false);
    fetch(`/api/v1/arrangements/${arrangement.id}/audio`)
      .then((res) => {
        if (!res.ok) throw new Error(`WAV 下载失败（${res.status}）`);
        return res.arrayBuffer();
      })
      .then(async (arr) => {
        const ctx = await ensureAudioContext();
        const decoded = await ctx.decodeAudioData(arr);
        if (cancelled) return;
        wavBufferRef.current = decoded;
        setAudioReady(true);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setLoadError(cause instanceof Error ? cause.message : "WAV 解码失败");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [arrangement.id, arrangement.wav_asset_id, ensureAudioContext]);

  const barToBeat = useCallback(
    (bar: number) => timelineBarToBeat(baseTimeline, bar),
    [baseTimeline],
  );

  const segmentOffsetBeats =
    introBars > 0 && introBars < baseTimeline.bars.length
      ? baseTimeline.bars[introBars].start_beat
      : introBars > 0
        ? baseTimeline.total_beats
        : 0;

  // Fallback OCR lyric sentence end when backend LyricAlignment is absent
  const ocrLyricEnd = useCallback(
    (fromBeat: number): number | null => {
      if (lyrics.length === 0) return null;
      const primaryLine = Math.min(...lyrics.map((item) => item.line ?? 0));
      const primaryLyrics = lyrics.filter((item) => (item.line ?? 0) === primaryLine);
      if (primaryLyrics.length === 0) return null;
      const spans = arrangement.score.melody_spans ?? [];
      const endBeats: { startBeat: number; endBeat: number }[] = [];
      let buffer = "";
      let startBar = primaryLyrics[0].bar;
      for (const line of primaryLyrics) {
        const parts = String(line.text).split(/(?<=[，,。.！!？?；;：:])/);
        for (const part of parts) {
          if (!part) continue;
          if (!buffer) startBar = line.bar;
          buffer += part;
          if (/[，,。.！!？?；;：:]\s*$/.test(part)) {
            const endBar = line.bar + introBars;
            const barStart = barToBeat(endBar);
            const barEnd =
              endBar < baseTimeline.bars.length
                ? baseTimeline.bars[endBar].start_beat
                : barStart + barBeats;
            // Only use right-hand melody spans/notes, never left-hand accompaniment
            let latest = 0;
            for (const s of spans) {
              if (s.start_beat < barEnd - 1e-6 && s.end_beat > barStart + 1e-6) {
                latest = Math.max(latest, s.end_beat);
              }
            }
            if (latest <= barStart + 1e-6) {
              for (const n of notesRef.current) {
                if (n.hand === "left") continue;
                if (n.beat < barEnd - 1e-6 && n.beat + n.beats > barStart + 1e-6) {
                  latest = Math.max(latest, n.beat + n.beats);
                }
              }
            }
            endBeats.push({
              startBeat: barToBeat(startBar + introBars),
              endBeat: latest > barStart + 1e-6 ? latest : barEnd,
            });
            buffer = "";
          }
        }
      }
      // Do not emit an unpunctuated catch-all to the very end of the song;
      // fall back to arrangementPhrases / melody_rest / measure_end instead.
      const current = endBeats
        .filter((item) => fromBeat >= item.startBeat - 1e-6 && fromBeat <= item.endBeat + 1e-6)
        .sort((a, b) => a.endBeat - b.endBeat)[0];
      if (!current) return null;
      const maxHorizonBeats = Math.max(4, barBeats * 4);
      if (current.endBeat - fromBeat > maxHorizonBeats) return null;
      return current.endBeat;
    },
    [arrangement.score.melody_spans, barBeats, barToBeat, baseTimeline.bars, introBars, lyrics],
  );

  const currentBeat = useCallback(() => {
    if (!playingRef.current) return positionBeat;
    if (sourceRef.current === "wav") {
      const ctx = audioCtxRef.current;
      if (!ctx || !wavSourceRef.current) return positionBeat;
      const elapsedSec = Math.max(0, ctx.currentTime - wavCtxStartRef.current);
      return secondsToBeat(baseTimeline, wavOffsetSecRef.current + elapsedSec);
    }
    const activeTimeline = timelineForBpm(bpmRef.current);
    const seconds = Math.max(0, Tone.now() - audioStartRef.current);
    const startSeconds = beatToSeconds(activeTimeline, baseBeatRef.current);
    return secondsToBeat(activeTimeline, startSeconds + seconds);
  }, [positionBeat, timelineForBpm, baseTimeline]);

  const startWavFromRef = useRef<(startBeat: number, onStarted?: () => void) => void>(() => {});
  const scheduleSynthFromRef = useRef<(startBeat: number, onStarted?: () => void) => void>(() => {});

  const enterTargetNow = useCallback(
    (cue: SegueCue) => {
      if (!controller.isCurrentGeneration(cue.generationId)) return;
      const targetBeat = cue.targetBeat;
      const startBar = cue.segment.start_bar + introBars;
      const endBar = cue.segment.end_bar + introBars;
      // Update loop range ONLY after actually entering the target segment
      setLoopStartBar(startBar);
      setLoopEndBar(endBar);
      loopRef.current = { enabled: loopRef.current.enabled, startBar, endBar };

      controller.beginTransition(cue);
      if (sourceRef.current === "wav") {
        startWavFromRef.current(targetBeat, () => controller.completeTransition(cue.segment.name));
      } else {
        scheduleSynthFromRef.current(targetBeat, () => controller.completeTransition(cue.segment.name));
      }
    },
    [controller, introBars],
  );

  const executeBridgeThenTarget = useCallback(
    (cue: SegueCue) => {
      if (!controller.isCurrentGeneration(cue.generationId)) return;
      controller.beginBridge();

      if (sourceRef.current === "wav") {
        // Stop old WAV cleanly with 15ms micro-fade (no 350ms content overlap)
        stopWebAudioNodes(MICRO_FADE_SEC);
        const ctx = audioCtxRef.current;
        if (ctx && cue.bridgeAudioBuffer) {
          const src = ctx.createBufferSource();
          const gain = ctx.createGain();
          src.buffer = cue.bridgeAudioBuffer;
          gain.gain.setValueAtTime(0, ctx.currentTime);
          gain.gain.linearRampToValueAtTime(1, ctx.currentTime + MICRO_FADE_SEC);
          src.connect(gain);
          gain.connect(ctx.destination);
          bridgeSourceRef.current = src;
          bridgeGainRef.current = gain;
          src.onended = () => {
            if (bridgeSourceRef.current === src) {
              bridgeSourceRef.current = null;
              bridgeGainRef.current = null;
            }
            if (controller.isCurrentGeneration(cue.generationId)) {
              enterTargetNow(cue);
            }
          };
          src.start(ctx.currentTime + MICRO_FADE_SEC);
          return;
        }
      }

      // MIDI synth bridge (or WAV fallback if bridge WAV failed to render)
      const bridgeNotes: BridgeNotePayload[] = cue.bridgeNotes ?? [];
      if (bridgeNotes.length > 0 && cue.bridgeDurationBeats && cue.bridgeDurationBeats > 0) {
        stopScheduler();
        const bSynth = new Tone.PolySynth(Tone.FMSynth).toDestination();
        bSynth.volume.value = -12;
        bridgeSynthRef.current = bSynth;
        const start = Tone.now() + 0.02;
        const durSec = beatToSeconds(secondsTimeline, cue.bridgeDurationBeats);
        bridgeNotes.forEach((note) => {
          const nStart = beatToSeconds(secondsTimeline, note.beat);
          const nEnd = beatToSeconds(secondsTimeline, note.beat + note.beats);
          bSynth.triggerAttackRelease(
            Tone.Frequency(note.midi, "midi").toFrequency(),
            Math.max(0.06, nEnd - nStart),
            start + nStart,
            Math.min(1, Math.max(0.08, note.velocity)),
          );
        });
        bridgeTimerRef.current = window.setTimeout(() => {
          bridgeTimerRef.current = null;
          if (controller.isCurrentGeneration(cue.generationId)) {
            enterTargetNow(cue);
          }
        }, Math.max(50, durSec * 1000));
        return;
      }

      // Safe fallback: direct entry
      enterTargetNow(cue);
    },
    [controller, enterTargetNow, secondsTimeline, stopScheduler, stopWebAudioNodes],
  );

  const launchCue = useCallback(
    (cue: SegueCue) => {
      if (!controller.isCurrentGeneration(cue.generationId)) return;
      if (cue.plan?.bridge_enabled && (cue.bridgeAudioBuffer || (cue.bridgeNotes?.length ?? 0) > 0)) {
        executeBridgeThenTarget(cue);
      } else {
        enterTargetNow(cue);
      }
    },
    [controller, enterTargetNow, executeBridgeThenTarget],
  );

  const startWavFrom = useCallback(
    (startBeat: number, onStarted?: () => void) => {
      const ctx = audioCtxRef.current;
      const buffer = wavBufferRef.current;
      if (!ctx || !buffer) {
        controller.fail("WAV 音频尚未解码就绪");
        return;
      }
      if (frameRef.current !== null) {
        cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
      stopWebAudioNodes(MICRO_FADE_SEC);

      const fromBeat = Math.max(0, Math.min(startBeat, baseTimeline.total_beats));
      const offsetSec = Math.max(0, Math.min(beatToSeconds(baseTimeline, fromBeat), buffer.duration));
      const src = ctx.createBufferSource();
      const gain = ctx.createGain();
      src.buffer = buffer;
      const now = ctx.currentTime;
      gain.gain.setValueAtTime(0, now);
      gain.gain.linearRampToValueAtTime(1, now + MICRO_FADE_SEC);
      src.connect(gain);
      gain.connect(ctx.destination);
      src.start(now, offsetSec);

      wavSourceRef.current = src;
      wavGainRef.current = gain;
      wavCtxStartRef.current = now;
      wavOffsetSecRef.current = offsetSec;
      setPositionBeat(fromBeat);
      controller.play();
      onStarted?.();

      const tick = () => {
        if (wavSourceRef.current !== src) return;
        const elapsed = Math.max(0, ctx.currentTime - wavCtxStartRef.current);
        const beat = secondsToBeat(baseTimeline, wavOffsetSecRef.current + elapsed);
        setPositionBeat(Math.min(beat, baseTimeline.total_beats));

        const queued = controller.peekCue();
        if (queued && beat >= queued.atBeat - 1e-4) {
          controller.takeCue();
          launchCue(queued);
          return;
        }

        const loop = loopRef.current;
        if (loop.enabled) {
          const startLoopBeat = barToBeat(loop.startBar);
          const endLoopBeat = barToBeat(loop.endBar + 1);
          if (beat >= endLoopBeat - 1e-4) {
            if (queued) {
              controller.takeCue();
              launchCue(queued);
            } else {
              startWavFrom(startLoopBeat);
            }
            return;
          }
        }

        if (wavOffsetSecRef.current + elapsed >= buffer.duration - 0.02 || beat >= baseTimeline.total_beats - 1e-4) {
          if (queued) {
            controller.takeCue();
            launchCue(queued);
          } else if (loop.enabled) {
            startWavFrom(barToBeat(loop.startBar));
          } else {
            stopWebAudioNodes(0);
            controller.completeSong();
            setPositionBeat(0);
          }
          return;
        }
        frameRef.current = requestAnimationFrame(tick);
      };
      frameRef.current = requestAnimationFrame(tick);
    },
    [barToBeat, baseTimeline, controller, launchCue, stopWebAudioNodes],
  );

  const sustainedNoteEnd = useCallback((noteStartBeat: number, noteEndBeat: number): number => {
    const pedals = pedalEventsRef.current;
    if (pedals.length === 0) return noteEndBeat;
    let pedalDown = false;
    let releaseBeat = noteEndBeat;
    for (const ev of pedals) {
      if (ev.beat <= noteEndBeat + 1e-6) {
        pedalDown = ev.down;
      } else if (pedalDown && !ev.down) {
        releaseBeat = Math.min(noteEndBeat + 4.0, ev.beat);
        break;
      }
    }
    if (pedalDown && releaseBeat === noteEndBeat) {
      releaseBeat = Math.min(noteEndBeat + 2.5, noteStartBeat + 4.5);
    }
    return Math.max(noteEndBeat, releaseBeat);
  }, []);

  const scheduleSynthFrom = useCallback(
    (startBeat: number, onStarted?: () => void, overrideBpm?: number, releaseExisting = true) => {
      stopScheduler(releaseExisting);
      const targetBpm = overrideBpm ?? bpmRef.current;
      bpmRef.current = targetBpm;
      const activeTimeline = timelineForBpm(targetBpm);

      const useSampler = synthPreset === "grand" && samplerReady;
      let activeInstrument: Tone.Sampler | Tone.PolySynth;
      if (useSampler) {
        activeInstrument = ensureSampler();
      } else {
        const presetOpts =
          synthPreset === "bright"
            ? { harmonicity: 1.0, modulationIndex: 2.2, oscillator: { type: "triangle" as const }, envelope: { attack: 0.002, decay: 0.75, sustain: 0.06, release: 0.9 } }
            : synthPreset === "epiano"
              ? { harmonicity: 3.0, modulationIndex: 1.2, oscillator: { type: "sine" as const }, envelope: { attack: 0.005, decay: 1.1, sustain: 0.14, release: 1.2 } }
              : { harmonicity: 1.0, modulationIndex: 0.9, oscillator: { type: "sine" as const }, envelope: { attack: 0.004, decay: 1.0, sustain: 0.1, release: 1.15 } };
        const synth = new Tone.PolySynth(Tone.FMSynth, {
          ...presetOpts,
          modulation: { type: "sine" },
          modulationEnvelope: { attack: 0.003, decay: 0.24, sustain: 0.02, release: 0.45 },
        }).toDestination();
        synth.volume.value = -12;
        synthRef.current = synth;
        activeInstrument = synth;
      }

      const loop = loopRef.current;
      const fromBeat = Math.max(0, startBeat);
      const loopStartBeat = barToBeat(loop.startBar);
      const loopEndBeat = barToBeat(loop.endBar + 1);
      const insideLoop =
        loop.enabled && fromBeat >= loopStartBeat - 1e-6 && fromBeat < loopEndBeat - 1e-6;
      const endBeat = insideLoop ? loopEndBeat : baseTimeline.total_beats;

      const transport = Tone.getTransport();
      const fromSeconds = beatToSeconds(activeTimeline, fromBeat);
      notesRef.current.forEach((note) => {
        if (note.beat < fromBeat - 1e-6 || note.beat >= endBeat - 1e-6) return;
        const noteStart = beatToSeconds(activeTimeline, note.beat);
        const effectiveEndBeat = useSampler
          ? Math.min(endBeat + 2.0, sustainedNoteEnd(note.beat, note.beat + note.beats))
          : note.beat + note.beats;
        const noteEnd = beatToSeconds(activeTimeline, effectiveEndBeat);
        const offsetSec = Math.max(0, noteStart - fromSeconds);
        const durationSec = Math.max((noteEnd - noteStart) * (useSampler ? 0.96 : 0.92), 0.06);
        const freq = Tone.Frequency(note.midi, "midi").toFrequency();
        const vel = Math.min(1, Math.max(0.05, note.velocity));
        transport.schedule((time) => {
          activeInstrument.triggerAttackRelease(freq, durationSec, time, vel);
        }, offsetSec);
      });

      const audioStart = Tone.now() + 0.05;
      transport.start(audioStart, 0);

      audioStartRef.current = audioStart;
      baseBeatRef.current = fromBeat;
      endBeatRef.current = endBeat;
      setPositionBeat(fromBeat);
      controller.play();
      onStarted?.();

      const tick = () => {
        const liveTimeline = timelineForBpm(bpmRef.current);
        const seconds = Math.max(0, Tone.now() - audioStartRef.current);
        const startSeconds = beatToSeconds(liveTimeline, baseBeatRef.current);
        const beat = secondsToBeat(liveTimeline, startSeconds + seconds);
        setPositionBeat(Math.min(beat, endBeatRef.current));
        const queued = controller.peekCue();
        if (queued && beat >= queued.atBeat - 1e-6) {
          controller.takeCue();
          launchCue(queued);
          return;
        }
        if (beat >= endBeatRef.current) {
          if (queued) {
            controller.takeCue();
            launchCue(queued);
          } else if (loopRef.current.enabled) {
            scheduleSynthFrom(barToBeat(loopRef.current.startBar));
          } else {
            stopRitardando();
            stopScheduler();
            controller.completeSong();
            setPositionBeat(0);
          }
          return;
        }
        frameRef.current = requestAnimationFrame(tick);
      };
      frameRef.current = requestAnimationFrame(tick);
    },
    [barToBeat, baseTimeline.total_beats, controller, ensureSampler, launchCue, samplerReady, stopRitardando, stopScheduler, sustainedNoteEnd, synthPreset, timelineForBpm],
  );

  useEffect(() => {
    startWavFromRef.current = startWavFrom;
  }, [startWavFrom]);

  useEffect(() => {
    scheduleSynthFromRef.current = scheduleSynthFrom;
  }, [scheduleSynthFrom]);

  const stop = useCallback(
    (reset = true) => {
      controller.stop();
      if (sourceRef.current === "wav") {
        if (frameRef.current !== null) {
          cancelAnimationFrame(frameRef.current);
          frameRef.current = null;
        }
        stopWebAudioNodes(MICRO_FADE_SEC);
        if (reset) setPositionBeat(0);
        return;
      }
      stopScheduler();
      if (reset) setPositionBeat(0);
    },
    [controller, stopScheduler, stopWebAudioNodes],
  );

  const requestSegue = useCallback(
    async (segment: PlaybackSegment) => {
      const targetBeat = segment.start_beat + segmentOffsetBeats;
      if (!playingRef.current) {
        controller.clearCue();
        setPositionBeat(targetBeat);
        return;
      }

      const requestId = `req-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      const generationId = controller.beginRequest(requestId);
      const fromBeat = currentBeat();
      controller.setPlanning(generationId);

      // Immediate local deterministic plan so playback never blocks on network
      const localPlan = planTransition({
        requestId,
        sourceSegmentId: controller.getSnapshot().activeSegmentName ?? "current",
        targetSegmentId: segment.name,
        strategy: segueTiming,
        bridgeChoice: effectiveBridgeChoice,
        fromBeat,
        targetBeat,
        targetOffsetBeats: Math.max(0, segment.start_offset_beats),
        timeline: baseTimeline,
        melodySpans: arrangement.score.melody_spans,
        notes: notesRef.current,
        lyricAlignments: arrangement.score.lyric_alignments,
        phraseBoundaries: arrangement.score.phrase_boundaries,
        arrangementPhrases: arrangement.score.global_plan?.phrases,
        lyricPhraseEndBeat: ocrLyricEnd(fromBeat),
      });

      const initialCue: SegueCue = {
        requestId,
        generationId,
        segment,
        atBeat: localPlan.source_stop_beat,
        targetBeat,
        plan: localPlan,
        bridgeStatus: effectiveBridgeChoice === "direct" ? "none" : "preparing",
      };

      if (effectiveBridgeChoice === "direct") {
        controller.setCue(initialCue);
        setNextSegmentId("");
        return;
      }

      // Pre-generate & pre-buffer bridge during source tail
      controller.setPreparingBridge(generationId, initialCue);
      setNextSegmentId("");

      try {
        const res = await createTransitionPlan(arrangement.song_id, {
          request_id: requestId,
          source_segment_id: initialCue.plan?.source_segment_id ?? "current",
          target_segment: {
            name: segment.name,
            start_bar: segment.start_bar,
            end_bar: segment.end_bar,
            start_offset_beats: segment.start_offset_beats,
            transition_bars: segment.transition_bars,
          },
          requested_at_beat: fromBeat,
          strategy: segueTiming,
          bridge_choice: effectiveBridgeChoice,
          intro_offset_beats: segmentOffsetBeats,
          render_bridge: sourceRef.current === "wav",
        });

        if (!controller.isCurrentGeneration(generationId)) return;

        let bridgeBuffer: AudioBuffer | null = null;
        if (sourceRef.current === "wav" && res.bridge_audio_url) {
          try {
            const ctx = await ensureAudioContext();
            const audioRes = await fetch(res.bridge_audio_url);
            if (audioRes.ok) {
              bridgeBuffer = await ctx.decodeAudioData(await audioRes.arrayBuffer());
            }
          } catch {
            bridgeBuffer = null;
          }
        }
        if (!controller.isCurrentGeneration(generationId)) return;

        const bridgeDurationBeats = res.bridge_timeline?.total_beats ?? 0;
        const hasBridge = Boolean(bridgeBuffer || res.bridge_notes.length > 0);
        controller.updateCueBridge(generationId, {
          bridgeStatus: hasBridge ? "ready" : "fallback",
          bridgeNotes: res.bridge_notes,
          bridgeAudioBuffer: bridgeBuffer,
          bridgeDurationBeats,
        });
      } catch {
        if (!controller.isCurrentGeneration(generationId)) return;
        controller.updateCueBridge(generationId, {
          bridgeStatus: "fallback",
        });
      }
    },
    [
      arrangement.score.lyric_alignments,
      arrangement.score.melody_spans,
      arrangement.score.phrase_boundaries,
      arrangement.song_id,
      baseTimeline,
      controller,
      currentBeat,
      effectiveBridgeChoice,
      ensureAudioContext,
      ocrLyricEnd,
      segmentOffsetBeats,
      segueTiming,
    ],
  );

  // Re-plan pending cue if user changes strategy mid-playback
  useEffect(() => {
    const cue = controller.peekCue();
    if (!cue || !playing) return;
    void requestSegue(cue.segment);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [segueTiming, bridgeMode, bridgeLength]);

  const togglePlay = async () => {
    if (source === "wav") {
      if (!audioReady) return;
      await ensureAudioContext();
      if (playing) {
        const beat = currentBeat();
        if (frameRef.current !== null) {
          cancelAnimationFrame(frameRef.current);
          frameRef.current = null;
        }
        stopWebAudioNodes(MICRO_FADE_SEC);
        controller.pause();
        setPositionBeat(beat);
        return;
      }
      startWavFrom(positionBeat);
      return;
    }
    if (!loaded) return;
    if (playing) {
      const beat = currentBeat();
      stopScheduler();
      controller.pause();
      setPositionBeat(beat);
      return;
    }
    await Tone.start();
    scheduleSynthFrom(positionBeat);
  };

  const seekToBar = (bar: number) => {
    controller.clearCue();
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
    if (playing) {
      if (source === "wav") startWavFrom(beat);
      else scheduleSynthFrom(beat);
    } else {
      setPositionBeat(beat);
    }
  };

  const startVampLoopAudio = useCallback(
    (vamp: { audioBuffer: AudioBuffer | null; notes: BridgeNotePayload[]; durationBeats: number }) => {
      vampPayloadRef.current = vamp;
      vampActiveRef.current = true;
      setVampActive(true);
      setVampPreparing(false);
      controller.beginBridge();

      if (sourceRef.current === "wav" && vamp.audioBuffer) {
        stopWebAudioNodes(MICRO_FADE_SEC);
        vampActiveRef.current = true;
        setVampActive(true);
        const ctx = audioCtxRef.current;
        if (ctx) {
          const src = ctx.createBufferSource();
          const gain = ctx.createGain();
          src.buffer = vamp.audioBuffer;
          src.loop = true;
          gain.gain.setValueAtTime(0, ctx.currentTime);
          gain.gain.linearRampToValueAtTime(1, ctx.currentTime + MICRO_FADE_SEC);
          src.connect(gain);
          gain.connect(ctx.destination);
          bridgeSourceRef.current = src;
          bridgeGainRef.current = gain;
          vampStartTimeRef.current = ctx.currentTime + MICRO_FADE_SEC;
          src.start(vampStartTimeRef.current);
          return;
        }
      }

      if (vamp.notes.length > 0 && vamp.durationBeats > 0) {
        stopScheduler();
        if (vampLoopTimerRef.current !== null) {
          window.clearTimeout(vampLoopTimerRef.current);
          vampLoopTimerRef.current = null;
        }
        const bSynth = new Tone.PolySynth(Tone.FMSynth).toDestination();
        bSynth.volume.value = -12;
        bridgeSynthRef.current = bSynth;
        const durSec = Math.max(0.5, beatToSeconds(secondsTimeline, vamp.durationBeats));
        const schedulePass = () => {
          if (!vampActiveRef.current || bridgeSynthRef.current !== bSynth) return;
          const start = Tone.now() + 0.02;
          vampStartTimeRef.current = start;
          vamp.notes.forEach((note) => {
            const nStart = beatToSeconds(secondsTimeline, note.beat);
            const nEnd = beatToSeconds(secondsTimeline, note.beat + note.beats);
            bSynth.triggerAttackRelease(
              Tone.Frequency(note.midi, "midi").toFrequency(),
              Math.max(0.06, nEnd - nStart),
              start + nStart,
              Math.min(1, Math.max(0.08, note.velocity)),
            );
          });
          vampLoopTimerRef.current = window.setTimeout(schedulePass, durSec * 1000);
        };
        schedulePass();
      }
    },
    [controller, secondsTimeline, stopScheduler, stopWebAudioNodes],
  );

  const startInterludeVamp = useCallback(async () => {
    const curBeat = playingRef.current ? currentBeat() : positionBeat;
    const curBar = beatToBar(baseTimeline, Math.min(curBeat, baseTimeline.total_beats)).bar;
    const anchorSeg: PlaybackSegment = segments[0] ?? {
      name: "间奏支撑",
      start_bar: Math.max(1, curBar - introBars),
      end_bar: Math.max(1, curBar - introBars),
      start_offset_beats: 0,
      transition_bars: 0,
      start_beat: curBeat,
      end_beat: curBeat + barBeats,
      play_from_beat: curBeat,
    };

    setVampPreparing(true);
    try {
      const fromBeat = playingRef.current ? currentBeat() : positionBeat;
      const requestId = `vamp-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      const res = await createTransitionPlan(arrangement.song_id, {
        request_id: requestId,
        source_segment_id: controller.getSnapshot().activeSegmentName ?? "current",
        target_segment: {
          name: anchorSeg.name,
          start_bar: anchorSeg.start_bar,
          end_bar: anchorSeg.end_bar,
          start_offset_beats: 0,
          transition_bars: 0,
        },
        requested_at_beat: fromBeat,
        strategy: segueTiming,
        bridge_choice: "4",
        intro_offset_beats: segmentOffsetBeats,
        render_bridge: sourceRef.current === "wav",
      });

      let bridgeBuffer: AudioBuffer | null = null;
      if (sourceRef.current === "wav" && res.bridge_audio_url) {
        const ctx = await ensureAudioContext();
        const audioRes = await fetch(res.bridge_audio_url);
        if (audioRes.ok) {
          bridgeBuffer = await ctx.decodeAudioData(await audioRes.arrayBuffer());
        }
      }
      const durationBeats = res.bridge_timeline?.total_beats ?? barBeats * 4;
      const vampData = {
        audioBuffer: bridgeBuffer,
        notes: res.bridge_notes,
        durationBeats,
      };

      if (!playingRef.current) {
        if (sourceRef.current === "wav") await ensureAudioContext();
        else await Tone.start();
        startVampLoopAudio(vampData);
        return;
      }

      // Wait until current phrase/bar finishes according to segueTiming
      const localPlan = planTransition({
        requestId,
        sourceSegmentId: controller.getSnapshot().activeSegmentName ?? "current",
        targetSegmentId: "串词间奏",
        strategy: segueTiming,
        bridgeChoice: "direct",
        fromBeat: currentBeat(),
        targetBeat: fromBeat,
        targetOffsetBeats: 0,
        timeline: baseTimeline,
        melodySpans: arrangement.score.melody_spans,
        notes: notesRef.current,
        lyricAlignments: arrangement.score.lyric_alignments,
        phraseBoundaries: arrangement.score.phrase_boundaries,
        arrangementPhrases: arrangement.score.global_plan?.phrases,
        lyricPhraseEndBeat: ocrLyricEnd(fromBeat),
      });
      const waitBeats = Math.max(0, localPlan.source_stop_beat - currentBeat());
      const waitMs = Math.max(0, beatToSeconds(secondsTimeline, waitBeats) * 1000);
      if (vampExitTimerRef.current !== null) {
        window.clearTimeout(vampExitTimerRef.current);
      }
      vampExitTimerRef.current = window.setTimeout(() => {
        vampExitTimerRef.current = null;
        startVampLoopAudio(vampData);
      }, waitMs);
    } catch {
      setVampPreparing(false);
    }
  }, [
    arrangement.score.global_plan?.phrases,
    arrangement.score.lyric_alignments,
    arrangement.score.melody_spans,
    arrangement.score.phrase_boundaries,
    arrangement.song_id,
    barBeats,
    baseTimeline,
    controller,
    currentBeat,
    ensureAudioContext,
    introBars,
    ocrLyricEnd,
    positionBeat,
    secondsTimeline,
    segmentOffsetBeats,
    segments,
    segueTiming,
    startVampLoopAudio,
  ]);

  const exitVampToSegment = useCallback(
    (segment: PlaybackSegment) => {
      const targetBeat = segment.start_beat + segmentOffsetBeats;
      const pickup = Math.max(0, segment.start_offset_beats);
      const vampDurBeats = Math.max(barBeats, vampPayloadRef.current?.durationBeats ?? barBeats * 4);
      const secPerBeat = Math.max(0.1, beatToSeconds(secondsTimeline, 1));
      const nowSec = sourceRef.current === "wav" ? audioCtxRef.current?.currentTime ?? 0 : Tone.now();
      const elapsedBeats = Math.max(0, (nowSec - vampStartTimeRef.current) / secPerBeat) % vampDurBeats;
      const barInVamp = Math.floor(elapsedBeats / barBeats);
      const barStartInVamp = barInVamp * barBeats;
      let waitBeats = 0;

      if (segueTiming === "immediate" && pickup <= 1e-6) {
        waitBeats = 0;
      } else {
        const candidate = barStartInVamp + pickup;
        if (candidate >= elapsedBeats + 0.12 && candidate < barStartInVamp + barBeats - 1e-6) {
          waitBeats = candidate - elapsedBeats;
        } else {
          waitBeats = barStartInVamp + barBeats + pickup - elapsedBeats;
        }
      }

      const waitMs = Math.max(0, waitBeats * secPerBeat * 1000);
      if (vampExitTimerRef.current !== null) {
        window.clearTimeout(vampExitTimerRef.current);
      }
      vampExitTimerRef.current = window.setTimeout(() => {
        vampExitTimerRef.current = null;
        vampActiveRef.current = false;
        setVampActive(false);
        if (vampLoopTimerRef.current !== null) {
          window.clearTimeout(vampLoopTimerRef.current);
          vampLoopTimerRef.current = null;
        }
        const requestId = `vamp-exit-${Date.now()}`;
        const generationId = controller.beginRequest(requestId);
        const startBar = segment.start_bar + introBars;
        const endBar = segment.end_bar + introBars;
        setLoopStartBar(startBar);
        setLoopEndBar(endBar);
        loopRef.current = { enabled: loopRef.current.enabled, startBar, endBar };
        controller.beginTransition({
          requestId,
          generationId,
          segment,
          atBeat: targetBeat,
          targetBeat,
          bridgeStatus: "none",
        });
        if (sourceRef.current === "wav") {
          startWavFromRef.current(targetBeat, () => controller.completeTransition(segment.name));
        } else {
          scheduleSynthFromRef.current(targetBeat, () => controller.completeTransition(segment.name));
        }
      }, waitMs);
    },
    [barBeats, controller, introBars, secondsTimeline, segmentOffsetBeats, segueTiming],
  );

  const playSegment = (segment: PlaybackSegment) => {
    if (vampActiveRef.current) {
      exitVampToSegment(segment);
      return;
    }
    if (playing) {
      const currentCue = controller.peekCue();
      if (
        currentCue &&
        currentCue.segment.name === segment.name &&
        currentCue.segment.start_bar === segment.start_bar
      ) {
        const taken = controller.takeCue();
        if (taken) launchCue(taken);
        return;
      }
      void requestSegue(segment);
      return;
    }
    controller.clearCue();
    const leadInBar = Math.max(1, segment.start_bar + introBars - segment.transition_bars);
    const endBar = segment.end_bar + introBars;
    const targetBeat = segment.play_from_beat + segmentOffsetBeats;
    setLoopStartBar(leadInBar);
    setLoopEndBar(endBar);
    loopRef.current = { enabled: loopEnabled, startBar: leadInBar, endBar };
    setPositionBeat(targetBeat);
  };

  const queueSegment = () => {
    const segment = segments[Number(nextSegmentId)];
    if (!segment) return;
    if (vampActiveRef.current) {
      exitVampToSegment(segment);
      setNextSegmentId("");
      return;
    }
    void requestSegue(segment);
  };

  const applyTempo = useCallback(
    (value: number) => {
      if (sourceRef.current === "wav") return;
      const next = Math.min(220, Math.max(30, Math.round(value * 10) / 10));
      const beat = currentBeat();
      bpmRef.current = next;
      setBpm(next);
      if (playingRef.current) {
        scheduleSynthFrom(beat, undefined, next, false);
      }
    },
    [currentBeat, scheduleSynthFrom],
  );

  const changeTempo = (value: number) => {
    stopRitardando();
    ritRestoreBpmRef.current = null;
    applyTempo(value);
  };

  const nudgeTempo = (factor: number) => {
    stopRitardando();
    ritRestoreBpmRef.current = null;
    applyTempo(bpmRef.current * factor);
  };

  const resetTempo = () => {
    stopRitardando();
    ritRestoreBpmRef.current = null;
    const baseBpm = midiTempoMap[0]?.bpm ?? arrangement.tempo ?? 100;
    applyTempo(Number(baseBpm.toFixed(1)));
  };

  const toggleRitardando = () => {
    if (sourceRef.current === "wav") return;
    if (ritActive) {
      stopRitardando();
      if (ritRestoreBpmRef.current !== null) {
        const restore = ritRestoreBpmRef.current;
        ritRestoreBpmRef.current = null;
        applyTempo(restore);
      }
      return;
    }
    const startBpm = bpmRef.current;
    ritRestoreBpmRef.current = startBpm;
    const floorBpm = Math.max(40, Math.round(startBpm * 0.72));
    setRitActive(true);
    ritTimerRef.current = window.setInterval(() => {
      const next = Math.max(floorBpm, Math.round(bpmRef.current * 0.96 * 10) / 10);
      applyTempo(next);
      if (next <= floorBpm + 0.2) {
        stopRitardando();
      }
    }, 240);
  };

  const switchSource = async (next: "wav" | "synth") => {
    if (next === source) return;
    const beat = currentBeat();
    const wasPlaying = playing;
    const preservedCue = controller.peekCue();
    stopRitardando();
    if (source === "wav") {
      if (frameRef.current !== null) {
        cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
      stopWebAudioNodes(MICRO_FADE_SEC);
    } else {
      stopScheduler();
    }
    setSource(next);
    sourceRef.current = next;
    setPositionBeat(beat);
    if (wasPlaying) {
      if (next === "wav") {
        await ensureAudioContext();
        startWavFrom(beat);
      } else {
        await Tone.start();
        scheduleSynthFrom(beat);
      }
      if (preservedCue) {
        controller.setCue(preservedCue);
      }
    }
  };

  useEffect(
    () => () => {
      stopRitardando();
      stopScheduler();
      stopWebAudioNodes(0);
      samplerRef.current?.dispose();
      samplerRef.current = null;
      samplerReverbRef.current?.dispose();
      samplerReverbRef.current = null;
    },
    [stopRitardando, stopScheduler, stopWebAudioNodes],
  );

  const barPosition = useMemo(
    () => beatToBar(baseTimeline, Math.min(positionBeat, baseTimeline.total_beats)),
    [positionBeat, baseTimeline],
  );
  const bar = barPosition.bar;
  const beatInBar = (barPosition.beatInBar + 1).toFixed(1);
  const cue = playback.cue;

  useEffect(() => {
    onPositionChange?.({
      arrangementBar: barPosition.bar,
      beatInBar: barPosition.beatInBar,
      playing,
    });
  }, [barPosition.bar, barPosition.beatInBar, playing, onPositionChange]);

  return (
    <section className="panel playback">
      <div className="panel-title">
        <h2>播放与导出</h2>
        <span className="muted">
          {source === "wav"
            ? "Web Audio 精确调度 WAV（固定速度，高保真）"
            : synthPreset === "grand" && samplerReady
              ? "Salamander 真钢采样 + 踏板还原，支持实时变速与渐慢"
              : "Tone.js 实时合成，支持实时变速与精确接段"}
        </span>
      </div>
      {loadError && (
        <div className="banner error">{loadError}</div>
      )}
      {source === "synth" && samplerError && (
        <div className="banner error">{samplerError}</div>
      )}
      <div className="preview-source">
        <button
          className={source === "wav" ? "active" : ""}
          disabled={!arrangement.wav_asset_id}
          onClick={() => void switchSource("wav")}
        >
          WAV 原声（固定速度）
        </button>
        <button
          className={source === "synth" ? "active" : ""}
          onClick={() => void switchSource("synth")}
        >
          真钢采样（可实时变速）
        </button>
        {source === "synth" && (
          <label style={{ marginLeft: 8 }}>
            音色
            <select
              value={synthPreset}
              onChange={(event) => {
                const next = event.target.value as SynthPreset;
                setSynthPreset(next);
              }}
            >
              <option value="grand">
                {samplerReady ? "Salamander 真钢采样（推荐）" : "Salamander 真钢采样（加载中…）"}
              </option>
              <option value="warm">温暖 FM 钢琴</option>
              <option value="bright">明亮 FM 钢琴</option>
              <option value="epiano">柔和电钢</option>
            </select>
          </label>
        )}
      </div>
      <div className="playback-bar">
        <button
          className="primary"
          onClick={() => void togglePlay()}
          disabled={source === "wav" ? !audioReady : !loaded}
        >
          {playing ? "暂停" : "播放"}
        </button>
        <button onClick={() => stop()} disabled={!loaded && !audioReady}>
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
            value={Math.round(bpm)}
            disabled={source === "wav"}
            onChange={(event) => changeTempo(Number(event.target.value))}
          />
          <span className="bpm">{Math.round(bpm)} BPM</span>
        </label>
        {source === "synth" && (
          <div className="tempo-quick-controls" style={{ display: "inline-flex", gap: 4, alignItems: "center", flexWrap: "wrap" }}>
            <button type="button" onClick={() => nudgeTempo(0.9)} title="放慢 10%">-10%</button>
            <button type="button" onClick={() => nudgeTempo(0.95)} title="放慢 5%">-5%</button>
            <button type="button" onClick={resetTempo} title="恢复乐谱原速">原速</button>
            <button type="button" onClick={() => nudgeTempo(1.05)} title="加快 5%（如第二遍提速）">+5%</button>
            <button type="button" onClick={() => nudgeTempo(1.1)} title="加快 10%">+10%</button>
            <button
              type="button"
              className={ritActive ? "active" : ""}
              onClick={toggleRitardando}
              title="平滑渐慢（Ritardando），适合最后一句突出情感；再点恢复原速"
            >
              {ritActive ? "渐慢中（点此恢复）" : "尾句渐慢"}
            </button>
          </div>
        )}
        <label className="checkbox">
          <input
            type="checkbox"
            checked={loopEnabled}
            onChange={(event) => setLoopEnabled(event.target.checked)}
          />
          循环
        </label>
        <label>
          接段时机
          <select
            value={segueTiming}
            onChange={(event) => setSegueTiming(event.target.value as TransitionStrategy)}
          >
            <option value="phrase_end">尾句结束后</option>
            <option value="immediate">尽快接入</option>
          </select>
        </label>
        <label>
          过渡方式
          <select
            value={bridgeMode}
            onChange={(event) => setBridgeMode(event.target.value as "direct" | "bridge")}
          >
            <option value="direct">直接衔接</option>
            <option value="bridge">自动插入间奏</option>
          </select>
        </label>
        {bridgeMode === "bridge" && (
          <label>
            间奏长度
            <select
              value={bridgeLength}
              onChange={(event) =>
                setBridgeLength(event.target.value as Exclude<BridgeLengthChoice, "direct">)
              }
            >
              <option value="auto">自动</option>
              <option value="1">1 小节</option>
              <option value="2">2 小节</option>
              <option value="4">4 小节</option>
            </select>
          </label>
        )}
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

      <div className="segue-status-bar">
        <span>
          状态：<b>{STATE_LABEL[playback.state] ?? playback.state}</b>
        </span>
        {playback.activeSegmentName && (
          <span>当前段落：{playback.activeSegmentName}</span>
        )}
        {cue && (() => {
          const cuePos = beatToBar(baseTimeline, Math.min(cue.atBeat, baseTimeline.total_beats));
          return (
            <>
              <span>
                待接目标：<b>{cue.segment.name}</b>
              </span>
              <span>
                预计第 {cuePos.bar} 小节第 {(cuePos.beatInBar + 1).toFixed(1)} 拍切换（再点一次立即切换）
              </span>
              <span>
                {cue.segment.start_offset_beats > 0
                  ? `弱起 +${cue.segment.start_offset_beats} 拍`
                  : "正拍进入"}
              </span>
              <span>间奏：{BRIDGE_STATUS_LABEL[cue.bridgeStatus]}</span>
              {cue.plan?.degraded_reason && (
                <span className="muted">（{cue.plan.degraded_reason}）</span>
              )}
              <button className="link" onClick={() => controller.cancelCue()}>
                取消待接段
              </button>
            </>
          );
        })()}
        {playback.error && <span className="error-text">{playback.error}</span>}
      </div>

      {segments.length > 0 && (
        <div className="playback-segments">
          {segments.map((segment, index) => (
            <button
              key={`${segment.name}-${segment.start_bar}-${index}`}
              onClick={() => playSegment(segment)}
              title={`谱面第 ${segment.start_bar} 小节${segment.start_offset_beats ? `第 ${segment.start_offset_beats} 拍弱起` : "强拍"}`}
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
          </label>
          <button
            className={vampActive ? "active" : ""}
            disabled={vampPreparing}
            onClick={() => {
              if (vampActive) {
                stop(false);
              } else {
                void startInterludeVamp();
              }
            }}
            title="等待当前乐句结束进入 4 小节钢琴间奏循环以支撑串词；串词结束后点击任意段落即可按弱起/正拍规则自然切入"
          >
            {vampPreparing
              ? "准备串词间奏…"
              : vampActive
                ? "串词间奏循环中（点段落切入 / 点此停止）"
                : "进入串词间奏（循环支撑）"}
          </button>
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
        {onDeleteArrangement && (
          <button
            type="button"
            className="link danger"
            disabled={deletingArrangement}
            onClick={() => {
              stop(true);
              onDeleteArrangement();
            }}
          >
            {deletingArrangement ? "删除中…" : "删除此音频"}
          </button>
        )}
        <span className="muted">
          伴奏 {arrangement.id} · {arrangement.status} · {arrangement.score.total_bars} 小节
        </span>
      </div>
      <p className="hint">
        原则：结束当前音乐 →（可选）完成钢琴间奏过渡 → 准确进入目标弱起或正拍，不发生两个完整音乐位置的非预期重叠。
      </p>
    </section>
  );
}
