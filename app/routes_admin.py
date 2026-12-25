"""Benutzerverwaltung (nur Administratoren)."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from . import audit
from .context import AppContext
from .deps import CurrentUser, admin_user, ctx
from .routes_auth import hash_token, revoke_upload_token, still_signed_in
from .routes_home import settings_key

router = APIRouter(prefix="/api/users")
INVITE_DAYS = 7


def _still_admin(c: AppContext, conn, me: CurrentUser) -> None:
    """In der Transaktion aufrufen: Während die Anfrage auf die Datenbank gewartet hat, kann diese Sitzung beendet oder
    dem Benutzer das Admin-Recht entzogen worden sein. Sonst entstünde danach noch ein neues Admin-Konto."""
    still_signed_in(c, me.session)
    if not conn.execute("SELECT 1 FROM users WHERE id=? AND is_admin=1 AND status='active'", (me.id,)).fetchone():
        raise HTTPException(403, "Nur für Administratoren")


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
def create_user(body: NewUser, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    with c.db.transaction() as conn:
        _still_admin(c, conn, me)
        if conn.execute("SELECT 1 FROM users WHERE username=?", (body.username,)).fetchone():
            raise HTTPException(409, "Benutzername ist bereits vergeben")
        cur = conn.execute(
            "INSERT INTO users(username, display_name, is_admin, status, webauthn_handle) VALUES (?,?,?,'invited',?)",
            (body.username, body.display_name, int(body.is_admin), secrets.token_bytes(32)),
        )
        url = _new_invite(conn, c, cur.lastrowid)
    return {"id": cur.lastrowid, "invite_url": url, "invite_days": INVITE_DAYS}


@router.post("/{user_id}/invite")
def renew_invite(user_id: int, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    with c.db.transaction() as conn:
        _still_admin(c, conn, me)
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
        _still_admin(c, conn, me)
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
        if body.disabled:  # vor dem Commit, wie in routes_auth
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
        _still_admin(c, conn, me)
        if conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
            raise HTTPException(404, "Nicht gefunden")
        conn.execute("UPDATE documents SET owner_id=? WHERE owner_id=? AND visibility='shared'", (me.id, user_id))
        private = [r["id"] for r in conn.execute(
            "SELECT id FROM documents WHERE owner_id=? AND visibility='private'", (user_id,))]
        name = conn.execute("SELECT display_name FROM users WHERE id=?", (user_id,)).fetchone()["display_name"]
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
        audit.log(conn, me.id, "user_delete", None, None, None, user=name, private_docs=len(private))
        if _active_admins(conn) == 0:
            raise HTTPException(400, "Es muss mindestens einen aktiven Administrator geben")
        c.sessions.delete_user(user_id)  # vor dem Commit, wie in routes_auth
    for doc_id in private:
        c.files.delete_document(doc_id)
    c.settings_store.delete(settings_key(user_id))  # seine Startseite
    # Mail-Konten dieses Benutzers stilllegen, sie haben keinen Besitzer mehr.
    # (IDs werden seit Migration 11 nicht mehr neu vergeben.)
    for acc in c.mail.accounts():
        if str(acc.get("owner_id")) == str(user_id):
            c.mail.update_account(acc["id"], owner_id=None, enabled=False)
    return {"ok": True, "deleted_private_documents": len(private)}


# --- Passkeys anderer Benutzer ------------------------------------------------
# Der Admin sieht nur Name und Datum. Beim Entfernen wird auch die an diesen Passkey
# gebundene Schlüsselhülle gelöscht (ON DELETE CASCADE). Der Benutzerschlüssel selbst
# wird dabei nie entschlüsselt: der Admin erhält keinen Zugriff auf private Dokumente.

@router.get("/{user_id}/passkeys")
def user_passkeys(user_id: int, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    with c.db.connect() as conn:
        user = conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone()
        if user is None:
            raise HTTPException(404, "Nicht gefunden")
        rows = conn.execute(
            "SELECT id, name, created_at, last_used_at FROM credentials WHERE user_id=? ORDER BY created_at",
            (user_id,),
        ).fetchall()
        recovery = conn.execute(
            "SELECT 1 FROM key_wraps WHERE user_id=? AND kind='recovery'", (user_id,)
        ).fetchone() is not None
    return {
        "passkeys": [{"id": bytes_to_base64url(r["id"]), "name": r["name"], "created_at": r["created_at"],
                      "last_used_at": r["last_used_at"]} for r in rows],
        "has_recovery": recovery,
    }


@router.delete("/{user_id}/passkeys/{cred_id}")
def user_passkey_delete(user_id: int, cred_id: str, c: AppContext = Depends(ctx),
                        me: CurrentUser = Depends(admin_user)):
    try:
        raw = base64url_to_bytes(cred_id)
    except ValueError:
        raise HTTPException(404, "Nicht gefunden") from None
    with c.db.transaction() as conn:
        _still_admin(c, conn, me)
        if not conn.execute("SELECT 1 FROM credentials WHERE id=? AND user_id=?", (raw, user_id)).fetchone():
            raise HTTPException(404, "Nicht gefunden")
        count = conn.execute("SELECT COUNT(*) FROM credentials WHERE user_id=?", (user_id,)).fetchone()[0]
        if user_id == me.id and count <= 1:
            raise HTTPException(400, "Deinen letzten Passkey kannst du nicht entfernen")
        conn.execute("DELETE FROM credentials WHERE id=? AND user_id=?", (raw, user_id))
        revoke_upload_token(conn, user_id)
        left = count - 1
        # angemeldete Geräte des Benutzers abmelden (beim eigenen Konto alle außer diesem), vor dem Commit wie in routes_auth
        c.sessions.delete_user(user_id, keep=me.session.sid if user_id == me.id else None)
    return {"ok": True, "remaining": left}
