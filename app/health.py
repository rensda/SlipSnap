"""Hinweise für Administratoren über der Belegliste: was sonst unbemerkt ausfallen würde.

Ein Hinweis ist ``{"id", "title", "text"}``, dazu optional ``href`` (Ziel in der App) und ``once``: Dann blendet
der Browser ihn aus, sobald das Ziel geöffnet wurde. Bei etwas Neuem muss sich dafür die ``id`` ändern.
"""
from __future__ import annotations

import logging
import os
import shutil
from datetime import date, datetime

from . import backup, virusscan
from .backup_service import SERVER, all_ids, last_ok
from .server import CERT_DAYS, EXPIRES

log = logging.getLogger("slipsnap.health")
OVERDUE = {"daily": 2, "weekly": 9, "monthly": 34}  # nach so vielen Tagen fehlt ein Backup wirklich
MIN_FREE = 2 * backup.GIB


def warnings(c) -> list[dict]:
    out: list[dict] = []
    for part in (_certificate, _damaged, _backups, _virus, _disk, _mail):
        try:
            out += part(c)
        except Exception:  # noqa: BLE001 – ein Hinweis darf nie die Anmeldung verhindern
            log.exception("Hinweise für Administratoren unvollständig")
    return out


def _certificate(c) -> list[dict]:
    expires = os.environ.get(EXPIRES)  # setzt server.py; ohne eigenes HTTPS (SLIPSNAP_TLS=off) leer
    if not expires:
        return []
    end = datetime.fromisoformat(expires).astimezone()
    days = (end.date() - date.today()).days
    if days >= CERT_DAYS:
        return []
    when = "ist abgelaufen" if days < 0 else "läuft heute ab" if days == 0 else "läuft morgen ab" if days == 1 \
        else f"läuft in {days} Tagen ab"
    return [{"id": "certificate", "title": f"Zertifikat {when}",
             "text": f"Ab {end:%d.%m.%Y} kann niemand mehr SlipSnap öffnen. Neues Zertifikat in den Ordner „certs“ "
                     "kopieren und den Container neu starten."}]


def _damaged(c) -> list[dict]:
    which = backup.damaged_text(c)
    if not which:
        return []
    text = f"{which}."
    if good := backup.held(c):
        text += f" In Backups bis {_day(min(good)[len('SlipSnap-Backup-'):])} noch heil, das letzte davon bleibt erhalten."
    return [{"id": "damaged", "title": "Belege fehlen oder sind beschädigt", "text": text, "href": "#/backup"}]


def _backups(c) -> list[dict]:
    cfg = backup.backup_config(c)
    run = cfg.get("last_run") or {}
    out, scheduled, target = [], False, False
    for pid in [SERVER, *all_ids()]:
        prov = None if pid == SERVER else c.backup.provider(pid)
        if prov and not prov.status()["connected"]:
            continue
        target = target or prov is not None
        sched = c.backup.schedule_for(pid, prov)
        if not cfg.get("key") or not sched.get("enabled"):
            continue
        scheduled = True
        state = prov.config() if prov else cfg
        last = (state.get("last") or {}) if prov else run
        good = last_ok(last)
        since = max(filter(None, (good, state.get("schedule_since"))), default=None)
        if not since or _days_ago(since) < OVERDUE[sched.get("freq", "daily")]:
            continue
        reason = last.get("error") if "file" in run else run.get("error")  # wurde gar keines erstellt, gilt das für alle
        out.append({"id": f"backup-{pid}", "title": f"Seit {_days_ago(good or since)} Tagen kein Backup", "href": "#/backup",
                    "text": f"{prov.name if prov else 'Kopie im Datenordner'}: {reason or 'kein Lauf'}"
                            + (f". Letztes gutes Backup am {_day(good)}." if good else "")})
    if not scheduled and (cfg.get("key") or target):
        out.append({"id": "backup-unscheduled", "title": "Backups laufen nicht automatisch", "href": "#/backup",
                    "text": "Es ist kein Zeitplan eingeschaltet.", "once": True})
    return out


def _virus(c) -> list[dict]:
    out, results = [], c.virus.results()
    ids = {f["id"] for r in results.values() for f in r["found"]}
    if which := backup.which_documents(c, ids):
        with c.db.connect() as conn:
            private = any(r["id"] in ids for r in conn.execute("SELECT id FROM documents WHERE visibility='private'"))
        text = f"{which}."
        if private:
            text += " Private Dokumente sieht und löscht nur ihr Besitzer, unter Einstellungen → Virenscan."
        out.append({"id": "virus-found", "title": "Virenscan: Schadsoftware gefunden", "text": text, "href": "#/virenscan"})
    sched = c.virus.schedule()
    if not c.virus.enabled or not sched["enabled"]:
        return out
    last = results.get(virusscan.SHARED) or {}
    good = last.get("started") and virusscan.local_time(last["started"]).isoformat()
    since = max(filter(None, (good, c.virus.config().get("schedule_since"))), default=None)
    if since and _days_ago(since) >= OVERDUE[sched["freq"]]:
        out.append({"id": "virus-overdue", "title": f"Seit {_days_ago(good or since)} Tagen kein Virenscan",
                    "text": last.get("error") or "Die automatische Prüfung ist nicht gelaufen.", "href": "#/virenscan"})
    return out


def _disk(c) -> list[dict]:
    free = shutil.disk_usage(c.settings.data_dir).free
    if free >= MIN_FREE:
        return []
    return [{"id": "disk", "title": "Speicherplatz wird knapp",
             "text": f"Im Datenordner sind nur noch {free / backup.GIB:.1f} GB frei.".replace(".", ",", 1)
                     + " Ist er voll, lässt sich SlipSnap nicht mehr öffnen."}]


def _mail(c) -> list[dict]:
    return getattr(c.mail, "warnings", list)()


def _days_ago(iso: str) -> int:
    return (datetime.now() - datetime.fromisoformat(iso)).days


def _day(iso: str) -> str:
    return f"{date.fromisoformat(iso[:10]):%d.%m.%Y}"
