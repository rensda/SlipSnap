"""Backup und Wiederherstellung (nur Administratoren)."""
from __future__ import annotations

import os
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import sqlcipher3
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from python_multipart import create_form_parser
from python_multipart.exceptions import FormParserError
from starlette.concurrency import run_in_threadpool

from . import backup, backup_crypto, cloud
from .backup_service import SERVER, all_ids
from .context import AppContext
from .deps import CurrentUser, TempFileResponse, admin_user, ctx, saving_as_admin, still_admin
from .limits import OWN_BODY
from .sessions import COOKIE

router = APIRouter(prefix="/api/backup")
_oauth_states: dict[str, dict] = {}
_restore_lock = threading.Lock()


def redirect_uri(c: AppContext) -> str:
    return f"{c.settings.origin}/api/backup/oauth/callback"


def _provider(c: AppContext, pid: str) -> cloud.Provider:
    try:
        return c.backup.provider(pid)
    except KeyError:
        raise HTTPException(404, "Unbekanntes Ziel") from None


def _target_info(c: AppContext, pid: str) -> dict:
    prov = c.backup.provider(pid)
    info = {"name": prov.name, "kind": getattr(prov, "kind", "cloud"), **prov.status(),
            "schedule": c.backup.schedule_for(pid, prov)}
    if info["kind"] == "lan":
        info["fields"] = prov.fields
    return info


@router.get("/status")
def status(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    cfg = backup.backup_config(c)
    local = sorted(c.backup.local_dir().glob("SlipSnap-Backup-*.slipsnap"), reverse=True) if c.backup.local_dir().exists() else []
    last = cfg.get("last_run")
    if last and last.get("damaged") and (which := backup.damaged_text(c)):
        last = {**last, "error": f"{last['error']}: {which}"}
    return {
        "passphrase_set": bool(cfg.get("key")),
        "passphrase_set_at": cfg.get("passphrase_set_at"),
        "running": c.backup.running,
        "last_run": last,
        "redirect_uri": redirect_uri(c),
        "targets": {pid: _target_info(c, pid) for pid in all_ids()},
        "server_schedule": c.backup.schedule_for(SERVER),
        "local": [{"name": f.name, "size": f.stat().st_size} for f in local],
    }


class Passphrase(BaseModel):
    passphrase: str = Field(min_length=backup.MIN_PASSPHRASE, max_length=500)


@router.post("/passphrase")
def set_passphrase(body: Passphrase, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    with saving_as_admin(c, me.session):
        backup.set_passphrase(c, body.passphrase)
    return {"ok": True}


class Timing(BaseModel):
    enabled: bool
    freq: Literal["daily", "weekly", "monthly"] = "daily"
    weekday: int = Field(default=0, ge=0, le=6)
    day: int = Field(default=1, ge=1, le=28)
    hour: int = Field(ge=0, le=23)


class Schedule(Timing):
    keep: int = Field(ge=1, le=365)


@router.post("/targets/{pid}/schedule")
def set_schedule(pid: str, body: Schedule, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    if pid != SERVER:
        _provider(c, pid)
    with saving_as_admin(c, me.session):
        c.backup.set_schedule(pid, body.model_dump())
    return {"ok": True}


class RunBody(BaseModel):
    target: str | None = None


@router.post("/run")
def run_now(body: RunBody | None = None, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    if not backup.backup_config(c).get("key"):
        raise HTTPException(400, "Bitte zuerst eine Backup-Passphrase festlegen")
    if c.backup.running:
        raise HTTPException(409, "Es läuft bereits ein Backup")
    targets_ = None
    if body and body.target:
        _provider(c, body.target)
        targets_ = [body.target]
    c.backup.run_async(targets_)
    return {"ok": True}


@router.get("/download")
def download(c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    """Erstellt ein Backup und lädt es herunter (z. B. zum Ablegen in iCloud Drive)."""
    if not backup.backup_config(c).get("key"):
        raise HTTPException(400, "Bitte zuerst eine Backup-Passphrase festlegen")
    tmpdir = Path(tempfile.mkdtemp(prefix="slipsnap-dl-", dir=c.settings.data_dir))
    try:
        path = backup.create_backup(c, tmpdir)
        with c.db.connect() as conn:  # das dauert Minuten
            still_admin(c, conn, me.session)
    except BaseException as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        if isinstance(exc, ValueError):  # zu wenig Speicherplatz, Datenbank beschädigt
            raise HTTPException(503, str(exc)) from exc
        raise
    return TempFileResponse(path, tmpdir, media_type="application/octet-stream", filename=path.name)


# --- Cloud-Ziele ---------------------------------------------------------------

class ClientConfig(BaseModel):
    client_id: str = Field(min_length=5, max_length=200)
    client_secret: str = Field(default="", max_length=300)


@router.post("/targets/{pid}/config")
def target_config(pid: str, body: ClientConfig, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    prov = _provider(c, pid)
    if getattr(prov, "kind", "cloud") != "cloud":
        raise HTTPException(400, "Nur für Cloud-Ziele")
    keep = {k: v for k, v in prov.config().items() if k == "schedule"}
    with saving_as_admin(c, me.session):
        prov.store.set(prov.key, {**keep, "client_id": body.client_id.strip(), "client_secret": body.client_secret.strip()})
    return {"ok": True}


# --- Ziele im Heimnetz (SMB, SFTP, Ordner) ---------------------------------------

@router.post("/targets/{pid}/settings")
def target_settings(pid: str, body: dict = Body(...), c: AppContext = Depends(ctx),
                    me: CurrentUser = Depends(admin_user)):
    prov = _provider(c, pid)
    if getattr(prov, "kind", "cloud") != "lan":
        raise HTTPException(400, "Nur für Ziele im Heimnetz")
    values = {k: v for k, v in body.items() if isinstance(v, (str, int)) and len(str(v)) <= 20000}
    try:
        with saving_as_admin(c, me.session):
            prov.configure(values)
    except cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/targets/{pid}/test")
def target_test(pid: str, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    prov = _provider(c, pid)
    if not prov.status()["connected"]:
        raise HTTPException(400, "Ziel ist noch nicht eingerichtet")
    try:
        where = prov.test()
    except cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Test fehlgeschlagen: {exc}") from exc
    return {"ok": True, "where": where, "host_key": prov.config().get("host_key")}


@router.post("/targets/{pid}/connect")
def target_connect(pid: str, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    prov = _provider(c, pid)
    verifier, challenge = cloud.pkce_pair()
    state = secrets.token_urlsafe(24)
    now = time.time()
    for k in [k for k, v in _oauth_states.items() if v["at"] < now - 900]:
        _oauth_states.pop(k, None)
    _oauth_states[state] = {"pid": pid, "verifier": verifier, "at": now, "sid": me.session.sid}
    try:
        return {"url": prov.authorize_url(redirect_uri(c), state, challenge)}
    except cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/oauth/callback")
def oauth_callback(state: str = "", code: str = "", error: str = "", c: AppContext = Depends(ctx)):
    """Rücksprung vom Anbieter. Ohne Cookie (SameSite=Strict): Der Zustand ist einmalig, kurzlebig und gehört zu der
    Sitzung, die „Verbinden“ gedrückt hat. Ist sie beendet oder kein Admin mehr, landen Backups sonst in seinem Konto."""
    info = _oauth_states.pop(state, None)
    if info is None or info["at"] < time.time() - 900:
        return RedirectResponse("/#/backup?fehler=Anmeldung%20abgelaufen", status_code=303)
    if error or not code:
        return RedirectResponse(f"/#/backup?fehler={quote((error or 'abgebrochen')[:100])}", status_code=303)
    session = c.sessions.get(info["sid"])
    try:
        if session is None:
            raise HTTPException(401, "Nicht angemeldet")
        with c.db.connect() as conn:
            still_admin(c, conn, session)  # vor der Anfrage beim Anbieter und noch einmal beim Speichern
        with saving_as_admin(c, session):
            c.backup.provider(info["pid"]).exchange_code(code, redirect_uri(c), info["verifier"])
    except (cloud.CloudError, HTTPException):
        return RedirectResponse("/#/backup?fehler=Anmeldung%20fehlgeschlagen", status_code=303)
    return RedirectResponse(f"/#/backup?verbunden={info['pid']}", status_code=303)


@router.post("/targets/{pid}/disconnect")
def target_disconnect(pid: str, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    with saving_as_admin(c, me.session):
        _provider(c, pid).disconnect()
    return {"ok": True}


@router.get("/targets/{pid}/files")
def target_files(pid: str, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    try:
        return {"files": sorted(_provider(c, pid).list(), key=lambda f: f["name"], reverse=True)}
    except cloud.CloudError as exc:
        raise HTTPException(502, str(exc)) from exc


# --- Wiederherstellen ------------------------------------------------------------

def _may_restore(request: Request, c: AppContext) -> None:
    """Admins dürfen immer; ohne eingerichtete Benutzer (Neuinstallation) darf jeder."""
    with c.db.connect() as conn:
        fresh = conn.execute("SELECT 1 FROM users WHERE status='active' LIMIT 1").fetchone() is None
    if fresh:
        return
    s = c.sessions.get(request.cookies.get(COOKIE))
    if s is None or not s.authenticated:
        raise HTTPException(401, "Nicht angemeldet")
    with c.db.connect() as conn:
        row = conn.execute("SELECT is_admin FROM users WHERE id=? AND status='active'", (s.user_id,)).fetchone()
    if not row or not row["is_admin"]:
        raise HTTPException(403, "Nur für Administratoren")


def _restore_from(request: Request, c: AppContext, src_path: Path, passphrase: str) -> dict:
    if not _restore_lock.acquire(blocking=False):
        raise HTTPException(409, "Es läuft bereits eine Wiederherstellung")
    try:
        staging = c.settings.data_dir / ".restore-staging"
        try:
            with open(src_path, "rb") as f:
                manifest = backup.extract(f, passphrase, staging)
        except backup_crypto.BackupError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise HTTPException(400, f"Backup konnte nicht gelesen werden: {exc}") from exc
        try:  # ab hier nie ohne Aufräumen hinaus: Im Ordner liegt auch der Master-Schlüssel
            try:
                c.ocr.wait(300)
            except TimeoutError as exc:
                raise HTTPException(503, "Die Texterkennung arbeitet noch. Bitte später noch einmal versuchen.") from exc
            # Upload, Entpacken und Warten dauern: inzwischen kann die Einrichtung fertig oder der Admin entfernt sein
            _may_restore(request, request.app.state.ctx)
            try:
                with c.db.transaction():  # laufende Änderungen abwarten
                    _may_restore(request, c)
                    # Ein laufender E-Mail-Abruf oder Virenscan und offene Anfragen haben noch den bisherigen Stand im Kopf.
                    # Ab hier ändern sie nichts mehr: Bei gleichem Schlüssel landete es sonst in den eingespielten Daten, z. B.
                    # gälten Rechnungen als schon abgeholt, oder es verschwänden eingespielte Dateien
                    c.db.retired = c.files.retired = True
            except sqlcipher3.OperationalError as exc:
                raise HTTPException(503, "Die Datenbank ist gerade beschäftigt. Bitte später noch einmal versuchen.") from exc
            aside = backup.prepare(c.settings, staging)
            c.stop()
            c.sessions.clear()  # ein laufender ZIP-Export fragt noch hier nach, ob das Gerät angemeldet ist
            backup.apply(c.settings, staging, aside)
        except BaseException:
            if request.app.state.ctx is c:
                c.db.retired = c.files.retired = False
            shutil.rmtree(staging, ignore_errors=True)
            raise
        new_ctx = AppContext.create(c.settings)
        request.app.state.ctx = new_ctx
        if c.started:
            # Eine Stunde Zeit, einen längst gelöschten Beleg aus dem alten Backup zu retten
            new_ctx.start(trash_delay=3600)
        return {"ok": True, "manifest": manifest}
    finally:
        _restore_lock.release()


_FORM_SLACK = 1024 * 1024  # Platz für Passphrase und Multipart-Rahmen


def _too_big() -> HTTPException:
    return HTTPException(413, f"Backup-Datei zu groß (höchstens {backup.MAX_RESTORE_UPLOAD // backup.GIB} GB)")


async def _limited(stream, cap: int):
    n = 0
    async for chunk in stream:
        n += len(chunk)
        if n > cap:
            raise _too_big()
        yield chunk


@router.post("/restore", max_body_size=OWN_BODY)
async def restore_upload(request: Request, c: AppContext = Depends(ctx)):
    # Formular selbst lesen: erst Berechtigung prüfen, dann den Upload mit Größenlimit annehmen
    # (FastAPI würde die Datei sonst schon vorher ungebremst zwischenspeichern).
    _may_restore(request, c)
    cap = backup.MAX_RESTORE_UPLOAD + _FORM_SLACK
    try:
        length = int(request.headers.get("content-length") or 0)
    except ValueError:
        raise HTTPException(400, "Ungültige Anfrage") from None
    if length > cap:
        raise _too_big()
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(400, "Bitte eine Backup-Datei wählen")
    no_space = HTTPException(507, "Zu wenig Speicherplatz im Datenordner für das Backup und die entpackten Daten")
    if shutil.disk_usage(c.settings.data_dir).free < 2 * length:
        raise no_space
    # Die Datei geht direkt in den Datenordner: /tmp liegt im Arbeitsspeicher und fasst nur 2 GB (unraid/slipsnap.xml)
    folder = Path(tempfile.mkdtemp(prefix="slipsnap-restore-", dir=c.settings.data_dir))
    fields: dict[bytes, bytes] = {}
    files = []

    def on_file(f) -> None:
        if files:
            raise FormParserError("nur eine Datei möglich")
        files.append(f)

    try:
        try:
            parser = create_form_parser(
                request.headers, lambda f: fields.update({f.field_name: f.value or b""}), on_file,
                {"UPLOAD_DIR": str(folder), "UPLOAD_DELETE_TMP": False, "MAX_FIELDS": 5, "MAX_FIELD_SIZE": 1024 * 1024})
            async for chunk in _limited(request.stream(), cap):
                await run_in_threadpool(parser.write, chunk)
        except OSError as exc:
            raise no_space from exc
        except FormParserError as exc:
            raise HTTPException(400, f"Upload fehlerhaft: {exc}") from exc
        if not files or files[0].field_name != b"file":
            raise HTTPException(400, "Bitte eine Backup-Datei wählen")
        passphrase = fields.get(b"passphrase", b"").decode("utf-8", "replace")
        if not passphrase:
            raise HTTPException(400, "Bitte die Backup-Passphrase eingeben")
        if files[0].in_memory:
            files[0].flush_to_disk()
        # Entpacken dauert Minuten: im eigenen Thread, sonst antwortet der Server solange niemandem
        return await run_in_threadpool(_restore_from, request, c, Path(os.fsdecode(files[0].actual_file_name)), passphrase)
    finally:
        for f in folder.iterdir():
            os.truncate(f, 0)  # nach einem Abbruch hält der Parser die Datei noch offen: Platz trotzdem gleich freigeben
        shutil.rmtree(folder, ignore_errors=True)


class CloudRestore(BaseModel):
    file_id: str = Field(min_length=1, max_length=300)
    passphrase: str = Field(min_length=1, max_length=500)


@router.post("/targets/{pid}/restore")
def restore_cloud(pid: str, body: CloudRestore, request: Request, c: AppContext = Depends(ctx),
                  _: CurrentUser = Depends(admin_user)):
    fd, tmp = tempfile.mkstemp(prefix="slipsnap-restore-", dir=c.settings.data_dir)
    os.close(fd)
    try:
        try:
            _provider(c, pid).download(body.file_id, Path(tmp))
        except cloud.CloudError as exc:
            raise HTTPException(502, str(exc)) from exc
        return _restore_from(request, c, Path(tmp), body.passphrase)
    finally:
        Path(tmp).unlink(missing_ok=True)
