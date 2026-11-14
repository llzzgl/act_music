import { useCallback, useEffect, useRef, useState } from "react";
import type { DragEvent } from "react";
import { OpenSheetMusicDisplay } from "opensheetmusicdisplay";
import * as api from "./api";
import type { Recognition, ScoreDoc, ScoreNote } from "./api";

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

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export default function App() {
  const [song, setSong] = useState<api.Song | null>(null);
  const [assetId, setAssetId] = useState<string | null>(null);
  const [run, setRun] = useState<Recognition | null>(null);
  const [xml, setXml] = useState<string | null>(null);
  const [scoreDoc, setScoreDoc] = useState<ScoreDoc | null>(null);
  const [notes, setNotes] = useState<ScoreNote[]>([]);
  const [editMessage, setEditMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveNote, setSaveNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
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

  const handleFile = useCallback(async (file: File) => {
    setBusy(true);
    setError(null);
    setSong(null);
    setRun(null);
    setXml(null);
    setAssetId(null);
    setScoreDoc(null);
    setNotes([]);
    setSaveNote(null);
    try {
      const title = file.name.replace(/\.[^.]+$/, "");
      const created = await api.createSong(title);
      setSong(created);
      const asset = await api.uploadAsset(created.id, file);
      setAssetId(asset.id);
      const started = await api.startRecognition(created.id, asset.id);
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
        setXml(await api.getMusicXml(created.id));
        const doc = await api.getScoreDoc(created.id);
        setScoreDoc(doc.score);
        setNotes(doc.score.notes.map((note) => ({ ...note })));
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }, []);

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
    setNotes([]);
    setSaveNote(null);
    setError(null);
  };

  const measureOf = (beat: number): number => {
    if (!scoreDoc) return 0;
    const measure = scoreDoc.measures.find(
      (item) => beat >= item.start_beat - 1e-6 && beat < item.start_beat + item.duration - 1e-6,
    );
    return measure?.measure_number ?? scoreDoc.measures.at(-1)?.measure_number ?? 0;
  };

  const updateNote = (index: number, field: keyof ScoreNote, value: number) => {
    setNotes((current) =>
      current.map((note, position) => (position === index ? { ...note, [field]: value } : note)),
    );
    setSaveNote(null);
  };

  const removeNote = (index: number) => {
    setNotes((current) => current.filter((_, position) => position !== index));
    setSaveNote(null);
  };

  const addNote = () => {
    const measure = scoreDoc?.measures.at(-1);
    setNotes((current) => [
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
    ]);
    setSaveNote(null);
  };

  const saveEdits = async () => {
    if (!song || !scoreDoc) return;
    setSaving(true);
    setError(null);
    try {
      const result = await api.patchScore(song.id, { ...scoreDoc, notes }, editMessage);
      setSaveNote(`已保存为修订 v${result.revision.revision_no}（${result.revision.note_count} 个音符）`);
      const [detail, doc] = await Promise.all([api.getSong(song.id), api.getScoreDoc(song.id)]);
      setSong(detail);
      setScoreDoc(doc.score);
      setNotes(doc.score.notes.map((note) => ({ ...note })));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSaving(false);
    }
  };

  const grade = run?.grade ?? song?.latest_recognition?.grade ?? null;
  const warnings = run?.warnings ?? song?.latest_recognition?.warnings ?? [];
  const issues = run?.issues ?? song?.latest_recognition?.issues ?? [];
  const status = run?.status ?? song?.status ?? "uploaded";

  return (
    <div className="app">
      <header className="header">
        <div>
          <h1>AI 钢琴伴奏 · 乐谱工作台</h1>
          <p className="subtitle">上传乐谱图片 → 识别 → 校对 → 生成伴奏</p>
        </div>
        <div className={`status status-${status}`}>{STATUS_TEXT[status] ?? status}</div>
      </header>

      {error && <div className="banner error">{error}</div>}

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
          <span>清晰单行旋律效果最好；钢琴大谱表会检查低声部是否丢失</span>
          <input
            ref={fileRef}
            type="file"
            hidden
            accept=".png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.pdf"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void handleFile(file);
            }}
          />
        </div>
      )}

      {song && (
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
            </div>
            {assetId ? (
              <img src={api.assetFileUrl(assetId)} alt="上传的乐谱" />
            ) : (
              <div className="placeholder">图片加载中…</div>
            )}
          </section>

          <section className="panel score-panel">
            <div className="panel-title">
              <h2>识别后的乐谱</h2>
              <span className="muted">只读预览（OSMD）</span>
            </div>
            {busy && !xml && <div className="placeholder">正在识别，请稍候…</div>}
            {!busy && !xml && status !== "queued" && status !== "processing" && (
              <div className="placeholder">还没有可显示的乐谱</div>
            )}
            <div ref={scoreRef} className="osmd" />
          </section>
        </main>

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
                      <tr key={index}>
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
        </>
      )}
    </div>
  );
}
