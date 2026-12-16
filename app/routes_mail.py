"""Einstellungen für den E-Mail-Import (nur Administratoren)."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .context import AppContext
from .deps import CurrentUser, admin_user, ctx
from .mail_import import INTERVALS

router = APIRouter(prefix="/api/mail-import")


def _public(cfg: dict) -> dict:
    return {
        "enabled": bool(cfg.get("enabled")),
        "host": cfg.get("host", ""), "port": cfg.get("port", 993), "security": cfg.get("security", "ssl"),
        "username": cfg.get("username", ""), "has_password": bool(cfg.get("password")),
        "folder": cfg.get("folder", "INBOX"), "include_junk": bool(cfg.get("include_junk")), "owner_id": cfg.get("owner_id"),
        "interval": cfg.get("interval", 15), "intervals": list(INTERVALS),
        "last_run": cfg.get("last_run"), "last_result": cfg.get("last_result"),
        "skipped_log": cfg.get("skipped_log") or [],
    }


@router.get("")
def get_settings(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    return _public(c.mail.config())


class MailSettings(BaseModel):
    enabled: bool = False
    host: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(default=993, ge=1, le=65535)
    security: Literal["ssl", "starttls"] = "ssl"
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=500)  # leer = unverändert
    folder: str = Field(default="INBOX", min_length=1, max_length=300)  # mehrere durch Komma getrennt
    include_junk: bool = False
    owner_id: int | None = None
    interval: int = 15


@router.post("")
def save_settings(body: MailSettings, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    if body.interval not in INTERVALS:
        raise HTTPException(422, "Ungültiges Intervall")
    changes = body.model_dump(exclude={"password"})
    if body.password:
        changes["password"] = body.password
    if body.enabled:
        cfg = c.mail.config() | changes
        if not (cfg.get("host") and cfg.get("username") and cfg.get("password") and cfg.get("owner_id")):
            raise HTTPException(400, "Server, Benutzername, Passwort und Besitzer sind nötig")
        with c.db.connect() as conn:
            if conn.execute("SELECT 1 FROM users WHERE id=? AND status='active'", (cfg["owner_id"],)).fetchone() is None:
                raise HTTPException(400, "Besitzer nicht gefunden")
    return _public(c.mail.save(**changes))


@router.post("/run")
def run_now(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    return c.mail.run()
