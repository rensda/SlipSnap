"""Gemeinsame Abhängigkeiten der API-Routen."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, Response

from .context import AppContext
from .sessions import COOKIE, Session


def ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def set_session_cookie(response: Response, c: AppContext, session: Session) -> None:
    response.set_cookie(
        COOKIE, session.sid, max_age=c.settings.session_days * 86400,
        httponly=True, secure=True, samesite="strict", path="/",
    )


def any_session(request: Request, response: Response, c: AppContext = Depends(ctx)) -> Session:
    """Sitzung holen oder (für Anmeldevorgänge) neu anlegen."""
    s = c.sessions.get(request.cookies.get(COOKIE))
    if s is None:
        s = c.sessions.create()
        set_session_cookie(response, c, s)
    return s


@dataclass
class CurrentUser:
    id: int
    username: str
    display_name: str
    is_admin: bool
    key: bytes
    session: Session


def current_user(request: Request, c: AppContext = Depends(ctx)) -> CurrentUser:
    s = c.sessions.get(request.cookies.get(COOKIE))
    if s is None or not s.authenticated:
        raise HTTPException(401, "Nicht angemeldet")
    with c.db.connect() as conn:
        row = conn.execute(
            "SELECT id, username, display_name, is_admin, status FROM users WHERE id=?", (s.user_id,)
        ).fetchone()
    if row is None or row["status"] != "active":
        c.sessions.delete(s.sid)
        raise HTTPException(401, "Nicht angemeldet")
    return CurrentUser(row["id"], row["username"], row["display_name"], bool(row["is_admin"]), s.user_key, s)


def admin_user(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(403, "Nur für Administratoren")
    return user
