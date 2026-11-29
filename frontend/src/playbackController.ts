import type { PlaybackSegment } from "./api";
import type { TransitionPlan } from "./transitionPlan";

export type PlaybackState =
  | "sequential"
  | "request_pending"
  | "planning"
  | "preparing_bridge"
  | "waiting_source_end"
  | "playing_bridge"
  | "entering_target"
  | "playing_target"
  | "completed"
  | "cancelled"
  | "failed";

/** Legacy phase kept for compatibility with existing callers/tests. */
export type PlaybackPhase =
  | "idle"
  | "preparing"
  | "playing"
  | "paused"
  | "transitioning"
  | "error";

export type BridgePrepStatus =
  | "none"
  | "preparing"
  | "ready"
  | "fallback"
  | "failed";

export type BridgeNotePayload = {
  midi: number;
  beat: number;
  beats: number;
  velocity: number;
  hand: "right" | "left";
  role: string;
};

export type SegueCue = {
  requestId: string;
  generationId: number;
  segment: PlaybackSegment;
  atBeat: number;
  targetBeat: number;
  plan?: TransitionPlan;
  bridgeStatus: BridgePrepStatus;
  bridgeNotes?: BridgeNotePayload[];
  bridgeAudioBuffer?: AudioBuffer | null;
  bridgeDurationBeats?: number;
};

export type PlaybackSnapshot = {
  phase: PlaybackPhase;
  state: PlaybackState;
  generationId: number;
  activeRequestId: string | null;
  activeSegmentName: string | null;
  cue: SegueCue | null;
  error: string | null;
};

/**
 * 11-state musical transition & playback state machine with generation-id
 * guarding so stale async plans or cancelled cues can never trigger.
 */
export class PlaybackController {
  private state: PlaybackSnapshot = {
    phase: "idle",
    state: "sequential",
    generationId: 0,
    activeRequestId: null,
    activeSegmentName: null,
    cue: null,
    error: null,
  };
  private listeners = new Set<() => void>();

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): PlaybackSnapshot => this.state;

  private update(next: Partial<PlaybackSnapshot>): void {
    this.state = { ...this.state, ...next };
    for (const listener of this.listeners) listener();
  }

  reset(): void {
    this.update({
      phase: "idle",
      state: "sequential",
      generationId: this.state.generationId + 1,
      activeRequestId: null,
      activeSegmentName: null,
      cue: null,
      error: null,
    });
  }

  prepare(): void {
    this.update({ phase: "preparing", state: "sequential", error: null });
  }

  play(): void {
    const nextState: PlaybackState = this.state.cue
      ? this.state.cue.bridgeStatus === "preparing"
        ? "preparing_bridge"
        : "waiting_source_end"
      : this.state.state === "playing_target"
        ? "playing_target"
        : "sequential";
    this.update({ phase: "playing", state: nextState, error: null });
  }

  pause(): void {
    if (this.state.phase === "error") return;
    this.update({ phase: "paused" });
  }

  stop(): void {
    this.update({
      phase: "idle",
      state: "sequential",
      generationId: this.state.generationId + 1,
      activeRequestId: null,
      cue: null,
      error: null,
    });
  }

  completeSong(): void {
    this.update({
      phase: "idle",
      state: "completed",
      generationId: this.state.generationId + 1,
      activeRequestId: null,
      cue: null,
      error: null,
    });
  }

  beginRequest(requestId: string): number {
    const generationId = this.state.generationId + 1;
    this.update({
      generationId,
      activeRequestId: requestId,
      state: "request_pending",
      error: null,
    });
    return generationId;
  }

  setPlanning(generationId: number): boolean {
    if (generationId !== this.state.generationId) return false;
    this.update({ state: "planning" });
    return true;
  }

  setPreparingBridge(generationId: number, cue: SegueCue): boolean {
    if (generationId !== this.state.generationId) return false;
    this.update({ state: "preparing_bridge", cue });
    return true;
  }

  setCue(cue: SegueCue): boolean {
    if (cue.generationId !== this.state.generationId && cue.generationId !== 0) {
      return false;
    }
    const nextGen = cue.generationId || this.state.generationId;
    this.update({
      generationId: nextGen,
      activeRequestId: cue.requestId,
      cue,
      state: "waiting_source_end",
      error: null,
    });
    return true;
  }

  updateCueBridge(
    generationId: number,
    patch: Partial<Pick<SegueCue, "bridgeStatus" | "bridgeNotes" | "bridgeAudioBuffer" | "bridgeDurationBeats">>,
  ): boolean {
    if (generationId !== this.state.generationId || !this.state.cue) return false;
    this.update({
      cue: { ...this.state.cue, ...patch },
      state:
        this.state.state === "preparing_bridge" && patch.bridgeStatus !== "preparing"
          ? "waiting_source_end"
          : this.state.state,
    });
    return true;
  }

  beginBridge(): void {
    this.update({
      phase: "transitioning",
      state: "playing_bridge",
      error: null,
    });
  }

  beginTransition(cue?: SegueCue | null): void {
    this.update({
      phase: "transitioning",
      state: "entering_target",
      cue: cue ?? this.state.cue,
      error: null,
    });
  }

  completeTransition(targetName?: string): void {
    if (this.state.phase !== "transitioning" && this.state.state !== "entering_target") {
      return;
    }
    this.update({
      phase: "playing",
      state: "playing_target",
      activeSegmentName: targetName ?? this.state.cue?.segment.name ?? this.state.activeSegmentName,
      cue: null,
      activeRequestId: null,
    });
  }

  resumeSequentialAfterTarget(): void {
    this.update({
      phase: "playing",
      state: "sequential",
      activeSegmentName: null,
    });
  }

  cancelCue(): void {
    if (this.state.cue === null && this.state.activeRequestId === null) return;
    const isPlaying = this.state.phase === "playing" || this.state.phase === "transitioning";
    this.update({
      generationId: this.state.generationId + 1,
      activeRequestId: null,
      cue: null,
      phase: isPlaying ? "playing" : this.state.phase,
      state: isPlaying ? "sequential" : "cancelled",
      error: null,
    });
  }

  clearCue(): void {
    this.cancelCue();
  }

  fail(message: string): void {
    this.update({
      phase: "error",
      state: "failed",
      generationId: this.state.generationId + 1,
      activeRequestId: null,
      cue: null,
      error: message,
    });
  }

  isCurrentGeneration(generationId: number): boolean {
    return generationId === this.state.generationId;
  }

  peekCue(): SegueCue | null {
    return this.state.cue;
  }

  takeCue(): SegueCue | null {
    const cue = this.state.cue;
    if (cue !== null) {
      this.update({ cue: null });
    }
    return cue;
  }
}
