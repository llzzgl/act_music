import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { DragEvent, PointerEvent as ReactPointerEvent } from "react";
import { OpenSheetMusicDisplay } from "opensheetmusicdisplay";
import * as api from "./api";
import type { Recognition, ScoreDoc, ScoreNote } from "./api";
import Playback from "./Playback";
import { JianpuView } from "./JianpuView";
import { VerificationPanel } from "./VerificationPanel";

const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

function noteName(pitch: number): string {
  return `${NOTE_NAMES[((pitch % 12) + 12) % 12]}${Math.floor(pitch / 12) - 1}`;
}

const STATUS_TEXT: Record<string, string> = {
  uploaded: "已上传",
  queued: "排队中",
  processing: "识别中…",
  needs_review: "需要人工校对",
  completed: "识别完成",
  failed: "识别失败",
};

const GRADE_TEXT: Record<string, string> = {
  A: "A · 高置信，可以直接生成伴奏",
  B: "B · 有个别偏差，建议先看一遍",
  C: "C · 多处缺失/时值异常，请先修正",
  D: "D · 没有得到可用乐谱，请重新上传",
};

const EMOTIONS = [
  { value: "neutral", label: "中性", tempo: null },
  { value: "passionate", label: "激情", tempo: 100 },
  { value: "solemn", label: "庄重", tempo: 72 },
  { value: "reverent", label: "肃穆", tempo: 60 },
  { value: "joyful", label: "欢乐", tempo: 112 },
] as const;

const KEY_PC_MAP: Record<string, number> = {
  C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5,
  "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11,
};

const THREE_ACCIDENTAL_KEYS = [
  { key: "Eb", minorKey: "Cm", label: "3降 · 1=E♭", minorLabel: "3降 · Cm", pc: 3 },
  { key: "Bb", minorKey: "Gm", label: "2降 · 1=B♭", minorLabel: "2降 · Gm", pc: 10 },
  { key: "F", minorKey: "Dm", label: "1降 · 1=F", minorLabel: "1降 · Dm", pc: 5 },
  { key: "C", minorKey: "Am", label: "无升降 · 1=C", minorLabel: "无升降 · Am", pc: 0 },
  { key: "G", minorKey: "Em", label: "1升 · 1=G", minorLabel: "1升 · Em", pc: 7 },
  { key: "D", minorKey: "Bm", label: "2升 · 1=D", minorLabel: "2升 · Bm", pc: 2 },
  { key: "A", minorKey: "F#m", label: "3升 · 1=A", minorLabel: "3升 · F#m", pc: 9 },
] as const;

function parseKeyTonic(keyLabel: string | undefined): { pc: number; isMinor: boolean } | null {
  if (!keyLabel) return null;
  const m = keyLabel.trim().match(/^([A-Ga-g][#b]?)\s*(major|maj|minor|min|m)?$/i);
  if (!m) return null;
  const raw = m[1].charAt(0).toUpperCase() + m[1].slice(1);
  const pc = KEY_PC_MAP[raw];
  if (pc === undefined) return null;
  const suffix = (m[2] ?? "").toLowerCase();
  return { pc, isMinor: suffix === "m" || suffix === "min" || suffix === "minor" };
}

function shortestSemitoneDelta(fromPc: number, toPc: number): number {
  let delta = ((toPc - fromPc) % 12 + 12) % 12;
  if (delta > 6) delta -= 12;
  return delta;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export default function App() {
  const [song, setSong] = useState<api.Song | null>(null);
  const [assetId, setAssetId] = useState<string | null>(null);
  const [run, setRun] = useState<Recognition | null>(null);
  const [xml, setXml] = useState<string | null>(null);
  const [scoreDoc, setScoreDoc] = useState<ScoreDoc | null>(null);
  const [scoreView, setScoreView] = useState<"staff" | "jianpu">("staff");
  const [revision, setRevision] = useState<api.Revision | null>(null);
  const [notes, setNotes] = useState<ScoreNote[]>([]);
  const [editMessage, setEditMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveNote, setSaveNote] = useState<string | null>(null);
  const [chords, setChords] = useState<api.ChordDoc | null>(null);
  const [chordBusy, setChordBusy] = useState(false);
  const [splitBeats, setSplitBeats] = useState<Record<number, string>>({});
  const [pattern, setPattern] = useState("texture");
  const [emotion, setEmotion] = useState("neutral");
  const [tempo, setTempo] = useState("");
  const [introBars, setIntroBars] = useState(4);
  const [outroBars, setOutroBars] = useState(4);
  const [bodyRepeats, setBodyRepeats] = useState(1);
  const [songSections, setSongSections] = useState(false);
  const [expressionOn, setExpressionOn] = useState(true);
  const [melodyMode, setMelodyMode] = useState<"throughout" | "guide">("guide");
  const [soundfonts, setSoundfonts] = useState<api.SoundfontInfo[]>([]);
  const [soundfont, setSoundfont] = useState<string>("");
  const [motifSections, setMotifSections] = useState(false);
  const [globalDensity, setGlobalDensity] = useState(false);
  const [interludeBars, setInterludeBars] = useState(0);
  const [interludeDevelopment, setInterludeDevelopment] = useState<"quote" | "sequence">("quote");
  const [segments, setSegments] = useState<api.PlaybackSegment[]>([]);
  const [segmentDraft, setSegmentDraft] = useState({
    name: "",
    start_bar: "1",
    end_bar: "1",
    start_offset_beats: "0",
    transition_bars: "1",
  });
  const [segmentsBusy, setSegmentsBusy] = useState(false);
  const [symbolDrafts, setSymbolDrafts] = useState<Record<number, string>>({});
  const [arrangement, setArrangement] = useState<api.Arrangement | null>(null);
  const [arrangementHistory, setArrangementHistory] = useState<api.Arrangement[]>([]);
  const [compareA, setCompareA] = useState("");
  const [compareB, setCompareB] = useState("");
  const [trimTail, setTrimTail] = useState(false);
  const [targetKey, setTargetKey] = useState("");
  const [transposeSemitones, setTransposeSemitones] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [kind, setKind] = useState<"staff" | "jianpu" | "auto">("auto");
  const [page, setPage] = useState<"upload" | "library">("upload");
  const [librarySongs, setLibrarySongs] = useState<api.SongSummary[]>([]);
  const [libraryLoading, setLibraryLoading] = useState(false);
  const [librarySearch, setLibrarySearch] = useState("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [libraryBatchMode, setLibraryBatchMode] = useState(false);
  const [librarySelectedIds, setLibrarySelectedIds] = useState<string[]>([]);
  const [libraryBusy, setLibraryBusy] = useState(false);
  const [renamingGroupKey, setRenamingGroupKey] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [libraryModal, setLibraryModal] = useState<
    | { kind: "delete"; songIds: string[]; title: string; versionCount: number }
    | { kind: "batchRename"; songIds: string[]; defaultTitle: string }
    | { kind: "renameVersion"; songId: string; defaultTitle: string }
    | null
  >(null);
  const [libraryModalInput, setLibraryModalInput] = useState("");
  const [duplicatePrompt, setDuplicatePrompt] = useState<{
    file: File;
    title: string;
    matches: api.SongSummary[];
  } | null>(null);
  const [secondaryBusy, setSecondaryBusy] = useState(false);
  const [verificationReport, setVerificationReport] = useState<api.ScoreVerificationReport | null>(null);
  const [activeIssueIndex, setActiveIssueIndex] = useState(0);
  const [verificationDecisions, setVerificationDecisions] = useState<Record<string, "kept" | unknown>>({});
  const [noteUndoStack, setNoteUndoStack] = useState<
    Array<{ notes: ScoreNote[]; decisions: Record<string, "kept" | unknown> }>
  >([]);
  const [focusedBBox, setFocusedBBox] = useState<api.VerificationBBox | null>(null);
  const [imageNaturalSize, setImageNaturalSize] = useState<{ width: number; height: number } | null>(null);
  const [selectedNoteIndex, setSelectedNoteIndex] = useState<number | null>(null);
  const [hasUnsavedEdits, setHasUnsavedEdits] = useState(false);
  const [playbackPos, setPlaybackPos] = useState<{
    arrangementBar: number;
    beatInBar: number;
    playing: boolean;
  } | null>(null);
  const [scoreFloating, setScoreFloating] = useState(false);
  const [scoreCollapsed, setScoreCollapsed] = useState(false);
  const [scoreFloatPos, setScoreFloatPos] = useState<{ x: number; y: number } | null>(null);
  const prevPlayingRef = useRef(false);
  const userDockedDuringPlayRef = useRef(false);
  const noteRowRefs = useRef<Record<number, HTMLTableRowElement | null>>({});
  const isJianpu =
    run?.engine === "rule_based_jianpu" ||
    run?.engine === "gemini_jianpu" ||
    run?.engine === "dolce_jianpu";
  const emotionProfile = EMOTIONS.find((item) => item.value === emotion) ?? EMOTIONS[0];

  useEffect(() => {
    api
      .getSoundfonts()
      .then((items) => {
        setSoundfonts(items);
        const def = items.find((item) => item.is_default) ?? items[0];
        if (def) setSoundfont((prev) => prev || def.id);
      })
      .catch(() => {
        /* ignore soundfont list error */
      });
  }, []);

  const detectStartBarOffset = useCallback(
    (barNumber: number): string => {
      if (!scoreDoc || !scoreDoc.measures.length) return "0";
      const idx = Math.min(Math.max(1, Math.round(barNumber)), scoreDoc.measures.length) - 1;
      const m = scoreDoc.measures[idx];
      if (!m) return "0";
      const barStart = m.start_beat;
      const barEnd = barStart + m.duration;
      const rhNotes = scoreDoc.notes.filter(
        (n) => n.start_beat >= barStart - 1e-6 && n.start_beat < barEnd - 1e-6 && n.voice === 0,
      );
      const candidates = rhNotes.length
        ? rhNotes
        : scoreDoc.notes.filter(
            (n) => n.start_beat >= barStart - 1e-6 && n.start_beat < barEnd - 1e-6,
          );
      if (!candidates.length) return "0";
      const firstBeat = Math.min(...candidates.map((n) => n.start_beat));
      const offset = Math.max(0, firstBeat - barStart);
      if (offset > 1e-4 && offset < m.duration - 1e-4) {
        return String(Number(offset.toFixed(2)));
      }
      return "0";
    },
    [scoreDoc],
  );

  useEffect(() => {
    setBodyRepeats(isJianpu ? 2 : 1);
    setSongSections(isJianpu);
    setScoreView(isJianpu ? "jianpu" : "staff");
  }, [isJianpu]);

  useEffect(() => {
    if (!isJianpu || !scoreDoc) return;
    const rawLyrics =
      (scoreDoc.metadata as { lyrics?: { line?: number }[] } | undefined)?.lyrics ?? [];
    const verseCount = new Set(rawLyrics.map((item) => item.line ?? 0)).size;
    if (verseCount >= 2) {
      setBodyRepeats(Math.min(8, verseCount));
    }
  }, [isJianpu, scoreDoc]);
  const scoreRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!xml || !scoreRef.current) return;
    const container = scoreRef.current;
    container.innerHTML = "";
    const osmd = new OpenSheetMusicDisplay(container, {
      autoResize: true,
      drawingParameters: "compacttight",
    });
    let cancelled = false;
    osmd
      .load(xml)
      .then(() => {
        if (!cancelled) osmd.render();
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(`乐谱渲染失败：${String(cause)}`);
      });
    return () => {
      cancelled = true;
    };
  }, [xml]);

  const refreshLibrarySongs = useCallback(async () => {
    setLibraryLoading(true);
    try {
      const items = await api.listSongs(undefined, 200);
      setLibrarySongs(items);
    } catch {
      /* ignore list error */
    } finally {
      setLibraryLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshLibrarySongs();
  }, [refreshLibrarySongs]);

  const loadSongById = useCallback(async (songId: string) => {
    setBusy(true);
    setError(null);
    setXml(null);
    setScoreDoc(null);
    setNotes([]);
    setSelectedNoteIndex(null);
    setHasUnsavedEdits(false);
    setPlaybackPos(null);
    setSaveNote(null);
    setVerificationReport(null);
    setActiveIssueIndex(0);
    setVerificationDecisions({});
    setNoteUndoStack([]);
    setFocusedBBox(null);
    setImageNaturalSize(null);
    setArrangement(null);
    setArrangementHistory([]);
    setChords(null);
    setSegments([]);
    setCompareA("");
    setCompareB("");
    setTargetKey("");
    setTransposeSemitones(0);
    try {
      const detail = await api.getSong(songId);
      setSong(detail);
      setRun(detail.latest_recognition);
      setAssetId(detail.latest_recognition?.source_asset_id ?? null);
      if (detail.current_revision) {
        const [doc, chordData, segData, arrList] = await Promise.all([
          api.getScoreDoc(songId),
          api.getChords(songId).catch(() => null),
          api.getSegments(songId).catch(() => []),
          api.listArrangements(songId).catch(() => []),
        ]);
        setRevision(doc.revision);
        setScoreDoc(doc.score);
        setNotes(doc.score.notes.map((note) => ({ ...note })));
        setChords(chordData);
        setSegments(segData);
        const readyArrs = arrList.filter(
          (item) => item.status === "ready" && (item.score?.total_bars ?? 0) > 0,
        );
        setArrangementHistory(readyArrs);
        if (readyArrs.length > 0) {
          setArrangement(readyArrs[0]);
          setCompareB(readyArrs[0].id);
        }
        api
          .getScoreVerification(songId)
          .then((res) => setVerificationReport(res.report))
          .catch(() => setVerificationReport(null));
        const recEngine = detail.latest_recognition?.engine ?? "";
        const needsRenderedScore =
          doc.revision.source === "manual" ||
          recEngine === "rule_based_jianpu" ||
          recEngine === "gemini_jianpu" ||
          recEngine === "dolce_jianpu";
        try {
          setXml(
            await api.getMusicXml(
              songId,
              needsRenderedScore ? "revision" : "recognition",
            ),
          );
        } catch (xmlCause) {
          setXml(null);
          setError(xmlCause instanceof Error ? xmlCause.message : String(xmlCause));
        }
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }, []);

  const proceedUploadAndRecognize = useCallback(async (file: File) => {
    setBusy(true);
    setError(null);
    setSong(null);
    setRun(null);
    setXml(null);
    setAssetId(null);
    setScoreDoc(null);
    setNotes([]);
    setSelectedNoteIndex(null);
    setHasUnsavedEdits(false);
    setPlaybackPos(null);
    setSaveNote(null);
    setVerificationReport(null);
    setActiveIssueIndex(0);
    setVerificationDecisions({});
    setNoteUndoStack([]);
    setFocusedBBox(null);
    setImageNaturalSize(null);
    try {
      const title = file.name.replace(/\.[^.]+$/, "");
      const created = await api.createSong(title);
      setSong(created);
      const asset = await api.uploadAsset(created.id, file);
      setAssetId(asset.id);
      const started = await api.startRecognition(
        created.id,
        asset.id,
        kind,
      );
      setRun(started);

      let current = started;
      for (let attempt = 0; attempt < 400; attempt += 1) {
        if (!["queued", "processing"].includes(current.status)) break;
        await sleep(1500);
        current = await api.getRecognition(started.id);
        setRun(current);
      }

      const detail = await api.getSong(created.id);
      setSong(detail);
      if (detail.current_revision) {
        const doc = await api.getScoreDoc(created.id);
        setRevision(doc.revision);
        const needsRenderedScore =
          doc.revision.source === "manual" ||
          current.engine === "rule_based_jianpu" ||
          current.engine === "gemini_jianpu" ||
          current.engine === "dolce_jianpu";
        setScoreDoc(doc.score);
        setNotes(doc.score.notes.map((note) => ({ ...note })));
        setSelectedNoteIndex(null);
        setHasUnsavedEdits(false);
        setChords(await api.getChords(created.id));
        setSegments(await api.getSegments(created.id));
        api
          .getScoreVerification(created.id)
          .then((res) => setVerificationReport(res.report))
          .catch(() => setVerificationReport(null));
        try {
          setXml(
            await api.getMusicXml(
              created.id,
              needsRenderedScore ? "revision" : "recognition",
            ),
          );
        } catch (xmlCause) {
          setXml(null);
          setError(xmlCause instanceof Error ? xmlCause.message : String(xmlCause));
        }
      }
      void refreshLibrarySongs();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }, [kind, refreshLibrarySongs]);

  const handleFile = useCallback(async (file: File) => {
    const title = file.name.replace(/\.[^.]+$/, "");
    setError(null);
    try {
      const matches = await api.findSongsByTitle(title);
      if (matches.length > 0) {
        setDuplicatePrompt({ file, title, matches });
        return;
      }
    } catch {
      /* if lookup fails, proceed directly */
    }
    void proceedUploadAndRecognize(file);
  }, [proceedUploadAndRecognize]);

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file) void handleFile(file);
  };

  const reset = () => {
    setSong(null);
    setRun(null);
    setXml(null);
    setAssetId(null);
    setScoreDoc(null);
    setRevision(null);
    setNotes([]);
    setSelectedNoteIndex(null);
    setHasUnsavedEdits(false);
    setPlaybackPos(null);
    setSaveNote(null);
    setChords(null);
    setSegments([]);
    setArrangement(null);
    setTargetKey("");
    setTransposeSemitones(0);
    setSplitBeats({});
    setVerificationReport(null);
    setActiveIssueIndex(0);
    setVerificationDecisions({});
    setNoteUndoStack([]);
    setFocusedBBox(null);
    setImageNaturalSize(null);
    setError(null);
  };

  const measureOf = (beat: number): number => {
    if (!scoreDoc) return 0;
    const measure = scoreDoc.measures.find(
      (item) => beat >= item.start_beat - 1e-6 && beat < item.start_beat + item.duration - 1e-6,
    );
    return measure?.measure_number ?? scoreDoc.measures.at(-1)?.measure_number ?? 0;
  };

  const pushUndoSnapshot = useCallback(() => {
    setNoteUndoStack((prev) => [
      ...prev.slice(-29),
      {
        notes: notes.map((n) => ({ ...n })),
        decisions: { ...verificationDecisions },
      },
    ]);
  }, [notes, verificationDecisions]);

  const handleUndo = useCallback(() => {
    setNoteUndoStack((prev) => {
      if (prev.length === 0) return prev;
      const last = prev[prev.length - 1];
      setNotes(last.notes.map((n) => ({ ...n })));
      setVerificationDecisions(last.decisions);
      setHasUnsavedEdits(true);
      setSaveNote("已撤销上一步修改（点击“保存新修订”或“保存修正”生效）");
      return prev.slice(0, -1);
    });
  }, []);

  const resolveIssueGlobalNoteIndex = useCallback(
    (issue: api.VerificationIssue): number | null => {
      if (issue.note_index === null) return null;
      if (issue.note_start_beat !== null) {
        const byBeat = notes.findIndex(
          (n) => Math.abs(n.start_beat - issue.note_start_beat!) < 1e-3,
        );
        if (byBeat >= 0) return byBeat;
      }
      if (!scoreDoc) return null;
      const measure = scoreDoc.measures.find((m) => m.measure_number === issue.bar_number);
      if (!measure) return null;
      const barEnd = measure.start_beat + measure.duration;
      const indicesInBar: number[] = [];
      notes.forEach((n, idx) => {
        if (n.start_beat >= measure.start_beat - 1e-4 && n.start_beat < barEnd - 1e-4) {
          indicesInBar.push(idx);
        }
      });
      return indicesInBar[issue.note_index] ?? null;
    },
    [notes, scoreDoc],
  );

  const locateVerificationIssue = useCallback(
    (issue: api.VerificationIssue) => {
      setFocusedBBox(issue.bbox ?? null);
      const globalIdx = resolveIssueGlobalNoteIndex(issue);
      if (globalIdx !== null) {
        setSelectedNoteIndex(globalIdx);
        noteRowRefs.current[globalIdx]?.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    },
    [resolveIssueGlobalNoteIndex],
  );

  const acceptVerificationCandidate = useCallback(
    (issue: api.VerificationIssue, value: unknown) => {
      pushUndoSnapshot();
      setVerificationDecisions((prev) => ({ ...prev, [issue.issue_id]: value }));
      const globalIdx = resolveIssueGlobalNoteIndex(issue);
      if (globalIdx !== null && typeof value === "number" && Number.isFinite(value)) {
        setNotes((current) =>
          current.map((note, idx) => {
            if (idx !== globalIdx) return note;
            if (issue.category === "pitch" || issue.category === "octave") {
              return { ...note, pitch: Math.round(value) };
            }
            if (issue.category === "duration" && value > 0.05) {
              return { ...note, duration: value };
            }
            return note;
          }),
        );
        setSelectedNoteIndex(globalIdx);
      }
      setHasUnsavedEdits(true);
      setSaveNote(null);
      setFocusedBBox(issue.bbox ?? null);
    },
    [pushUndoSnapshot, resolveIssueGlobalNoteIndex],
  );

  const keepOriginalIssue = useCallback(
    (issue: api.VerificationIssue) => {
      pushUndoSnapshot();
      setVerificationDecisions((prev) => ({ ...prev, [issue.issue_id]: "kept" }));
    },
    [pushUndoSnapshot],
  );

  const updateNote = (index: number, field: keyof ScoreNote, value: number) => {
    pushUndoSnapshot();
    setNotes((current) =>
      current.map((note, position) => (position === index ? { ...note, [field]: value } : note)),
    );
    setHasUnsavedEdits(true);
    setSaveNote(null);
  };

  const patchNote = (index: number, patch: Partial<ScoreNote>) => {
    pushUndoSnapshot();
    setNotes((current) =>
      current.map((note, position) => (position === index ? { ...note, ...patch } : note)),
    );
    setHasUnsavedEdits(true);
    setSaveNote(null);
  };

  const insertNote = (afterIndex: number, note: ScoreNote) => {
    pushUndoSnapshot();
    setNotes((current) => [
      ...current.slice(0, afterIndex + 1),
      note,
      ...current.slice(afterIndex + 1),
    ]);
    setSelectedNoteIndex(afterIndex + 1);
    setHasUnsavedEdits(true);
    setSaveNote(null);
  };

  const removeNote = (index: number) => {
    pushUndoSnapshot();
    setNotes((current) => current.filter((_, position) => position !== index));
    setSelectedNoteIndex((prev) => {
      if (prev === null) return null;
      if (prev === index) return null;
      return prev > index ? prev - 1 : prev;
    });
    setHasUnsavedEdits(true);
    setSaveNote(null);
  };

  const mergeWithNextNote = (index: number) => {
    if (index < 0 || index + 1 >= notes.length) return;
    const cur = notes[index];
    const next = notes[index + 1];
    const mergedEnd = Math.max(
      cur.start_beat + cur.duration,
      next.start_beat + next.duration,
    );
    const mergedDuration = Number(Math.max(0.25, mergedEnd - cur.start_beat).toFixed(4));
    pushUndoSnapshot();
    setNotes((current) =>
      current
        .map((note, position) =>
          position === index ? { ...note, duration: mergedDuration } : note,
        )
        .filter((_, position) => position !== index + 1),
    );
    setHasUnsavedEdits(true);
    setSaveNote(null);
  };

  const addNote = () => {
    pushUndoSnapshot();
    const measure = scoreDoc?.measures.at(-1);
    setNotes((current) => {
      const next = [
        ...current,
        {
          pitch: 60,
          start_beat: measure?.start_beat ?? 0,
          duration: 1,
          velocity: 80,
          voice: 0,
          part_id: "P1",
          staff_id: 1,
          voice_id: 1,
          tie: "none",
        },
      ];
      setSelectedNoteIndex(next.length - 1);
      return next;
    });
    setHasUnsavedEdits(true);
    setSaveNote(null);
  };

  const saveEdits = async () => {
    if (!song || !scoreDoc) return;
    setSaving(true);
    setError(null);
    try {
      const result = await api.patchScore(song.id, { ...scoreDoc, notes }, editMessage);
      setSaveNote(`已保存为修订 v${result.revision.revision_no}（${result.revision.note_count} 个音符）`);
      setHasUnsavedEdits(false);
      setVerificationDecisions({});
      const [detail, doc, exported] = await Promise.all([
        api.getSong(song.id),
        api.getScoreDoc(song.id),
        api.getMusicXml(song.id, "revision").catch(() => null),
      ]);
      setSong(detail);
      setRevision(doc.revision);
      setXml(exported);
      setScoreDoc(doc.score);
      setNotes(doc.score.notes.map((note) => ({ ...note })));
      setChords(await api.getChords(song.id));
      setSegments(await api.getSegments(song.id));
      api
        .getScoreVerification(song.id)
        .then((res) => setVerificationReport(res.report))
        .catch(() => null);
      setArrangement(null);
      void refreshLibrarySongs();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSaving(false);
    }
  };

  const batchConfirmHighConfidence = async () => {
    if (!song) return;
    setSaving(true);
    setError(null);
    try {
      const res = await api.applyScoreVerification(song.id, {
        decisions: verificationDecisions,
        accept_high_confidence: true,
        min_confidence: 0.8,
        message: editMessage || "批量确认高置信度智能校验建议",
      });
      setSaveNote(
        `已批量确认 ${res.applied_count} 项建议，保存为修订 v${res.revision.revision_no}`,
      );
      setHasUnsavedEdits(false);
      setVerificationDecisions({});
      setVerificationReport(res.report);
      const [detail, doc, exported] = await Promise.all([
        api.getSong(song.id),
        api.getScoreDoc(song.id),
        api.getMusicXml(song.id, "revision").catch(() => null),
      ]);
      setSong(detail);
      setRevision(doc.revision);
      setXml(exported);
      setScoreDoc(doc.score);
      setNotes(doc.score.notes.map((note) => ({ ...note })));
      setChords(await api.getChords(song.id));
      setSegments(await api.getSegments(song.id));
      setArrangement(null);
      void refreshLibrarySongs();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSaving(false);
    }
  };

  const handleRunSecondaryVerification = async () => {
    if (!song) return;
    setSecondaryBusy(true);
    setError(null);
    try {
      const res = await api.runSecondaryVerification(song.id);
      setVerificationReport(res.report);
      setActiveIssueIndex(0);
      const triggered = Number(res.secondary_stats?.bars_checked ?? 0);
      const crossValidated = Number(
        res.secondary_stats?.cross_validated_issues ?? res.secondary_stats?.issues_added ?? 0,
      );
      if (triggered > 0) {
        setSaveNote(
          `局部疑点二次识别完成：共检查 ${triggered} 个可疑小节，新增 ${crossValidated} 条交叉验证建议`,
        );
      } else {
        setSaveNote("当前未发现需要二次识别的局部疑点");
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSecondaryBusy(false);
    }
  };

  const chooseChord = async (index: number, candidate: api.ChordCandidate) => {
    if (!song) return;
    setChordBusy(true);
    setError(null);
    try {
      setChords(
        await api.patchChord(song.id, index, {
          root_pc: candidate.root_pc,
          quality: candidate.quality,
          inversion: candidate.inversion,
        }),
      );
      setArrangement(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setChordBusy(false);
    }
  };

  const splitChordWindow = async (index: number) => {
    if (!song) return;
    const beat = Number(splitBeats[index]);
    if (!Number.isFinite(beat) || beat <= 0) {
      setError("拆分位置需要是大于 0 的拍数");
      return;
    }
    setChordBusy(true);
    setError(null);
    try {
      setChords(await api.splitChord(song.id, index, beat));
      setArrangement(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setChordBusy(false);
    }
  };

  const editChordSymbol = async (index: number) => {
    if (!song) return;
    const symbol = (symbolDrafts[index] ?? "").trim();
    if (!symbol) return;
    setChordBusy(true);
    setError(null);
    try {
      setChords(await api.patchChord(song.id, index, { symbol }));
      setArrangement(null);
      const next = { ...symbolDrafts };
      delete next[index];
      setSymbolDrafts(next);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setChordBusy(false);
    }
  };

  const restoreAllChords = async () => {
    if (!song) return;
    setChordBusy(true);
    setError(null);
    try {
      setChords(await api.restoreChords(song.id));
      setArrangement(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setChordBusy(false);
    }
  };

  const refreshArrangementHistory = async (songId: string) => {
    try {
      const items = await api.listArrangements(songId);
      setArrangementHistory(
        items.filter((item) => item.status === "ready" && (item.score?.total_bars ?? 0) > 0),
      );
    } catch {
      setArrangementHistory([]);
    }
  };

  useEffect(() => {
    if (!song) {
      setArrangementHistory([]);
      setCompareA("");
      setCompareB("");
      return;
    }
    void refreshArrangementHistory(song.id);
  }, [song?.id]);

  const generateArrangement = async () => {
    if (!song) return;
    setChordBusy(true);
    setError(null);
    try {
      const created = await api.createArrangement(song.id, {
        pattern,
        emotion,
        tempo: tempo.trim() ? Number(tempo) : null,
        intro_bars: introBars,
        outro_bars: outroBars,
        body_repeats: bodyRepeats,
        song_sections: songSections,
        expression: expressionOn,
        melody_mode: melodyMode,
        motif_sections: motifSections,
        global_density: globalDensity,
        interlude_bars: interludeBars,
        interlude_development: interludeDevelopment,
        soundfont: soundfont || null,
        trim_tail: trimTail,
        render_audio: true,
        transpose_semitones: transposeSemitones,
        target_key: targetKey || null,
      });
      setArrangement(created);
      setCompareB(created.id);
      if (created.score.segments) setSegments(created.score.segments);
      await refreshArrangementHistory(song.id);
      void refreshLibrarySongs();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setChordBusy(false);
    }
  };

  const deleteArrangementById = async (arrangementId: string) => {
    if (!song) return;
    setChordBusy(true);
    setError(null);
    try {
      await api.deleteArrangement(arrangementId);
      setArrangement((prev) => (prev?.id === arrangementId ? null : prev));
      setCompareA((prev) => (prev === arrangementId ? "" : prev));
      setCompareB((prev) => (prev === arrangementId ? "" : prev));
      await refreshArrangementHistory(song.id);
      void refreshLibrarySongs();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setChordBusy(false);
    }
  };

  const segmentPayload = (items: api.PlaybackSegment[]) =>
    items.map((item) => ({
      name: item.name,
      start_bar: item.start_bar,
      end_bar: item.end_bar,
      start_offset_beats: item.start_offset_beats,
      transition_bars: item.transition_bars,
    }));

  const addSegment = async () => {
    if (!song) return;
    const startBar = Number(segmentDraft.start_bar);
    const endBar = Number(segmentDraft.end_bar);
    const offset = Number(segmentDraft.start_offset_beats);
    const transition = Number(segmentDraft.transition_bars);
    if (![startBar, endBar, offset, transition].every(Number.isFinite)) {
      setError("段落的小节和拍位必须是数字");
      return;
    }
    setSegmentsBusy(true);
    setError(null);
    try {
      const saved = await api.putSegments(song.id, [
        ...segmentPayload(segments),
        {
          name: segmentDraft.name.trim() || `段落 ${segments.length + 1}`,
          start_bar: startBar,
          end_bar: endBar,
          start_offset_beats: offset,
          transition_bars: transition,
        },
      ]);
      setSegments(saved);
      setSegmentDraft({
        name: "",
        start_bar: String(startBar),
        end_bar: String(Math.min(endBar + 4, scoreDoc?.measures.length ?? endBar + 4)),
        start_offset_beats: "0",
        transition_bars: String(transition),
      });
      setArrangement(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSegmentsBusy(false);
    }
  };

  const removeSegment = async (index: number) => {
    if (!song) return;
    setSegmentsBusy(true);
    setError(null);
    try {
      const saved = await api.putSegments(
        song.id,
        segmentPayload(segments.filter((_, position) => position !== index)),
      );
      setSegments(saved);
      setArrangement(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSegmentsBusy(false);
    }
  };

  useEffect(() => {
    const isPlaying = Boolean(playbackPos?.playing);
    if (isPlaying && !prevPlayingRef.current) {
      userDockedDuringPlayRef.current = false;
      if (!scoreFloating && !userDockedDuringPlayRef.current) {
        setScoreFloating(true);
        setScoreCollapsed(false);
        setScoreFloatPos((prev) =>
          prev ?? {
            x: Math.max(16, (typeof window !== "undefined" ? window.innerWidth : 1280) - 620),
            y: 16,
          },
        );
      }
    }
    prevPlayingRef.current = isPlaying;
  }, [playbackPos?.playing, scoreFloating]);

  const toggleFloating = () => {
    setScoreFloating((prev) => {
      const next = !prev;
      if (next) {
        setScoreFloatPos((pos) =>
          pos ?? {
            x: Math.max(16, (typeof window !== "undefined" ? window.innerWidth : 1280) - 620),
            y: 16,
          },
        );
      } else if (playbackPos?.playing) {
        userDockedDuringPlayRef.current = true;
      }
      return next;
    });
  };

  const startScoreDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!scoreFloating) return;
    const target = event.target as HTMLElement | null;
    if (target && target.closest("button, a, input, select")) return;
    event.preventDefault();
    const originX = scoreFloatPos?.x ?? Math.max(16, window.innerWidth - 620);
    const originY = scoreFloatPos?.y ?? 16;
    const startX = event.clientX;
    const startY = event.clientY;
    const onMove = (moveEvent: PointerEvent) => {
      const nextX = Math.min(Math.max(8, originX + moveEvent.clientX - startX), Math.max(8, window.innerWidth - 280));
      const nextY = Math.min(Math.max(8, originY + moveEvent.clientY - startY), Math.max(8, window.innerHeight - 60));
      setScoreFloatPos({ x: nextX, y: nextY });
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const activeIntroBars = Number(arrangement?.config?.intro_bars ?? 0);
  let activeScoreBar: number | null = null;
  let activeScoreBeat: number | null = null;
  if (
    playbackPos &&
    scoreDoc &&
    scoreDoc.measures.length > 0 &&
    (playbackPos.playing || playbackPos.arrangementBar > 1 || playbackPos.beatInBar > 0)
  ) {
    const bodyBar = playbackPos.arrangementBar - activeIntroBars;
    if (bodyBar >= 1) {
      const scoreBar = ((bodyBar - 1) % scoreDoc.measures.length) + 1;
      const m = scoreDoc.measures[scoreBar - 1];
      activeScoreBar = scoreBar;
      activeScoreBeat = m
        ? m.start_beat + Math.min(playbackPos.beatInBar, Math.max(0, m.duration - 0.01))
        : null;
    }
  }

  const grade = run?.grade ?? song?.latest_recognition?.grade ?? null;
  const warnings = run?.warnings ?? song?.latest_recognition?.warnings ?? [];
  const issues = run?.issues ?? song?.latest_recognition?.issues ?? [];
  const status = run?.status ?? song?.status ?? "uploaded";
  const lyricHints =
    ((scoreDoc?.metadata as {
      lyrics?: { bar: number; text: string; confidence?: number; line?: number }[];
    })?.lyrics ?? []);
  const hasMultiVerse = new Set(lyricHints.map((item) => item.line ?? 0)).size > 1;

  const groupedLibrarySongs = useMemo(() => {
    const q = librarySearch.trim().toLowerCase();
    const filtered = q
      ? librarySongs.filter(
          (item) =>
            item.title.toLowerCase().includes(q) ||
            (item.key_label ?? "").toLowerCase().includes(q) ||
            (item.engine ?? "").toLowerCase().includes(q),
        )
      : librarySongs;
    const groups: Array<{ key: string; title: string; items: api.SongSummary[] }> = [];
    const byKey = new Map<string, { key: string; title: string; items: api.SongSummary[] }>();
    for (const item of filtered) {
      const displayTitle = item.title.trim() || "未命名曲目";
      const normKey = displayTitle.toLowerCase();
      let group = byKey.get(normKey);
      if (!group) {
        group = { key: normKey, title: displayTitle, items: [] };
        byKey.set(normKey, group);
        groups.push(group);
      }
      group.items.push(item);
    }
    return groups;
  }, [librarySongs, librarySearch]);

  const sameTitleSongs = useMemo(() => {
    if (!song) return [];
    const norm = (song.title.trim() || "未命名曲目").toLowerCase();
    return librarySongs.filter(
      (item) => (item.title.trim() || "未命名曲目").toLowerCase() === norm,
    );
  }, [librarySongs, song]);

  const visibleLibraryIds = useMemo(
    () => groupedLibrarySongs.flatMap((group) => group.items.map((item) => item.id)),
    [groupedLibrarySongs],
  );

  const allVisibleSelected =
    visibleLibraryIds.length > 0 &&
    visibleLibraryIds.every((id) => librarySelectedIds.includes(id));

  const toggleGroupSelection = (items: api.SongSummary[]) => {
    const ids = items.map((item) => item.id);
    setLibrarySelectedIds((prev) => {
      const allIn = ids.every((id) => prev.includes(id));
      if (allIn) {
        return prev.filter((id) => !ids.includes(id));
      }
      return Array.from(new Set([...prev, ...ids]));
    });
  };

  const toggleSelectAllVisible = () => {
    if (allVisibleSelected) {
      setLibrarySelectedIds((prev) => prev.filter((id) => !visibleLibraryIds.includes(id)));
    } else {
      setLibrarySelectedIds((prev) => Array.from(new Set([...prev, ...visibleLibraryIds])));
    }
  };

  const handleRenameSongs = async (songIds: string[], nextTitle: string) => {
    const trimmed = nextTitle.trim();
    if (!trimmed) {
      setError("曲名不能为空");
      return;
    }
    setLibraryBusy(true);
    setError(null);
    try {
      if (songIds.length === 1) {
        await api.renameSong(songIds[0], trimmed);
      } else {
        await api.batchSongs({ action: "rename", song_ids: songIds, title: trimmed });
      }
      if (song && songIds.includes(song.id)) {
        setSong((prev) => (prev ? { ...prev, title: trimmed } : prev));
      }
      setRenamingGroupKey(null);
      setRenameDraft("");
      setLibraryModal(null);
      setLibraryModalInput("");
      await refreshLibrarySongs();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLibraryBusy(false);
    }
  };

  const handleDeleteSongs = async (songIds: string[]) => {
    if (songIds.length === 0) return;
    setLibraryBusy(true);
    setError(null);
    try {
      if (songIds.length === 1) {
        await api.deleteSong(songIds[0]);
      } else {
        await api.batchSongs({ action: "delete", song_ids: songIds });
      }
      setLibrarySelectedIds((prev) => prev.filter((id) => !songIds.includes(id)));
      setLibraryModal(null);
      const remaining = librarySongs.filter((item) => !songIds.includes(item.id));
      await refreshLibrarySongs();
      if (song && songIds.includes(song.id)) {
        if (remaining.length > 0) {
          await loadSongById(remaining[0].id);
        } else {
          reset();
        }
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLibraryBusy(false);
    }
  };

  const workbenchNode = song ? (
    <>
        <main className="workbench">
          <aside className="panel quality">
            <div className="panel-title">
              <h2>识别质量</h2>
              <button className="link" onClick={reset} disabled={busy}>
                换一张
              </button>
            </div>
            <div className={`grade grade-${grade ?? "?"}`}>
              {grade ? GRADE_TEXT[grade] ?? grade : "等待识别结果"}
            </div>
            <dl className="facts">
              <dt>文件</dt>
              <dd>{song.title}</dd>
              <dt>状态</dt>
              <dd>{STATUS_TEXT[status] ?? status}</dd>
              {run?.engine && (
                <>
                  <dt>识别引擎</dt>
                  <dd>
                    {run.engine} {run.engine_version}
                  </dd>
                </>
              )}
              {song.current_revision && (
                <>
                  <dt>小节 / 音符</dt>
                  <dd>
                    {song.current_revision.measure_count} / {song.current_revision.note_count}
                  </dd>
                  <dt>调性</dt>
                  <dd>{song.current_revision.key_label}</dd>
                </>
              )}
            </dl>

            {issues.length > 0 && (
              <section>
                <h3>需要检查的位置</h3>
                <ul className="issues">
                  {issues.map((issue, index) => (
                    <li key={`${issue.kind}-${index}`}>
                      {issue.measure ? <b>第 {issue.measure} 小节</b> : <b>整体</b>}
                      <span>{issue.message}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {warnings.length > 0 && (
              <section>
                <h3>识别提示</h3>
                <ul className="warnings">
                  {warnings.map((warning) => (
                    <li key={warning}>{warning}</li>
                  ))}
                </ul>
              </section>
            )}

            {run?.errors && run.errors.length > 0 && (
              <section>
                <h3>错误</h3>
                <ul className="warnings">
                  {run.errors.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </section>
            )}

            <p className="hint">
              识别结果不是最终乐谱；下一步是在这里逐小节校对音符与和弦，再生成伴奏。
            </p>
          </aside>

          <section className="panel image-panel">
            <div className="panel-title">
              <h2>原始乐谱</h2>
              {focusedBBox && (
                <button className="link" onClick={() => setFocusedBBox(null)}>
                  清除定位框
                </button>
              )}
            </div>
            {assetId ? (
              <div className="image-bbox-wrap">
                <img
                  src={api.assetFileUrl(assetId)}
                  alt="上传的乐谱"
                  onLoad={(e) =>
                    setImageNaturalSize({
                      width: e.currentTarget.naturalWidth,
                      height: e.currentTarget.naturalHeight,
                    })
                  }
                />
                {focusedBBox &&
                  (focusedBBox.normalized ||
                    (imageNaturalSize &&
                      imageNaturalSize.width > 0 &&
                      imageNaturalSize.height > 0)) && (
                    <div
                      className="image-bbox-highlight"
                      style={{
                        left: `${
                          focusedBBox.normalized
                            ? focusedBBox.x * 100
                            : (focusedBBox.x / imageNaturalSize!.width) * 100
                        }%`,
                        top: `${
                          focusedBBox.normalized
                            ? focusedBBox.y * 100
                            : (focusedBBox.y / imageNaturalSize!.height) * 100
                        }%`,
                        width: `${
                          focusedBBox.normalized
                            ? focusedBBox.width * 100
                            : (focusedBBox.width / imageNaturalSize!.width) * 100
                        }%`,
                        height: `${
                          focusedBBox.normalized
                            ? focusedBBox.height * 100
                            : (focusedBBox.height / imageNaturalSize!.height) * 100
                        }%`,
                      }}
                    />
                  )}
              </div>
            ) : (
              <div className="placeholder">图片加载中…</div>
            )}
          </section>

          {scoreFloating && (
            <section className="panel score-panel-docked-placeholder">
              <div className="panel-title">
                <h2>乐谱预览已浮动</h2>
                <button className="link" onClick={toggleFloating}>
                  停回此处
                </button>
              </div>
              <p className="hint">当前预览窗口正在页面上方浮动显示，可自由拖动或收起。</p>
            </section>
          )}

          <section
            className={`panel score-panel${scoreFloating ? " is-floating" : ""}${scoreCollapsed ? " is-collapsed" : ""}`}
            style={
              scoreFloating && scoreFloatPos
                ? { left: scoreFloatPos.x, top: scoreFloatPos.y }
                : undefined
            }
          >
            <div
              className={`panel-title${scoreFloating ? " score-panel-drag-handle" : ""}`}
              onPointerDown={startScoreDrag}
              title={scoreFloating ? "按住标题栏可拖动预览窗口位置" : undefined}
            >
              <div className="score-panel-heading">
                {scoreFloating && <span className="drag-grip" aria-hidden="true">⋮⋮</span>}
                <h2>
                  {revision?.source === "manual"
                    ? `修正后的乐谱（v${revision.revision_no}）`
                    : isJianpu
                      ? "简谱识别结果"
                      : "识别后的乐谱"}
                </h2>
                {activeScoreBar !== null && (
                  <span className="playing-bar-badge">
                    播放中 · 第 {activeScoreBar} 小节
                  </span>
                )}
              </div>
              <div className="score-panel-actions">
                <div className="score-tabs">
                  <button
                    className={scoreView === "staff" ? "active" : ""}
                    onClick={() => setScoreView("staff")}
                  >
                    五线谱
                  </button>
                  <button
                    className={scoreView === "jianpu" ? "active" : ""}
                    onClick={() => setScoreView("jianpu")}
                  >
                    简谱
                  </button>
                </div>
                {song && revision && (
                  <a className="muted" href={api.musicXmlDownloadUrl(song.id)}>
                    MusicXML
                  </a>
                )}
                <button
                  type="button"
                  className="window-btn"
                  onClick={toggleFloating}
                  title={scoreFloating ? "停回页面网格布局" : "设为可拖动浮动窗口"}
                >
                  {scoreFloating ? "停回页面" : "浮动窗口"}
                </button>
                <button
                  type="button"
                  className="window-btn"
                  onClick={() => setScoreCollapsed((prev) => !prev)}
                >
                  {scoreCollapsed ? "展开" : "收起"}
                </button>
              </div>
            </div>
            {!scoreCollapsed && (
              <div className="score-panel-body">
                {isJianpu && (
                  <p className="hint">
                    可直接点击下方简谱中的任意音符，按唱名（1–7）、升降号、八度与拍数修改，修改会即时反映在预览中；播放时红框会随小节和音符移动。
                  </p>
                )}
                {busy && !xml && <div className="placeholder">正在识别，请稍候…</div>}
                {!busy && !xml && status !== "queued" && status !== "processing" && (
                  <div className="placeholder">还没有可显示的乐谱</div>
                )}
                <div
                  ref={scoreRef}
                  className="osmd"
                  style={{ display: scoreView === "staff" ? "block" : "none" }}
                />
                {scoreView === "jianpu" && scoreDoc && (
                  <JianpuView
                    songId={song.id}
                    score={scoreDoc}
                    notes={notes}
                    selectedNoteIndex={selectedNoteIndex}
                    suspiciousNoteIndices={
                      new Set(
                        (verificationReport?.issues ?? [])
                          .map((it) => resolveIssueGlobalNoteIndex(it))
                          .filter((idx): idx is number => idx !== null),
                      )
                    }
                    onSelectNote={setSelectedNoteIndex}
                    onUpdateNote={patchNote}
                    onRemoveNote={removeNote}
                    onInsertNote={insertNote}
                    onMergeNextNote={mergeWithNextNote}
                    onSaveEdits={() => void saveEdits()}
                    saving={saving}
                    hasUnsavedEdits={hasUnsavedEdits}
                    saveNote={saveNote}
                    activeBar={activeScoreBar}
                    activeBeat={activeScoreBeat}
                    playing={Boolean(playbackPos?.playing)}
                  />
                )}
                {scoreView === "jianpu" && !scoreDoc && (
                  <div className="placeholder">识别完成后可查看简谱</div>
                )}
              </div>
            )}
          </section>
        </main>

        <VerificationPanel
          report={verificationReport}
          activeIssueIndex={activeIssueIndex}
          onSelectIssueIndex={setActiveIssueIndex}
          onLocateIssue={locateVerificationIssue}
          onAcceptCandidate={acceptVerificationCandidate}
          onKeepOriginal={keepOriginalIssue}
          onUndo={handleUndo}
          canUndo={noteUndoStack.length > 0}
          onBatchHighConfidence={() => void batchConfirmHighConfidence()}
          onSaveRevision={() => void saveEdits()}
          onRunSecondaryVerification={() => void handleRunSecondaryVerification()}
          secondaryBusy={secondaryBusy}
          saving={saving}
          hasPendingChanges={
            hasUnsavedEdits || Object.keys(verificationDecisions).length > 0
          }
          decisions={verificationDecisions}
        />

        <section className="panel editor">
          <div className="panel-title">
            <h2>音符校对</h2>
            <span className="muted">保存为新修订，识别原稿不会被覆盖</span>
          </div>
          {!scoreDoc && <div className="placeholder">识别完成后可逐音符校对</div>}
          {scoreDoc && (
            <>
              <div className="editor-toolbar">
                <button onClick={addNote} disabled={saving}>
                  添加音符
                </button>
                <input
                  className="message-input"
                  placeholder="修订说明（可选，例如“第 2 小节第三个音应为 D”）"
                  value={editMessage}
                  maxLength={200}
                  onChange={(event) => setEditMessage(event.target.value)}
                />
                <button className="primary" onClick={() => void saveEdits()} disabled={saving}>
                  {saving ? "保存中…" : "保存修正"}
                </button>
                {saveNote && <span className="save-note">{saveNote}</span>}
              </div>
              <div className="note-table-wrap">
                <table className="note-table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>小节</th>
                      <th>音高 (MIDI)</th>
                      <th>音名</th>
                      <th>开始拍</th>
                      <th>时值（拍）</th>
                      <th>声部</th>
                      <th>谱表</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {notes.map((note, index) => (
                      <tr
                        key={index}
                        ref={(el) => {
                          noteRowRefs.current[index] = el;
                        }}
                        className={selectedNoteIndex === index ? "is-selected" : ""}
                        onClick={() => setSelectedNoteIndex(index)}
                      >
                        <td>{index + 1}</td>
                        <td>{measureOf(note.start_beat)}</td>
                        <td>
                          <input
                            type="number"
                            min={12}
                            max={108}
                            value={note.pitch}
                            onChange={(event) =>
                              updateNote(index, "pitch", Number(event.target.value))
                            }
                          />
                        </td>
                        <td className="note-name">{noteName(note.pitch)}</td>
                        <td>
                          <input
                            type="number"
                            step="0.25"
                            min={0}
                            value={note.start_beat}
                            onChange={(event) =>
                              updateNote(index, "start_beat", Number(event.target.value))
                            }
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.25"
                            min={0.25}
                            value={note.duration}
                            onChange={(event) =>
                              updateNote(index, "duration", Number(event.target.value))
                            }
                          />
                        </td>
                        <td>
                          <select
                            value={note.voice_id}
                            onChange={(event) =>
                              updateNote(index, "voice_id", Number(event.target.value))
                            }
                          >
                            <option value={1}>右手 1</option>
                            <option value={2}>左手 2</option>
                          </select>
                        </td>
                        <td>
                          <select
                            value={note.staff_id}
                            onChange={(event) =>
                              updateNote(index, "staff_id", Number(event.target.value))
                            }
                          >
                            <option value={1}>1</option>
                            <option value={2}>2</option>
                          </select>
                        </td>
                        <td>
                          <button className="link danger" onClick={() => removeNote(index)}>
                            删除
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="hint">
                当前支持音高、开始拍、时值、声部、谱表与增删音符；拍号与小节网格修改留到后续里程碑。
                保存后会生成新的 ScoreRevision，旧的和弦分析与伴奏会被标记为过期。
              </p>
            </>
          )}
        </section>

        <section className="panel chords">
          <div className="panel-title">
            <h2>和弦与伴奏</h2>
            <span className="muted">候选由分析引擎给出；选择候选即人工锁定该窗口</span>
          </div>
          {!chords && <div className="placeholder">识别完成后可查看和弦候选</div>}
          {chords && (
            <>
              <div className="chord-summary">
                <span>调性 {chords.key_signature}</span>
                <span>调中心 {chords.tonal_center}</span>
                {chords.warnings.map((warning) => (
                  <span key={warning} className="warning">
                    {warning}
                  </span>
                ))}
                <button className="link" onClick={() => void restoreAllChords()} disabled={chordBusy}>
                  恢复自动分析
                </button>
              </div>
              <div className="note-table-wrap">
                <table className="note-table chord-table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>小节</th>
                      <th>拍位</th>
                      <th>时值</th>
                      <th>和弦</th>
                      <th>候选</th>
                      <th>拆分</th>
                      <th>状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {chords.windows.map((window, index) => (
                      <tr key={index} className={window.source === "manual" ? "manual" : ""}>
                        <td>{index + 1}</td>
                        <td>{measureOf(window.start_beat)}</td>
                        <td>{window.start_beat}</td>
                        <td>{window.duration}</td>
                        <td className="chord-symbol">
                          <input
                            value={symbolDrafts[index] ?? window.symbol}
                            disabled={chordBusy}
                            onChange={(event) =>
                              setSymbolDrafts({ ...symbolDrafts, [index]: event.target.value })
                            }
                            onKeyDown={(event) => {
                              if (event.key === "Enter") void editChordSymbol(index);
                            }}
                            onBlur={() => {
                              if ((symbolDrafts[index] ?? window.symbol) !== window.symbol) {
                                void editChordSymbol(index);
                              }
                            }}
                          />
                        </td>
                        <td className="candidates">
                          {window.candidates.slice(0, 3).map((candidate, position) => (
                            <button
                              key={position}
                              title={`分析得分 ${candidate.score.toFixed(3)}`}
                              disabled={chordBusy}
                              onClick={() => void chooseChord(index, candidate)}
                            >
                              {candidate.symbol}
                            </button>
                          ))}
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.5"
                            min={0.5}
                            placeholder="拍"
                            value={splitBeats[index] ?? ""}
                            onChange={(event) =>
                              setSplitBeats({ ...splitBeats, [index]: event.target.value })
                            }
                          />
                          <button
                            className="link"
                            disabled={chordBusy}
                            onClick={() => void splitChordWindow(index)}
                          >
                            拆分
                          </button>
                        </td>
                        <td>
                          {window.source === "manual"
                            ? "人工"
                            : window.source === "printed"
                              ? "谱面和弦"
                              : "推断"}
                          {window.is_locked ? " · 已锁定" : ""}
                          {window.source !== "manual" && window.confidence != null
                            ? ` · ${Math.round(window.confidence * 100)}%`
                            : ""}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="editor-toolbar">
                <label>
                  情绪
                  <select
                    value={emotion}
                    onChange={(event) => setEmotion(event.target.value)}
                  >
                    {EMOTIONS.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}{item.tempo ? ` · 推荐 ${item.tempo}` : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  伴奏型
                  <select value={pattern} onChange={(event) => setPattern(event.target.value)}>
                    <option value="arpeggio">分解和弦</option>
                    <option value="block">柱式和弦</option>
                    <option value="bass_chord">低音加和弦</option>
                    <option value="texture">旋律引导 + 乐句织体</option>
                  </select>
                </label>
                <label>
                  钢琴音色
                  <select value={soundfont} onChange={(event) => setSoundfont(event.target.value)}>
                    {soundfonts.length === 0 && <option value="">默认音色</option>}
                    {soundfonts.map((sf) => (
                      <option key={sf.id} value={sf.id}>
                        {sf.name}（{sf.size_mb} MB）
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  旋律
                  <select
                    value={melodyMode}
                    onChange={(event) => setMelodyMode(event.target.value as "throughout" | "guide")}
                  >
                    <option value="throughout">全程主旋律</option>
                    <option value="guide">只在乐句/段落起点引导</option>
                  </select>
                </label>
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={expressionOn}
                    onChange={(event) => setExpressionOn(event.target.checked)}
                  />
                  力度/踏板/加花
                </label>
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={motifSections}
                    onChange={(event) => setMotifSections(event.target.checked)}
                  />
                  动机前奏/尾奏
                </label>
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={globalDensity}
                    onChange={(event) => setGlobalDensity(event.target.checked)}
                  />
                  按段落密度增减伴奏
                </label>
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={trimTail}
                    onChange={(event) => setTrimTail(event.target.checked)}
                  />
                  裁剪混响尾音
                </label>
                <label>
                  速度
                  <input
                    type="number"
                    min={20}
                    max={240}
                    placeholder={emotionProfile.tempo ? `推荐 ${emotionProfile.tempo}` : "乐谱速度"}
                    value={tempo}
                    onChange={(event) => setTempo(event.target.value)}
                  />
                  <span className="hint">
                    {emotionProfile.tempo
                      ? `留空使用 ${emotionProfile.tempo} BPM`
                      : "留空使用乐谱速度"}
                  </span>
                </label>
                <label title="在三升三降内选择目标调性，自动移调主旋律与和弦后再编配生成">
                  升降调（三升三降）
                  <select
                    value={targetKey}
                    onChange={(event) => {
                      const nextKey = event.target.value;
                      setTargetKey(nextKey);
                      if (!nextKey) {
                        setTransposeSemitones(0);
                        return;
                      }
                      const orig = parseKeyTonic(scoreDoc?.key);
                      const picked = parseKeyTonic(nextKey);
                      if (orig && picked) {
                        setTransposeSemitones(shortestSemitoneDelta(orig.pc, picked.pc));
                      }
                    }}
                  >
                    <option value="">
                      原调（{scoreDoc?.key ?? chords.key_signature}）
                    </option>
                    {THREE_ACCIDENTAL_KEYS.map((item) => {
                      const orig = parseKeyTonic(scoreDoc?.key);
                      const isMinor = Boolean(orig?.isMinor);
                      const value = isMinor ? item.minorKey : `${item.key} major`;
                      const label = isMinor ? item.minorLabel : item.label;
                      const isOrig = orig && orig.pc === item.pc;
                      return (
                        <option key={item.key} value={value}>
                          {label}{isOrig ? "（当前原调）" : ""}
                        </option>
                      );
                    })}
                  </select>
                </label>
                <label title="可在 -12 到 +12 半音内微调或调整八度">
                  半音偏移
                  <input
                    type="number"
                    min={-12}
                    max={12}
                    value={transposeSemitones}
                    onChange={(event) => {
                      const val = Math.max(-12, Math.min(12, Number(event.target.value) || 0));
                      setTransposeSemitones(val);
                      setTargetKey("");
                    }}
                  />
                </label>
                <label>
                  前奏
                  <input
                    type="number"
                    min={0}
                    max={16}
                    value={introBars}
                    onChange={(event) => setIntroBars(Number(event.target.value))}
                  />
                </label>
                <label>
                  间奏
                  <input
                    type="number"
                    min={0}
                    max={16}
                    value={interludeBars}
                    onChange={(event) => setInterludeBars(Number(event.target.value))}
                  />
                </label>
                <label title="仅 texture：间奏材料原样引用或做移调模进">
                  间奏展开
                  <select
                    value={interludeDevelopment}
                    onChange={(event) =>
                      setInterludeDevelopment(event.target.value as "quote" | "sequence")
                    }
                  >
                    <option value="quote">原样引用</option>
                    <option value="sequence">移调模进</option>
                  </select>
                </label>
                <label>
                  尾奏
                  <input
                    type="number"
                    min={0}
                    max={16}
                    value={outroBars}
                    onChange={(event) => setOutroBars(Number(event.target.value))}
                  />
                </label>
                {isJianpu && (
                  <>
                    <label>
                      主体重复
                      <input
                        type="number"
                        min={1}
                        max={8}
                        value={bodyRepeats}
                        onChange={(event) => setBodyRepeats(Number(event.target.value))}
                      />
                    </label>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={songSections}
                        onChange={(event) => setSongSections(event.target.checked)}
                      />
                      用歌曲自身前奏/尾奏
                    </label>
                  </>
                )}
                <button className="primary" onClick={() => void generateArrangement()} disabled={chordBusy}>
                  {chordBusy ? "生成中…" : "生成伴奏"}
                </button>
                {arrangement && (
                  <span className="save-note">
                    伴奏 {arrangement.id} · {arrangement.status}
                  </span>
                )}
                {arrangement?.midi_asset_id && (
                  <a className="download" href={api.arrangementFileUrl(arrangement.id, "midi")}>
                    下载 MIDI
                  </a>
                )}
                {arrangement?.wav_asset_id && (
                  <a className="download" href={api.arrangementFileUrl(arrangement.id, "audio")}>
                    下载 WAV
                  </a>
                )}
                {arrangement && (
                  <button
                    type="button"
                    className="link danger"
                    disabled={chordBusy}
                    onClick={() => void deleteArrangementById(arrangement.id)}
                  >
                    删除此伴奏
                  </button>
                )}
              </div>
              <p className="hint">
                点候选和弦即可替换并锁定；拆分会把当前窗口按拍位切成两个和弦窗口。
                修改音符或和弦后旧伴奏会被标记为过期，重新点击“生成伴奏”即可。
              </p>
              {arrangement?.score.global_plan && (
                <div className="plan-panel">
                  <div className="plan-head">
                    <strong>编曲计划</strong>
                    <span>
                      {arrangement.score.global_plan.sections.length} 段 ·{" "}
                      {arrangement.score.global_plan.phrases?.length ?? 0} 乐句 ·{" "}
                      {arrangement.score.global_plan.pattern} ·{" "}
                      {String(arrangement.config?.key ?? scoreDoc?.key ?? "")} ·{" "}
                      {Math.round(Number(arrangement.config?.tempo ?? arrangement.tempo))} BPM
                      {Number(arrangement.config?.transpose_semitones ?? 0) !== 0
                        ? `（移调 ${Number(arrangement.config.transpose_semitones) > 0 ? "+" : ""}${arrangement.config.transpose_semitones} 半音）`
                        : ""}
                    </span>
                  </div>
                  <div className="plan-sections">
                    {arrangement.score.global_plan.sections.map((section) => (
                      <div className="plan-section" key={`${section.kind}-${section.start_bar}`}>
                        <span className="plan-name">{section.name}</span>
                        <span>第 {section.start_bar}–{section.end_bar} 小节</span>
                        <span>密度 {section.density.toFixed(2)}</span>
                        <span>{section.texture}</span>
                      </div>
                    ))}
                  </div>
                  {arrangement.score.global_plan.phrases?.length ? (
                    <div className="plan-phrases">
                      {arrangement.score.global_plan.phrases.map((phrase) => (
                        <span
                          className="plan-phrase"
                          key={phrase.index}
                          title={`${phrase.section} · ${phrase.cadence} · 张力 ${(phrase.tension ?? 0).toFixed(2)}`}
                        >
                          P{phrase.index} · {phrase.start_bar}–{phrase.end_bar} ·{" "}
                          {phrase.cadence} · {(phrase.tension ?? 0).toFixed(2)}
                          {(phrase.pickup_beats ?? 0) > 0
                            ? ` · 弱起 ${phrase.pickup_beats} 拍`
                            : ""}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>
              )}
            </>
          )}
        </section>

        {song && scoreDoc && (
          <section className="panel segment-panel">
            <div className="panel-title">
              <h2>演奏段落标注</h2>
              <span className="muted">小节号按识别谱面；成品含前奏时播放器自动加偏移。现场接段按下一拍位自然衔接，0–2 小节过渡仅用于暂停试听</span>
            </div>
            {lyricHints.length > 0 && (
              <div className="lyrics-reference">
                <div className="lyrics-reference-title">
                  歌词参考
                  <span>按歌词找到段落边界，再点“设为起点/终点”</span>
                </div>
                <div className="lyrics-reference-list">
                  {lyricHints.map((item, index) => (
                    <div className="lyric-hint" key={`${item.bar}-${item.line ?? 0}-${index}`}>
                      <span className="lyric-hint-bar">
                        {hasMultiVerse && (
                          <span className="lyric-hint-verse">第 {(item.line ?? 0) + 1} 段</span>
                        )}
                        谱面第 {item.bar} 小节
                      </span>
                      <span className="lyric-hint-text">{item.text}</span>
                      <button
                        className="link"
                        onClick={() =>
                          setSegmentDraft({
                            ...segmentDraft,
                            start_bar: String(item.bar),
                            start_offset_beats: detectStartBarOffset(item.bar),
                          })
                        }
                      >
                        设为起点
                      </button>
                      <button
                        className="link"
                        onClick={() =>
                          setSegmentDraft({ ...segmentDraft, end_bar: String(item.bar) })
                        }
                      >
                        设为终点
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}
            <div className="editor-toolbar">
              <label>
                名称
                <input
                  value={segmentDraft.name}
                  placeholder="如 副歌"
                  onChange={(event) => setSegmentDraft({ ...segmentDraft, name: event.target.value })}
                />
              </label>
              <label>
                开始小节
                <input
                  type="number"
                  min={1}
                  max={scoreDoc.measures.length}
                  value={segmentDraft.start_bar}
                  onChange={(event) => {
                    const barVal = event.target.value;
                    const num = Number(barVal);
                    setSegmentDraft({
                      ...segmentDraft,
                      start_bar: barVal,
                      start_offset_beats: Number.isFinite(num) && num >= 1 ? detectStartBarOffset(num) : segmentDraft.start_offset_beats,
                    });
                  }}
                />
              </label>
              <label>
                弱起拍位
                <input
                  type="number"
                  min={0}
                  step="0.5"
                  value={segmentDraft.start_offset_beats}
                  onChange={(event) =>
                    setSegmentDraft({ ...segmentDraft, start_offset_beats: event.target.value })
                  }
                />
              </label>
              <label>
                结束小节
                <input
                  type="number"
                  min={1}
                  max={scoreDoc.measures.length}
                  value={segmentDraft.end_bar}
                  onChange={(event) => setSegmentDraft({ ...segmentDraft, end_bar: event.target.value })}
                />
              </label>
              <label>
                试听过渡
                <input
                  type="number"
                  min={0}
                  max={2}
                  value={segmentDraft.transition_bars}
                  onChange={(event) =>
                    setSegmentDraft({ ...segmentDraft, transition_bars: event.target.value })
                  }
                />
                小节
              </label>
              <button className="primary" onClick={() => void addSegment()} disabled={segmentsBusy}>
                {segmentsBusy ? "保存中…" : "添加段落"}
              </button>
            </div>
            {segments.length > 0 ? (
              <div className="segment-list">
                {segments.map((segment, index) => (
                  <div className="segment-row" key={`${segment.name}-${index}`}>
                    <b>{segment.name}</b>
                    <span>
                      第 {segment.start_bar} 小节
                      {segment.start_offset_beats > 0 ? ` + ${segment.start_offset_beats} 拍` : ""}
                      {" – "}第 {segment.end_bar} 小节
                    </span>
                    <span className="muted">
                      过渡 {segment.transition_bars} 小节 · 实际从第 {segment.play_from_beat.toFixed(1)} 拍开始
                    </span>
                    <button className="link" onClick={() => void removeSegment(index)} disabled={segmentsBusy}>
                      删除
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="hint">还没有段落。添加后可在播放器中一键跳转，并从段落前的过渡小节开始。</p>
            )}
          </section>
        )}

        {arrangementHistory.length > 1 && (
          <section className="panel compare-panel">
            <h2>版本 A/B 对比</h2>
            <p className="hint">选择两个已生成版本，切换试听；切换会停止当前播放。</p>
            <div className="compare-row">
              <label>
                A
                <select value={compareA} onChange={(event) => setCompareA(event.target.value)}>
                  <option value="">选择版本 A</option>
                  {arrangementHistory.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.pattern} · {Math.round(item.tempo)} BPM · {item.id.slice(-6)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                B
                <select value={compareB} onChange={(event) => setCompareB(event.target.value)}>
                  <option value="">选择版本 B</option>
                  {arrangementHistory.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.pattern} · {Math.round(item.tempo)} BPM · {item.id.slice(-6)}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="link"
                disabled={!compareA}
                onClick={() => {
                  const picked = arrangementHistory.find((item) => item.id === compareA);
                  if (picked) setArrangement(picked);
                }}
              >
                试听 A
              </button>
              <button
                className="link"
                disabled={!compareB}
                onClick={() => {
                  const picked = arrangementHistory.find((item) => item.id === compareB);
                  if (picked) setArrangement(picked);
                }}
              >
                试听 B
              </button>
            </div>
            {arrangement && (
              <p className="hint">
                当前：{arrangement.id} · {arrangement.pattern} · {Math.round(arrangement.tempo)} BPM
              </p>
            )}
          </section>
        )}

        {arrangement && arrangement.status === "ready" && (
          <Playback
            key={arrangement.id}
            arrangement={arrangement}
            barBeats={arrangement.score.bar_beats ?? 4}
            totalBars={arrangement.score.total_bars}
            timeline={arrangement.score.timeline}
            introBars={Number(arrangement.config?.intro_bars ?? 0)}
            sections={arrangement.score.sections ?? []}
            segments={arrangement.score.segments ?? segments}
            lyrics={lyricHints}
            onPositionChange={setPlaybackPos}
            onDeleteArrangement={() => void deleteArrangementById(arrangement.id)}
            deletingArrangement={chordBusy}
          />
        )}
    </>
  ) : null;

  return (
    <div className="app">
      <header className="header">
        <div>
          <h1>AI 钢琴伴奏 · 乐谱工作台</h1>
          <p className="subtitle">上传乐谱图片 → 识别 → 校对 → 生成伴奏</p>
        </div>
        <div className="header-right">
          <nav className="header-nav" aria-label="页面导航">
            <button
              type="button"
              className={page === "upload" ? "active" : ""}
              onClick={() => setPage("upload")}
            >
              新上传识别
            </button>
            <button
              type="button"
              className={page === "library" ? "active" : ""}
              onClick={() => {
                setPage("library");
                void refreshLibrarySongs();
                if (!song && librarySongs.length > 0) {
                  void loadSongById(librarySongs[0].id);
                }
              }}
            >
              已保存曲库 ({librarySongs.length})
            </button>
          </nav>
          <div className={`status status-${status}`}>{STATUS_TEXT[status] ?? status}</div>
        </div>
      </header>

      {error && <div className="banner error">{error}</div>}

      {duplicatePrompt && (
        <div
          className="duplicate-modal-backdrop"
          onClick={() => setDuplicatePrompt(null)}
        >
          <div
            className="duplicate-modal"
            onClick={(event) => event.stopPropagation()}
          >
            <h3>曲库中已有同名乐谱「{duplicatePrompt.title}」</h3>
            <p className="hint">
              共找到 {duplicatePrompt.matches.length} 个历史版本；最新记录：
              {duplicatePrompt.matches[0].key_label ?? "未知调性"} ·{" "}
              {duplicatePrompt.matches[0].note_count} 音符 ·{" "}
              {duplicatePrompt.matches[0].arrangement_count} 个伴奏版本（
              {new Date(duplicatePrompt.matches[0].updated_at).toLocaleString()}）
            </p>
            <div className="duplicate-modal-actions">
              <button
                type="button"
                className="primary"
                onClick={() => {
                  const targetId = duplicatePrompt.matches[0].id;
                  setDuplicatePrompt(null);
                  setPage("library");
                  void loadSongById(targetId);
                }}
              >
                直接查看已有音乐
              </button>
              <button
                type="button"
                onClick={() => {
                  const f = duplicatePrompt.file;
                  setDuplicatePrompt(null);
                  void proceedUploadAndRecognize(f);
                }}
              >
                仍然重新识别生成
              </button>
              <button
                type="button"
                className="link"
                onClick={() => setDuplicatePrompt(null)}
              >
                取消
              </button>
            </div>
          </div>
        </div>
      )}

      {page === "upload" && (
        <>
          {!song && (
            <div
              className={`dropzone ${dragging ? "dragging" : ""}`}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              onClick={() => fileRef.current?.click()}
            >
              <strong>{busy ? "正在上传并识别…" : "把乐谱图片拖到这里，或点击选择文件"}</strong>
              <span>支持 PNG / JPG / TIFF / BMP / WebP / PDF，最大 20 MB</span>
              <span>自动识别会先试五线谱，失败时回退到简谱；也可手动指定</span>
              <div
                className="kind-picker"
                onClick={(event) => event.stopPropagation()}
              >
                <label>
                  <input
                    type="radio"
                    name="recognition-kind"
                    checked={kind === "auto"}
                    onChange={() => setKind("auto")}
                  />
                  自动识别（推荐）
                </label>
                <label>
                  <input
                    type="radio"
                    name="recognition-kind"
                    checked={kind === "staff"}
                    onChange={() => setKind("staff")}
                  />
                  五线谱
                </label>
                <label>
                  <input
                    type="radio"
                    name="recognition-kind"
                    checked={kind === "jianpu"}
                    onChange={() => setKind("jianpu")}
                  />
                  简谱（数字谱图片）
                </label>
              </div>

              <input
                ref={fileRef}
                type="file"
                hidden
                accept=".png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.pdf"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void handleFile(file);
                  event.target.value = "";
                }}
              />
            </div>
          )}
          {workbenchNode}
        </>
      )}

      {page === "library" && (
        <div className={`library-layout${sidebarCollapsed ? " is-collapsed" : ""}`}>
          {sidebarCollapsed ? (
            <div className="library-sidebar-collapsed">
              <button
                type="button"
                className="window-btn"
                onClick={() => setSidebarCollapsed(false)}
                title="展开已保存曲库列表"
              >
                展开曲库 ▶
              </button>
            </div>
          ) : (
            <aside className="panel library-sidebar">
              <div className="panel-title">
                <h2>已保存曲库</h2>
                <div className="library-sidebar-actions">
                  <button
                    type="button"
                    className={`window-btn${libraryBatchMode ? " is-active" : ""}`}
                    onClick={() => {
                      setLibraryBatchMode((prev) => !prev);
                      setLibrarySelectedIds([]);
                      setRenamingGroupKey(null);
                    }}
                    disabled={librarySongs.length === 0 || libraryBusy}
                  >
                    {libraryBatchMode ? "退出批量" : "批量管理"}
                  </button>
                  <button
                    type="button"
                    className="link"
                    onClick={() => void refreshLibrarySongs()}
                    disabled={libraryLoading || libraryBusy}
                  >
                    {libraryLoading ? "刷新中…" : "刷新"}
                  </button>
                  <button
                    type="button"
                    className="window-btn"
                    onClick={() => setSidebarCollapsed(true)}
                  >
                    收起 ◀
                  </button>
                </div>
              </div>

              {libraryBatchMode && (
                <div className="library-batch-bar">
                  <button
                    type="button"
                    className="link"
                    onClick={toggleSelectAllVisible}
                    disabled={visibleLibraryIds.length === 0 || libraryBusy}
                  >
                    {allVisibleSelected ? "取消全选" : "全选"}
                  </button>
                  <span className="muted">已选 {librarySelectedIds.length} 项</span>
                  <div className="library-batch-actions">
                    <button
                      type="button"
                      className="window-btn"
                      disabled={librarySelectedIds.length === 0 || libraryBusy}
                      onClick={() => {
                        const firstSelected = librarySongs.find((item) =>
                          librarySelectedIds.includes(item.id),
                        );
                        const defaultTitle = firstSelected?.title ?? "";
                        setLibraryModalInput(defaultTitle);
                        setLibraryModal({
                          kind: "batchRename",
                          songIds: librarySelectedIds,
                          defaultTitle,
                        });
                      }}
                    >
                      重命名
                    </button>
                    <button
                      type="button"
                      className="window-btn danger-btn"
                      disabled={librarySelectedIds.length === 0 || libraryBusy}
                      onClick={() =>
                        setLibraryModal({
                          kind: "delete",
                          songIds: librarySelectedIds,
                          title: `已选中的 ${librarySelectedIds.length} 首曲目`,
                          versionCount: librarySelectedIds.length,
                        })
                      }
                    >
                      删除
                    </button>
                  </div>
                </div>
              )}

              <div className="library-search">
                <input
                  type="text"
                  value={librarySearch}
                  placeholder="搜索歌名、调性或引擎…"
                  onChange={(event) => setLibrarySearch(event.target.value)}
                />
                {librarySearch && (
                  <button
                    type="button"
                    className="link"
                    onClick={() => setLibrarySearch("")}
                  >
                    ×
                  </button>
                )}
              </div>

              <div className="library-group-list">
                {libraryLoading && librarySongs.length === 0 && (
                  <div className="placeholder">正在加载曲库…</div>
                )}
                {!libraryLoading && groupedLibrarySongs.length === 0 && (
                  <div className="placeholder">
                    {librarySearch ? "没有匹配的乐谱" : "还没有保存的乐谱"}
                  </div>
                )}
                {groupedLibrarySongs.map((group) => {
                  const latest = group.items[0];
                  const groupIds = group.items.map((item) => item.id);
                  const isActiveGroup =
                    song !== null &&
                    (song.title.trim() || "未命名曲目").toLowerCase() === group.key;
                  const isGroupSelected =
                    groupIds.length > 0 &&
                    groupIds.every((id) => librarySelectedIds.includes(id));
                  const isRenaming = renamingGroupKey === group.key;
                  return (
                    <div
                      key={group.key}
                      className={`library-group-item${isActiveGroup ? " is-active" : ""}${isGroupSelected ? " is-selected" : ""}`}
                      onClick={() => {
                        if (isRenaming) return;
                        if (libraryBatchMode) {
                          toggleGroupSelection(group.items);
                        } else {
                          void loadSongById(latest.id);
                        }
                      }}
                    >
                      {isRenaming ? (
                        <div
                          className="library-inline-rename"
                          onClick={(event) => event.stopPropagation()}
                        >
                          <input
                            type="text"
                            value={renameDraft}
                            autoFocus
                            disabled={libraryBusy}
                            onChange={(event) => setRenameDraft(event.target.value)}
                            onKeyDown={(event) => {
                              if (event.key === "Enter") {
                                void handleRenameSongs(groupIds, renameDraft);
                              } else if (event.key === "Escape") {
                                setRenamingGroupKey(null);
                                setRenameDraft("");
                              }
                            }}
                          />
                          <button
                            type="button"
                            className="window-btn primary"
                            disabled={libraryBusy}
                            onClick={() => void handleRenameSongs(groupIds, renameDraft)}
                          >
                            保存
                          </button>
                          <button
                            type="button"
                            className="link"
                            disabled={libraryBusy}
                            onClick={() => {
                              setRenamingGroupKey(null);
                              setRenameDraft("");
                            }}
                          >
                            取消
                          </button>
                        </div>
                      ) : (
                        <>
                          <div className="library-group-head">
                            <div className="library-group-title-row">
                              {libraryBatchMode && (
                                <input
                                  type="checkbox"
                                  className="library-check"
                                  checked={isGroupSelected}
                                  onChange={() => toggleGroupSelection(group.items)}
                                  onClick={(event) => event.stopPropagation()}
                                />
                              )}
                              <strong>{group.title}</strong>
                            </div>
                            {group.items.length > 1 && (
                              <span className="library-version-badge">
                                {group.items.length} 版
                              </span>
                            )}
                          </div>
                          <div className="library-group-foot">
                            <div className="library-group-meta">
                              <span>{latest.key_label ?? "未知调性"}</span>
                              <span>{latest.note_count} 音符</span>
                              <span>
                                {latest.has_ready_arrangement
                                  ? `${latest.arrangement_count} 伴奏`
                                  : "待生成"}
                              </span>
                            </div>
                            {!libraryBatchMode && (
                              <div
                                className="library-group-actions"
                                onClick={(event) => event.stopPropagation()}
                              >
                                <button
                                  type="button"
                                  className="link"
                                  disabled={libraryBusy}
                                  onClick={() => {
                                    setRenamingGroupKey(group.key);
                                    setRenameDraft(group.title);
                                  }}
                                >
                                  重命名
                                </button>
                                <button
                                  type="button"
                                  className="link danger"
                                  disabled={libraryBusy}
                                  onClick={() =>
                                    setLibraryModal({
                                      kind: "delete",
                                      songIds: groupIds,
                                      title: group.title,
                                      versionCount: group.items.length,
                                    })
                                  }
                                >
                                  删除
                                </button>
                              </div>
                            )}
                          </div>
                        </>
                      )}
                    </div>
                  );
                })}
              </div>
            </aside>
          )}

          <div className="library-main">
            {song ? (
              <>
                <div className="panel library-version-bar">
                  <div className="library-version-controls">
                    <label>
                      同曲名版本
                      <select
                        value={song.id}
                        onChange={(event) => void loadSongById(event.target.value)}
                      >
                        {(sameTitleSongs.length > 0
                          ? sameTitleSongs
                          : [
                              {
                                id: song.id,
                                title: song.title,
                                status: song.status,
                                created_at: new Date().toISOString(),
                                updated_at: new Date().toISOString(),
                                note_count: song.current_revision?.note_count ?? notes.length,
                                measure_count:
                                  song.current_revision?.measure_count ??
                                  scoreDoc?.measures.length ??
                                  0,
                                key_label: song.current_revision?.key_label ?? null,
                                engine: run?.engine ?? null,
                                arrangement_count: arrangementHistory.length,
                                has_ready_arrangement: arrangementHistory.length > 0,
                                latest_arrangement_id: arrangementHistory[0]?.id ?? null,
                              },
                            ]
                        ).map((item, idx) => (
                          <option key={item.id} value={item.id}>
                            版本 {idx + 1} · {item.key_label ?? "未知调性"} · {item.note_count}{" "}
                            音符 · {new Date(item.created_at).toLocaleString()}
                          </option>
                        ))}
                      </select>
                    </label>

                    {arrangementHistory.length > 0 && (
                      <label>
                        伴奏版本
                        <select
                          value={arrangement?.id ?? ""}
                          onChange={(event) => {
                            const picked = arrangementHistory.find(
                              (item) => item.id === event.target.value,
                            );
                            if (picked) setArrangement(picked);
                          }}
                        >
                          {arrangementHistory.map((item, idx) => (
                            <option key={item.id} value={item.id}>
                              伴奏 {idx + 1} · {item.pattern} · {Math.round(item.tempo)} BPM ·{" "}
                              {item.id.slice(-6)}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                  </div>

                  <div className="library-version-actions">
                    <button
                      type="button"
                      className="link"
                      disabled={libraryBusy}
                      onClick={() => {
                        setLibraryModalInput(song.title);
                        setLibraryModal({
                          kind: "renameVersion",
                          songId: song.id,
                          defaultTitle: song.title,
                        });
                      }}
                    >
                      重命名此版本
                    </button>
                    <button
                      type="button"
                      className="link danger"
                      disabled={libraryBusy}
                      onClick={() =>
                        setLibraryModal({
                          kind: "delete",
                          songIds: [song.id],
                          title: song.title,
                          versionCount: 1,
                        })
                      }
                    >
                      删除此版本
                    </button>
                    <button
                      type="button"
                      className="link"
                      onClick={() => {
                        setPage("upload");
                        reset();
                      }}
                    >
                      + 上传新版本
                    </button>
                  </div>
                </div>
                {workbenchNode}
              </>
            ) : (
              <div className="panel">
                <div className="placeholder">
                  从左侧曲库选择一首已保存的乐谱，即可查看、修改音符/时值、设置段落与速度并播放
                  WAV / MIDI
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {libraryModal && (
        <div
          className="duplicate-modal-backdrop"
          onClick={() => {
            if (!libraryBusy) setLibraryModal(null);
          }}
        >
          <div
            className="duplicate-modal"
            onClick={(event) => event.stopPropagation()}
          >
            {libraryModal.kind === "delete" ? (
              <>
                <h3>确认删除「{libraryModal.title}」</h3>
                <p className="hint">
                  {libraryModal.versionCount > 1
                    ? `将永久删除全部 ${libraryModal.versionCount} 个版本及其关联的乐谱、和弦、伴奏与音频文件，无法恢复。`
                    : "将永久删除该曲谱及其关联的乐谱、和弦、伴奏与音频文件，无法恢复。"}
                </p>
                <div className="duplicate-modal-actions">
                  <button
                    type="button"
                    className="danger-btn"
                    disabled={libraryBusy}
                    onClick={() => void handleDeleteSongs(libraryModal.songIds)}
                  >
                    {libraryBusy ? "删除中…" : "确认删除"}
                  </button>
                  <button
                    type="button"
                    className="link"
                    disabled={libraryBusy}
                    onClick={() => setLibraryModal(null)}
                  >
                    取消
                  </button>
                </div>
              </>
            ) : (
              <>
                <h3>
                  {libraryModal.kind === "batchRename"
                    ? `批量重命名（${libraryModal.songIds.length} 项）`
                    : "重命名当前版本"}
                </h3>
                <p className="hint">
                  {libraryModal.kind === "batchRename"
                    ? "同一歌名下的多个版本会自动合并为一个曲目组。"
                    : "修改此版本的歌名后，将自动归入对应歌名分组（若与已有曲目同名则合并）。"}
                </p>
                <input
                  type="text"
                  className="library-modal-input"
                  value={libraryModalInput}
                  autoFocus
                  disabled={libraryBusy}
                  placeholder="请输入新歌名"
                  onChange={(event) => setLibraryModalInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      const ids =
                        libraryModal.kind === "batchRename"
                          ? libraryModal.songIds
                          : [libraryModal.songId];
                      void handleRenameSongs(ids, libraryModalInput);
                    } else if (event.key === "Escape" && !libraryBusy) {
                      setLibraryModal(null);
                    }
                  }}
                />
                <div className="duplicate-modal-actions">
                  <button
                    type="button"
                    className="primary"
                    disabled={libraryBusy || !libraryModalInput.trim()}
                    onClick={() => {
                      const ids =
                        libraryModal.kind === "batchRename"
                          ? libraryModal.songIds
                          : [libraryModal.songId];
                      void handleRenameSongs(ids, libraryModalInput);
                    }}
                  >
                    {libraryBusy ? "保存中…" : "保存"}
                  </button>
                  <button
                    type="button"
                    className="link"
                    disabled={libraryBusy}
                    onClick={() => setLibraryModal(null)}
                  >
                    取消
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
