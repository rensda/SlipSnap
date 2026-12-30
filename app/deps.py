"""Gemeinsame Abhängigkeiten der API-Routen."""
from __future__ import annotations

import os
import shutil
from contextlib import contextmanager
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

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


def still_signed_in(c: AppContext, session: Session) -> None:
    """In der Transaktion aufrufen: Während die Anfrage auf die Datenbank gewartet hat, kann ein anderes Gerät diese
    Sitzung beendet haben (gestohlenes Handy). Sonst entstünde danach noch ein Upload-Schlüssel oder Passkey."""
    if c.sessions.get(session.sid) is not session:
        raise HTTPException(401, "Nicht angemeldet")


def still_active(c: AppContext, conn, session: Session) -> None:
    """Für Antworten, die lange dauern: vor jedem weiteren Beleg aufrufen."""
    still_signed_in(c, session)
    if not conn.execute("SELECT 1 FROM users WHERE id=? AND status='active'", (session.user_id,)).fetchone():
        raise HTTPException(401, "Nicht angemeldet")


def still_admin(c: AppContext, conn, session: Session) -> None:
    """In der Transaktion aufrufen: Während die Anfrage gewartet hat (auf die Datenbank, auf einen fremden Server), kann
    diese Sitzung beendet oder dem Benutzer das Admin-Recht entzogen worden sein. Sonst entstünde danach noch ein neues
    Admin-Konto, oder Belege gingen an einen Server, den ein gesperrter Admin eingetragen hat."""
    still_signed_in(c, session)
    if not conn.execute("SELECT 1 FROM users WHERE id=? AND is_admin=1 AND status='active'", (session.user_id,)).fetchone():
        raise HTTPException(403, "Nur für Administratoren")


@contextmanager
def writing_as(c: AppContext, user: CurrentUser):
    """``with writing_as(c, user) as conn``: Transaktion für Änderungen des Benutzers. Wartet die Anfrage auf die Datenbank,
    während er gesperrt oder sein Gerät abgemeldet wird, ändert sie nichts mehr."""
    with c.db.transaction() as conn:
        still_active(c, conn, user.session)
        user.is_admin = bool(conn.execute("SELECT is_admin FROM users WHERE id=?", (user.id,)).fetchone()["is_admin"])
        yield conn


def saving_as_user(c: AppContext, user: CurrentUser):
    """Wie writing_as, für Einstellungen."""
    return c.settings_store.only_if(lambda conn: still_active(c, conn, user.session))


def saving_as_admin(c: AppContext, session: Session):
    """``with saving_as_admin(…)``: Einstellungen nur speichern, wenn der Benutzer im selben Moment noch Admin ist."""
    return c.settings_store.only_if(lambda conn: still_admin(c, conn, session))


def delete_temp(path) -> None:
    """Temporäre Datei oder temporären Ordner löschen."""
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.exists(path):
        os.unlink(path)


class TempFileResponse(FileResponse):
    """Datei ausliefern und danach ``temp`` (die Datei oder ihren Ordner) immer löschen.

    Ein BackgroundTask reicht nicht: Bei ungültigem Range-Header antwortet FileResponse, ohne ihn auszuführen."""

    def __init__(self, path, temp, **kwargs):
        super().__init__(path, **kwargs)
        self.temp = temp

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            delete_temp(self.temp)
