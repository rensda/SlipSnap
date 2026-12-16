"""Benutzerverwaltung (nur Administratoren)."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .context import AppContext
from .deps import CurrentUser, admin_user, ctx
from .routes_auth import hash_token

router = APIRouter(prefix="/api/users")
INVITE_DAYS = 7


def _new_invite(conn, c: AppContext, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("DELETE FROM invites WHERE user_id=?", (user_id,))
    conn.execute("INSERT INTO invites(token_hash, user_id, expires_at) VALUES (?,?,?)",
                 (hash_token(token), user_id, expires))
    return f"{c.settings.origin}/#/einladung/{token}"


@router.get("")
def list_users(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    with c.db.connect() as conn:
        rows = conn.execute(
            "SELECT u.id, u.username, u.display_name, u.is_admin, u.status, u.created_at, "
            "(SELECT COUNT(*) FROM credentials c WHERE c.user_id=u.id) AS passkeys, "
            "(SELECT MAX(expires_at) FROM invites i WHERE i.user_id=u.id) AS invite_expires "
            "FROM users u ORDER BY u.display_name COLLATE NOCASE"
        ).fetchall()
    return {"users": [dict(r) | {"is_admin": bool(r["is_admin"])} for r in rows]}


class NewUser(BaseModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=80)
    is_admin: bool = False


@router.post("")
def create_user(body: NewUser, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    with c.db.transaction() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username=?", (body.username,)).fetchone():
            raise HTTPException(409, "Benutzername ist bereits vergeben")
        cur = conn.execute(
            "INSERT INTO users(username, display_name, is_admin, status, webauthn_handle) VALUES (?,?,?,'invited',?)",
            (body.username, body.display_name, int(body.is_admin), secrets.token_bytes(32)),
        )
        url = _new_invite(conn, c, cur.lastrowid)
    return {"id": cur.lastrowid, "invite_url": url, "invite_days": INVITE_DAYS}


@router.post("/{user_id}/invite")
def renew_invite(user_id: int, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    with c.db.transaction() as conn:
        row = conn.execute("SELECT status FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Nicht gefunden")
        if row["status"] != "invited":
            raise HTTPException(400, "Benutzer ist bereits aktiv")
        url = _new_invite(conn, c, user_id)
    return {"invite_url": url, "invite_days": INVITE_DAYS}


class UpdateUser(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    is_admin: bool | None = None
    disabled: bool | None = None


def _active_admins(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM users WHERE is_admin=1 AND status='active'").fetchone()[0]


@router.patch("/{user_id}")
def update_user(user_id: int, body: UpdateUser, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    with c.db.transaction() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Nicht gefunden")
        if body.display_name is not None:
            conn.execute("UPDATE users SET display_name=? WHERE id=?", (body.display_name, user_id))
        if body.is_admin is not None:
            conn.execute("UPDATE users SET is_admin=? WHERE id=?", (int(body.is_admin), user_id))
        if body.disabled is not None and row["status"] != "invited":
            if user_id == me.id and body.disabled:
                raise HTTPException(400, "Du kannst dich nicht selbst sperren")
            conn.execute("UPDATE users SET status=? WHERE id=?", ("disabled" if body.disabled else "active", user_id))
        if _active_admins(conn) == 0:
            raise HTTPException(400, "Es muss mindestens einen aktiven Administrator geben")
    if body.disabled:
        c.sessions.delete_user(user_id)
    return {"ok": True}


@router.delete("/{user_id}")
def delete_user(user_id: int, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    """Löscht den Benutzer und seine privaten Dokumente.

    Dokumente "für alle" bleiben erhalten und gehören danach dem Admin.
    """
    if user_id == me.id:
        raise HTTPException(400, "Du kannst dich nicht selbst löschen")
    with c.db.transaction() as conn:
        if conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
            raise HTTPException(404, "Nicht gefunden")
        conn.execute("UPDATE documents SET owner_id=? WHERE owner_id=? AND visibility='shared'", (me.id, user_id))
        private = [r["id"] for r in conn.execute(
            "SELECT id FROM documents WHERE owner_id=? AND visibility='private'", (user_id,))]
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
        if _active_admins(conn) == 0:
            raise HTTPException(400, "Es muss mindestens einen aktiven Administrator geben")
    for doc_id in private:
        c.files.delete_document(doc_id)
    c.sessions.delete_user(user_id)
    return {"ok": True, "deleted_private_documents": len(private)}
