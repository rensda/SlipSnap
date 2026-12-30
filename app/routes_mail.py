"""Einstellungen für den E-Mail-Import (nur Administratoren). Mehrere Postfächer möglich."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from . import textsafe
from .context import AppContext
from .deps import CurrentUser, admin_user, ctx, saving_as_admin
from .mail_import import INTERVALS, entry_key

router = APIRouter(prefix="/api/mail-import")


def _public(acc: dict) -> dict:
    return {
        "id": acc["id"], "name": acc.get("name", ""),
        "enabled": bool(acc.get("enabled")),
        "host": acc.get("host", ""), "port": acc.get("port", 993), "security": acc.get("security", "ssl"),
        "username": acc.get("username", ""), "has_password": bool(acc.get("password")),
        "folder": acc.get("folder", "INBOX"), "include_junk": bool(acc.get("include_junk")),
        "skip_extras": bool(acc.get("skip_extras", True)),
        "body_pdf": bool(acc.get("body_pdf", True)),
        "owner_id": acc.get("owner_id"), "interval": acc.get("interval", 15),
        "last_run": acc.get("last_run"), "last_result": acc.get("last_result"),
        # Betreff und Dateinamen fremder Absender
        "skipped_log": textsafe.clean_all([{**e, "key": entry_key(e)} for e in acc.get("skipped_log") or []]),
    }


@router.get("")
def get_settings(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    return {"accounts": [_public(a) for a in c.mail.accounts()], "intervals": list(INTERVALS)}


class MailSettings(BaseModel):
    name: str = Field(default="", max_length=100)
    enabled: bool = False
    host: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(default=993, ge=1, le=65535)
    security: Literal["ssl", "starttls"] = "ssl"
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=500)  # leer = unverändert
    folder: str = Field(default="INBOX", min_length=1, max_length=300)  # mehrere durch Komma getrennt
    include_junk: bool = False
    skip_extras: bool = True  # AGB, Widerrufsbelehrung, Datenschutz usw. nicht übernehmen
    body_pdf: bool = True  # Rechnung im Mailtext (ohne Anhang) als PDF übernehmen
    owner_id: int | None = None
    interval: int = 15


def _check(c: AppContext, body: MailSettings, current: dict) -> dict:
    if body.interval not in INTERVALS:
        raise HTTPException(422, "Ungültiges Intervall")
    changes = body.model_dump(exclude={"password"})
    if body.password:
        changes["password"] = body.password
    elif current.get("password") and (body.host, body.port) != (current.get("host"), current.get("port", 993)):
        # Das gespeicherte Passwort zeigt SlipSnap nie an, also darf es auch nicht an einen anderen Server gehen
        raise HTTPException(400, "Der Server hat sich geändert. Bitte das Passwort neu eingeben.")
    if body.enabled:
        acc = current | changes
        if not (acc.get("host") and acc.get("username") and acc.get("password") and acc.get("owner_id")):
            raise HTTPException(400, "Server, Benutzername, Passwort und Besitzer sind nötig")
        with c.db.connect() as conn:
            if conn.execute("SELECT 1 FROM users WHERE id=? AND status='active'", (acc["owner_id"],)).fetchone() is None:
                raise HTTPException(400, "Besitzer nicht gefunden")
    return changes


def _get(c: AppContext, account_id: str) -> dict:
    acc = c.mail.account(account_id)
    if acc is None:
        raise HTTPException(404, "Konto nicht gefunden")
    return acc


@router.post("/accounts")
def add_account(body: MailSettings, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    changes = _check(c, body, {})
    with saving_as_admin(c, me.session):
        return _public(c.mail.add_account(**changes))


@router.put("/accounts/{account_id}")
def save_account(account_id: str, body: MailSettings, c: AppContext = Depends(ctx),
                 me: CurrentUser = Depends(admin_user)):
    changes = _check(c, body, _get(c, account_id))
    with saving_as_admin(c, me.session):
        return _public(c.mail.update_account(account_id, **changes))


@router.delete("/accounts/{account_id}")
def delete_account(account_id: str, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    _get(c, account_id)
    with saving_as_admin(c, me.session):
        c.mail.delete_account(account_id)
    return {"ok": True}


@router.post("/accounts/{account_id}/run")
def run_account(account_id: str, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    _get(c, account_id)
    return c.mail.run(account_id)


def _index(c: AppContext, account_id: str, key: str) -> int:
    """Stelle eines Eintrags in „Nicht übernommen“."""
    for i, entry in enumerate(_get(c, account_id).get("skipped_log") or []):
        if entry_key(entry) == key:
            return i
    raise HTTPException(409, "Liste hat sich geändert, bitte neu laden")


class RetryBody(BaseModel):
    key: str = Field(max_length=40)


@router.post("/accounts/{account_id}/retry")
def retry_message(account_id: str, body: RetryBody, c: AppContext = Depends(ctx),
                  _: CurrentUser = Depends(admin_user)):
    """Eine nicht übernommene E-Mail neu einlesen, egal ob sie im Postfach gelesen oder ungelesen ist."""
    return c.mail.retry(account_id, _index(c, account_id, body.key))


@router.delete("/accounts/{account_id}/skipped/{key}")
def delete_skipped(account_id: str, key: str, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    """Eintrag aus „Nicht übernommen“ löschen; die E-Mail selbst bleibt im Postfach."""
    _get(c, account_id)
    try:
        return _public(c.mail.dismiss(account_id, key))
    except (LookupError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/accounts/{account_id}/raw")
def raw_message(account_id: str, key: str = Query(max_length=40), c: AppContext = Depends(ctx),
                _: CurrentUser = Depends(admin_user)):
    """Original einer nicht übernommenen E-Mail als .eml (zur Fehlersuche)."""
    index = _index(c, account_id, key)
    try:
        data = c.mail.raw(account_id, index)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        from .mail_import import _message
        raise HTTPException(502, _message(exc)) from exc
    return Response(data, media_type="message/rfc822",
                    headers={"Content-Disposition": 'attachment; filename="mail.eml"', "Cache-Control": "no-store"})


@router.post("/run")
def run_all(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    return c.mail.run_all()
