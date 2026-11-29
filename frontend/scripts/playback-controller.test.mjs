import assert from "node:assert/strict";
import { PlaybackController } from "../.tmp/playback-controller/playbackController.js";

const segment = {
  name: "chorus",
  start_bar: 3,
  end_bar: 6,
  start_offset_beats: 0,
  transition_bars: 1,
  start_beat: 8,
  end_beat: 24,
  play_from_beat: 4,
};

const controller = new PlaybackController();
let notifications = 0;
const off = controller.subscribe(() => {
  notifications += 1;
});

assert.equal(controller.getSnapshot().phase, "idle");
controller.play();
assert.equal(controller.getSnapshot().phase, "playing");

controller.setCue({ segment, atBeat: 20, targetBeat: 8 });
assert.equal(controller.peekCue()?.segment.name, "chorus");
controller.beginTransition();
assert.equal(controller.getSnapshot().phase, "transitioning");
controller.completeTransition();
assert.equal(controller.getSnapshot().phase, "playing");
assert.equal(controller.peekCue(), null);

controller.setCue({ segment, atBeat: 20, targetBeat: 8 });
controller.stop();
assert.equal(controller.getSnapshot().phase, "idle");
assert.equal(controller.peekCue(), null);

controller.fail("deck failed");
assert.equal(controller.getSnapshot().phase, "error");
assert.equal(controller.getSnapshot().error, "deck failed");
controller.reset();
assert.equal(controller.getSnapshot().phase, "idle");

assert.ok(notifications > 0);
off();
console.log("playback controller checks passed");
