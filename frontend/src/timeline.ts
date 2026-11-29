/**
 * Authoritative bar/beat/second conversions for playback.
 *
 * The backend returns a `timeline` DTO. Older arrangements do not have one;
 * `uniformTimeline` is the explicit fallback for those legacy payloads only.
 * Do not reintroduce `(bar - 1) * barBeats` in components.
 */

export type TimelineBar = {
  bar: number;
  start_beat: number;
  duration: number;
  end_beat: number;
  numerator: number;
  denominator: number;
  time_signature: string;
  bar_beats: number;
  is_pickup: boolean;
};

export type TempoMark = { beat: number; bpm: number };

export type TimeSignatureMark = {
  beat: number;
  numerator: number;
  denominator: number;
};

export type Timeline = {
  bars: TimelineBar[];
  tempo_map: TempoMark[];
  time_signature_events: TimeSignatureMark[];
  total_beats: number;
  duration_seconds: number;
  warnings?: string[];
};

const EPS = 1e-6;

export function uniformTimeline(
  totalBars: number,
  barBeats: number,
  bpm: number,
): Timeline {
  const count = Math.max(1, Math.round(totalBars || 1));
  const width = barBeats > 0 ? barBeats : 4;
  const bars: TimelineBar[] = Array.from({ length: count }, (_, index) => ({
    bar: index + 1,
    start_beat: index * width,
    duration: width,
    end_beat: (index + 1) * width,
    numerator: 4,
    denominator: 4,
    time_signature: "4/4",
    bar_beats: width,
    is_pickup: false,
  }));
  const total = count * width;
  const tempo = bpm > 0 ? bpm : 100;
  return {
    bars,
    tempo_map: [{ beat: 0, bpm: tempo }],
    time_signature_events: [{ beat: 0, numerator: 4, denominator: 4 }],
    total_beats: total,
    duration_seconds: (total * 60) / tempo,
  };
}

export function timelineFromPayload(
  raw: unknown,
  fallback: { totalBars: number; barBeats: number; bpm: number },
): Timeline {
  if (raw && typeof raw === "object") {
    const candidate = raw as Partial<Timeline>;
    if (Array.isArray(candidate.bars) && candidate.bars.length > 0) {
      return {
        bars: candidate.bars,
        tempo_map: candidate.tempo_map?.length
          ? candidate.tempo_map
          : [{ beat: 0, bpm: fallback.bpm }],
        time_signature_events: candidate.time_signature_events ?? [],
        total_beats:
          typeof candidate.total_beats === "number"
            ? candidate.total_beats
            : candidate.bars[candidate.bars.length - 1].end_beat,
        duration_seconds:
          typeof candidate.duration_seconds === "number"
            ? candidate.duration_seconds
            : 0,
        warnings: candidate.warnings,
      };
    }
  }
  return uniformTimeline(fallback.totalBars, fallback.barBeats, fallback.bpm);
}

export function barToBeat(
  timeline: Timeline,
  bar: number,
  beatInBar = 0,
): number {
  if (!timeline.bars.length) return 0;
  const index = Math.min(Math.max(Math.round(bar) - 1, 0), timeline.bars.length - 1);
  const position = timeline.bars[index];
  return position.start_beat + Math.max(0, Math.min(beatInBar, position.duration));
}

export function beatToBar(
  timeline: Timeline,
  beat: number,
): { bar: number; beatInBar: number; startBeat: number } {
  if (!timeline.bars.length) return { bar: 1, beatInBar: 0, startBeat: 0 };
  const clamped = Math.max(0, Math.min(beat, timeline.total_beats));
  let low = 0;
  let high = timeline.bars.length - 1;
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if (timeline.bars[mid].start_beat <= clamped + EPS) low = mid;
    else high = mid - 1;
  }
  const position = timeline.bars[low];
  let offset = clamped - position.start_beat;
  if (offset >= position.duration - EPS && low + 1 < timeline.bars.length) {
    return {
      bar: timeline.bars[low + 1].bar,
      beatInBar: 0,
      startBeat: timeline.bars[low + 1].start_beat,
    };
  }
  offset = Math.max(0, Math.min(offset, position.duration));
  return { bar: position.bar, beatInBar: offset, startBeat: position.start_beat };
}

export function beatToSeconds(timeline: Timeline, beat: number): number {
  const marks = timeline.tempo_map.length
    ? timeline.tempo_map
    : [{ beat: 0, bpm: 100 }];
  const target = Math.max(0, beat);
  let seconds = 0;
  let previousBeat = 0;
  let bpm = marks[0].bpm;
  for (const mark of marks) {
    if (mark.beat >= target - EPS) break;
    seconds += ((mark.beat - previousBeat) * 60) / bpm;
    previousBeat = mark.beat;
    bpm = mark.bpm;
  }
  return seconds + ((target - previousBeat) * 60) / bpm;
}

export function secondsToBeat(timeline: Timeline, seconds: number): number {
  const marks = timeline.tempo_map.length
    ? timeline.tempo_map
    : [{ beat: 0, bpm: 100 }];
  let remaining = Math.max(0, seconds);
  let previousBeat = 0;
  let bpm = marks[0].bpm;
  for (let index = 1; index < marks.length; index += 1) {
    const mark = marks[index];
    const span = ((mark.beat - previousBeat) * 60) / bpm;
    if (remaining <= span) {
      return previousBeat + (remaining * bpm) / 60;
    }
    remaining -= span;
    previousBeat = mark.beat;
    bpm = mark.bpm;
  }
  return previousBeat + (remaining * bpm) / 60;
}

export function barToSeconds(
  timeline: Timeline,
  bar: number,
  beatInBar = 0,
): number {
  return beatToSeconds(timeline, barToBeat(timeline, bar, beatInBar));
}

export function timelineTempoAt(timeline: Timeline, beat: number): number {
  let bpm = timeline.tempo_map[0]?.bpm ?? 100;
  for (const mark of timeline.tempo_map) {
    if (mark.beat > beat + EPS) break;
    bpm = mark.bpm;
  }
  return bpm;
}

/** Scale every tempo mark by a global factor (synth-only tempo control). */
export function scaleTimeline(timeline: Timeline, factor: number): Timeline {
  const safe = factor > 0 ? factor : 1;
  return {
    ...timeline,
    tempo_map: timeline.tempo_map.map((mark) => ({
      ...mark,
      bpm: mark.bpm * safe,
    })),
    duration_seconds: timeline.duration_seconds / safe,
  };
}
