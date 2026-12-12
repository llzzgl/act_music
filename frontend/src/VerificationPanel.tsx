import { useState } from "react";
import type { ScoreVerificationReport, VerificationIssue } from "./api";

type Props = {
  report: ScoreVerificationReport | null;
  activeIssueIndex: number;
  onSelectIssueIndex: (index: number) => void;
  onLocateIssue: (issue: VerificationIssue) => void;
  onAcceptCandidate: (issue: VerificationIssue, value: unknown) => void;
  onKeepOriginal: (issue: VerificationIssue) => void;
  onUndo: () => void;
  canUndo: boolean;
  onBatchHighConfidence: () => void;
  onSaveRevision: () => void;
  onRunSecondaryVerification?: () => void;
  secondaryBusy?: boolean;
  saving: boolean;
  hasPendingChanges: boolean;
  decisions: Record<string, "kept" | unknown>;
};

const CATEGORY_LABELS: Record<VerificationIssue["category"], string> = {
  duration: "时值疑点",
  pitch: "音高疑点",
  octave: "八度疑点",
  structure: "结构疑点",
};

export function VerificationPanel({
  report,
  activeIssueIndex,
  onSelectIssueIndex,
  onLocateIssue,
  onAcceptCandidate,
  onKeepOriginal,
  onUndo,
  canUndo,
  onBatchHighConfidence,
  onSaveRevision,
  onRunSecondaryVerification,
  secondaryBusy = false,
  saving,
  hasPendingChanges,
  decisions,
}: Props) {
  const [filterCat, setFilterCat] = useState<string>("all");

  if (!report) {
    return (
      <section className="panel verification-panel">
        <div className="panel-title">
          <h2>智能校验面板</h2>
        </div>
        <div className="placeholder">识别完成后将自动生成音高、八度、时值与结构校验报告</div>
      </section>
    );
  }

  const { summary, issues } = report;
  const visibleIssues =
    filterCat === "all" ? issues : issues.filter((it) => it.category === filterCat);
  const clampedIndex =
    visibleIssues.length > 0 ? Math.min(Math.max(0, activeIssueIndex), visibleIssues.length - 1) : 0;
  const currentIssue = visibleIssues[clampedIndex] ?? null;

  const goPrev = () => {
    if (visibleIssues.length === 0) return;
    const nextIdx = (clampedIndex - 1 + visibleIssues.length) % visibleIssues.length;
    onSelectIssueIndex(nextIdx);
    onLocateIssue(visibleIssues[nextIdx]);
  };

  const goNext = () => {
    if (visibleIssues.length === 0) return;
    const nextIdx = (clampedIndex + 1) % visibleIssues.length;
    onSelectIssueIndex(nextIdx);
    onLocateIssue(visibleIssues[nextIdx]);
  };

  return (
    <section className="panel verification-panel">
      <div className="panel-title">
        <div>
          <h2>智能校验面板</h2>
          <span className="muted">
            独立校验引擎不会覆盖原始 OMR 修订；点击疑点可定位原图与乐谱位置
          </span>
        </div>
        <div className="verification-actions">
          {onRunSecondaryVerification && (
            <button
              type="button"
              onClick={onRunSecondaryVerification}
              disabled={secondaryBusy || saving || issues.length === 0}
              title="发现疑点后，仅裁剪可疑小节调用 Gemini 进行局部交叉验证"
            >
              {secondaryBusy ? "局部二次识别中…" : `局部疑点二次识别 (${issues.length})`}
            </button>
          )}
          <button type="button" onClick={goPrev} disabled={visibleIssues.length === 0}>
            上一个疑点
          </button>
          <button type="button" onClick={goNext} disabled={visibleIssues.length === 0}>
            下一个疑点
          </button>
          <button type="button" onClick={onUndo} disabled={!canUndo || saving}>
            撤销修改
          </button>
          <button
            type="button"
            onClick={onBatchHighConfidence}
            disabled={saving || summary.high_confidence_count === 0}
          >
            批量确认高置信度建议 ({summary.high_confidence_count})
          </button>
          <button
            type="button"
            className="primary"
            onClick={onSaveRevision}
            disabled={saving || !hasPendingChanges}
          >
            {saving ? "保存中…" : "保存新修订"}
          </button>
        </div>
      </div>

      <div className="verification-summary-grid">
        <button
          type="button"
          className={`summary-chip ${filterCat === "all" ? "active" : ""}`}
          onClick={() => setFilterCat("all")}
        >
          <span>正常音符</span>
          <strong>{summary.normal_notes} / {summary.total_notes}</strong>
        </button>
        <button
          type="button"
          className={`summary-chip ${filterCat === "duration" ? "active" : ""}`}
          onClick={() => setFilterCat("duration")}
        >
          <span>时值疑点</span>
          <strong>{summary.duration_issues}</strong>
        </button>
        <button
          type="button"
          className={`summary-chip ${filterCat === "pitch" ? "active" : ""}`}
          onClick={() => setFilterCat("pitch")}
        >
          <span>音高疑点</span>
          <strong>{summary.pitch_issues}</strong>
        </button>
        <button
          type="button"
          className={`summary-chip ${filterCat === "octave" ? "active" : ""}`}
          onClick={() => setFilterCat("octave")}
        >
          <span>八度疑点</span>
          <strong>{summary.octave_issues}</strong>
        </button>
        <button
          type="button"
          className={`summary-chip ${filterCat === "structure" ? "active" : ""}`}
          onClick={() => setFilterCat("structure")}
        >
          <span>结构疑点</span>
          <strong>{summary.structure_issues}</strong>
        </button>
      </div>

      {visibleIssues.length === 0 ? (
        <p className="hint">当前筛选条件下没有需要人工核对的疑点。</p>
      ) : (
        <div className="verification-list">
          {visibleIssues.map((issue, idx) => {
            const isCurrent = currentIssue?.issue_id === issue.issue_id;
            const decision = decisions[issue.issue_id];
            return (
              <div
                key={issue.issue_id}
                className={`verification-card ${isCurrent ? "is-active" : ""} severity-${issue.severity}`}
                onClick={() => {
                  onSelectIssueIndex(idx);
                  onLocateIssue(issue);
                }}
              >
                <div className="verification-card-head">
                  <span className="badge">{CATEGORY_LABELS[issue.category]}</span>
                  <strong>
                    第 {issue.bar_number} 小节 ·{" "}
                    {issue.note_index !== null ? `音符 #${issue.note_index + 1}` : "小节结构"}
                  </strong>
                  <span className="muted">
                    原值: <b>{String(issue.original_value)}</b> → 建议:{" "}
                    <b>{String(issue.suggested_value)}</b>
                  </span>
                  <span className="confidence-pill">
                    置信度 {Math.round(issue.confidence * 100)}%
                  </span>
                  {decision !== undefined && (
                    <span className="decision-pill">
                      {decision === "kept" ? "已保留原值" : `已选: ${String(decision)}`}
                    </span>
                  )}
                </div>
                <div className="verification-card-meta">
                  <span>原因：{issue.reason}</span>
                  <span>证据来源：{issue.evidence_sources.join("、")}</span>
                </div>
                <div
                  className="verification-card-controls"
                  onClick={(e) => e.stopPropagation()}
                >
                  {issue.candidates.map((cand, cIdx) => (
                    <button
                      key={`${issue.issue_id}-c${cIdx}`}
                      type="button"
                      className={decision === cand.value ? "active" : ""}
                      onClick={() => onAcceptCandidate(issue, cand.value)}
                    >
                      接受：{cand.label} ({Math.round(cand.confidence * 100)}%)
                    </button>
                  ))}
                  <button
                    type="button"
                    className={decision === "kept" ? "active" : ""}
                    onClick={() => onKeepOriginal(issue)}
                  >
                    保留原始结果
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
