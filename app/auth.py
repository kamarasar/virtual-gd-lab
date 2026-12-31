from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request, Response, status

from app.config import APP_SESSION_SECRET, SESSION_COOKIE_NAME
from app.db import db_session

COOKIE_MAX_AGE_SECONDS = 60 * 60 * 12  # 12 hours


def _sign(payload_b64: str) -> str:
    return hmac.new(
        APP_SESSION_SECRET.encode("utf-8"),
        payload_b64.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def create_session_token(user_id: str) -> str:
    payload = {"uid": user_id, "exp": int(time.time()) + COOKIE_MAX_AGE_SECONDS}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = _sign(b64)
    return f"{b64}.{sig}"


def verify_session_token(token: str) -> Optional[str]:
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    b64, sig = parts
    expected = _sign(b64)
    if not hmac.compare_digest(sig, expected):
        return None
    padding = "=" * (-len(b64) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(b64 + padding).decode("utf-8"))
    except Exception:
        return None
    if int(data.get("exp", 0)) < int(time.time()):
        return None
    return data.get("uid")


def set_login_cookie(response: Response, user_id: str) -> None:
    token = create_session_token(user_id)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )


def clear_login_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def get_current_user(request: Request) -> Dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE_NAME, "")
    user_id = verify_session_token(token)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not logged in. Please choose a demo user first.",
        )
    with db_session() as conn:
        row = conn.execute("SELECT id, name, role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found.",
        )
    return dict(row)


def require_staff(user: Dict[str, Any]) -> Dict[str, Any]:
    if user.get("role") != "staff":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staff access required.",
        )
    return user


def require_student(user: Dict[str, Any]) -> Dict[str, Any]:
    if user.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student access required.",
        )
    return user


def require_student_assigned(session_id: int, student_id: str) -> Dict[str, Any]:
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT session_id, student_id, consent_given, consent_at, joined_at
            FROM session_students
            WHERE session_id = ? AND student_id = ?
            """,
            (session_id, student_id),
        ).fetchone()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not assigned to this session.",
        )
    return dict(row)
