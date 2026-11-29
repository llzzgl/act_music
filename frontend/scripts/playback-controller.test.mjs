import assert from "node:assert/strict";
import { PlaybackController } from "../.tmp/playback-controller/playbackController.js";

const segmentA = {
  name: "chorus",
  start_bar: 3,
  end_bar: 6,
  start_offset_beats: 0,
  transition_bars: 1,
  start_beat: 8,
  end_beat: 24,
  play_from_beat: 4,
};

const segmentB = {
  name: "bridge-target",
  start_bar: 7,
  end_bar: 10,
  start_offset_beats: 1,
  transition_bars: 0,
  start_beat: 25,
  end_beat: 40,
  play_from_beat: 25,
};

const controller = new PlaybackController();
let notifications = 0;
const off = controller.subscribe(() => {
  notifications += 1;
});

assert.equal(controller.getSnapshot().phase, "idle");
assert.equal(controller.getSnapshot().state, "sequential");
controller.play();
assert.equal(controller.getSnapshot().phase, "playing");
assert.equal(controller.getSnapshot().state, "sequential");

// 11-state transition lifecycle + generationId guard
const gen1 = controller.beginRequest("req-1");
assert.equal(controller.getSnapshot().state, "request_pending");
assert.equal(controller.setPlanning(gen1), true);
assert.equal(controller.getSnapshot().state, "planning");

// Consecutive click overrides gen1 -> gen1 becomes stale
const gen2 = controller.beginRequest("req-2");
assert.equal(controller.isCurrentGeneration(gen1), false);
assert.equal(controller.isCurrentGeneration(gen2), true);
assert.equal(controller.setPlanning(gen1), false);

controller.setPreparingBridge(gen2, {
  requestId: "req-2",
  generationId: gen2,
  segment: segmentB,
  atBeat: 20,
  targetBeat: 25,
  bridgeStatus: "preparing",
});
assert.equal(controller.getSnapshot().state, "preparing_bridge");

controller.updateCueBridge(gen2, { bridgeStatus: "ready", bridgeDurationBeats: 8 });
assert.equal(controller.getSnapshot().state, "waiting_source_end");
assert.equal(controller.peekCue()?.segment.name, "bridge-target");

controller.beginBridge();
assert.equal(controller.getSnapshot().state, "playing_bridge");
controller.beginTransition();
assert.equal(controller.getSnapshot().phase, "transitioning");
assert.equal(controller.getSnapshot().state, "entering_target");
controller.completeTransition("bridge-target");
assert.equal(controller.getSnapshot().phase, "playing");
assert.equal(controller.getSnapshot().state, "playing_target");
assert.equal(controller.getSnapshot().activeSegmentName, "bridge-target");
assert.equal(controller.peekCue(), null);

// Cancellation prevents stale execution
const gen3 = controller.beginRequest("req-3");
controller.setCue({
  requestId: "req-3",
  generationId: gen3,
  segment: segmentA,
  atBeat: 36,
  targetBeat: 8,
  bridgeStatus: "none",
});
controller.cancelCue();
assert.equal(controller.isCurrentGeneration(gen3), false);
assert.equal(controller.peekCue(), null);
assert.equal(controller.getSnapshot().state, "sequential");

// Stop, fail, reset
controller.stop();
assert.equal(controller.getSnapshot().phase, "idle");
assert.equal(controller.getSnapshot().state, "sequential");

controller.fail("deck failed");
assert.equal(controller.getSnapshot().phase, "error");
assert.equal(controller.getSnapshot().state, "failed");
assert.equal(controller.getSnapshot().error, "deck failed");
controller.reset();
assert.equal(controller.getSnapshot().phase, "idle");
assert.equal(controller.getSnapshot().state, "sequential");

assert.ok(notifications > 0);
off();
console.log("playback controller checks passed");
