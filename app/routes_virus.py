"""Einstellungen für den Virenscan (nur Administratoren)."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import crypto, virusscan
from .context import AppContext
from .deps import CurrentUser, admin_user, ctx, current_user

router = APIRouter(prefix="/api/virus-scan")


def _public(cfg: dict) -> dict:
    return {"enabled": bool(cfg.get("enabled")), "host": cfg.get("host", ""), "port": cfg.get("port", 3310),
            **{k: bool(cfg.get(k, True)) for k in SOURCES}}


SOURCES = ("scan_app", "scan_share", "scan_mail")  # wo geprüft wird; Standard überall ein


class VirusSettings(BaseModel):
    enabled: bool = False
    host: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(default=3310, ge=1, le=65535)
    scan_app: bool = True
    scan_share: bool = True
    scan_mail: bool = True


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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _scan_all(c: AppContext, user_id: int, user_key: bytes, job: virusscan.ScanAll, host: str, port: int) -> None:
    from .routes_docs import _aad
    try:
        with c.db.connect() as conn:
            rows = conn.execute("SELECT id, owner_id, visibility, wrapped_key, meta, deleted_at, created_at, file_gen FROM documents "
                                "WHERE visibility='shared' OR owner_id=? ORDER BY created_at", (user_id,)).fetchall()
            pages: dict[str, list[int]] = {}
            for p in conn.execute("SELECT document_id, page_no FROM document_pages ORDER BY page_no"):
                pages.setdefault(p["document_id"], []).append(p["page_no"])
            job.others_private = conn.execute("SELECT COUNT(*) FROM documents WHERE visibility='private' "
                                              "AND owner_id<>?", (user_id,)).fetchone()[0]
        job.total = len(rows)
        for row in rows:
            try:
                wrap = c.family_key if row["visibility"] == "shared" else user_key
                dek = crypto.decrypt(wrap, row["wrapped_key"], _aad(row["id"], "key"))
                meta = json.loads(crypto.decrypt(dek, row["meta"], _aad(row["id"], "meta")))
            except (crypto.DecryptionError, ValueError):
                job.unreadable += 1
                job.done += 1
                continue
            for page_no in pages.get(row["id"], []):
                try:
                    data = c.files.read_page(row["id"], page_no, dek, gen=row["file_gen"])
                except (OSError, crypto.DecryptionError):
                    job.unreadable += 1
                    continue
                job.pages += 1
                try:
                    virusscan.scan_bytes(host, port, data)
                except virusscan.Infected as exc:
                    job.found.append({"id": row["id"], "title": meta.get("title") or "Dokument",
                                      "date": meta.get("doc_date") or row["created_at"][:10],
                                      "page": page_no, "signature": exc.signature,
                                      "in_trash": row["deleted_at"] is not None})
                    break
            job.done += 1
    except virusscan.Unavailable as exc:
        job.error = str(exc)
    except Exception as exc:  # noqa: BLE001 – Ergebnis soll den Abbruch zeigen statt still zu hängen
        job.error = f"Prüfung abgebrochen: {exc.__class__.__name__}"
    finally:
        job.running = False
        job.finished_at = _now()


@router.get("/all")
def scan_all_status(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    job = c.virus.jobs.get(user.id)
    return {"enabled": c.virus.enabled, "job": job.public() if job else None}


@router.post("/all")
def scan_all_start(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Alle Dokumente prüfen, die der Benutzer sehen kann (inkl. Papierkorb)."""
    cfg = c.virus.config()
    if not c.virus.enabled:
        raise HTTPException(400, "Virenscan ist nicht eingeschaltet")
    host, port = cfg["host"], int(cfg.get("port") or 3310)
    try:
        virusscan.ping(host, port)
    except virusscan.Unavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    with c.virus.lock:
        old = c.virus.jobs.get(user.id)
        if old and old.running:
            raise HTTPException(409, "Prüfung läuft bereits")
        job = virusscan.ScanAll()
        job.running, job.started_at = True, _now()
        c.virus.jobs[user.id] = job
    threading.Thread(target=_scan_all, args=(c, user.id, user.key, job, host, port), daemon=True).start()
    return job.public()
