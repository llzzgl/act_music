import { useMemo } from "react";

import type { ScoreDoc } from "./api";

type KeyInfo = {
  tonicPc: number;
  scale: number[];
};

const PITCH_CLASSES: Record<string, number> = {
  C: 0,
  "C#": 1,
  Db: 1,
  D: 2,
  "D#": 3,
  Eb: 3,
  E: 4,
  F: 5,
  "F#": 6,
  Gb: 6,
  G: 7,
  "G#": 8,
  Ab: 8,
  A: 9,
  "A#": 10,
  Bb: 10,
  B: 11,
};

const MAJOR_STEPS = [0, 2, 4, 5, 7, 9, 11];
const MINOR_STEPS = [0, 2, 3, 5, 7, 8, 10];
const CJK = /[\u3400-\u9fff]/;

function keyInfo(key: string): KeyInfo {
  const match = /^([A-G][#b]?)/.exec(key.trim());
  const tonicPc = match ? (PITCH_CLASSES[match[1]] ?? 0) : 0;
  const minor = /\b(minor|min|m)\b/i.test(key) || /m$/.test(key.trim());
  return { tonicPc, scale: minor ? MINOR_STEPS : MAJOR_STEPS };
}

function noteLabel(pitch: number, key: KeyInfo): {
  accidental: string;
  degree: number;
  octave: number;
} {
  const rel = ((pitch - key.tonicPc) % 12 + 12) % 12;
  let degree = 0;
  let best = 99;
  for (let index = 0; index < key.scale.length; index += 1) {
    const value = key.scale[index];
    const distance = Math.min((rel - value + 12) % 12, (value - rel + 12) % 12);
    if (distance < best) {
      best = distance;
      degree = index;
    }
  }
  let delta = rel - key.scale[degree];
  if (delta > 6) delta -= 12;
  if (delta < -6) delta += 12;
  const accidental = delta > 0 ? "♯".repeat(delta) : delta < 0 ? "♭".repeat(-delta) : "";
  const base = 48 + key.tonicPc + key.scale[degree]; // jianpu base octave = 3
  const octave = Math.floor((pitch - base) / 12 + 0.001);
  return { accidental, degree: degree + 1, octave };
}

function durationDecoration(duration: number): {
  dashes: number;
  dotted: boolean;
  underlines: number;
} {
  const dashes = Math.max(0, Math.floor(duration + 1e-6) - 1);
  const dotted = Math.abs(duration - Math.floor(duration) - 0.5) < 0.01;
  const underlines = duration < 0.5 ? 2 : duration < 1 ? 1 : 0;
  return { dashes, dotted, underlines };
}

type Lyric = { bar: number; text: string; confidence?: number };

export function JianpuView({ score }: { score: ScoreDoc }) {
  const key = useMemo(() => keyInfo(String(score.key ?? "C")), [score.key]);
  const lyrics = useMemo(() => {
    const metadata = score.metadata as { lyrics?: Lyric[] } | undefined;
    return metadata?.lyrics ?? [];
  }, [score.metadata]);
  const lyricsByBar = useMemo(() => {
    const grouped = new Map<number, string[]>();
    for (const item of lyrics) {
      if (!CJK.test(item.text)) continue;
      grouped.set(item.bar, [...(grouped.get(item.bar) ?? []), item.text]);
    }
    return grouped;
  }, [lyrics]);
  const measures = useMemo(
    () =>
      score.measures.map((measure) => {
        const end = measure.start_beat + measure.duration;
        const notes = score.notes
          .filter((note) => note.start_beat >= measure.start_beat - 1e-6 && note.start_beat < end - 1e-6)
          .sort((left, right) => left.start_beat - right.start_beat);
        return { measure, notes };
      }),
    [score.measures, score.notes],
  );

  return (
    <div className="jianpu-score" aria-label="简谱预览">
      <div className="jianpu-key">
        1={String(score.key ?? "C").replace(/\s*minor$/i, "m").replace(/\s*major$/i, "")}
        <span> · 由当前 SongScore 生成（近似排版，以音符表为准）</span>
      </div>
      <div className="jianpu-measures">
        {measures.map(({ measure, notes }) => (
          <div className="jianpu-measure" key={measure.measure_number}>
            <span className="jianpu-bar-number">{measure.measure_number}</span>
            <div className="jianpu-events">
              {notes.map((note, index) => {
                const label = noteLabel(note.pitch, key);
                const decoration = durationDecoration(note.duration);
                const className = [
                  "jianpu-event",
                  decoration.underlines === 1 ? "u1" : "",
                  decoration.underlines === 2 ? "u2" : "",
                ].filter(Boolean).join(" ");
                return (
                  <span
                    className={className}
                    key={`${note.start_beat}-${note.pitch}-${index}`}
                    title={`MIDI ${note.pitch} · ${note.duration.toFixed(2)} 拍`}
                  >
                    <span className="jianpu-dots">
                      {label.octave > 0 ? "•".repeat(label.octave) : "\u00a0"}
                    </span>
                    <span className="jianpu-body">
                      <span className="jianpu-digit">
                        {label.accidental}
                        {label.degree}
                        {decoration.dotted && <span className="jianpu-dot">.</span>}
                      </span>
                      <span className="jianpu-dashes">
                        {Array.from({ length: decoration.dashes }, (_, dash) => (
                          <span key={dash}>-</span>
                        ))}
                      </span>
                    </span>
                    <span className="jianpu-lowdots">
                      {label.octave < 0 ? "•".repeat(-label.octave) : "\u00a0"}
                    </span>
                  </span>
                );
              })}
              {notes.length === 0 && <span className="jianpu-rest">0</span>}
            </div>
            <span className="jianpu-barline">|</span>
            {lyricsByBar.has(measure.measure_number) && (
              <span className="jianpu-lyric">{lyricsByBar.get(measure.measure_number)?.join(" ")}</span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
