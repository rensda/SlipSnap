"""Virenscan: Einstellungen (nur Administratoren) und Prüfung des Bestands."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import virusscan
from .context import AppContext
from .deps import CurrentUser, admin_user, ctx, current_user
from .routes_backup import Timing

router = APIRouter(prefix="/api/virus-scan")


def _public(c: AppContext) -> dict:
    cfg = c.virus.config()
    return {"enabled": bool(cfg.get("enabled")), "host": cfg.get("host", ""), "port": cfg.get("port", 3310),
            "schedule": c.virus.schedule(),
            **{k: bool(cfg.get(k, True)) for k in SOURCES}}


SOURCES = ("scan_app", "scan_share", "scan_mail")  # wo geprüft wird; Standard überall ein


class VirusSettings(BaseModel):
    enabled: bool = False
    host: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(default=3310, ge=1, le=65535)
    scan_app: bool = True
    scan_share: bool = True
    scan_mail: bool = True
    schedule: Timing | None = None  # wann der Bestand geprüft wird; None = unverändert


@router.get("")
def get_settings(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    return _public(c)


@router.post("")
def save_settings(body: VirusSettings, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    if body.enabled:
        if not body.host:
            raise HTTPException(400, "Server ist nötig")
        try:
            virusscan.ping(body.host, body.port)  # nur einschalten, was auch erreichbar ist
        except virusscan.Unavailable as exc:
            raise HTTPException(400, str(exc)) from exc
    changes = body.model_dump(exclude_none=True)
    if changes.get("schedule", c.virus.schedule()) != c.virus.schedule() or body.enabled and not c.virus.enabled:
        changes["schedule_since"] = datetime.now().isoformat(timespec="seconds")  # ab jetzt zählen, nichts Altes nachholen
    c.virus.save(**changes)
    return _public(c)


@router.post("/test")
def test(body: VirusSettings, _: CurrentUser = Depends(admin_user)):
    """Verbindung prüfen und die harmlose EICAR-Testdatei scannen lassen."""
    eicar = virusscan.eicar()
    try:
        version = virusscan.ping(body.host, body.port)
        virusscan.scan_bytes(body.host, body.port, eicar)
    except virusscan.Infected:
        return {"ok": True, "version": version}
    except virusscan.Unavailable as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "ClamAV erkennt die Testdatei nicht (Signaturen fehlen?)"}


def _status(c: AppContext, user: CurrentUser) -> dict:
    job = c.virus.status(user.id, user.key)
    if job:
        with c.db.connect() as conn:
            job["others_private"] = conn.execute("SELECT COUNT(*) FROM documents WHERE visibility='private' "
                                                 "AND owner_id<>?", (user.id,)).fetchone()[0]
            # Andere haben schon geprüft, er selbst noch nie: „Keine Funde“ gilt dann nicht für seine privaten
            scanned = job["running"] or str(user.id) in c.virus.results()
            job["own_pending"] = 0 if scanned else conn.execute(
                "SELECT COUNT(*) FROM documents WHERE visibility='private' AND owner_id=?", (user.id,)).fetchone()[0]
    return {"enabled": c.virus.enabled, "schedule": c.virus.schedule(), "job": job}


@router.get("/all")
def scan_all_status(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    return _status(c, user)


@router.post("/all")
def scan_all_start(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Alle Dokumente prüfen, die der Benutzer sehen kann (inkl. Papierkorb)."""
    cfg = c.virus.config()
    if not c.virus.enabled:
        raise HTTPException(400, "Virenscan ist nicht eingeschaltet")
    try:
        virusscan.ping(cfg["host"], int(cfg.get("port") or 3310))
    except virusscan.Unavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    job = c.virus.begin({virusscan.SHARED: c.family_key, str(user.id): user.key})
    if not job:
        raise HTTPException(409, "Prüfung läuft bereits")
    c.virus.run_async(job)
    return _status(c, user)
