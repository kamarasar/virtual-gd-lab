from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List

from app.config import WHISPER_COMPUTE_TYPE, WHISPER_DEVICE, WHISPER_MODEL

_model_lock = threading.Lock()
_whisper_model = None


def _get_model():
    global _whisper_model
    if _whisper_model is None:
        with _model_lock:
            if _whisper_model is None:
                from faster_whisper import WhisperModel

                _whisper_model = WhisperModel(
                    WHISPER_MODEL,
                    device=WHISPER_DEVICE,
                    compute_type=WHISPER_COMPUTE_TYPE,
                )
    return _whisper_model


def transcribe_recording(file_path: str | Path, start_offset_sec: float = 0.0) -> List[Dict[str, Any]]:
    """Transcribe a single student's recording with faster-whisper and shift timestamps by start_offset_sec."""
    model = _get_model()
    segments_iter, _info = model.transcribe(
        str(file_path),
        vad_filter=True,
        beam_size=1,
    )
    results: List[Dict[str, Any]] = []
    for seg in segments_iter:
        text = (seg.text or "").strip()
        if not text:
            continue
        start_sec = max(0.0, float(seg.start) + float(start_offset_sec))
        end_sec = max(start_sec, float(seg.end) + float(start_offset_sec))
        results.append(
            {
                "start_sec": round(start_sec, 2),
                "end_sec": round(end_sec, 2),
                "text": text,
            }
        )
    return results


def merge_transcript_segments(all_segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Sort all students' offset-adjusted segments chronologically."""
    return sorted(all_segments, key=lambda s: (float(s["start_sec"]), float(s["end_sec"]), str(s["student_id"])))


def compute_student_stats(
    student_ids: List[str],
    merged_segments: List[Dict[str, Any]],
    turn_gap_sec: float = 2.0,
) -> Dict[str, Dict[str, Any]]:
    """
    Calculate per-student speaking_seconds, turns, words, and participation score (1-5) in Python.
    A new turn starts whenever the speaker changes from the previous segment OR there is a pause > turn_gap_sec.
    """
    stats: Dict[str, Dict[str, Any]] = {
        sid: {"student_id": sid, "speaking_seconds": 0.0, "turns": 0, "words": 0}
        for sid in student_ids
    }

    prev_speaker: str | None = None
    prev_end: float | None = None

    for seg in merged_segments:
        sid = seg["student_id"]
        if sid not in stats:
            continue
        start = float(seg["start_sec"])
        end = float(seg["end_sec"])
        duration = max(0.0, end - start)
        words = len(str(seg.get("text", "")).split())

        stats[sid]["speaking_seconds"] += duration
        stats[sid]["words"] += words

        if prev_speaker != sid or prev_end is None or (start - prev_end) > turn_gap_sec:
            stats[sid]["turns"] += 1

        prev_speaker = sid
        prev_end = max(prev_end or 0.0, end) if prev_speaker == sid else end

    total_seconds = sum(s["speaking_seconds"] for s in stats.values())
    n_students = max(1, len(student_ids))
    ideal_share = 1.0 / n_students

    for sid, s in stats.items():
        secs = s["speaking_seconds"]
        words = s["words"]
        turns = s["turns"]
        s["speaking_seconds"] = round(secs, 2)

        # Participation score computed strictly in code (1 to 5)
        if words == 0 or secs < 1.0:
            score = 1
        elif total_seconds <= 0:
            score = 1
        else:
            share = secs / total_seconds
            ratio = share / ideal_share
            # Reward balanced, active contribution; penalize near-silence or extreme dominance mildly
            if words < 15 or secs < 5.0 or ratio < 0.25:
                score = 1
            elif ratio < 0.50 or turns < 2:
                score = 2
            elif ratio < 0.75:
                score = 3
            elif ratio <= 1.65:
                score = 5 if (turns >= 3 and words >= 45) else 4
            elif ratio <= 2.2:
                score = 4
            else:
                # Over-dominating the GD reduces participation balance score slightly
                score = 3

        s["participation_score"] = int(max(1, min(5, score)))

    return stats


def format_transcript_for_prompt(merged_segments: List[Dict[str, Any]]) -> str:
    """Format merged transcript using student_id only (never real names)."""
    lines: List[str] = []
    for seg in merged_segments:
        start = float(seg["start_sec"])
        end = float(seg["end_sec"])
        mm_s, ss_s = divmod(int(start), 60)
        mm_e, ss_e = divmod(int(end), 60)
        lines.append(f"[{mm_s:02d}:{ss_s:02d}-{mm_e:02d}:{ss_e:02d}] {seg['student_id']}: {seg['text']}")
    return "\n".join(lines)
