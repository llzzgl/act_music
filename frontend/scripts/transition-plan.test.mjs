import assert from "node:assert/strict";
import { planTransition } from "../.tmp/transition-plan/transitionPlan.js";

const timeline = {
  total_beats: 16,
  duration_seconds: 8,
  bars: [
    { bar: 1, start_beat: 0, duration: 4, end_beat: 4, numerator: 4, denominator: 4, bar_beats: 4, is_pickup: false },
    { bar: 2, start_beat: 4, duration: 4, end_beat: 8, numerator: 4, denominator: 4, bar_beats: 4, is_pickup: false },
    { bar: 3, start_beat: 8, duration: 4, end_beat: 12, numerator: 4, denominator: 4, bar_beats: 4, is_pickup: false },
    { bar: 4, start_beat: 12, duration: 4, end_beat: 16, numerator: 4, denominator: 4, bar_beats: 4, is_pickup: false },
  ],
  tempo_map: [{ beat: 0, bpm: 120 }],
  time_signature_events: [],
  warnings: [],
};

const base = { timeline, targetBeat: 8, targetOffsetBeats: 0 };
assert.deepEqual(
  (({ strategy, atBeat }) => ({ strategy, atBeat }))(planTransition({ ...base, strategy: "immediate", fromBeat: 6.5 })),
  { strategy: "immediate", atBeat: 6.5 },
);

let plan = planTransition({ ...base, strategy: "bar", fromBeat: 5 });
assert.equal(plan.atBeat, 8);
assert.equal(plan.strategy, "bar");

plan = planTransition({ ...base, strategy: "bar", fromBeat: 9.5 });
assert.equal(plan.atBeat, 12);

plan = planTransition({ ...base, strategy: "bar", fromBeat: 5, targetOffsetBeats: 1 });
assert.equal(plan.atBeat, 9);

plan = planTransition({ ...base, strategy: "phrase", fromBeat: 5, lyricPhraseEndBeat: 7.25 });
assert.equal(plan.atBeat, 8);

plan = planTransition({ ...base, strategy: "phrase", fromBeat: 5, lyricPhraseEndBeat: null });
assert.equal(plan.strategy, "bar");
assert.equal(plan.atBeat, 8);

plan = planTransition({ ...base, strategy: "bar", fromBeat: 5, protectUntilBeat: 6.5 });
assert.equal(plan.atBeat, 8);

plan = planTransition({ ...base, strategy: "auto", fromBeat: 5 });
assert.equal(plan.strategy, "bar");
