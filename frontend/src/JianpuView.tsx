import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";

import type { ScoreDoc, ScoreNote } from "./api";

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
const DURATION_PRESETS = [0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4];

function keyInfo(key: string): KeyInfo {
  const match = /^([A-G][#b]?)/.exec(key.trim());
  const tonicPc = match ? (PITCH_CLASSES[match[1]] ?? 0) : 0;
  const minor = /\b(minor|min|m)\b/i.test(key) || /m$/.test(key.trim());
  return { tonicPc, scale: minor ? MINOR_STEPS : MAJOR_STEPS };
}

export function noteLabel(
  pitch: number,
  key: KeyInfo,
  baseOctave = 3,
): {
  accidental: "" | "♯" | "♭";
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
  const accidental: "" | "♯" | "♭" = delta > 0 ? "♯" : delta < 0 ? "♭" : "";
  const base = (baseOctave + 1) * 12 + key.tonicPc + key.scale[degree];
  const octave = Math.round((pitch - (base + delta)) / 12);
  return { accidental, degree: degree + 1, octave };
}

export function jianpuToMidi(
  degree: number,
  accidental: "" | "♯" | "♭",
  octave: number,
  key: KeyInfo,
  baseOctave = 3,
): number {
  const safeDegree = Math.min(7, Math.max(1, Math.round(degree)));
  const step = key.scale[safeDegree - 1] ?? 0;
  const base = (baseOctave + 1) * 12 + key.tonicPc + step;
  const accOffset = accidental === "♯" ? 1 : accidental === "♭" ? -1 : 0;
  const pitch = base + accOffset + octave * 12;
  return Math.min(108, Math.max(12, pitch));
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

type Lyric = { bar: number; text: string; confidence?: number; line?: number };
type LyricAlignment = { syllable: string; start_beat: number; end_beat: number; line?: number };

function tokenizeLyricSyllables(text: string): string[] {
  const tokens: string[] = [];
  const re =
    /[\u3400-\u9fff][，,。.！!？?；;：:、（）()“”‘’]*|[A-Za-z0-9']+[，,。.！!？?；;：:]?/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    tokens.push(match[0]);
  }
  return tokens;
}
type ChordGridItem = { bar: number; symbol: string; beat_offset?: number };
type StructureMeta = {
  repeat_starts?: number[];
  repeat_ends?: number[];
  endings?: Record<string, number[]>;
  section_marks?: { bar: number; name: string }[];
};

type Props = {
  score: ScoreDoc;
  notes?: ScoreNote[];
  isManualRevision?: boolean;
  selectedNoteIndex?: number | null;
  onSelectNote?: (index: number | null) => void;
  onUpdateNote?: (index: number, patch: Partial<ScoreNote>) => void;
  onRemoveNote?: (index: number) => void;
  onInsertNote?: (afterIndex: number, note: ScoreNote) => void;
  onSaveEdits?: () => void;
  saving?: boolean;
  hasUnsavedEdits?: boolean;
  saveNote?: string | null;
  activeBar?: number | null;
  activeBeat?: number | null;
  playing?: boolean;
};

export function JianpuView({
  score,
  notes: liveNotes,
  isManualRevision = false,
  selectedNoteIndex = null,
  onSelectNote,
  onUpdateNote,
  onRemoveNote,
  onInsertNote,
  onSaveEdits,
  saving = false,
  hasUnsavedEdits = false,
  saveNote = null,
  activeBar = null,
  activeBeat = null,
  playing = false,
}: Props) {
  const notes = liveNotes ?? score.notes;
  const key = useMemo(() => keyInfo(String(score.key ?? "C")), [score.key]);
  const metadata = (score.metadata ?? {}) as {
    base_octave?: number;
    engine?: string;
    dolce_svg?: string;
    lyrics?: Lyric[];
    lyric_alignments?: LyricAlignment[];
    chord_grid?: ChordGridItem[];
    structure?: StructureMeta;
  };
  const baseOctave =
    typeof metadata.base_octave === "number"
      ? metadata.base_octave
      : metadata.engine === "dolce_jianpu"
        ? 4
        : 3;

  const dolceSvg = useMemo(() => {
    return typeof metadata.dolce_svg === "string" && metadata.dolce_svg.includes("<svg")
      ? metadata.dolce_svg
      : null;
  }, [metadata.dolce_svg]);

  const [renderMode, setRenderMode] = useState<"interactive" | "native_svg">("interactive");
  const [editorPos, setEditorPos] = useState<{ x: number; y: number } | null>(null);
  const editorRef = useRef<HTMLDivElement>(null);
  const measureRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const lastScrolledBarRef = useRef<number | null>(null);

  const startEditorDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest("button, a, input, select")) return;
    const rect = editorRef.current?.getBoundingClientRect();
    if (!rect) return;
    event.preventDefault();
    const startX = event.clientX;
    const startY = event.clientY;
    const originX = rect.left;
    const originY = rect.top;
    const onMove = (moveEvent: PointerEvent) => {
      const nextX = Math.max(
        8,
        Math.min(window.innerWidth - 280, originX + (moveEvent.clientX - startX)),
      );
      const nextY = Math.max(
        8,
        Math.min(window.innerHeight - 60, originY + (moveEvent.clientY - startY)),
      );
      setEditorPos({ x: nextX, y: nextY });
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  useEffect(() => {
    if (!playing || activeBar == null) {
      lastScrolledBarRef.current = null;
      return;
    }
    if (lastScrolledBarRef.current === activeBar) return;
    lastScrolledBarRef.current = activeBar;
    const el = measureRefs.current.get(activeBar);
    if (el) {
      el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
    }
  }, [activeBar, playing]);

  const lyrics = metadata.lyrics ?? [];
  const lyricsByBar = useMemo(() => {
    const grouped = new Map<number, { line: number; text: string }[]>();
    for (const item of lyrics) {
      if (!CJK.test(item.text)) continue;
      const lineNo = item.line ?? 0;
      const list = grouped.get(item.bar) ?? [];
      list.push({ line: lineNo, text: item.text });
      grouped.set(item.bar, list);
    }
    for (const list of grouped.values()) {
      list.sort((a, b) => a.line - b.line);
    }
    return grouped;
  }, [lyrics]);

  const chordsByBar = useMemo(() => {
    const grouped = new Map<number, string[]>();
    const grid = metadata.chord_grid ?? [];
    if (grid.length > 0) {
      for (const c of grid) {
        if (!c.symbol) continue;
        grouped.set(c.bar, [...(grouped.get(c.bar) ?? []), c.symbol]);
      }
      return grouped;
    }
    const rawChords = Array.isArray((score as { chords?: unknown }).chords)
      ? ((score as { chords?: { start_beat?: number; symbol?: string }[] }).chords ?? [])
      : [];
    for (const c of rawChords) {
      if (typeof c.start_beat !== "number" || !c.symbol) continue;
      const startBeat = c.start_beat;
      const m = score.measures.find(
        (item) =>
          startBeat >= item.start_beat - 1e-6 &&
          startBeat < item.start_beat + item.duration - 1e-6,
      );
      if (m) {
        grouped.set(m.measure_number, [...(grouped.get(m.measure_number) ?? []), c.symbol]);
      }
    }
    return grouped;
  }, [metadata.chord_grid, score.chords, score.measures]);

  const structure = metadata.structure;
  const repeatStartSet = useMemo(() => new Set(structure?.repeat_starts ?? []), [structure?.repeat_starts]);
  const repeatEndSet = useMemo(() => new Set(structure?.repeat_ends ?? []), [structure?.repeat_ends]);
  const endingsByBar = useMemo(() => {
    const map = new Map<number, string[]>();
    const endings = structure?.endings;
    if (!endings) return map;
    for (const endingNo of Object.keys(endings)) {
      const bars = endings[endingNo];
      if (!Array.isArray(bars)) continue;
      for (const b of bars) {
        map.set(Number(b), [...(map.get(Number(b)) ?? []), endingNo]);
      }
    }
    return map;
  }, [structure?.endings]);
  const sectionByBar = useMemo(() => {
    const map = new Map<number, string>();
    for (const mark of structure?.section_marks ?? []) {
      map.set(mark.bar, mark.name);
    }
    return map;
  }, [structure?.section_marks]);

  const measures = useMemo(
    () =>
      score.measures.map((measure) => {
        const end = measure.start_beat + measure.duration;
        const indexedNotes = notes
          .map((note, index) => ({ note, index }))
          .filter(
            ({ note }) =>
              note.start_beat >= measure.start_beat - 1e-6 && note.start_beat < end - 1e-6,
          )
          .sort((left, right) => left.note.start_beat - right.note.start_beat);
        return { measure, indexedNotes };
      }),
    [score.measures, notes],
  );

  const selectedNote =
    selectedNoteIndex !== null && selectedNoteIndex !== undefined
      ? notes[selectedNoteIndex] ?? null
      : null;
  const selectedLabel = selectedNote ? noteLabel(selectedNote.pitch, key, baseOctave) : null;
  const selectedMeasure = selectedNote
    ? score.measures.find(
        (m) =>
          selectedNote.start_beat >= m.start_beat - 1e-6 &&
          selectedNote.start_beat < m.start_beat + m.duration - 1e-6,
      )?.measure_number ?? "?"
    : null;

  const keyLabel = String(score.key ?? "C")
    .replace(/\s*minor$/i, "m")
    .replace(/\s*major$/i, "");

  return (
    <div className="jianpu-score" aria-label="简谱预览">
      <div className="jianpu-topbar">
        <div className="jianpu-key">
          1={keyLabel}
          <span>
            {renderMode === "native_svg" && dolceSvg && !isManualRevision
              ? " · Dolce 原生排印视图（只读）"
              : " · 点击任意音符可直接按简谱唱名、八度与拍数修改，修改即时生效"}
          </span>
        </div>
        {dolceSvg && !isManualRevision && (
          <div className="jianpu-mode-toggle">
            <button
              type="button"
              className={renderMode === "interactive" ? "active" : ""}
              onClick={() => setRenderMode("interactive")}
            >
              交互校对视图
            </button>
            <button
              type="button"
              className={renderMode === "native_svg" ? "active" : ""}
              onClick={() => setRenderMode("native_svg")}
            >
              Dolce 原生排印
            </button>
          </div>
        )}
      </div>

      {selectedNote && selectedLabel && selectedNoteIndex !== null && renderMode === "interactive" && (
        <div
          ref={editorRef}
          className="jianpu-note-editor"
          style={
            editorPos
              ? { left: editorPos.x, top: editorPos.y, bottom: "auto", transform: "none" }
              : undefined
          }
        >
          <div
            className="jianpu-editor-head"
            onPointerDown={startEditorDrag}
            title="按住标题栏可拖动调音窗口位置"
          >
            <div className="jianpu-editor-title">
              <span className="drag-grip" aria-hidden="true">
                ⋮⋮
              </span>
              <strong>
                音符 #{selectedNoteIndex + 1} · 第 {selectedMeasure} 小节 ·{" "}
                {selectedLabel.accidental}
                {selectedLabel.degree}
                {selectedLabel.octave > 0
                  ? `（高${selectedLabel.octave}八度）`
                  : selectedLabel.octave < 0
                    ? `（低${-selectedLabel.octave}八度）`
                    : "（中音）"}
              </strong>
            </div>
            <span className="muted">
              MIDI {selectedNote.pitch} · 第 {selectedNote.start_beat} 拍 · {selectedNote.duration} 拍
            </span>
            <div className="jianpu-editor-head-actions">
              {onSaveEdits && (
                <button
                  type="button"
                  className={hasUnsavedEdits ? "primary" : ""}
                  disabled={saving}
                  onClick={onSaveEdits}
                >
                  {saving ? "保存中…" : hasUnsavedEdits ? "保存修正 *" : "保存修正"}
                </button>
              )}
              {saveNote && <span className="save-note">{saveNote}</span>}
              <button
                type="button"
                className="link"
                onClick={() => onSelectNote?.(null)}
              >
                收起
              </button>
            </div>
          </div>

          <div className="jianpu-editor-controls">
            <div className="jianpu-control-group">
              <span className="jianpu-control-label">唱名</span>
              <div className="jianpu-btn-row">
                {[1, 2, 3, 4, 5, 6, 7].map((deg) => (
                  <button
                    key={deg}
                    type="button"
                    className={selectedLabel.degree === deg ? "active" : ""}
                    onClick={() => {
                      const pitch = jianpuToMidi(
                        deg,
                        selectedLabel.accidental,
                        selectedLabel.octave,
                        key,
                        baseOctave,
                      );
                      onUpdateNote?.(selectedNoteIndex, { pitch });
                    }}
                  >
                    {deg}
                  </button>
                ))}
              </div>
            </div>

            <div className="jianpu-control-group">
              <span className="jianpu-control-label">升降</span>
              <div className="jianpu-btn-row">
                {(
                  [
                    { value: "", label: "还原" },
                    { value: "♯", label: "♯" },
                    { value: "♭", label: "♭" },
                  ] as const
                ).map((acc) => (
                  <button
                    key={acc.label}
                    type="button"
                    className={selectedLabel.accidental === acc.value ? "active" : ""}
                    onClick={() => {
                      const pitch = jianpuToMidi(
                        selectedLabel.degree,
                        acc.value,
                        selectedLabel.octave,
                        key,
                        baseOctave,
                      );
                      onUpdateNote?.(selectedNoteIndex, { pitch });
                    }}
                  >
                    {acc.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="jianpu-control-group">
              <span className="jianpu-control-label">八度</span>
              <div className="jianpu-btn-row">
                {(
                  [
                    { oct: -2, label: "低2" },
                    { oct: -1, label: "低1" },
                    { oct: 0, label: "中" },
                    { oct: 1, label: "高1" },
                    { oct: 2, label: "高2" },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.oct}
                    type="button"
                    className={selectedLabel.octave === item.oct ? "active" : ""}
                    onClick={() => {
                      const pitch = jianpuToMidi(
                        selectedLabel.degree,
                        selectedLabel.accidental,
                        item.oct,
                        key,
                        baseOctave,
                      );
                      onUpdateNote?.(selectedNoteIndex, { pitch });
                    }}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="jianpu-control-group">
              <span className="jianpu-control-label">时值</span>
              <div className="jianpu-btn-row">
                {DURATION_PRESETS.map((dur) => (
                  <button
                    key={dur}
                    type="button"
                    className={Math.abs(selectedNote.duration - dur) < 0.01 ? "active" : ""}
                    onClick={() => onUpdateNote?.(selectedNoteIndex, { duration: dur })}
                  >
                    {dur}
                  </button>
                ))}
                <input
                  type="number"
                  step="0.25"
                  min={0.25}
                  value={selectedNote.duration}
                  onChange={(event) => {
                    const val = Number(event.target.value);
                    if (Number.isFinite(val) && val >= 0.25) {
                      onUpdateNote?.(selectedNoteIndex, { duration: val });
                    }
                  }}
                />
              </div>
            </div>

            <div className="jianpu-control-group">
              <span className="jianpu-control-label">拍位</span>
              <div className="jianpu-btn-row">
                <input
                  type="number"
                  step="0.25"
                  min={0}
                  value={selectedNote.start_beat}
                  onChange={(event) => {
                    const val = Number(event.target.value);
                    if (Number.isFinite(val) && val >= 0) {
                      onUpdateNote?.(selectedNoteIndex, { start_beat: val });
                    }
                  }}
                />
                {onInsertNote && (
                  <button
                    type="button"
                    onClick={() =>
                      onInsertNote(selectedNoteIndex, {
                        ...selectedNote,
                        start_beat: selectedNote.start_beat + selectedNote.duration,
                        duration: Math.min(selectedNote.duration, 1),
                      })
                    }
                  >
                    + 后插一音
                  </button>
                )}
                {onRemoveNote && (
                  <button
                    type="button"
                    className="danger-btn"
                    onClick={() => onRemoveNote(selectedNoteIndex)}
                  >
                    删除此音
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {renderMode === "native_svg" && dolceSvg && !isManualRevision ? (
        <div
          className="jianpu-svg-wrap"
          dangerouslySetInnerHTML={{ __html: dolceSvg }}
        />
      ) : (
        <div className="jianpu-measures">
          {measures.map(({ measure, indexedNotes }) => {
            const barNo = measure.measure_number;
            const isPlayingMeasure = activeBar === barNo;
            const barChords = chordsByBar.get(barNo) ?? [];
            const sectionLabel = sectionByBar.get(barNo);
            const endings = endingsByBar.get(barNo);
            const barLyricLines = lyricsByBar.get(barNo) ?? [];
            const noteLyricGrid = new Map<number, Map<number, string>>();
            if (indexedNotes.length > 0 && barLyricLines.length > 0) {
              const barEnd = measure.start_beat + measure.duration;
              const allAlignments = metadata.lyric_alignments ?? [];
              for (const entry of barLyricLines) {
                const lineAligns = allAlignments.filter(
                  (a) =>
                    (a.line ?? 0) === entry.line &&
                    a.start_beat >= measure.start_beat - 1e-4 &&
                    a.start_beat < barEnd - 1e-4,
                );
                if (lineAligns.length > 0) {
                  for (const align of lineAligns) {
                    let bestIdx = indexedNotes[0].index;
                    let bestDist = Infinity;
                    for (const { note, index } of indexedNotes) {
                      const dist = Math.abs(note.start_beat - align.start_beat);
                      if (dist < bestDist) {
                        bestDist = dist;
                        bestIdx = index;
                      }
                    }
                    const byLine = noteLyricGrid.get(bestIdx) ?? new Map<number, string>();
                    byLine.set(entry.line, (byLine.get(entry.line) ?? "") + align.syllable);
                    noteLyricGrid.set(bestIdx, byLine);
                  }
                } else {
                  const tokens = tokenizeLyricSyllables(entry.text);
                  if (tokens.length <= indexedNotes.length) {
                    for (let i = 0; i < tokens.length; i += 1) {
                      const noteIdx = indexedNotes[i].index;
                      const byLine = noteLyricGrid.get(noteIdx) ?? new Map<number, string>();
                      byLine.set(entry.line, tokens[i]);
                      noteLyricGrid.set(noteIdx, byLine);
                    }
                  } else {
                    for (let i = 0; i < indexedNotes.length; i += 1) {
                      const startTok = Math.floor((i * tokens.length) / indexedNotes.length);
                      const endTok = Math.floor(((i + 1) * tokens.length) / indexedNotes.length);
                      const sliceText = tokens.slice(startTok, endTok).join("");
                      if (sliceText) {
                        const noteIdx = indexedNotes[i].index;
                        const byLine = noteLyricGrid.get(noteIdx) ?? new Map<number, string>();
                        byLine.set(entry.line, sliceText);
                        noteLyricGrid.set(noteIdx, byLine);
                      }
                    }
                  }
                }
              }
            }
            return (
              <div
                key={barNo}
                ref={(el) => {
                  if (el) measureRefs.current.set(barNo, el);
                  else measureRefs.current.delete(barNo);
                }}
                className={`jianpu-measure${isPlayingMeasure ? " is-playing" : ""}`}
              >
                <span className="jianpu-bar-number">{barNo}</span>
                <div className="jianpu-measure-main">
                  {(sectionLabel || barChords.length > 0 || endings?.length) && (
                    <div className="jianpu-measure-meta">
                      {sectionLabel && <span className="jianpu-section-badge">{sectionLabel}</span>}
                      {endings?.map((e) => (
                        <span className="jianpu-ending-badge" key={e}>
                          {e}.
                        </span>
                      ))}
                      {barChords.length > 0 && (
                        <span className="jianpu-chords">{barChords.join("  ")}</span>
                      )}
                    </div>
                  )}
                  <div className="jianpu-events">
                    {repeatStartSet.has(barNo) && (
                      <span className="jianpu-repeat-mark" title="反复开始">
                        ||:
                      </span>
                    )}
                    {indexedNotes.map(({ note, index }) => {
                      const label = noteLabel(note.pitch, key, baseOctave);
                      const decoration = durationDecoration(note.duration);
                      const isSelected = selectedNoteIndex === index;
                      const isPlayingNote =
                        isPlayingMeasure &&
                        activeBeat !== null &&
                        activeBeat !== undefined &&
                        activeBeat >= note.start_beat - 1e-6 &&
                        activeBeat < note.start_beat + note.duration - 1e-6;
                      const className = [
                        "jianpu-event",
                        "is-clickable",
                        decoration.underlines === 1 ? "u1" : "",
                        decoration.underlines === 2 ? "u2" : "",
                        isSelected ? "is-selected" : "",
                        isPlayingNote ? "is-playing" : "",
                      ]
                        .filter(Boolean)
                        .join(" ");
                      return (
                        <div
                          className="jianpu-note-col"
                          key={`${index}-${note.start_beat}-${note.pitch}`}
                        >
                          <button
                            type="button"
                            className={className}
                            onClick={() => onSelectNote?.(isSelected ? null : index)}
                            title={`#${index + 1} · ${label.accidental}${label.degree} (MIDI ${note.pitch}) · ${note.duration.toFixed(2)} 拍 · 点击修改`}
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
                          </button>
                          {barLyricLines.length > 0 && (
                            <div className="jianpu-note-lyrics">
                              {barLyricLines.map((lineEntry) => (
                                <span
                                  key={lineEntry.line}
                                  className="jianpu-note-lyric-cell"
                                >
                                  {noteLyricGrid.get(index)?.get(lineEntry.line) || "\u00a0"}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })}
                    {indexedNotes.length === 0 && <span className="jianpu-rest">0</span>}
                    {repeatEndSet.has(barNo) && (
                      <span className="jianpu-repeat-mark" title="反复结束">
                        :||
                      </span>
                    )}
                  </div>
                  {indexedNotes.length === 0 && barLyricLines.length > 0 && (
                    <div className="jianpu-lyric">
                      {barLyricLines.map((entry, idx) => (
                        <div key={`${entry.line}-${idx}`} className="jianpu-lyric-line">
                          {entry.text}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
                <span className="jianpu-barline">|</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
