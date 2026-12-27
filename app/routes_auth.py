"""Anmeldung mit Passkeys (WebAuthn), Einladungen und Wiederherstellung."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from . import crypto, health, keys, passkey_cbor  # noqa: F401 – passkey_cbor prüft CBOR in webauthn
from .context import AppContext
from .deps import CurrentUser, any_session, ctx, current_user, set_session_cookie
from .sessions import COOKIE, Session

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

PRF_SALT = hashlib.sha256(keys.PRF_SALT_INFO).digest()
MIN_PASSPHRASE = 10
MAX_UNLOCK_TRIES = 5


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _user_dict(row) -> dict:
    return {
        "id": row["id"], "username": row["username"], "display_name": row["display_name"],
        "is_admin": bool(row["is_admin"]),
    }


def still_signed_in(c: AppContext, session: Session) -> None:
    """In der Transaktion aufrufen: Während die Anfrage auf die Datenbank gewartet hat, kann ein anderes Gerät diese
    Sitzung beendet haben (gestohlenes Handy). Sonst entstünde danach noch ein Upload-Schlüssel oder Passkey."""
    if c.sessions.get(session.sid) is not session:
        raise HTTPException(401, "Nicht angemeldet")


def _login(c: AppContext, response: Response, session: Session, user_id: int, user_key: bytes) -> None:
    session.user_id, session.user_key = user_id, user_key
    new = c.sessions.rotate(session)
    set_session_cookie(response, c, new)


def _registration_options(c: AppContext, session: Session, *, username: str, display_name: str,
                          handle: bytes, exclude: list[bytes], **pending) -> dict:
    opts = generate_registration_options(
        rp_id=c.settings.rp_id,
        rp_name=c.settings.rp_name,
        user_name=username,
        user_id=handle,
        user_display_name=display_name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=cid) for cid in exclude],
        timeout=120000,
    )
    session.set_pending(kind="register", challenge=opts.challenge, username=username,
                        display_name=display_name, handle=handle, **pending)
    return {"options": json.loads(options_to_json(opts)), "prf_salt": bytes_to_base64url(PRF_SALT)}


# --- Status ----------------------------------------------------------------

@router.get("/status")
def status(request: Request, c: AppContext = Depends(ctx)):
    s = c.sessions.get(request.cookies.get(COOKIE))
    with c.db.connect() as conn:
        setup_required = conn.execute("SELECT 1 FROM users WHERE status='active' LIMIT 1").fetchone() is None
        user = None
        if s and s.authenticated:
            row = conn.execute(
                "SELECT * FROM users WHERE id=? AND status='active'", (s.user_id,)
            ).fetchone()
            user = _user_dict(row) if row else None
    if user and user["is_admin"]:
        user["warnings"] = health.warnings(c)
    return {"setup_required": setup_required, "user": user, "version": c.settings.version,
            "built": c.settings.built}


# --- Ersteinrichtung und Einladungen ---------------------------------------

class SetupBegin(BaseModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=80)


@router.post("/setup/begin")
def setup_begin(body: SetupBegin, c: AppContext = Depends(ctx), session: Session = Depends(any_session)):
    with c.db.connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE status='active'").fetchone():
            raise HTTPException(409, "Die Einrichtung wurde bereits abgeschlossen")
    return _registration_options(
        c, session, username=body.username, display_name=body.display_name,
        handle=secrets.token_bytes(32), exclude=[], mode="setup",
    )


class InviteBegin(BaseModel):
    token: str = Field(min_length=10, max_length=200)


def _invite_row(conn, token: str):
    return conn.execute(
        "SELECT u.* FROM invites i JOIN users u ON u.id=i.user_id "
        "WHERE i.token_hash=? AND i.expires_at > strftime('%Y-%m-%dT%H:%M:%SZ','now') AND u.status='invited'",
        (hash_token(token),),
    ).fetchone()


@router.post("/invite/info")
def invite_info(body: InviteBegin, c: AppContext = Depends(ctx)):
    with c.db.connect() as conn:
        row = _invite_row(conn, body.token)
    if row is None:
        raise HTTPException(404, "Einladung ungültig oder abgelaufen")
    return {"username": row["username"], "display_name": row["display_name"]}


@router.post("/invite/begin")
def invite_begin(body: InviteBegin, c: AppContext = Depends(ctx), session: Session = Depends(any_session)):
    with c.db.connect() as conn:
        row = _invite_row(conn, body.token)
    if row is None:
        raise HTTPException(404, "Einladung ungültig oder abgelaufen")
    return _registration_options(
        c, session, username=row["username"], display_name=row["display_name"],
        handle=row["webauthn_handle"], exclude=[], mode="invite", user_id=row["id"],
        token_hash=hash_token(body.token),
    )


@router.post("/passkeys/begin")
def passkey_add_begin(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user.id,)).fetchone()
        existing = [r["id"] for r in conn.execute("SELECT id FROM credentials WHERE user_id=?", (user.id,))]
        has_passphrase = keys.has_wrap(conn, user.id, "passphrase")  # sonst fragt die App nach einer, falls PRF fehlt
    return _registration_options(
        c, user.session, username=row["username"], display_name=row["display_name"],
        handle=row["webauthn_handle"], exclude=existing, mode="add", user_id=user.id,
    ) | {"has_passphrase": has_passphrase}


class RegisterFinish(BaseModel):
    credential: dict
    prf_output: str | None = None
    passphrase: str | None = Field(default=None, max_length=500)
    device_name: str = Field(default="Passkey", max_length=60)


@router.post("/register/finish")
def register_finish(body: RegisterFinish, response: Response, c: AppContext = Depends(ctx),
                    session: Session = Depends(any_session)):
    pending = session.take_pending("register")
    if pending is None:
        raise HTTPException(400, "Kein laufender Registrierungsvorgang")
    prf_output = base64url_to_bytes(body.prf_output) if body.prf_output else None
    if prf_output is not None and len(prf_output) != 32:
        raise HTTPException(400, "Ungültige PRF-Antwort")
    passphrase = body.passphrase or None
    if passphrase is not None and len(passphrase) < MIN_PASSPHRASE:
        raise HTTPException(400, f"Die Passphrase braucht mindestens {MIN_PASSPHRASE} Zeichen")

    try:
        verified = verify_registration_response(
            credential=body.credential,
            expected_challenge=pending["challenge"],
            expected_rp_id=c.settings.rp_id,
            expected_origin=c.settings.origin,
            require_user_verification=True,
        )
    except Exception as exc:
        log.info("Passkey-Registrierung abgelehnt: %s", exc)
        raise HTTPException(400, "Passkey konnte nicht geprüft werden") from exc

    mode = pending["mode"]
    recovery_code = None
    with c.db.transaction() as conn:
        if mode == "setup":
            if conn.execute("SELECT 1 FROM users WHERE status='active'").fetchone():
                raise HTTPException(409, "Die Einrichtung wurde bereits abgeschlossen")
            conn.execute("DELETE FROM users")  # Reste abgebrochener Einrichtungen
            cur = conn.execute(
                "INSERT INTO users(username, display_name, is_admin, status, webauthn_handle) VALUES (?,?,1,'active',?)",
                (pending["username"], pending["display_name"], pending["handle"]),
            )
            user_id, user_key, new_user = cur.lastrowid, crypto.random_key(), True
        elif mode == "invite":
            user_id = pending["user_id"]
            deleted = conn.execute(
                "DELETE FROM invites WHERE token_hash=? AND user_id=?", (pending["token_hash"], user_id)
            ).rowcount
            if not deleted:
                raise HTTPException(404, "Einladung ungültig oder abgelaufen")
            conn.execute("UPDATE users SET status='active' WHERE id=?", (user_id,))
            user_key, new_user = crypto.random_key(), True
        else:  # add
            if not session.authenticated or session.user_id != pending["user_id"]:
                raise HTTPException(401, "Nicht angemeldet")
            still_signed_in(c, session)
            user_id, user_key, new_user = session.user_id, session.user_key, False

        if prf_output is None and passphrase is None and not keys.has_wrap(conn, user_id, "passphrase"):
            raise HTTPException(
                400, "Dieses Gerät unterstützt keine Passkey-Verschlüsselung (PRF). Bitte eine Passphrase festlegen."
            )

        conn.execute(
            "INSERT INTO credentials(id, user_id, public_key, sign_count, transports, name) VALUES (?,?,?,?,?,?)",
            (verified.credential_id, user_id, verified.credential_public_key, verified.sign_count,
             json.dumps(body.credential.get("response", {}).get("transports") or []), body.device_name),
        )
        if prf_output is not None:
            keys.add_wrap(conn, user_id, user_key, "prf", prf_output, verified.credential_id)
        if passphrase is not None:
            keys.add_wrap(conn, user_id, user_key, "passphrase", passphrase)
        if new_user:
            recovery_code = crypto.new_recovery_code()
            keys.add_wrap(conn, user_id, user_key, "recovery", recovery_code)
        elif passphrase is not None:  # Passphrase geändert: andere Geräte abmelden
            revoke_upload_token(conn, user_id)
            c.sessions.delete_user(user_id, keep=session.sid)

    if mode != "add":
        _login(c, response, session, user_id, user_key)
    return {"ok": True, "recovery_code": recovery_code}


# --- Anmeldung -------------------------------------------------------------

@router.post("/login/begin")
def login_begin(c: AppContext = Depends(ctx), session: Session = Depends(any_session)):
    opts = generate_authentication_options(
        rp_id=c.settings.rp_id, user_verification=UserVerificationRequirement.REQUIRED, timeout=120000,
    )
    session.set_pending(kind="login", challenge=opts.challenge)
    return {"options": json.loads(options_to_json(opts)), "prf_salt": bytes_to_base64url(PRF_SALT)}


class LoginFinish(BaseModel):
    credential: dict
    prf_output: str | None = None


@router.post("/login/finish")
def login_finish(body: LoginFinish, response: Response, c: AppContext = Depends(ctx),
                 session: Session = Depends(any_session)):
    pending = session.take_pending("login")
    if pending is None:
        raise HTTPException(400, "Kein laufender Anmeldevorgang")
    try:
        cred_id = base64url_to_bytes(body.credential["rawId"])
    except Exception as exc:
        raise HTTPException(400, "Ungültige Anmeldedaten") from exc
    with c.db.connect() as conn:
        cred = conn.execute(
            "SELECT c.*, u.status FROM credentials c JOIN users u ON u.id=c.user_id WHERE c.id=?", (cred_id,)
        ).fetchone()
    if cred is None or cred["status"] != "active":
        raise HTTPException(401, "Dieser Passkey ist hier nicht (mehr) registriert")
    try:
        verified = verify_authentication_response(
            credential=body.credential, expected_challenge=pending["challenge"],
            expected_rp_id=c.settings.rp_id, expected_origin=c.settings.origin,
            credential_public_key=cred["public_key"], credential_current_sign_count=cred["sign_count"],
            require_user_verification=True,
        )
    except Exception as exc:
        raise HTTPException(401, "Anmeldung fehlgeschlagen") from exc

    prf_output = base64url_to_bytes(body.prf_output) if body.prf_output else None
    user_id = cred["user_id"]
    with c.db.transaction() as conn:
        conn.execute(
            "UPDATE credentials SET sign_count=?, last_used_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            (verified.new_sign_count, cred_id),
        )
        user_key = keys.unwrap(conn, user_id, "prf", prf_output, cred_id) if prf_output else None
        has_passphrase = keys.has_wrap(conn, user_id, "passphrase")
        if user_key is not None:
            # noch in der Transaktion: Wer den Passkey gerade löscht, beendet auch diese Sitzung
            _login(c, response, session, user_id, user_key)
            return {"ok": True}
    # Passkey bestätigt, aber Schlüssel nicht ableitbar -> Passphrase oder Wiederherstellungsschlüssel
    session.set_pending(kind="unlock", user_id=user_id, credential_id=cred_id, prf_output=prf_output, tries=0)
    return {"ok": False, "need_unlock": True, "has_passphrase": has_passphrase}


class Unlock(BaseModel):
    passphrase: str | None = Field(default=None, max_length=500)
    recovery_code: str | None = Field(default=None, max_length=100)


@router.post("/unlock")
def unlock(body: Unlock, response: Response, c: AppContext = Depends(ctx), session: Session = Depends(any_session)):
    pending = session.peek_pending("unlock")
    if pending is None:
        raise HTTPException(400, "Bitte zuerst mit dem Passkey anmelden")
    user_id = pending["user_id"]
    with c.db.transaction() as conn:
        # Parallele Anfragen warten hier aufeinander: Zähler erst jetzt prüfen, sonst mehr Versuche als erlaubt
        if session.peek_pending("unlock") is not pending or pending["tries"] >= MAX_UNLOCK_TRIES:
            raise HTTPException(401, "Zu viele Fehlversuche, bitte neu anmelden")
        # Der Passkey kann seit der Prüfung gelöscht worden sein; diese Sitzung hat noch keinen Benutzer,
        # delete_user erreicht sie also nicht
        if not conn.execute("SELECT 1 FROM credentials WHERE id=? AND user_id=?",
                            (pending["credential_id"], user_id)).fetchone():
            session.take_pending("unlock")
            raise HTTPException(401, "Dieser Passkey ist hier nicht (mehr) registriert")
        if body.passphrase:
            user_key = keys.unwrap(conn, user_id, "passphrase", body.passphrase)
        elif body.recovery_code:
            user_key = keys.unwrap(conn, user_id, "recovery", body.recovery_code)
        else:
            raise HTTPException(400, "Passphrase oder Wiederherstellungsschlüssel fehlt")
        if user_key is None:
            pending["tries"] += 1
            if pending["tries"] >= MAX_UNLOCK_TRIES:
                session.take_pending("unlock")
            time.sleep(1)
            raise HTTPException(401, "Falsche Eingabe")
        if pending.get("prf_output"):
            keys.add_wrap(conn, user_id, user_key, "prf", pending["prf_output"], pending["credential_id"])
        session.take_pending("unlock")
        _login(c, response, session, user_id, user_key)
    return {"ok": True}


class Recover(BaseModel):
    username: str = Field(max_length=40)
    recovery_code: str = Field(max_length=100)


@router.post("/recover")
def recover(body: Recover, response: Response, c: AppContext = Depends(ctx), session: Session = Depends(any_session)):
    """Neues Gerät / alle Passkeys verloren: Anmeldung per Wiederherstellungsschlüssel."""
    with c.db.connect() as conn:
        row = conn.execute(
            "SELECT id FROM users WHERE username=? AND status='active'", (body.username,)
        ).fetchone()
        user_key = keys.unwrap(conn, row["id"], "recovery", body.recovery_code) if row else None
    if user_key is None:
        time.sleep(1)
        raise HTTPException(401, "Benutzername oder Wiederherstellungsschlüssel falsch")
    with c.db.transaction() as conn:
        # Der Schlüssel kann seit der Prüfung erneuert worden sein; delete_user kennt diese Sitzung noch nicht
        if keys.unwrap(conn, row["id"], "recovery", body.recovery_code) is None:
            raise HTTPException(401, "Benutzername oder Wiederherstellungsschlüssel falsch")
        _login(c, response, session, row["id"], user_key)
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, c: AppContext = Depends(ctx)):
    sid = request.cookies.get(COOKIE)
    if sid:
        c.sessions.delete(sid)
    response.delete_cookie(COOKIE, path="/")
    response.headers["Clear-Site-Data"] = '"cache"'  # auch „für alle“-Seiten nicht im Browser zurücklassen
    return {"ok": True}


# --- Eigene Passkeys und Sicherheit ----------------------------------------

@router.get("/passkeys")
def passkeys_list(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        rows = conn.execute(
            "SELECT c.id, c.name, c.created_at, c.last_used_at, "
            "EXISTS(SELECT 1 FROM key_wraps k WHERE k.credential_id=c.id) AS prf "
            "FROM credentials c WHERE c.user_id=? ORDER BY c.created_at", (user.id,)
        ).fetchall()
        has_passphrase = keys.has_wrap(conn, user.id, "passphrase")
    return {
        "passkeys": [
            {"id": bytes_to_base64url(r["id"]), "name": r["name"], "created_at": r["created_at"],
             "last_used_at": r["last_used_at"], "prf": bool(r["prf"])}
            for r in rows
        ],
        "has_passphrase": has_passphrase,
    }


@router.delete("/passkeys/{cred_id}")
def passkey_delete(cred_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    try:
        raw = base64url_to_bytes(cred_id)
    except ValueError:
        raise HTTPException(404, "Nicht gefunden") from None
    with c.db.transaction() as conn:
        still_signed_in(c, user.session)
        count = conn.execute("SELECT COUNT(*) FROM credentials WHERE user_id=?", (user.id,)).fetchone()[0]
        if count <= 1:
            raise HTTPException(400, "Der letzte Passkey kann nicht gelöscht werden")
        if not conn.execute("DELETE FROM credentials WHERE id=? AND user_id=?", (raw, user.id)).rowcount:
            raise HTTPException(404, "Nicht gefunden")
        revoked = revoke_upload_token(conn, user.id)
        # z. B. gestohlenes Handy: dessen Sitzung darf nicht weiterlaufen. Vor dem Commit, damit eine wartende
        # Anfrage dieser Sitzung danach nichts mehr anlegt (still_signed_in)
        c.sessions.delete_user(user.id, keep=user.session.sid)
    return {"ok": True, "upload_token_revoked": revoked}


# --- Upload-Schlüssel (Teilen vom iPhone per Kurzbefehl) ---------------------

@router.get("/upload-token")
def upload_token_status(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        row = conn.execute("SELECT created_at FROM key_wraps WHERE user_id=? AND kind='upload'", (user.id,)).fetchone()
    return {"exists": row is not None, "created_at": row["created_at"] if row else None}


@router.post("/upload-token")
def upload_token_new(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Neuer Upload-Schlüssel; ein vorhandener wird ungültig. Wird nur einmal angezeigt."""
    token = f"ss1_{user.id}_{secrets.token_urlsafe(32)}"
    with c.db.transaction() as conn:
        still_signed_in(c, user.session)
        keys.add_wrap(conn, user.id, user.key, "upload", token)
    return {"token": token, "url": f"{c.settings.origin}/api/inbox"}


@router.delete("/upload-token")
def upload_token_delete(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.transaction() as conn:
        conn.execute("DELETE FROM key_wraps WHERE user_id=? AND kind='upload'", (user.id,))
    return {"ok": True}


def revoke_upload_token(conn, user_id: int) -> bool:
    """Upload-Schlüssel ungültig machen (z. B. gestohlenes Handy: Passkey gelöscht, Passphrase geändert).

    Der Kurzbefehl muss danach mit einem neuen Schlüssel eingerichtet werden."""
    return conn.execute("DELETE FROM key_wraps WHERE user_id=? AND kind='upload'", (user_id,)).rowcount > 0


def user_from_upload_token(c: AppContext, token: str) -> tuple[int, bytes] | None:
    parts = token.split("_", 2)
    if len(parts) != 3 or parts[0] != "ss1" or not re.fullmatch(r"[0-9]{1,18}", parts[1]) or len(token) > 200:
        return None
    user_id = int(parts[1])
    with c.db.connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE id=? AND status='active'", (user_id,)).fetchone() is None:
            return None
        user_key = keys.unwrap(conn, user_id, "upload", token)
    return (user_id, user_key) if user_key else None


class Passphrase(BaseModel):
    passphrase: str = Field(min_length=MIN_PASSPHRASE, max_length=500)


@router.post("/passphrase")
def set_passphrase(body: Passphrase, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.transaction() as conn:
        still_signed_in(c, user.session)
        keys.add_wrap(conn, user.id, user.key, "passphrase", body.passphrase)
        revoked = revoke_upload_token(conn, user.id)
        c.sessions.delete_user(user.id, keep=user.session.sid)  # andere Geräte abmelden
    return {"ok": True, "upload_token_revoked": revoked}


@router.post("/recovery-code")
def renew_recovery_code(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    code = crypto.new_recovery_code()
    with c.db.transaction() as conn:
        still_signed_in(c, user.session)
        keys.add_wrap(conn, user.id, user.key, "recovery", code)
        revoked = revoke_upload_token(conn, user.id)
        c.sessions.delete_user(user.id, keep=user.session.sid)  # andere Geräte abmelden
    return {"recovery_code": code, "upload_token_revoked": revoked}
