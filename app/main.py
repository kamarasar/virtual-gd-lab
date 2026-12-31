from __future__ import annotations

import csv
import io
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.auth import (
    clear_login_cookie,
    get_current_user,
    require_staff,
    require_student,
    require_student_assigned,
    set_login_cookie,
)
from app.config import (
    BASE_DIR,
    LIVEKIT_URL,
    RECORDINGS_DIR,
    get_gemini_config,
    get_masked_key_status,
    update_env_settings,
)
from app.db import db_session, init_db
from app.evaluator import (
    SAMPLE_SEGMENTS,
    SAMPLE_STUDENTS,
    SAMPLE_TOPIC,
    evaluate_with_gemini,
)
from app.livekit_utils import create_room_token
from app.schemas import (
    ConsentRequest,
    CreateSessionRequest,
    EditEvaluationRequest,
    LoginRequest,
)
from app.whisper_service import (
    compute_student_stats,
    merge_transcript_segments,
    transcribe_recording,
)
from seed import seed

STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Virtual GD Lab", version="1.0.0")
# Compress HTML, CSS, JS (including local LiveKit SDK), and JSON over forwarded ports
app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=6)


@app.middleware("http")
async def cache_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/static/js/vendor/"):
        response.headers["Cache-Control"] = "public, max-age=604800, immutable"
    elif path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    elif path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


_lk_health_cache: Dict[str, Any] = {"ts": 0.0, "online": False}


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    # Seed automatically if users table is empty so fresh clones work smoothly
    with db_session() as conn:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        seed()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_session_or_404(session_id: int) -> Dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Session not found.")
    return dict(row)


def _get_session_students(session_id: int) -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT ss.session_id, ss.student_id, u.name, ss.consent_given, ss.consent_at, ss.joined_at,
                   (SELECT COUNT(*) FROM recordings r WHERE r.session_id = ss.session_id AND r.student_id = ss.student_id) AS has_recording
            FROM session_students ss
            JOIN users u ON u.id = ss.student_id
            WHERE ss.session_id = ?
            ORDER BY ss.student_id
            """,
            (session_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _serialize_evaluation_row(row: Any, include_name: bool = True) -> Dict[str, Any]:
    d = dict(row)
    result = {
        "session_id": d["session_id"],
        "student_id": d["student_id"],
        "speaking_seconds": d["speaking_seconds"],
        "turns": d["turns"],
        "words": d["words"],
        "ai_scores": json.loads(d["ai_scores"]),
        "final_scores": json.loads(d["final_scores"]),
        "evidence_quotes": json.loads(d["evidence_quotes"]),
        "strengths": json.loads(d["strengths"]),
        "improvements": json.loads(d["improvements"]),
        "insufficient_data": bool(d["insufficient_data"]),
        "status": d["status"],
        "updated_at": d["updated_at"],
    }
    if include_name and "student_name" in d:
        result["student_name"] = d["student_name"]
    return result


def _set_eval_status(session_id: int, eval_status: str, error: str | None = None) -> None:
    with db_session() as conn:
        conn.execute(
            "UPDATE sessions SET eval_status = ?, eval_error = ? WHERE id = ?",
            (eval_status, error, session_id),
        )


def _store_evaluation_results(
    session_id: int,
    student_ids: List[str],
    stats: Dict[str, Dict[str, Any]],
    ai_output: Any,
) -> None:
    by_id = {e.student_id: e for e in ai_output.evaluations}
    now = time.time()
    with db_session() as conn:
        for sid in student_ids:
            st = stats[sid]
            ai_item = by_id.get(sid)
            if ai_item is not None:
                scores_dict = {
                    "content_relevance": int(ai_item.scores.content_relevance),
                    "clarity_of_ideas": int(ai_item.scores.clarity_of_ideas),
                    "listening_and_response": int(ai_item.scores.listening_and_response),
                    "leadership": int(ai_item.scores.leadership),
                    "participation": int(st["participation_score"]),
                }
                quotes_dict = ai_item.evidence_quotes.model_dump()
                strengths = list(ai_item.strengths)[:2]
                improvements = list(ai_item.improvements)[:2]
                insufficient = 1 if ai_item.insufficient_data else 0
            else:
                scores_dict = {
                    "content_relevance": 1,
                    "clarity_of_ideas": 1,
                    "listening_and_response": 1,
                    "leadership": 1,
                    "participation": int(st["participation_score"]),
                }
                quotes_dict = {
                    "content_relevance": "(no relevant speech)",
                    "clarity_of_ideas": "(no relevant speech)",
                    "listening_and_response": "(no relevant speech)",
                    "leadership": "(no relevant speech)",
                }
                strengths = ["Joined the session", "Available for future rounds"]
                improvements = ["Contribute at least a few points on the topic", "Respond to peers' arguments"]
                insufficient = 1

            conn.execute(
                """
                INSERT INTO evaluations (
                    session_id, student_id, speaking_seconds, turns, words,
                    ai_scores, final_scores, evidence_quotes, strengths, improvements,
                    insufficient_data, status, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?)
                ON CONFLICT(session_id, student_id) DO UPDATE SET
                    speaking_seconds = excluded.speaking_seconds,
                    turns = excluded.turns,
                    words = excluded.words,
                    ai_scores = excluded.ai_scores,
                    final_scores = excluded.final_scores,
                    evidence_quotes = excluded.evidence_quotes,
                    strengths = excluded.strengths,
                    improvements = excluded.improvements,
                    insufficient_data = excluded.insufficient_data,
                    status = 'draft',
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    sid,
                    st["speaking_seconds"],
                    st["turns"],
                    st["words"],
                    json.dumps(scores_dict),
                    json.dumps(scores_dict),
                    json.dumps(quotes_dict),
                    json.dumps(strengths),
                    json.dumps(improvements),
                    insufficient,
                    now,
                ),
            )


def run_evaluation_pipeline(session_id: int) -> None:
    """Background task: transcribe recordings (if not already a sample session), merge, compute stats, call Gemini."""
    try:
        session = _get_session_or_404(session_id)
        students = _get_session_students(session_id)
        student_ids = [s["student_id"] for s in students]

        if session["is_sample"]:
            with db_session() as conn:
                rows = conn.execute(
                    """
                    SELECT student_id, start_sec, end_sec, text
                    FROM transcript_segments
                    WHERE session_id = ?
                    ORDER BY start_sec ASC, end_sec ASC
                    """,
                    (session_id,),
                ).fetchall()
            merged = [dict(r) for r in rows]
        else:
            _set_eval_status(session_id, "transcribing", None)
            with db_session() as conn:
                rec_rows = conn.execute(
                    "SELECT * FROM recordings WHERE session_id = ? ORDER BY student_id",
                    (session_id,),
                ).fetchall()

            if not rec_rows:
                raise RuntimeError("No audio recordings have been uploaded for this session yet.")

            all_segments: List[Dict[str, Any]] = []
            for rec in rec_rows:
                rec_path = Path(rec["file_path"])
                if not rec_path.exists():
                    continue
                segs = transcribe_recording(rec_path, start_offset_sec=float(rec["start_offset_sec"]))
                for seg in segs:
                    all_segments.append(
                        {
                            "student_id": rec["student_id"],
                            "start_sec": seg["start_sec"],
                            "end_sec": seg["end_sec"],
                            "text": seg["text"],
                        }
                    )

            merged = merge_transcript_segments(all_segments)
            with db_session() as conn:
                conn.execute("DELETE FROM transcript_segments WHERE session_id = ?", (session_id,))
                conn.executemany(
                    """
                    INSERT INTO transcript_segments (session_id, student_id, start_sec, end_sec, text)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (session_id, s["student_id"], s["start_sec"], s["end_sec"], s["text"])
                        for s in merged
                    ],
                )

        _set_eval_status(session_id, "evaluating", None)
        stats = compute_student_stats(student_ids, merged)
        ai_result = evaluate_with_gemini(session["topic"], student_ids, merged, stats)
        _store_evaluation_results(session_id, student_ids, stats, ai_result)
        _set_eval_status(session_id, "completed", None)
    except Exception as exc:
        _set_eval_status(session_id, "failed", str(exc))


# ---------------------------------------------------------------------------
# Health & Time sync
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "server_time_ms": int(time.time() * 1000)}


@app.get("/api/time")
def server_time() -> Dict[str, Any]:
    return {"server_time_ms": int(time.time() * 1000)}


# ---------------------------------------------------------------------------
# Auth / Demo Login (seeded users, no passwords)
# ---------------------------------------------------------------------------

@app.get("/api/users")
def list_users() -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT id, name, role FROM users ORDER BY role DESC, id ASC").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/auth/login")
def login(payload: LoginRequest, response: Response) -> Dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT id, name, role FROM users WHERE id = ?", (payload.user_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Seeded user not found.")
    user = dict(row)
    set_login_cookie(response, user["id"])
    return {"user": user}


@app.post("/api/auth/logout")
def logout(response: Response) -> Dict[str, Any]:
    clear_login_cookie(response)
    return {"ok": True}


@app.get("/api/auth/me")
def me(request: Request) -> Dict[str, Any]:
    return {"user": get_current_user(request)}


# ---------------------------------------------------------------------------
# Sessions & Assignment
# ---------------------------------------------------------------------------

@app.get("/api/sessions")
def list_sessions(request: Request) -> List[Dict[str, Any]]:
    user = get_current_user(request)
    with db_session() as conn:
        if user["role"] == "staff":
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY created_at DESC, id DESC"
            ).fetchall()
            sessions = [dict(r) for r in rows]
            if sessions:
                # Single batch query instead of N+1 separate connections
                ss_rows = conn.execute(
                    """
                    SELECT ss.session_id, ss.student_id, u.name, ss.consent_given, ss.consent_at, ss.joined_at,
                           (SELECT COUNT(*) FROM recordings r
                            WHERE r.session_id = ss.session_id AND r.student_id = ss.student_id) AS has_recording
                    FROM session_students ss
                    JOIN users u ON u.id = ss.student_id
                    ORDER BY ss.session_id, ss.student_id
                    """
                ).fetchall()
                by_session: Dict[int, List[Dict[str, Any]]] = {}
                for sr in ss_rows:
                    d = dict(sr)
                    by_session.setdefault(d["session_id"], []).append(d)
                for s in sessions:
                    s["students"] = by_session.get(s["id"], [])
            return sessions
        else:
            rows = conn.execute(
                """
                SELECT s.*, ss.consent_given, ss.joined_at,
                       (SELECT COUNT(*) FROM recordings r WHERE r.session_id = s.id AND r.student_id = ?) AS has_recording,
                       (SELECT status FROM evaluations e WHERE e.session_id = s.id AND e.student_id = ?) AS my_eval_status
                FROM sessions s
                JOIN session_students ss ON ss.session_id = s.id
                WHERE ss.student_id = ?
                ORDER BY s.created_at DESC, s.id DESC
                """,
                (user["id"], user["id"], user["id"]),
            ).fetchall()
            return [dict(r) for r in rows]


@app.post("/api/sessions", status_code=status.HTTP_201_CREATED)
def create_session(payload: CreateSessionRequest, request: Request) -> Dict[str, Any]:
    user = require_staff(get_current_user(request))
    unique_ids = list(dict.fromkeys(payload.student_ids))
    if len(unique_ids) < 2 or len(unique_ids) > 6:
        raise HTTPException(
            status_code=400,
            detail="Please assign between 2 and 6 distinct students.",
        )

    with db_session() as conn:
        placeholders = ",".join("?" for _ in unique_ids)
        valid_rows = conn.execute(
            f"SELECT id FROM users WHERE role = 'student' AND id IN ({placeholders})",
            unique_ids,
        ).fetchall()
        found_ids = {r["id"] for r in valid_rows}
        missing = [sid for sid in unique_ids if sid not in found_ids]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid student IDs: {', '.join(missing)}",
            )

        now = time.time()
        temp_room = f"gd-tmp-{int(now * 1000)}"
        cur = conn.execute(
            """
            INSERT INTO sessions (topic, duration_minutes, room_name, status, eval_status, created_by, created_at)
            VALUES (?, ?, ?, 'scheduled', 'none', ?, ?)
            """,
            (payload.topic.strip(), payload.duration_minutes, temp_room, user["id"], now),
        )
        session_id = int(cur.lastrowid)
        room_name = f"gd-session-{session_id}"
        conn.execute("UPDATE sessions SET room_name = ? WHERE id = ?", (room_name, session_id))
        conn.executemany(
            "INSERT INTO session_students (session_id, student_id) VALUES (?, ?)",
            [(session_id, sid) for sid in unique_ids],
        )

    session = _get_session_or_404(session_id)
    session["students"] = _get_session_students(session_id)
    return session


@app.get("/api/sessions/{session_id}")
def get_session_detail(session_id: int, request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    session = _get_session_or_404(session_id)

    if user["role"] == "staff":
        session["students"] = _get_session_students(session_id)
        with db_session() as conn:
            t_rows = conn.execute(
                """
                SELECT student_id, start_sec, end_sec, text
                FROM transcript_segments
                WHERE session_id = ?
                ORDER BY start_sec ASC, end_sec ASC
                """,
                (session_id,),
            ).fetchall()
            e_rows = conn.execute(
                """
                SELECT e.*, u.name AS student_name
                FROM evaluations e
                JOIN users u ON u.id = e.student_id
                WHERE e.session_id = ?
                ORDER BY e.student_id ASC
                """,
                (session_id,),
            ).fetchall()
        session["transcript"] = [dict(r) for r in t_rows]
        session["evaluations"] = [_serialize_evaluation_row(r) for r in e_rows]
        session["server_time_ms"] = int(time.time() * 1000)
        return session

    # Student view: strictly own assignment only
    assignment = require_student_assigned(session_id, user["id"])
    with db_session() as conn:
        rec = conn.execute(
            "SELECT id, start_offset_sec, size_bytes, uploaded_at FROM recordings WHERE session_id = ? AND student_id = ?",
            (session_id, user["id"]),
        ).fetchone()
    return {
        "id": session["id"],
        "topic": session["topic"],
        "duration_minutes": session["duration_minutes"],
        "room_name": session["room_name"],
        "status": session["status"],
        "started_at": session["started_at"],
        "ended_at": session["ended_at"],
        "consent_given": bool(assignment["consent_given"]),
        "has_recording": rec is not None,
        "server_time_ms": int(time.time() * 1000),
    }


@app.post("/api/sessions/{session_id}/consent")
def give_consent(session_id: int, payload: ConsentRequest, request: Request) -> Dict[str, Any]:
    user = require_student(get_current_user(request))
    _get_session_or_404(session_id)
    require_student_assigned(session_id, user["id"])
    with db_session() as conn:
        conn.execute(
            """
            UPDATE session_students
            SET consent_given = ?, consent_at = ?
            WHERE session_id = ? AND student_id = ?
            """,
            (1 if payload.consent else 0, time.time() if payload.consent else None, session_id, user["id"]),
        )
    return {"ok": True, "consent_given": payload.consent}


@app.post("/api/sessions/{session_id}/join")
def join_session(session_id: int, request: Request) -> Dict[str, Any]:
    user = get_current_user(request)
    session = _get_session_or_404(session_id)

    is_staff = user["role"] == "staff"
    if not is_staff:
        assignment = require_student_assigned(session_id, user["id"])
        if session["status"] == "ended":
            raise HTTPException(status_code=400, detail="This session has already ended.")
        if not assignment["consent_given"]:
            raise HTTPException(
                status_code=400,
                detail="Please give recording consent before joining the room.",
            )
    elif session["status"] == "ended":
        raise HTTPException(status_code=400, detail="This session has already ended.")

    now = time.time()
    with db_session() as conn:
        if session["started_at"] is None:
            conn.execute(
                "UPDATE sessions SET status = 'active', started_at = ? WHERE id = ?",
                (now, session_id),
            )
            started_at = now
        else:
            started_at = float(session["started_at"])
        if not is_staff:
            conn.execute(
                "UPDATE session_students SET joined_at = COALESCE(joined_at, ?) WHERE session_id = ? AND student_id = ?",
                (now, session_id, user["id"]),
            )

    token = create_room_token(
        room_name=session["room_name"],
        participant_identity=user["id"],
        participant_name=f"{user['name']} (Moderator)" if is_staff else user["name"],
    )
    return {
        "livekit_url": LIVEKIT_URL,
        "token": token,
        "room_name": session["room_name"],
        "topic": session["topic"],
        "duration_minutes": session["duration_minutes"],
        "session_started_at_ms": int(started_at * 1000),
        "server_time_ms": int(now * 1000),
        "participant_identity": user["id"],
        "participant_name": user["name"],
        "role": user["role"],
    }


@app.post("/api/sessions/{session_id}/end")
def end_session(session_id: int, request: Request) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    session = _get_session_or_404(session_id)
    if session["status"] == "ended":
        return {"ok": True, "status": "ended", "ended_at": session["ended_at"]}
    now = time.time()
    with db_session() as conn:
        conn.execute(
            "UPDATE sessions SET status = 'ended', ended_at = ? WHERE id = ?",
            (now, session_id),
        )
    return {"ok": True, "status": "ended", "ended_at": now}


# ---------------------------------------------------------------------------
# Recording Upload
# ---------------------------------------------------------------------------

def _safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", value)


@app.post("/api/sessions/{session_id}/recordings")
async def upload_recording(
    session_id: int,
    request: Request,
    audio: UploadFile = File(...),
    start_offset_sec: float = Form(0.0),
) -> Dict[str, Any]:
    user = require_student(get_current_user(request))
    _get_session_or_404(session_id)
    assignment = require_student_assigned(session_id, user["id"])
    if not assignment["consent_given"]:
        raise HTTPException(status_code=403, detail="Recording consent is required to upload audio.")

    if start_offset_sec < 0:
        start_offset_sec = 0.0

    session_dir = RECORDINGS_DIR / f"session_{session_id}"
    session_dir.mkdir(parents=True, exist_ok=True)
    ext = ".webm"
    if audio.filename and "." in audio.filename:
        candidate = Path(audio.filename).suffix.lower()
        if candidate in {".webm", ".ogg", ".wav", ".m4a", ".mp3"}:
            ext = candidate
    dest = session_dir / f"{_safe_filename(user['id'])}{ext}"

    content = await audio.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty.")

    dest.write_bytes(content)
    mime = audio.content_type or "audio/webm"
    now = time.time()

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO recordings (session_id, student_id, file_path, mime_type, start_offset_sec, size_bytes, uploaded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, student_id) DO UPDATE SET
                file_path = excluded.file_path,
                mime_type = excluded.mime_type,
                start_offset_sec = excluded.start_offset_sec,
                size_bytes = excluded.size_bytes,
                uploaded_at = excluded.uploaded_at
            """,
            (session_id, user["id"], str(dest), mime, float(start_offset_sec), len(content), now),
        )

    return {
        "ok": True,
        "session_id": session_id,
        "student_id": user["id"],
        "start_offset_sec": round(float(start_offset_sec), 3),
        "size_bytes": len(content),
    }


# ---------------------------------------------------------------------------
# Evaluation (background task + status + sample data)
# ---------------------------------------------------------------------------

@app.post("/api/sessions/{session_id}/evaluate")
def trigger_evaluation(
    session_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    session = _get_session_or_404(session_id)
    if session["status"] != "ended":
        raise HTTPException(status_code=400, detail="Please end the session before running evaluation.")
    if session["eval_status"] in {"pending", "transcribing", "evaluating"}:
        return {"ok": True, "eval_status": session["eval_status"], "message": "Evaluation already running."}

    _set_eval_status(session_id, "pending", None)
    background_tasks.add_task(run_evaluation_pipeline, session_id)
    return {"ok": True, "eval_status": "pending"}


@app.get("/api/sessions/{session_id}/eval-status")
def get_eval_status(session_id: int, request: Request) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    session = _get_session_or_404(session_id)
    return {
        "session_id": session_id,
        "eval_status": session["eval_status"],
        "eval_error": session["eval_error"],
    }


@app.post("/api/sessions/sample-evaluate", status_code=status.HTTP_201_CREATED)
def create_and_evaluate_sample(background_tasks: BackgroundTasks, request: Request) -> Dict[str, Any]:
    """Create a sample session with a fake Tamil-English transcript and trigger Gemini evaluation."""
    user = require_staff(get_current_user(request))
    now = time.time()
    with db_session() as conn:
        temp_room = f"gd-sample-{int(now * 1000)}"
        cur = conn.execute(
            """
            INSERT INTO sessions (
                topic, duration_minutes, room_name, status, eval_status,
                created_by, created_at, started_at, ended_at, is_sample
            )
            VALUES (?, 10, ?, 'ended', 'pending', ?, ?, ?, ?, 1)
            """,
            (f"[SAMPLE] {SAMPLE_TOPIC}", temp_room, user["id"], now, now - 130, now),
        )
        session_id = int(cur.lastrowid)
        conn.execute("UPDATE sessions SET room_name = ? WHERE id = ?", (f"gd-session-{session_id}", session_id))
        conn.executemany(
            """
            INSERT INTO session_students (session_id, student_id, consent_given, consent_at, joined_at)
            VALUES (?, ?, 1, ?, ?)
            """,
            [(session_id, sid, now - 130, now - 125) for sid in SAMPLE_STUDENTS],
        )
        conn.executemany(
            """
            INSERT INTO transcript_segments (session_id, student_id, start_sec, end_sec, text)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (session_id, s["student_id"], s["start_sec"], s["end_sec"], s["text"])
                for s in SAMPLE_SEGMENTS
            ],
        )

    background_tasks.add_task(run_evaluation_pipeline, session_id)
    return {"ok": True, "session_id": session_id, "eval_status": "pending"}


# ---------------------------------------------------------------------------
# Staff Review, Edit & Publish
# ---------------------------------------------------------------------------

@app.put("/api/sessions/{session_id}/evaluations/{student_id}")
def update_evaluation(
    session_id: int,
    student_id: str,
    payload: EditEvaluationRequest,
    request: Request,
) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    _get_session_or_404(session_id)
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM evaluations WHERE session_id = ? AND student_id = ?",
            (session_id, student_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Evaluation not found for this student.")

        strengths = payload.strengths if payload.strengths is not None else json.loads(row["strengths"])
        improvements = payload.improvements if payload.improvements is not None else json.loads(row["improvements"])
        conn.execute(
            """
            UPDATE evaluations
            SET final_scores = ?, strengths = ?, improvements = ?, updated_at = ?
            WHERE session_id = ? AND student_id = ?
            """,
            (
                json.dumps(payload.final_scores.model_dump()),
                json.dumps(strengths),
                json.dumps(improvements),
                time.time(),
                session_id,
                student_id,
            ),
        )
        updated = conn.execute(
            """
            SELECT e.*, u.name AS student_name
            FROM evaluations e
            JOIN users u ON u.id = e.student_id
            WHERE e.session_id = ? AND e.student_id = ?
            """,
            (session_id, student_id),
        ).fetchone()
    return _serialize_evaluation_row(updated)


@app.post("/api/sessions/{session_id}/publish")
def publish_evaluations(session_id: int, request: Request) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    _get_session_or_404(session_id)
    with db_session() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM evaluations WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        if count == 0:
            raise HTTPException(status_code=400, detail="No evaluations to publish yet.")
        conn.execute(
            "UPDATE evaluations SET status = 'published', updated_at = ? WHERE session_id = ?",
            (time.time(), session_id),
        )
    return {"ok": True, "published_count": count}


@app.get("/api/sessions/{session_id}/my-result")
def get_my_result(session_id: int, request: Request) -> Dict[str, Any]:
    user = require_student(get_current_user(request))
    session = _get_session_or_404(session_id)
    require_student_assigned(session_id, user["id"])
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT * FROM evaluations
            WHERE session_id = ? AND student_id = ? AND status = 'published'
            """,
            (session_id, user["id"]),
        ).fetchone()
    if not row:
        raise HTTPException(
            status_code=404,
            detail="Your result has not been published yet.",
        )
    data = _serialize_evaluation_row(row, include_name=False)
    data["topic"] = session["topic"]
    return data


# ---------------------------------------------------------------------------
# Staff Settings (Server-side .env port & health checks) & Export
# ---------------------------------------------------------------------------

class UpdateSettingsRequest(BaseModel):
    gemini_model: Optional[str] = None
    gemini_api_key: Optional[str] = None


@app.get("/api/admin/settings")
def get_admin_settings(request: Request) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    info = get_masked_key_status()
    # Lightweight LiveKit health check cached for 5s so /staff loads fast over tunnels
    now = time.time()
    if now - _lk_health_cache["ts"] < 5.0:
        livekit_online = _lk_health_cache["online"]
    else:
        lk_http = info["livekit_url"].replace("ws://", "http://").replace("wss://", "https://").rstrip("/")
        livekit_online = False
        try:
            r = httpx.get(lk_http, timeout=0.6)
            livekit_online = r.status_code == 200
        except Exception:
            livekit_online = False
        _lk_health_cache["ts"] = now
        _lk_health_cache["online"] = livekit_online
    info["livekit_online"] = livekit_online
    return info


@app.put("/api/admin/settings")
def save_admin_settings(payload: UpdateSettingsRequest, request: Request) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    if payload.gemini_api_key is not None and payload.gemini_api_key.strip() == "":
        payload.gemini_api_key = None
    updated = update_env_settings(
        gemini_model=payload.gemini_model,
        gemini_api_key=payload.gemini_api_key,
    )
    return {"ok": True, **updated}


@app.post("/api/admin/test-gemini")
def test_gemini_connection(request: Request) -> Dict[str, Any]:
    require_staff(get_current_user(request))
    api_key, model = get_gemini_config()
    if not api_key or api_key == "your_gemini_api_key_here":
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY is not configured yet.")
    from google import genai
    client = genai.Client(api_key=api_key)
    for m in dict.fromkeys([model, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]):
        try:
            r = client.models.generate_content(model=m, contents="Reply with only: OK")
            return {
                "ok": True,
                "configured_model": model,
                "responded_model": m,
                "reply": (r.text or "").strip()[:40],
                "used_fallback": m != model,
            }
        except Exception as exc:
            msg = str(exc)
            if any(c in msg for c in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                continue
            raise HTTPException(status_code=502, detail=f"Gemini error ({m}): {msg[:200]}")
    raise HTTPException(
        status_code=503,
        detail="All tested Gemini models are temporarily experiencing high demand (503). Please try again shortly.",
    )


@app.get("/api/sessions/{session_id}/export")
def export_session_evaluations(session_id: int, request: Request, format: str = "csv"):
    require_staff(get_current_user(request))
    session = _get_session_or_404(session_id)
    with db_session() as conn:
        e_rows = conn.execute(
            """
            SELECT e.*, u.name AS student_name
            FROM evaluations e
            JOIN users u ON u.id = e.student_id
            WHERE e.session_id = ?
            ORDER BY e.student_id ASC
            """,
            (session_id,),
        ).fetchall()
    evals = [_serialize_evaluation_row(r) for r in e_rows]

    fmt = format.lower()
    if fmt == "json":
        payload = {
            "session_id": session["id"],
            "topic": session["topic"],
            "duration_minutes": session["duration_minutes"],
            "status": session["status"],
            "evaluations": evals,
        }
        return StreamingResponse(
            io.BytesIO(json.dumps(payload, indent=2).encode("utf-8")),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="gd_session_{session_id}_report.json"'},
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "session_id", "topic", "student_id", "student_name", "status", "insufficient_data",
        "speaking_seconds", "turns", "words",
        "content_relevance", "clarity_of_ideas", "listening_and_response", "leadership", "participation",
        "strengths", "improvements",
    ])
    for ev in evals:
        fs = ev["final_scores"]
        writer.writerow([
            session["id"], session["topic"], ev["student_id"], ev.get("student_name", ""),
            ev["status"], ev["insufficient_data"], ev["speaking_seconds"], ev["turns"], ev["words"],
            fs["content_relevance"], fs["clarity_of_ideas"], fs["listening_and_response"],
            fs["leadership"], fs["participation"],
            " | ".join(ev["strengths"]), " | ".join(ev["improvements"]),
        ])
    return StreamingResponse(
        io.BytesIO(buf.getvalue().encode("utf-8-sig")),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="gd_session_{session_id}_report.csv"'},
    )


# ---------------------------------------------------------------------------
# HTML Pages & Static Assets
# ---------------------------------------------------------------------------

@app.get("/")
def index_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/staff")
def staff_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "staff.html")


@app.get("/student")
def student_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "student.html")


@app.get("/room")
def room_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "room.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
