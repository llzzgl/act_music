import { Timeline, beatToBar } from "./timeline.js";

export type TransitionStrategy = "immediate" | "bar" | "phrase";

export type TransitionRequestedStrategy = TransitionStrategy | "auto";

export type TransitionInput = {
  strategy: TransitionRequestedStrategy;
  fromBeat: number;
  targetBeat: number;
  targetOffsetBeats: number;
  timeline: Timeline;
  lyricPhraseEndBeat?: number | null;
  protectUntilBeat?: number | null;
  minLeadBeats?: number;
};

export type TransitionPlan = {
  strategy: TransitionStrategy;
  /** Absolute beat at which the target audio/MIDI should start. */
  atBeat: number;
  /** Absolute beat inside the target arrangement (its own bar start). */
  targetBeat: number;
  /** Latest beat of the current musical material that must not be cut. */
  protectUntilBeat?: number;
  reason: string;
};

function barAtBeat(timeline: Timeline, beat: number) {
  return beatToBar(timeline, Math.max(0, beat));
}

function barDuration(timeline: Timeline, barNumber: number): number {
  return timeline.bars[barNumber - 1]?.duration ?? 4;
}

function afterBar(timeline: Timeline, beat: number): { startBeat: number; duration: number } {
  const bar = barAtBeat(timeline, Math.max(0, beat - 1e-6));
  const duration = barDuration(timeline, bar.bar);
  return {
    startBeat: bar.startBeat + duration,
    duration,
  };
}

/**
 * Pure musical placement for a live segue.
 *
 * `bar`: fit the target pickup at the same offset in the next viable bar.
 * `phrase`: wait for the current lyric sentence to finish, then fit the same
 * pickup offset; if the pickup would land on the sentence's last beat, delay a
 * bar. `immediate`: hand over now, used for panic/stop-style direction.
 */
export function planTransition(input: TransitionInput): TransitionPlan {
  const timeline = input.timeline;
  const fromBeat = Math.max(0, input.fromBeat);
  const offset = Math.max(0, input.targetOffsetBeats);
  const minLead = Math.max(0, input.minLeadBeats ?? 0.12);
  const targetBeat = input.targetBeat;
  const protectUntil = input.protectUntilBeat;

  if (input.strategy === "immediate") {
    return {
      strategy: "immediate",
      atBeat: fromBeat,
      targetBeat,
      reason: "立即切换",
    };
  }

  let strategy: TransitionStrategy = input.strategy === "auto" ? "bar" : input.strategy;
  if (strategy === "phrase" && (input.lyricPhraseEndBeat == null || !Number.isFinite(input.lyricPhraseEndBeat))) {
    strategy = "bar";
  }

  let atBeat: number;
  let reason: string;
  if (strategy === "phrase") {
    const sentenceEnd = Math.max(fromBeat, input.lyricPhraseEndBeat as number);
    const sentenceBar = barAtBeat(timeline, sentenceEnd);
    const sentenceDuration = barDuration(timeline, sentenceBar.bar);
    atBeat = sentenceBar.startBeat + offset;
    if (atBeat < sentenceEnd - 1e-6) atBeat += sentenceDuration;
    if (atBeat < fromBeat - 1e-6) atBeat += sentenceDuration;
    if (offset > 0 && atBeat - fromBeat < minLead) atBeat += sentenceDuration;
    reason = "等当前歌词句唱完，再把弱起放在同一拍位";
  } else {
    const current = barAtBeat(timeline, fromBeat);
    const currentDuration = barDuration(timeline, current.bar);
    atBeat = current.startBeat + offset;
    if (atBeat < fromBeat - 1e-6 || (offset > 0 && atBeat - fromBeat < minLead)) {
      atBeat += currentDuration;
    }
    reason = offset > 0 ? "在当前/下一小节同拍位接弱起" : "在下一小节强拍进入";
  }

  if (protectUntil != null && Number.isFinite(protectUntil) && atBeat < protectUntil - 1e-6) {
    const next = afterBar(timeline, protectUntil);
    atBeat = next.startBeat + offset;
    if (offset > 0 && atBeat - protectUntil < minLead) atBeat += next.duration;
    reason = "等当前乐句最后一个音结束，再顺延一小节";
  }

  return {
    strategy,
    atBeat,
    targetBeat,
    protectUntilBeat: protectUntil ?? undefined,
    reason,
  };
}
