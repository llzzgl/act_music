"""Independent pitch and octave validator for Jianpu and Staff scores."""

from __future__ import annotations

from typing import Any

from backend.models.score_verification import (
    EvidenceSource,
    IssueCategory,
    IssueSeverity,
    VerificationCandidate,
    VerificationIssue,
    VisualSymbolEvidence,
)
from backend.models.song_score import SongScore
from backend.music.theory import parse_key_name, scale_pitch_classes


class PitchValidator:
    """Validate pitch class and octave separately without forcing chromatic notes into scale."""

    def validate(
        self,
        score: SongScore,
        visual_evidence: dict[tuple[int, int], VisualSymbolEvidence] | None = None,
        *,
        base_octave: int | None = None,
    ) -> list[VerificationIssue]:
        source_type = str(score.metadata.get("source_type") or "jianpu").lower()
        meta_status = str(score.metadata.get("base_octave_status") or "").lower()
        meta_source = str(score.metadata.get("base_octave_source") or "").lower()
        if base_octave is not None:
            resolved_base_octave = int(base_octave)
            base_octave_source = "explicit_arg"
            base_octave_status = "confirmed"
            base_octave_confidence = 1.0
        elif "base_octave" in score.metadata and score.metadata["base_octave"] is not None:
            resolved_base_octave = int(score.metadata["base_octave"])
            base_octave_source = meta_source or "score_metadata"
            if meta_status == "confirmed" or meta_source == "user_confirmed":
                base_octave_status = "confirmed"
                base_octave_confidence = 1.0
            else:
                base_octave_status = "inferred"
                base_octave_confidence = float(score.metadata.get("base_octave_confidence") or 0.7)
        else:
            resolved_base_octave = 4
            base_octave_source = "default_jianpu_4" if source_type == "jianpu" else "default_staff_4"
            base_octave_status = "unknown"
            base_octave_confidence = 0.4

        tonic_pc, mode = parse_key_name(score.key)
        scale_pcs = set(scale_pitch_classes(tonic_pc, mode))
        visual_evidence = visual_evidence or {}

        # Group notes by voice (part_id, staff_id, voice_id) so melodic leaps are checked per voice
        voice_notes: dict[tuple[str, int, int], list[Any]] = {}
        for n in score.notes:
            vk = (n.part_id, int(n.staff_id), int(n.voice_id))
            voice_notes.setdefault(vk, []).append(n)

        voice_pos_lookup: dict[int, tuple[tuple[str, int, int], int]] = {}
        for vk, vlist in voice_notes.items():
            vlist.sort(key=lambda n: (n.start_beat, n.pitch))
            for idx, n in enumerate(vlist):
                voice_pos_lookup[id(n)] = (vk, idx)

        issues: list[VerificationIssue] = []
        for measure in score.measures:
            bar_no = measure.measure_number
            for n_idx, note in enumerate(measure.notes):
                ev = visual_evidence.get((bar_no, n_idx))
                vk_info = voice_pos_lookup.get(id(note))
                if vk_info is not None:
                    vk, v_idx = vk_info
                    vlist = voice_notes[vk]
                    prev_note = vlist[v_idx - 1] if v_idx > 0 else None
                    next_note = vlist[v_idx + 1] if v_idx < len(vlist) - 1 else None
                else:
                    prev_note = None
                    next_note = None

                octave_issue = self._check_octave(
                    bar_no=bar_no,
                    note_idx=n_idx,
                    note=note,
                    prev_note=prev_note,
                    next_note=next_note,
                    ev=ev,
                    tonic_pc=tonic_pc,
                    base_octave=resolved_base_octave,
                    base_octave_source=base_octave_source,
                    base_octave_status=base_octave_status,
                    base_octave_confidence=base_octave_confidence,
                    source_type=source_type,
                )
                if octave_issue is not None:
                    issues.append(octave_issue)

                pitch_issue = self._check_pitch_class(
                    bar_no=bar_no,
                    note_idx=n_idx,
                    note=note,
                    prev_note=prev_note,
                    next_note=next_note,
                    ev=ev,
                    scale_pcs=scale_pcs,
                    source_type=source_type,
                )
                if pitch_issue is not None:
                    issues.append(pitch_issue)

        return issues

    def _resolve_octave_dot_state(self, ev: VisualSymbolEvidence | None) -> str:
        if ev is None:
            return "unknown"
        if ev.octave_dots_above > 0 or ev.octave_dots_below > 0:
            return "detected"
        if ev.octave_dot_status in ("detected", "confirmed_none", "unknown"):
            return ev.octave_dot_status
        return "unknown"

    def _check_octave(
        self,
        *,
        bar_no: int,
        note_idx: int,
        note: Any,
        prev_note: Any | None,
        next_note: Any | None,
        ev: VisualSymbolEvidence | None,
        tonic_pc: int,
        base_octave: int,
        base_octave_source: str,
        base_octave_status: str,
        base_octave_confidence: float,
        source_type: str,
    ) -> VerificationIssue | None:
        p = int(note.pitch)
        tonic_midi = (base_octave + 1) * 12 + tonic_pc
        dot_state = self._resolve_octave_dot_state(ev)
        octave_confirmed = base_octave_status == "confirmed"
        unconfirmed_suffix = "" if octave_confirmed else "（基础八度未人工确认，不自动修正）"

        # Visual octave-dot evidence in Jianpu (3-state: detected / confirmed_none / unknown)
        if source_type == "jianpu" and ev is not None and ev.confidence >= 0.60:
            if dot_state == "detected":
                expected_oct_shift = ev.octave_dots_above - ev.octave_dots_below
                rel_oct = (p - tonic_midi) // 12
                if rel_oct != expected_oct_shift:
                    target_p = max(21, min(108, p + (expected_oct_shift - rel_oct) * 12))
                    if target_p != p:
                        cands = (
                            VerificationCandidate(
                                value=target_p,
                                label=f"MIDI {target_p} (八度点={expected_oct_shift:+d})",
                                score=0.95,
                                confidence=round(ev.confidence, 3),
                                reason="visual_octave_dots_disagree_with_midi_octave",
                                evidence_sources=(EvidenceSource.VISUAL_CV.value,),
                            ),
                            VerificationCandidate(
                                value=p,
                                label=f"保留原音高 {p}",
                                score=0.35,
                                confidence=0.35,
                                reason="original_omr_pitch",
                                evidence_sources=(EvidenceSource.DOLCE_SVG.value,),
                            ),
                        )
                        return VerificationIssue(
                            issue_id=f"oct-b{bar_no}-n{note_idx}",
                            bar_number=bar_no,
                            note_index=note_idx,
                            note_start_beat=note.start_beat,
                            category=IssueCategory.OCTAVE,
                            severity=IssueSeverity.WARNING,
                            original_value=p,
                            suggested_value=target_p,
                            candidates=cands,
                            reason=f"原图上下八度点({expected_oct_shift:+d})与当前八度不一致{unconfirmed_suffix}",
                            evidence_sources=(EvidenceSource.VISUAL_CV.value,),
                            confidence=round(ev.confidence, 3),
                            auto_applicable=octave_confirmed and ev.confidence >= 0.80,
                            bbox=ev.primary_bbox if ev else None,
                            metadata={
                                "octave_dots_above": ev.octave_dots_above,
                                "octave_dots_below": ev.octave_dots_below,
                                "octave_dot_status": dot_state,
                                "base_octave": base_octave,
                                "base_octave_source": base_octave_source,
                                "base_octave_status": base_octave_status,
                                "base_octave_confidence": base_octave_confidence,
                            },
                        )
            elif dot_state == "confirmed_none":
                rel_oct = (p - tonic_midi) // 12
                if rel_oct != 0:
                    target_p = max(21, min(108, p - rel_oct * 12))
                    if target_p != p:
                        cands = (
                            VerificationCandidate(
                                value=target_p,
                                label=f"MIDI {target_p} (无八度点=中音区)",
                                score=0.82,
                                confidence=round(ev.confidence, 3),
                                reason="visual_confirmed_no_octave_dots",
                                evidence_sources=(EvidenceSource.VISUAL_CV.value,),
                            ),
                            VerificationCandidate(
                                value=p,
                                label=f"保留原音高 {p}",
                                score=0.45,
                                confidence=0.45,
                                reason="original_omr_pitch",
                                evidence_sources=(EvidenceSource.DOLCE_SVG.value,),
                            ),
                        )
                        return VerificationIssue(
                            issue_id=f"oct-b{bar_no}-n{note_idx}",
                            bar_number=bar_no,
                            note_index=note_idx,
                            note_start_beat=note.start_beat,
                            category=IssueCategory.OCTAVE,
                            severity=IssueSeverity.WARNING,
                            original_value=p,
                            suggested_value=target_p,
                            candidates=cands,
                            reason=f"原图确认上下均无八度点，但当前音高偏离基准八度{unconfirmed_suffix}",
                            evidence_sources=(EvidenceSource.VISUAL_CV.value,),
                            confidence=round(ev.confidence, 3),
                            auto_applicable=octave_confirmed and ev.confidence >= 0.85,
                            bbox=ev.primary_bbox if ev else None,
                            metadata={
                                "octave_dots_above": 0,
                                "octave_dots_below": 0,
                                "octave_dot_status": "confirmed_none",
                                "base_octave": base_octave,
                                "base_octave_source": base_octave_source,
                                "base_octave_status": base_octave_status,
                                "base_octave_confidence": base_octave_confidence,
                            },
                        )

        # Melodic contour check (per voice): never auto-override without visual proof
        if prev_note is not None and next_note is not None:
            d_prev = p - prev_note.pitch
            d_next = p - next_note.pitch
            is_isolated_high_spike = d_prev >= 9 and d_next >= 9 and p - 12 >= 36
            is_isolated_low_spike = d_prev <= -9 and d_next <= -9 and p + 12 <= 108

            if is_isolated_high_spike or is_isolated_low_spike:
                if ev is not None and dot_state == "detected" and (
                    (is_isolated_high_spike and ev.octave_dots_above > 0)
                    or (is_isolated_low_spike and ev.octave_dots_below > 0)
                ):
                    return None

                up_p = min(127, p + 12)
                down_p = max(0, p - 12)
                orig_cost = abs(p - prev_note.pitch) + abs(p - next_note.pitch)
                up_cost = abs(up_p - prev_note.pitch) + abs(up_p - next_note.pitch)
                down_cost = abs(down_p - prev_note.pitch) + abs(down_p - next_note.pitch)
                best_alt = down_p if down_cost <= up_cost else up_p
                best_cost = min(down_cost, up_cost)
                if best_cost <= orig_cost - 10:
                    cands = (
                        VerificationCandidate(
                            value=best_alt,
                            label=f"MIDI {best_alt} ({'降八度' if best_alt < p else '升八度'})",
                            score=0.72,
                            confidence=0.58,
                            reason="melodic_leap_octave_candidate",
                            evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                        ),
                        VerificationCandidate(
                            value=p,
                            label=f"保留原音高 {p}",
                            score=0.65,
                            confidence=0.55,
                            reason="keep_original_high_or_low_note",
                            evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                        ),
                        VerificationCandidate(
                            value=up_p if best_alt == down_p else down_p,
                            label=f"MIDI {up_p if best_alt == down_p else down_p}",
                            score=0.20,
                            confidence=0.20,
                            reason="opposite_octave_candidate",
                            evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                        ),
                    )
                    return VerificationIssue(
                        issue_id=f"oct-b{bar_no}-n{note_idx}",
                        bar_number=bar_no,
                        note_index=note_idx,
                        note_start_beat=note.start_beat,
                        category=IssueCategory.OCTAVE,
                        severity=IssueSeverity.WARNING,
                        original_value=p,
                        suggested_value=best_alt,
                        candidates=cands,
                        reason="同声部旋律出现孤立大跳，建议人工核对八度点（低置信度不自动覆盖）",
                        evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                        confidence=0.58,
                        auto_applicable=False,
                        bbox=ev.primary_bbox if ev else None,
                        metadata={
                            "octave_dot_status": dot_state,
                            "base_octave": base_octave,
                            "base_octave_source": base_octave_source,
                        },
                    )
        return None

    def _check_pitch_class(
        self,
        *,
        bar_no: int,
        note_idx: int,
        note: Any,
        prev_note: Any | None,
        next_note: Any | None,
        ev: VisualSymbolEvidence | None,
        scale_pcs: set[int],
        source_type: str,
    ) -> VerificationIssue | None:
        p = int(note.pitch)
        pc = p % 12
        if p < 36 or p > 100:
            return VerificationIssue(
                issue_id=f"pit-b{bar_no}-n{note_idx}",
                bar_number=bar_no,
                note_index=note_idx,
                note_start_beat=note.start_beat,
                category=IssueCategory.PITCH,
                severity=IssueSeverity.WARNING,
                original_value=p,
                suggested_value=p,
                candidates=(
                    VerificationCandidate(
                        value=p,
                        label=f"保留原音高 {p}",
                        score=0.60,
                        confidence=0.60,
                        reason="extreme_vocal_or_melody_register",
                        evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                    ),
                ),
                reason=f"音高 MIDI {p} 超出常规旋律音域，请核对谱号/调号或加线",
                evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                confidence=0.55,
                auto_applicable=False,
                bbox=ev.primary_bbox if ev else None,
                metadata={"source_type": source_type},
            )

        if pc not in scale_pcs and prev_note is not None and next_note is not None:
            if abs(p - prev_note.pitch) >= 7 and abs(p - next_note.pitch) >= 7:
                nearest_diatonic = min(
                    [cand for cand in range(p - 2, p + 3) if cand % 12 in scale_pcs] or [p],
                    key=lambda cand: abs(cand - p),
                )
                return VerificationIssue(
                    issue_id=f"pit-b{bar_no}-n{note_idx}",
                    bar_number=bar_no,
                    note_index=note_idx,
                    note_start_beat=note.start_beat,
                    category=IssueCategory.PITCH,
                    severity=IssueSeverity.INFO,
                    original_value=p,
                    suggested_value=p,
                    candidates=(
                        VerificationCandidate(
                            value=p,
                            label=f"保留临时升降记号音 {p}",
                            score=0.70,
                            confidence=0.65,
                            reason="preserve_chromatic_alteration",
                            evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                        ),
                        VerificationCandidate(
                            value=nearest_diatonic,
                            label=f"候选调内音 {nearest_diatonic}",
                            score=0.50,
                            confidence=0.45,
                            reason="diatonic_neighbor_if_ocr_misread",
                            evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                        ),
                    ),
                    reason="调外音且前后大跳，请确认是否为真实临时升降号（不强制改为调内音）",
                    evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                    confidence=0.50,
                    auto_applicable=False,
                    bbox=ev.primary_bbox if ev else None,
                )
        return None
