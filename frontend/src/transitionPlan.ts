import { Timeline, beatToBar } from "./timeline.js";

export type TransitionStrategy = "immediate" | "phrase_end";
export type TransitionRequestedStrategy = TransitionStrategy | "bar" | "phrase" | "auto";
export type BridgeLengthChoice = "direct" | "1" | "2" | "4" | "auto";

export type TrackNoteEvent = {
  midi: number;
  beat: number;
  beats: number;
  velocity: number;
  trackIndex?: number;
  trackName?: string;
  channel?: number;
  hand?: "right" | "left";
  role?: string;
  source?: string;
};

export type MelodySpan = {
  pitch: number;
  start_beat: number;
  end_beat: number;
  role?: string;
};

export type LyricAlignmentDTO = {
  lyric_id: string;
  syllable: string;
  start_beat: number;
  end_beat: number;
  note_ids?: string[];
  confidence?: number;
};

export type PhraseBoundaryDTO = {
  phrase_id?: string;
  start_beat?: number;
  end_beat: number;
  cadence_type?: string;
  confidence?: number;
};

export type SourcePhraseEnd = {
  phrase_id: string;
  end_beat: number;
  last_melody_note_id: string | null;
  note_release_beat: number;
  pedal_release_beat: number | null;
  cadence_type: string;
  confidence: number;
  source_priority:
    | "lyric_alignment"
    | "manual_phrase"
    | "arrangement_plan"
    | "melody_rest"
    | "measure_end";
  degraded_reason: string | null;
};

export type TargetEntry = {
  segment_id: string;
  bar_start_beat: number;
  pickup_offset_beats: number;
  vocal_entry_beat: number;
  accompaniment_preroll_beats: number;
  downbeat_beat: number;
  time_signature: string;
  entry_confidence: number;
};

export type TransitionInput = {
  requestId?: string;
  sourceSegmentId?: string;
  targetSegmentId?: string;
  strategy: TransitionRequestedStrategy;
  bridgeChoice?: BridgeLengthChoice;
  fromBeat: number;
  targetBeat: number;
  targetOffsetBeats: number;
  timeline: Timeline;
  melodySpans?: MelodySpan[];
  notes?: TrackNoteEvent[];
  lyricAlignments?: LyricAlignmentDTO[];
  phraseBoundaries?: PhraseBoundaryDTO[];
  arrangementPhrases?: { start_bar: number; end_bar: number; cadence?: string }[];
  lyricPhraseEndBeat?: number | null;
  protectUntilBeat?: number | null;
  minLeadBeats?: number;
};

export type TransitionPlan = {
  request_id: string;
  source_segment_id: string;
  target_segment_id: string;
  requested_at_beat: number;
  source_phrase_end_beat: number;
  source_release_beat: number;
  source_stop_beat: number;
  target_audio_start_beat: number;
  target_vocal_entry_beat: number;
  transition_strategy: TransitionStrategy;
  bridge_enabled: boolean;
  bridge_bars: number;
  bridge_plan_id: string | null;
  confidence: number;
  reason: string;
  degraded_reason: string | null;
  source_phrase_end: SourcePhraseEnd;
  target_entry: TargetEntry;
  /** Compatibility aliases for callers expecting atBeat/targetBeat/strategy. */
  strategy: TransitionStrategy | "bar" | "phrase";
  atBeat: number;
  targetBeat: number;
  protectUntilBeat?: number;
};

const EPS = 1e-6;

function barAtBeat(timeline: Timeline, beat: number) {
  return beatToBar(timeline, Math.max(0, beat));
}

function barInfo(timeline: Timeline, barNumber: number) {
  const index = Math.min(Math.max(0, barNumber - 1), Math.max(0, timeline.bars.length - 1));
  return timeline.bars[index] ?? {
    bar: barNumber,
    start_beat: (barNumber - 1) * 4,
    duration: 4,
    end_beat: barNumber * 4,
    numerator: 4,
    denominator: 4,
    time_signature: "4/4",
    bar_beats: 4,
    is_pickup: false,
  };
}

/**
 * Extract strictly melody-role spans, never mistaking left-hand accompaniment
 * or right-hand guide fill notes for singing melody.
 */
export function extractMelodySpans(
  notes: TrackNoteEvent[] = [],
  melodySpans?: MelodySpan[],
): MelodySpan[] {
  if (melodySpans && melodySpans.length > 0) {
    return melodySpans
      .filter((item) => item.end_beat > item.start_beat + EPS)
      .slice()
      .sort((a, b) => a.start_beat - b.start_beat);
  }
  const excluded = new Set(["accompaniment", "guide_fill", "intro", "outro", "interlude"]);
  return notes
    .filter((note) => {
      if (note.hand === "left" || note.channel === 1) return false;
      if (note.trackName && note.trackName.toLowerCase().includes("left")) return false;
      if (note.role && excluded.has(note.role)) return false;
      return true;
    })
    .map((note) => ({
      pitch: note.midi,
      start_beat: note.beat,
      end_beat: note.beat + note.beats,
      role: note.role ?? "melody",
    }))
    .sort((a, b) => a.start_beat - b.start_beat);
}

export function detectSourcePhraseEnd(input: {
  fromBeat: number;
  timeline: Timeline;
  melody: MelodySpan[];
  lyricAlignments?: LyricAlignmentDTO[];
  phraseBoundaries?: PhraseBoundaryDTO[];
  arrangementPhrases?: { start_bar: number; end_bar: number; cadence?: string }[];
  lyricPhraseEndBeat?: number | null;
}): SourcePhraseEnd {
  const {
    fromBeat,
    timeline,
    melody,
    lyricAlignments,
    phraseBoundaries,
    arrangementPhrases,
    lyricPhraseEndBeat,
  } = input;

  // 1. Explicit word/syllable alignment
  if (lyricAlignments && lyricAlignments.length > 0) {
    const ordered = lyricAlignments.slice().sort((a, b) => a.start_beat - b.start_beat);
    const activeIndex = ordered.findIndex(
      (item) => fromBeat >= item.start_beat - EPS && fromBeat <= item.end_beat + EPS,
    );
    if (activeIndex >= 0) {
      let sentenceEnd = ordered[activeIndex].end_beat;
      let lastItem = ordered[activeIndex];
      for (let i = activeIndex; i < ordered.length; i += 1) {
        lastItem = ordered[i];
        sentenceEnd = Math.max(sentenceEnd, lastItem.end_beat);
        if (/[，,。.！!？?；;]/.test(lastItem.syllable)) break;
      }
      return {
        phrase_id: lastItem.lyric_id,
        end_beat: sentenceEnd,
        last_melody_note_id: lastItem.note_ids?.at(-1) ?? null,
        note_release_beat: sentenceEnd,
        pedal_release_beat: null,
        cadence_type: "lyric_sentence",
        confidence: lastItem.confidence ?? 0.95,
        source_priority: "lyric_alignment",
        degraded_reason: null,
      };
    }
  }

  if (lyricPhraseEndBeat != null && Number.isFinite(lyricPhraseEndBeat)) {
    const end = Math.max(fromBeat, lyricPhraseEndBeat);
    return {
      phrase_id: "lyric-ocr-sentence",
      end_beat: end,
      last_melody_note_id: null,
      note_release_beat: end,
      pedal_release_beat: null,
      cadence_type: "lyric_sentence",
      confidence: 0.85,
      source_priority: "lyric_alignment",
      degraded_reason: null,
    };
  }

  // 2. Manual phrase boundaries
  if (phraseBoundaries && phraseBoundaries.length > 0) {
    const match = phraseBoundaries.find(
      (p) => fromBeat >= (p.start_beat ?? 0) - EPS && fromBeat <= p.end_beat + EPS,
    );
    if (match) {
      return {
        phrase_id: match.phrase_id ?? "manual-phrase",
        end_beat: match.end_beat,
        last_melody_note_id: null,
        note_release_beat: match.end_beat,
        pedal_release_beat: null,
        cadence_type: match.cadence_type ?? "manual",
        confidence: match.confidence ?? 0.9,
        source_priority: "manual_phrase",
        degraded_reason: "未找到可靠歌词字词对齐，已回退至人工乐句边界",
      };
    }
  }

  const bar = barAtBeat(timeline, fromBeat);
  const info = barInfo(timeline, bar.bar);

  // 3. ArrangementPlan phrase & cadence boundaries
  if (arrangementPhrases && arrangementPhrases.length > 0) {
    const match = arrangementPhrases.find(
      (p) => bar.bar >= p.start_bar && bar.bar <= p.end_bar,
    );
    if (match) {
      const startBarInfo = barInfo(timeline, match.start_bar);
      const endBarInfo = barInfo(timeline, match.end_bar);
      let lastNoteEnd = 0;
      for (const note of melody) {
        if (note.start_beat >= startBarInfo.start_beat - EPS && note.start_beat < endBarInfo.end_beat - EPS) {
          lastNoteEnd = Math.max(lastNoteEnd, Math.min(note.end_beat, endBarInfo.end_beat));
        }
      }
      const phraseRelease = lastNoteEnd > fromBeat + EPS
        ? lastNoteEnd
        : lastNoteEnd > startBarInfo.start_beat + EPS
          ? Math.max(fromBeat, lastNoteEnd)
          : endBarInfo.end_beat;
      return {
        phrase_id: `plan-${match.start_bar}-${match.end_bar}`,
        end_beat: phraseRelease,
        last_melody_note_id: null,
        note_release_beat: phraseRelease,
        pedal_release_beat: null,
        cadence_type: match.cadence ?? "PAC",
        confidence: 0.78,
        source_priority: "arrangement_plan",
        degraded_reason: "未找到可靠歌词字词对齐，已回退至编曲乐句边界",
      };
    }
  }

  // 4. Melody rest and long-note release (bounded to current bar so it never runs away)
  const activeIdx = melody.findIndex(
    (note) => fromBeat >= note.start_beat - EPS && fromBeat < note.end_beat - EPS,
  );
  if (activeIdx >= 0) {
    let release = melody[activeIdx].end_beat;
    for (let i = activeIdx + 1; i < melody.length; i += 1) {
      if (melody[i].start_beat >= info.end_beat - EPS) break;
      if (melody[i].start_beat - release >= 0.25 - EPS) break;
      release = Math.max(release, melody[i].end_beat);
    }
    return {
      phrase_id: `melody-rest-${activeIdx}`,
      end_beat: release,
      last_melody_note_id: `melody-${activeIdx}`,
      note_release_beat: release,
      pedal_release_beat: null,
      cadence_type: "melody_rest",
      confidence: 0.68,
      source_priority: "melody_rest",
      degraded_reason: "未找到可靠歌词字词对齐，已回退至旋律休止与长音结束检测",
    };
  }

  // 5. Measure end fallback (prefer actual last melody note release in bar if before bar end)
  let barLastNote = 0;
  for (const note of melody) {
    if (note.start_beat >= info.start_beat - EPS && note.start_beat < info.end_beat - EPS) {
      barLastNote = Math.max(barLastNote, Math.min(note.end_beat, info.end_beat));
    }
  }
  const fallbackEnd = barLastNote > info.start_beat + EPS
    ? Math.max(fromBeat, barLastNote)
    : info.end_beat;
  return {
    phrase_id: `measure-${bar.bar}`,
    end_beat: fallbackEnd,
    last_melody_note_id: null,
    note_release_beat: fallbackEnd,
    pedal_release_beat: null,
    cadence_type: "bar_end",
    confidence: 0.5,
    source_priority: "measure_end",
    degraded_reason: "未找到可靠歌词字词对齐，已回退至当前小节结束位置",
  };
}

export function analyzeTargetEntry(input: {
  segmentId: string;
  targetBeat: number;
  targetOffsetBeats: number;
  timeline: Timeline;
  melody: MelodySpan[];
}): TargetEntry {
  const offset = Math.max(0, input.targetOffsetBeats);
  const barStart = Math.max(0, input.targetBeat - offset);
  const bar = barAtBeat(input.timeline, barStart);
  const info = barInfo(input.timeline, bar.bar);
  const firstMelody = input.melody.find(
    (note) => note.start_beat >= bar.startBeat - EPS && note.start_beat < info.end_beat - EPS,
  );
  const pickupOffset =
    offset > EPS
      ? offset
      : firstMelody && firstMelody.start_beat > bar.startBeat + EPS
        ? firstMelody.start_beat - bar.startBeat
        : 0;
  const vocalEntry = bar.startBeat + pickupOffset;
  const downbeat = pickupOffset > EPS ? bar.startBeat + info.duration : bar.startBeat;

  return {
    segment_id: input.segmentId,
    bar_start_beat: bar.startBeat,
    pickup_offset_beats: pickupOffset,
    vocal_entry_beat: vocalEntry,
    accompaniment_preroll_beats: pickupOffset > EPS ? pickupOffset : 0,
    downbeat_beat: downbeat,
    time_signature: info.time_signature || `${info.numerator}/${info.denominator}`,
    entry_confidence: offset > EPS || firstMelody ? 0.92 : 0.78,
  };
}

export function planTransition(input: TransitionInput): TransitionPlan {
  const timeline = input.timeline;
  const fromBeat = Math.max(0, input.fromBeat);
  const minLead = Math.max(0, input.minLeadBeats ?? 0.12);
  const requestId = input.requestId ?? `req-${Math.round(fromBeat * 1000)}`;
  const sourceSegmentId = input.sourceSegmentId ?? "current";
  const targetSegmentId = input.targetSegmentId ?? "target";
  const melody = extractMelodySpans(input.notes, input.melodySpans);
  const targetEntry = analyzeTargetEntry({
    segmentId: targetSegmentId,
    targetBeat: input.targetBeat,
    targetOffsetBeats: input.targetOffsetBeats,
    timeline,
    melody,
  });

  const normalizedStrategy: TransitionStrategy =
    input.strategy === "immediate" ? "immediate" : "phrase_end";
  const bridgeChoice = input.bridgeChoice ?? "direct";
  const bridgeEnabled = bridgeChoice !== "direct";

  let sourceEnd: SourcePhraseEnd;
  let releaseBeat: number;

  if (normalizedStrategy === "immediate") {
    const activeIdx = melody.findIndex(
      (note) => fromBeat >= note.start_beat - EPS && fromBeat < note.end_beat - EPS,
    );
    if (activeIdx >= 0) {
      const note = melody[activeIdx];
      sourceEnd = {
        phrase_id: `immediate-${activeIdx}`,
        end_beat: note.end_beat,
        last_melody_note_id: `melody-${activeIdx}`,
        note_release_beat: note.end_beat,
        pedal_release_beat: null,
        cadence_type: "immediate_note_release",
        confidence: 0.9,
        source_priority: "melody_rest",
        degraded_reason: null,
      };
      releaseBeat = note.end_beat;
    } else {
      const bar = barAtBeat(timeline, fromBeat);
      sourceEnd = {
        phrase_id: `immediate-bar-${bar.bar}`,
        end_beat: fromBeat,
        last_melody_note_id: null,
        note_release_beat: fromBeat,
        pedal_release_beat: null,
        cadence_type: "immediate_boundary",
        confidence: 0.9,
        source_priority: "measure_end",
        degraded_reason: null,
      };
      releaseBeat = fromBeat;
    }
  } else if (input.strategy === "bar") {
    const bar = barAtBeat(timeline, fromBeat);
    sourceEnd = {
      phrase_id: `bar-${bar.bar}`,
      end_beat: fromBeat,
      last_melody_note_id: null,
      note_release_beat: fromBeat,
      pedal_release_beat: null,
      cadence_type: "bar_boundary",
      confidence: 0.85,
      source_priority: "measure_end",
      degraded_reason: null,
    };
    releaseBeat = fromBeat;
  } else {
    sourceEnd = detectSourcePhraseEnd({
      fromBeat,
      timeline,
      melody,
      lyricAlignments: input.lyricAlignments,
      phraseBoundaries: input.phraseBoundaries,
      arrangementPhrases: input.arrangementPhrases,
      lyricPhraseEndBeat: input.lyricPhraseEndBeat,
    });
    releaseBeat = Math.max(fromBeat, sourceEnd.note_release_beat);
  }

  if (
    input.protectUntilBeat != null &&
    Number.isFinite(input.protectUntilBeat) &&
    input.strategy !== "immediate"
  ) {
    releaseBeat = Math.max(releaseBeat, input.protectUntilBeat);
  }

  const bridgeBars = !bridgeEnabled
    ? 0
    : bridgeChoice === "auto"
      ? sourceEnd.cadence_type === "lyric_sentence" || sourceEnd.cadence_type === "PAC"
        ? 2
        : 1
      : Number(bridgeChoice);

  const pickup = targetEntry.pickup_offset_beats;
  const releaseBar = barAtBeat(timeline, releaseBeat);
  const releaseBarInfo = barInfo(timeline, releaseBar.bar);

  let sourceStopBeat: number;
  let reason: string;

  if (input.strategy === "immediate" && !bridgeEnabled && pickup <= EPS) {
    sourceStopBeat = Math.max(fromBeat, releaseBeat);
    reason = "立即释放当前音符并无缝进入目标段落";
  } else if (bridgeEnabled) {
    // Bridge starts on the next clean barline after source release
    sourceStopBeat =
      Math.abs(releaseBeat - releaseBar.startBeat) <= EPS
        ? releaseBar.startBeat
        : releaseBarInfo.end_beat;
    reason = `等待当前释放后插入 ${bridgeBars} 小节钢琴间奏，再进入目标段落`;
  } else {
    // Try fitting target pickup/entry in the phrase's final bar (before advancing to next bar)
    let effectiveReleaseBar = releaseBar;
    let effectiveReleaseBarInfo = releaseBarInfo;
    if (
      pickup > EPS &&
      releaseBeat > EPS &&
      Math.abs(releaseBeat - releaseBar.startBeat) <= EPS
    ) {
      const prevBar = barAtBeat(timeline, Math.max(0, releaseBeat - 0.01));
      const prevBarCandidate = prevBar.startBeat + pickup;
      const hasMelodyPastCandidate = melody.some(
        (note) =>
          note.start_beat < releaseBeat - EPS &&
          note.end_beat > prevBarCandidate + EPS,
      );
      const prevBarInfo = barInfo(timeline, prevBar.bar);
      if (
        !hasMelodyPastCandidate &&
        fromBeat <= prevBarCandidate - minLead + EPS &&
        prevBarCandidate < prevBarInfo.end_beat - EPS
      ) {
        effectiveReleaseBar = prevBar;
        effectiveReleaseBarInfo = prevBarInfo;
      }
    }
    const candidate = effectiveReleaseBar.startBeat + pickup;
    const fitsCurrentBar =
      (effectiveReleaseBar.bar < releaseBar.bar || candidate >= releaseBeat - EPS) &&
      candidate - fromBeat >= (pickup > EPS ? minLead : 0) - EPS &&
      candidate < effectiveReleaseBarInfo.end_beat - EPS;
    if (fitsCurrentBar) {
      sourceStopBeat = candidate;
      reason =
        pickup > EPS
          ? "句尾末尾小节余量充足，在对应弱起拍位前衔接目标弱起"
          : "在当前可执行边界切入目标正拍";
    } else {
      sourceStopBeat = releaseBarInfo.end_beat + pickup;
      reason =
        pickup > EPS
          ? "当前小节空间不足，顺延至下一小节对应拍位接目标弱起"
          : "等待当前乐句结束后在下一小节强拍进入目标";
    }
  }

  const hasLyricEnd =
    Boolean(input.lyricAlignments && input.lyricAlignments.length > 0) ||
    (input.lyricPhraseEndBeat != null && Number.isFinite(input.lyricPhraseEndBeat));
  const compatStrategy: TransitionStrategy | "bar" | "phrase" =
    input.strategy === "bar"
      ? "bar"
      : input.strategy === "phrase"
        ? hasLyricEnd
          ? "phrase"
          : "bar"
        : input.strategy === "auto"
          ? hasLyricEnd
            ? "phrase"
            : "bar"
          : normalizedStrategy;

  return {
    request_id: requestId,
    source_segment_id: sourceSegmentId,
    target_segment_id: targetSegmentId,
    requested_at_beat: fromBeat,
    source_phrase_end_beat: sourceEnd.end_beat,
    source_release_beat: releaseBeat,
    source_stop_beat: sourceStopBeat,
    target_audio_start_beat: targetEntry.bar_start_beat,
    target_vocal_entry_beat: targetEntry.vocal_entry_beat,
    transition_strategy: normalizedStrategy,
    bridge_enabled: bridgeEnabled,
    bridge_bars: bridgeBars,
    bridge_plan_id: bridgeEnabled ? `bridge-${requestId}` : null,
    confidence: Math.min(sourceEnd.confidence, targetEntry.entry_confidence),
    reason,
    degraded_reason: sourceEnd.degraded_reason,
    source_phrase_end: sourceEnd,
    target_entry: targetEntry,
    strategy: compatStrategy,
    atBeat: sourceStopBeat,
    targetBeat: input.targetBeat,
    protectUntilBeat: releaseBeat,
  };
}
