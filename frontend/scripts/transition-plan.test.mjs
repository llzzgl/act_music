import assert from "node:assert/strict";
import { extractMelodySpans, planTransition } from "../.tmp/transition-plan/transitionPlan.js";

const timeline = {
  total_beats: 16,
  duration_seconds: 8,
  bars: [
    { bar: 1, start_beat: 0, duration: 4, end_beat: 4, numerator: 4, denominator: 4, time_signature: "4/4", bar_beats: 4, is_pickup: false },
    { bar: 2, start_beat: 4, duration: 4, end_beat: 8, numerator: 4, denominator: 4, time_signature: "4/4", bar_beats: 4, is_pickup: false },
    { bar: 3, start_beat: 8, duration: 4, end_beat: 12, numerator: 4, denominator: 4, time_signature: "4/4", bar_beats: 4, is_pickup: false },
    { bar: 4, start_beat: 12, duration: 4, end_beat: 16, numerator: 4, denominator: 4, time_signature: "4/4", bar_beats: 4, is_pickup: false },
  ],
  tempo_map: [{ beat: 0, bpm: 120 }],
  time_signature_events: [],
  warnings: [],
};

const base = { timeline, targetBeat: 8, targetOffsetBeats: 0 };

// 1. immediate jump without pickup
let plan = planTransition({ ...base, strategy: "immediate", fromBeat: 6.5 });
assert.equal(plan.strategy, "immediate");
assert.equal(plan.transition_strategy, "immediate");
assert.equal(plan.atBeat, 6.5);

// 2. bar / next bar
plan = planTransition({ ...base, strategy: "bar", fromBeat: 5 });
assert.equal(plan.atBeat, 8);
assert.equal(plan.strategy, "bar");

plan = planTransition({ ...base, strategy: "bar", fromBeat: 9.5 });
assert.equal(plan.atBeat, 12);

// 3. same-bar pickup when room is sufficient vs next-bar delay when insufficient
plan = planTransition({ ...base, strategy: "bar", fromBeat: 4.2, targetOffsetBeats: 1 });
assert.equal(plan.atBeat, 5); // fits in bar 2 (4 + 1)

plan = planTransition({ ...base, strategy: "bar", fromBeat: 5.5, targetOffsetBeats: 1 });
assert.equal(plan.atBeat, 9); // bar 2 beat 5 already passed -> bar 3 (8 + 1)

// 4. phrase_end with explicit LyricAlignment
plan = planTransition({
  ...base,
  strategy: "phrase_end",
  fromBeat: 5,
  lyricAlignments: [
    { lyric_id: "l1", syllable: "你", start_beat: 4, end_beat: 5.5 },
    { lyric_id: "l2", syllable: "好。", start_beat: 5.5, end_beat: 7.25 },
  ],
});
assert.equal(plan.source_phrase_end_beat, 7.25);
assert.equal(plan.degraded_reason, null);
assert.equal(plan.atBeat, 8);

// 5. fallback when lyric alignment is absent
plan = planTransition({ ...base, strategy: "phrase", fromBeat: 5, lyricPhraseEndBeat: null });
assert.equal(plan.strategy, "bar");
assert.equal(plan.atBeat, 8);
assert.ok(plan.degraded_reason);

// 6. left-hand high-velocity accompaniment must NOT be treated as melody
const mixedNotes = [
  { midi: 48, beat: 4, beats: 3.9, velocity: 0.95, hand: "left", role: "accompaniment" },
  { midi: 72, beat: 4, beats: 1.5, velocity: 0.8, hand: "right", role: "melody" },
];
const melodyOnly = extractMelodySpans(mixedNotes);
assert.equal(melodyOnly.length, 1);
assert.equal(melodyOnly[0].pitch, 72);
assert.equal(melodyOnly[0].end_beat, 5.5);

// 7. bridge planning (1 / 2 / 4 / auto)
plan = planTransition({
  ...base,
  strategy: "phrase_end",
  bridgeChoice: "2",
  fromBeat: 5,
  lyricPhraseEndBeat: 7.5,
});
assert.equal(plan.bridge_enabled, true);
assert.equal(plan.bridge_bars, 2);
assert.equal(plan.source_stop_beat, 8);

// 8. variable time signature (4/4 -> 3/4)
const mixedMeterTimeline = {
  total_beats: 7,
  duration_seconds: 3.5,
  bars: [
    { bar: 1, start_beat: 0, duration: 4, end_beat: 4, numerator: 4, denominator: 4, time_signature: "4/4", bar_beats: 4, is_pickup: false },
    { bar: 2, start_beat: 4, duration: 3, end_beat: 7, numerator: 3, denominator: 4, time_signature: "3/4", bar_beats: 3, is_pickup: false },
  ],
  tempo_map: [{ beat: 0, bpm: 120 }],
  time_signature_events: [],
};
plan = planTransition({
  timeline: mixedMeterTimeline,
  strategy: "phrase_end",
  fromBeat: 4.5,
  targetBeat: 0,
  targetOffsetBeats: 1,
});
assert.equal(plan.target_entry.time_signature, "4/4");
assert.equal(plan.atBeat, 7 + 1); // bar 2 ends at 7, so next bar + 1 = 8

// 9. 3-beat pickup in phrase_end: switch after beat 3 of phrase's final bar (bar 2 beat 3 -> beat 7), NOT counting 3 beats into bar 3!
plan = planTransition({
  ...base,
  strategy: "phrase_end",
  fromBeat: 4.5,
  targetBeat: 11, // bar 3 + 3 beats
  targetOffsetBeats: 3,
  arrangementPhrases: [{ start_bar: 1, end_bar: 2, cadence: "PAC" }],
  melodySpans: [{ pitch: 67, start_beat: 4, end_beat: 6.5 }],
});
assert.equal(plan.atBeat, 7);

console.log("transition plan checks passed");
