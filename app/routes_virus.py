"""Einstellungen für den Virenscan (nur Administratoren)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import virusscan
from .context import AppContext
from .deps import CurrentUser, admin_user, ctx

router = APIRouter(prefix="/api/virus-scan")


def _public(cfg: dict) -> dict:
    return {"enabled": bool(cfg.get("enabled")), "host": cfg.get("host", ""), "port": cfg.get("port", 3310)}


class VirusSettings(BaseModel):
    enabled: bool = False
    host: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(default=3310, ge=1, le=65535)


@router.get("")
def get_settings(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    return _public(c.virus.config())


@router.post("")
def save_settings(body: VirusSettings, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    if body.enabled:
        if not body.host:
            raise HTTPException(400, "Server ist nötig")
        try:
            virusscan.ping(body.host, body.port)  # nur einschalten, was auch erreichbar ist
        except virusscan.Unavailable as exc:
            raise HTTPException(400, str(exc)) from exc
    return _public(c.virus.save(**body.model_dump()))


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
