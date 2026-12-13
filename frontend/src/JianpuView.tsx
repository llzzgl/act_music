import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import * as api from "./api";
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
  baseOctave = 4,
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
  baseOctave = 4,
): number {
  const safeDegree = Math.min(7, Math.max(1, Math.round(degree)));
  const step = key.scale[safeDegree - 1] ?? 0;
  const base = (baseOctave + 1) * 12 + key.tonicPc + step;
  const accOffset = accidental === "♯" ? 1 : accidental === "♭" ? -1 : 0;
  const pitch = base + accOffset + octave * 12;
  return Math.min(108, Math.max(12, pitch));
}

type Props = {
  songId?: string;
  score: ScoreDoc;
  notes?: ScoreNote[];
  selectedNoteIndex?: number | null;
  suspiciousNoteIndices?: Set<number>;
  onSelectNote?: (index: number | null) => void;
  onUpdateNote?: (index: number, patch: Partial<ScoreNote>) => void;
  onRemoveNote?: (index: number) => void;
  onInsertNote?: (afterIndex: number, note: ScoreNote) => void;
  onMergeNextNote?: (index: number) => void;
  onSaveEdits?: () => void;
  saving?: boolean;
  hasUnsavedEdits?: boolean;
  saveNote?: string | null;
  activeBar?: number | null;
  activeBeat?: number | null;
  playing?: boolean;
};

export function JianpuView({
  songId,
  score,
  notes: liveNotes,
  selectedNoteIndex = null,
  suspiciousNoteIndices,
  onSelectNote,
  onUpdateNote,
  onRemoveNote,
  onInsertNote,
  onMergeNextNote,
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
  };
  const baseOctave =
    typeof metadata.base_octave === "number"
      ? metadata.base_octave
      : metadata.engine === "dolce_jianpu"
        ? 4
        : 3;

  const initialDolceSvg = useMemo(() => {
    return typeof metadata.dolce_svg === "string" && metadata.dolce_svg.includes("<svg")
      ? metadata.dolce_svg
      : null;
  }, [metadata.dolce_svg]);

  const [liveSvg, setLiveSvg] = useState<string | null>(null);
  const [svgRendering, setSvgRendering] = useState(false);
  const [editorPos, setEditorPos] = useState<{ x: number; y: number } | null>(null);
  const editorRef = useRef<HTMLDivElement>(null);
  const svgWrapRef = useRef<HTMLDivElement>(null);

  // Reset live SVG only when switching to a score that already has a fresh initialDolceSvg
  useEffect(() => {
    if (initialDolceSvg) {
      setLiveSvg(null);
    }
  }, [score, initialDolceSvg]);

  // Re-render Dolce native SVG in real time when notes are edited or when initial SVG is missing
  const notesFingerprint = useMemo(
    () =>
      notes
        .map(
          (n) =>
            `${n.pitch}:${n.start_beat.toFixed(3)}:${n.duration.toFixed(3)}:${n.fermata ? 1 : 0}`,
        )
        .join("|"),
    [notes],
  );
  const initialFingerprint = useMemo(
    () =>
      score.notes
        .map(
          (n) =>
            `${n.pitch}:${n.start_beat.toFixed(3)}:${n.duration.toFixed(3)}:${n.fermata ? 1 : 0}`,
        )
        .join("|"),
    [score.notes],
  );

  useEffect(() => {
    if (!songId) return;
    if (notesFingerprint === initialFingerprint && initialDolceSvg) {
      setLiveSvg(null);
      return;
    }
    let cancelled = false;
    const delayMs = !initialDolceSvg && notesFingerprint === initialFingerprint ? 0 : 180;
    const timer = window.setTimeout(() => {
      setSvgRendering(true);
      api
        .renderJianpuSvg(songId, notes)
        .then((res) => {
          if (!cancelled && res.svg && res.svg.includes("<svg")) {
            setLiveSvg(res.svg);
          }
        })
        .catch(() => {
          /* keep last valid SVG on transient error */
        })
        .finally(() => {
          if (!cancelled) setSvgRendering(false);
        });
    }, delayMs);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [songId, notes, notesFingerprint, initialFingerprint, initialDolceSvg]);

  const activeSvg = liveSvg ?? initialDolceSvg;

  // Bind interactive click & highlight attributes directly onto Dolce native SVG note elements
  useEffect(() => {
    const container = svgWrapRef.current;
    if (!container || !activeSvg) return;

    const svgEl = container.querySelector("svg");
    if (!svgEl) return;

    const expectedDegrees = notes.map((n) => String(noteLabel(n.pitch, key, baseOctave).degree));
    const textEls = Array.from(svgEl.querySelectorAll("text"));

    // Clear previous interactive bindings
    svgEl.querySelectorAll("[data-note-index]").forEach((el) => {
      el.removeAttribute("data-note-index");
      el.classList.remove("dolce-note-hit", "is-selected", "is-playing", "is-suspicious");
    });

    // Skip the `1=X` header prefix (`1`, `=`, key) if present at the very start
    let startIdx = 0;
    for (let i = 0; i < Math.min(6, textEls.length); i += 1) {
      if ((textEls[i].textContent ?? "").trim() === "=") {
        startIdx = i + 2;
        break;
      }
    }

    // Collect candidate note-digit <text> elements (1..7 with main note font-size >= 10)
    const digitTexts: SVGTextElement[] = [];
    for (let i = startIdx; i < textEls.length; i += 1) {
      const el = textEls[i];
      const txt = (el.textContent ?? "").trim();
      if (!/^[1-7]$/.test(txt)) continue;
      const fs = Number.parseFloat(el.getAttribute("font-size") ?? "12");
      if (Number.isFinite(fs) && fs < 10) continue; // skip small time-sig / bar / volta numbers
      digitTexts.push(el);
    }

    // Subsequence-align candidate SVG digits to `expectedDegrees`
    let domCursor = 0;
    for (let noteIdx = 0; noteIdx < expectedDegrees.length; noteIdx += 1) {
      const targetDeg = expectedDegrees[noteIdx];
      let matchedPos = -1;
      for (let scan = domCursor; scan < Math.min(digitTexts.length, domCursor + 6); scan += 1) {
        if ((digitTexts[scan].textContent ?? "").trim() === targetDeg) {
          matchedPos = scan;
          break;
        }
      }
      if (matchedPos < 0 && domCursor < digitTexts.length) {
        matchedPos = domCursor;
      }
      if (matchedPos < 0) continue;

      const textNode = digitTexts[matchedPos];
      const targetEl = (textNode.parentElement as unknown as SVGElement) ?? textNode;
      targetEl.setAttribute("data-note-index", String(noteIdx));
      targetEl.classList.add("dolce-note-hit");

      const note = notes[noteIdx];
      const isSelected = selectedNoteIndex === noteIdx;
      const isSuspicious = Boolean(suspiciousNoteIndices?.has(noteIdx));
      const isPlayingNote =
        Boolean(playing) &&
        activeBar != null &&
        activeBeat != null &&
        activeBeat >= note.start_beat - 1e-6 &&
        activeBeat < note.start_beat + note.duration - 1e-6;

      if (isSelected) targetEl.classList.add("is-selected");
      if (isSuspicious) targetEl.classList.add("is-suspicious");
      if (isPlayingNote) targetEl.classList.add("is-playing");

      domCursor = matchedPos + 1;
    }
  }, [
    activeSvg,
    notes,
    key,
    baseOctave,
    selectedNoteIndex,
    suspiciousNoteIndices,
    playing,
    activeBar,
    activeBeat,
  ]);

  const handleSvgClick = (event: ReactMouseEvent<HTMLDivElement>) => {
    const hit = (event.target as Element | null)?.closest("[data-note-index]");
    if (!hit) return;
    const raw = hit.getAttribute("data-note-index");
    if (raw == null) return;
    const idx = Number.parseInt(raw, 10);
    if (Number.isFinite(idx)) {
      onSelectNote?.(selectedNoteIndex === idx ? null : idx);
    }
  };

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
    <div className="jianpu-score" aria-label="Dolce 原生简谱交互视图">
      <div className="jianpu-topbar">
        <div className="jianpu-key">
          1={keyLabel}
          <span>
            {" · Dolce 原生排印交互视图：点击谱面任意音符即可修改唱名、升降、八度与时值，修改实时重排"}
            {svgRendering ? "（重排中…）" : ""}
          </span>
        </div>
      </div>

      {selectedNote && selectedLabel && selectedNoteIndex !== null && (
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
                {selectedNote.fermata ? " · 𝄐自由延音" : ""}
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
                {onMergeNextNote && selectedNoteIndex + 1 < notes.length && (
                  <button
                    type="button"
                    title="将当前音与紧邻后音合并为单个延音；跨小节会自动生成连音线"
                    onClick={() => onMergeNextNote(selectedNoteIndex)}
                  >
                    {notes[selectedNoteIndex + 1].pitch === selectedNote.pitch
                      ? "合并后音（恢复连音）"
                      : "合并后音为连音"}
                  </button>
                )}
                <button
                  type="button"
                  className={selectedNote.fermata ? "active" : ""}
                  title="标记自由延音符（𝄐），编配时将自动延长至额外完整一小节"
                  onClick={() =>
                    onUpdateNote?.(selectedNoteIndex, { fermata: !selectedNote.fermata })
                  }
                >
                  自由延音 𝄐
                </button>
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

      {activeSvg ? (
        <div
          ref={svgWrapRef}
          className="jianpu-svg-wrap"
          onClick={handleSvgClick}
          dangerouslySetInnerHTML={{ __html: activeSvg }}
        />
      ) : (
        <div className="placeholder">
          {svgRendering ? "正在生成 Dolce 原生简谱排印…" : "Dolce 原生排印暂不可用"}
        </div>
      )}
    </div>
  );
}
