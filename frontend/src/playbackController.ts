import type { PlaybackSegment } from "./api";

export type PlaybackPhase =
  | "idle"
  | "preparing"
  | "playing"
  | "paused"
  | "transitioning"
  | "error";

export type SegueCue = {
  segment: PlaybackSegment;
  atBeat: number;
  targetBeat: number;
};

export type PlaybackSnapshot = {
  phase: PlaybackPhase;
  cue: SegueCue | null;
  error: string | null;
};

/**
 * Small state machine for the shared playback concerns: phase and the pending
 * live segue.  Audio/synth details stay in the React component, but stopping or
 * seeking can invalidate a cue through one method instead of three refs.
 */
export class PlaybackController {
  private state: PlaybackSnapshot = { phase: "idle", cue: null, error: null };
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
    this.update({ phase: "idle", cue: null, error: null });
  }

  prepare(): void {
    this.update({ phase: "preparing", error: null });
  }

  play(): void {
    this.update({ phase: "playing", error: null });
  }

  pause(): void {
    if (this.state.phase === "error") return;
    this.update({ phase: "paused" });
  }

  stop(): void {
    this.update({ phase: "idle", cue: null, error: null });
  }

  beginTransition(cue?: SegueCue | null): void {
    this.update({ phase: "transitioning", cue: cue ?? this.state.cue, error: null });
  }

  completeTransition(): void {
    if (this.state.phase !== "transitioning") return;
    this.update({ phase: "playing", cue: null });
  }

  fail(message: string): void {
    this.update({ phase: "error", cue: null, error: message });
  }

  setCue(cue: SegueCue): void {
    this.update({ cue });
  }

  clearCue(): void {
    if (this.state.cue === null) return;
    this.update({ cue: null });
  }

  peekCue(): SegueCue | null {
    return this.state.cue;
  }

  takeCue(): SegueCue | null {
    const cue = this.state.cue;
    if (cue !== null) this.update({ cue: null });
    return cue;
  }
}
