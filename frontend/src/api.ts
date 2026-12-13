import type { Timeline } from "./timeline";

export type Issue = {
  measure: number | null;
  kind: string;
  message: string;
};

export type Recognition = {
  id: string;
  song_id: string;
  source_asset_id?: string | null;
  status: "queued" | "processing" | "needs_review" | "completed" | "failed";
  grade: string | null;
  manual_review_required: boolean;
  engine: string;
  engine_version: string;
  warnings: string[];
  errors: string[];
  issues: Issue[];
  statistics: Record<string, number | string>;
  quality: Record<string, unknown>;
};

export type SongSummary = {
  id: string;
  title: string;
  status: string;
  latest_recognition_run_id: string | null;
  latest_score_revision_id: string | null;
  created_at: string;
  updated_at: string;
  note_count: number;
  measure_count: number;
  key_label: string;
  engine: string;
  arrangement_count: number;
  has_ready_arrangement: boolean;
  latest_arrangement_id: string | null;
};

export type Song = {
  id: string;
  title: string;
  status: string;
  latest_recognition_run_id: string | null;
  latest_score_revision_id: string | null;
  current_revision: { revision_no: number; note_count: number; measure_count: number; key_label: string } | null;
  latest_recognition: Recognition | null;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/v1${path}`, init);
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      message = body.detail ?? body.error?.message ?? message;
    } catch {
      /* keep status text */
    }
    throw new Error(message);
  }
  return (await response.json()) as T;
}

export async function createSong(title: string): Promise<Song> {
  return request<Song>("/songs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
}

export async function listSongs(q?: string, limit = 200): Promise<SongSummary[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (q && q.trim()) params.set("q", q.trim());
  return request<SongSummary[]>(`/songs?${params.toString()}`);
}

export async function findSongsByTitle(title: string): Promise<SongSummary[]> {
  const params = new URLSearchParams({ title });
  return request<SongSummary[]>(`/songs/by-title?${params.toString()}`);
}

export async function renameSong(songId: string, title: string): Promise<SongSummary> {
  return request<SongSummary>(`/songs/${songId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
}

export async function deleteSong(
  songId: string,
): Promise<{ deleted: boolean; id: string; removed_files?: string[] }> {
  return request<{ deleted: boolean; id: string; removed_files?: string[] }>(
    `/songs/${songId}`,
    { method: "DELETE" },
  );
}

export async function batchSongs(body: {
  action: "delete" | "rename";
  song_ids: string[];
  title?: string;
}): Promise<{
  action: string;
  affected_count: number;
  song_ids: string[];
  missing_ids: string[];
}> {
  return request(`/songs/batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function uploadAsset(songId: string, file: File): Promise<{ id: string }> {
  const form = new FormData();
  form.append("file", file);
  return request<{ id: string }>(`/songs/${songId}/assets`, { method: "POST", body: form });
}

export async function startRecognition(
  songId: string,
  assetId: string,
  kind: "staff" | "jianpu" | "auto" = "auto",
): Promise<Recognition> {
  return request<Recognition>(`/songs/${songId}/recognitions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      asset_id: assetId,
      kind,
    }),
  });
}

export type VerificationBBox = {
  x: number;
  y: number;
  width: number;
  height: number;
  normalized: boolean;
  page: number;
};

export type VerificationCandidate = {
  value: unknown;
  label: string;
  score: number;
  confidence: number;
  reason: string;
  evidence_sources: string[];
  metadata?: Record<string, unknown>;
};

export type VerificationIssue = {
  issue_id: string;
  bar_number: number;
  note_index: number | null;
  note_start_beat: number | null;
  category: "duration" | "pitch" | "octave" | "structure";
  severity: "info" | "warning" | "error";
  original_value: unknown;
  suggested_value: unknown;
  candidates: VerificationCandidate[];
  reason: string;
  evidence_sources: string[];
  confidence: number;
  auto_applicable: boolean;
  status: string;
  bbox: VerificationBBox | null;
  metadata?: Record<string, unknown>;
};

export type VerificationSummary = {
  total_notes: number;
  normal_notes: number;
  duration_issues: number;
  pitch_issues: number;
  octave_issues: number;
  structure_issues: number;
  auto_fixable_count: number;
  high_confidence_count: number;
};

export type ScoreVerificationReport = {
  score_id: string;
  source_type: string;
  engine: string;
  summary: VerificationSummary;
  issues: VerificationIssue[];
  before_after_diff?: Record<string, unknown>[];
  metadata?: Record<string, unknown>;
};

export async function getScoreVerification(
  songId: string,
): Promise<{ song_id: string; revision_id: string; report: ScoreVerificationReport }> {
  return request<{ song_id: string; revision_id: string; report: ScoreVerificationReport }>(
    `/songs/${songId}/verification`,
  );
}

export async function applyScoreVerification(
  songId: string,
  body: {
    decisions?: Record<string, unknown>;
    accept_high_confidence?: boolean;
    min_confidence?: number;
    message?: string;
  },
): Promise<{
  song_id: string;
  revision: Revision;
  applied_count: number;
  diff: Record<string, unknown>[];
  report: ScoreVerificationReport;
}> {
  return request(`/songs/${songId}/verification/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function runSecondaryVerification(
  songId: string,
): Promise<{
  song_id: string;
  revision_id: string;
  report: ScoreVerificationReport;
  secondary_stats: Record<string, unknown>;
}> {
  return request(`/songs/${songId}/verification/secondary`, {
    method: "POST",
  });
}

export async function renderJianpuSvg(
  songId: string,
  notes?: ScoreNote[],
): Promise<{ svg: string }> {
  return request<{ svg: string }>(`/songs/${songId}/jianpu-svg`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(notes ? { notes } : {}),
  });
}

export async function getRecognition(runId: string): Promise<Recognition> {
  return request<Recognition>(`/recognitions/${runId}`);
}

export async function getSong(songId: string): Promise<Song> {
  return request<Song>(`/songs/${songId}`);
}

export type ScoreNote = {
  pitch: number;
  start_beat: number;
  duration: number;
  velocity: number;
  voice: number;
  part_id: string;
  staff_id: number;
  voice_id: number;
  tie: string;
  fermata?: boolean;
};

export type ScoreDoc = {
  notes: ScoreNote[];
  measures: { measure_number: number; start_beat: number; duration: number }[];
  time_signature: { numerator: number; denominator: number };
  key: string;
  [key: string]: unknown;
};

export type Revision = {
  id: string;
  revision_no: number;
  source: string;
  note_count: number;
  measure_count: number;
  key_label: string;
};

export async function getScoreDoc(songId: string): Promise<{ revision: Revision; score: ScoreDoc }> {
  return request<{ revision: Revision; score: ScoreDoc }>(`/songs/${songId}/score`);
}

export async function patchScore(
  songId: string,
  score: ScoreDoc,
  message: string,
): Promise<{ revision: Revision; validation: Record<string, unknown> }> {
  return request<{ revision: Revision; validation: Record<string, unknown> }>(
    `/songs/${songId}/score`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ score, message }),
    },
  );
}

export type MusicXmlSource = "recognition" | "revision";

export async function getMusicXml(
  songId: string,
  source: MusicXmlSource = "recognition",
): Promise<string> {
  const response = await fetch(`/api/v1/songs/${songId}/score/musicxml?source=${source}`);
  if (!response.ok) {
    throw new Error(`无法读取乐谱 MusicXML (${response.status})`);
  }
  return response.text();
}

export function musicXmlDownloadUrl(songId: string): string {
  return `/api/v1/songs/${songId}/score/musicxml?source=revision&download=true`;
}

export function assetFileUrl(assetId: string): string {
  return `/api/v1/assets/${assetId}/file`;
}

export type ChordCandidate = {
  root_pc: number;
  quality: string;
  score: number;
  bass_pc: number | null;
  inversion: number;
  symbol: string;
};

export type ChordWindow = {
  index: number;
  root_pc: number;
  quality: string;
  symbol: string;
  start_beat: number;
  duration: number;
  bass_pc: number | null;
  inversion: number;
  source: string;
  is_locked: boolean;
  confidence?: number | null;
  candidates: ChordCandidate[];
};

export type ChordDoc = {
  analysis_id: string;
  song_id: string;
  revision_id: string;
  source: string;
  digest: string;
  key_signature: string;
  tonal_center: string;
  warnings: string[];
  windows: ChordWindow[];
};

export type Arrangement = {
  id: string;
  song_id: string;
  score_revision_id: string;
  chord_analysis_id: string | null;
  pattern: string;
  tempo: number;
  status: string;
  config: Record<string, unknown>;
  midi_path: string | null;
  wav_path: string | null;
  midi_asset_id: string | null;
  wav_asset_id: string | null;
  score: {
    total_bars: number;
    total_beats: number;
    duration_seconds: number;
    note_count: number;
    bar_beats?: number;
    sections?: { name: string; start_bar: number; end_bar: number }[];
    segments?: PlaybackSegment[];
    melody_spans?: { pitch: number; start_beat: number; end_beat: number; role: string }[];
    lyric_alignments?: {
      lyric_id: string;
      syllable: string;
      start_beat: number;
      end_beat: number;
      note_ids?: string[];
      confidence?: number;
    }[];
    phrase_boundaries?: {
      phrase_id?: string;
      start_beat?: number;
      end_beat: number;
      cadence_type?: string;
      confidence?: number;
    }[];
    expression?: boolean;
    melody_mode?: string;
    timeline?: Timeline;
    global_plan?: GlobalPlan;
  };
};

export interface GlobalPlanSection {
  name: string;
  kind: string;
  start_bar: number;
  end_bar: number;
  density: number;
  texture: string;
}

export interface GlobalPlan {
  total_bars: number;
  total_beats: number;
  pattern: string;
  emotion: string;
  melody_mode: string;
  sections: GlobalPlanSection[];
  phrases?: {
    index: number;
    section: string;
    start_bar: number;
    end_bar: number;
    density: number;
    cadence: string;
    tension: number;
    pickup_beats?: number;
    start_offset_beats?: number;
  }[];
}

export type SoundfontInfo = {
  id: string;
  name: string;
  format: string;
  size_mb: number;
  is_default: boolean;
};

export async function getSoundfonts(): Promise<SoundfontInfo[]> {
  return request<SoundfontInfo[]>("/soundfonts");
}

export async function getBarPickup(
  songId: string,
  startBar: number,
): Promise<{ song_id: string; start_bar: number; pickup_beats: number; start_offset_beats: number }> {
  return request(`/songs/${songId}/pickup?start_bar=${startBar}`);
}

export async function getChords(songId: string): Promise<ChordDoc> {
  return request<ChordDoc>(`/songs/${songId}/chords`);
}

export async function patchChord(
  songId: string,
  index: number,
  body: { root_pc?: number; quality?: string; inversion?: number; symbol?: string },
): Promise<ChordDoc> {
  return request<ChordDoc>(`/songs/${songId}/chords/${index}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function splitChord(songId: string, index: number, atBeat: number): Promise<ChordDoc> {
  return request<ChordDoc>(`/songs/${songId}/chords/${index}/split`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ index, at_beat: atBeat }),
  });
}

export async function restoreChords(songId: string): Promise<ChordDoc> {
  return request<ChordDoc>(`/songs/${songId}/chords/restore-all`, { method: "POST" });
}

export type PlaybackSegment = {
  name: string;
  start_bar: number;
  end_bar: number;
  start_offset_beats: number;
  transition_bars: number;
  start_beat: number;
  end_beat: number;
  play_from_beat: number;
};

export async function getSegments(songId: string): Promise<PlaybackSegment[]> {
  const payload = await request<{ segments: PlaybackSegment[] }>(`/songs/${songId}/segments`);
  return payload.segments;
}

export async function putSegments(
  songId: string,
  segments: {
    name: string;
    start_bar: number;
    end_bar: number;
    start_offset_beats: number;
    transition_bars: number;
  }[],
): Promise<PlaybackSegment[]> {
  const payload = await request<{ segments: PlaybackSegment[] }>(`/songs/${songId}/segments`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ segments }),
  });
  return payload.segments;
}

export async function createArrangement(
  songId: string,
  body: {
    pattern: string;
    emotion?: string;
    tempo: number | null;
    intro_bars: number;
    outro_bars: number;
    body_repeats: number;
    song_sections: boolean;
    expression?: boolean;
    melody_mode?: string;
    motif_sections?: boolean;
    global_density?: boolean;
    interlude_bars?: number;
    interlude_development?: "quote" | "sequence";
    soundfont?: string | null;
    trim_tail?: boolean;
    render_audio: boolean;
    transpose_semitones?: number;
    target_key?: string | null;
  },
): Promise<Arrangement> {
  return request<Arrangement>(`/songs/${songId}/arrangements`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function listArrangements(songId: string): Promise<Arrangement[]> {
  return request<Arrangement[]>(`/songs/${songId}/arrangements`);
}

export async function deleteArrangement(
  arrangementId: string,
): Promise<{ deleted: boolean; id: string; removed_files?: string[] }> {
  return request<{ deleted: boolean; id: string; removed_files?: string[] }>(
    `/arrangements/${arrangementId}`,
    { method: "DELETE" },
  );
}

export function arrangementFileUrl(arrangementId: string, kind: "midi" | "audio"): string {
  return `/api/v1/arrangements/${arrangementId}/${kind}`;
}

export type TransitionPlanOut = {
  plan: Record<string, unknown>;
  bridge_midi_url: string | null;
  bridge_audio_url: string | null;
  bridge_timeline: Timeline | null;
  bridge_notes: {
    midi: number;
    beat: number;
    beats: number;
    velocity: number;
    hand: "right" | "left";
    role: string;
  }[];
};

export async function createTransitionPlan(
  songId: string,
  body: {
    request_id: string;
    source_segment_id: string;
    target_segment: {
      name: string;
      start_bar: number;
      end_bar: number;
      start_offset_beats: number;
      transition_bars: number;
    };
    requested_at_beat: number;
    strategy: "immediate" | "phrase_end";
    bridge_choice: "direct" | "1" | "2" | "4" | "auto";
    intro_offset_beats: number;
    render_bridge: boolean;
  },
): Promise<TransitionPlanOut> {
  return request<TransitionPlanOut>(`/songs/${songId}/transition-plan`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
