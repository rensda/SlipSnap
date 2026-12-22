"""Backup-Läufe (manuell und nach Zeitplan) über alle verbundenen Ziele.

Jedes Ziel hat einen eigenen Zeitplan (täglich, wöchentlich oder monatlich zu einer Uhrzeit)
und eine eigene Aufbewahrung (wie viele Backups dort bleiben).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from . import backup, cloud, targets

log = logging.getLogger("slipsnap.backup")
LOCAL_KEEP = 3
FREQUENCIES = ("daily", "weekly", "monthly")
# Versuche je Termin, wenn das Ziel nicht erreichbar ist: die ersten stündlich, danach einmal täglich
HOURLY_TRIES, MAX_TRIES = 4, 10
SERVER = "server"  # Backups im Datenordner des Servers (ohne externes Ziel)


def all_ids() -> list[str]:
    return list(cloud.PROVIDERS) + list(targets.TARGETS)


def last_ok(last: dict | None) -> str | None:
    """Zeitpunkt des letzten gelungenen Backups aus einem gespeicherten Ergebnis."""
    last = last or {}
    return last.get("ok_at") or (last.get("at") or last.get("started") if last.get("ok") else None)


class BackupService:
    def __init__(self, ctx, transport=None):
        self.ctx = ctx
        self.transport = transport
        self.lock = threading.Lock()
        self.running = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def provider(self, pid: str):
        if pid in cloud.PROVIDERS:
            return cloud.PROVIDERS[pid](self.ctx.settings_store, self.transport)
        if pid in targets.TARGETS:
            return targets.TARGETS[pid](self.ctx.settings_store)
        raise KeyError(pid)

    def schedule_for(self, pid: str, prov=None) -> dict:
        """Zeitplan eines Ziels. Ältere Installationen hatten einen gemeinsamen Zeitplan – der gilt als Vorgabe."""
        g = backup.backup_config(self.ctx)
        if pid == SERVER:
            return g.get("schedule") or {"enabled": bool(g.get("schedule_enabled")), "freq": "daily", "weekday": 0,
                                         "day": 1, "hour": int(g.get("schedule_hour", 3)), "keep": LOCAL_KEEP}
        prov = prov or self.provider(pid)
        own = prov.config().get("schedule")
        if own:
            return own
        if pid not in cloud.PROVIDERS:
            return {"enabled": False, "freq": "daily", "weekday": 0, "day": 1, "hour": 3, "keep": 10}
        return {"enabled": bool(g.get("schedule_enabled")), "freq": "daily", "weekday": 0, "day": 1,
                "hour": int(g.get("schedule_hour", 3)), "keep": int(g.get("keep", 10))}

    def _save(self, pid: str, **changes) -> None:
        if pid == SERVER:
            self.ctx.settings_store.update(backup.SETTINGS_KEY, **changes)
        else:
            self.provider(pid).save(**changes)

    def set_schedule(self, pid: str, sched: dict, now: datetime | None = None) -> None:
        old = self.schedule_for(pid)
        changes = {"schedule": sched}
        if any(old.get(k) != v for k, v in sched.items() if k != "keep"):
            # anderer Termin: ab jetzt zählen, nichts Altes nachholen
            changes.update(schedule_since=(now or datetime.now()).isoformat(timespec="seconds"),
                           last_scheduled=None, attempt=None)
        self._save(pid, **changes)

    @staticmethod
    def last_slot(sched: dict, now: datetime) -> str:
        """Tag des letzten Termins, dessen Uhrzeit schon erreicht ist."""
        day = now.date() if now.hour >= int(sched.get("hour", 3)) else now.date() - timedelta(days=1)
        freq = sched.get("freq", "daily")
        if freq == "weekly":
            day -= timedelta(days=(day.weekday() - int(sched.get("weekday", 0))) % 7)
        elif freq == "monthly":
            due = int(sched.get("day", 1))  # höchstens 28
            day = (day if day.day >= due else day.replace(day=1) - timedelta(days=1)).replace(day=due)
        return day.isoformat()

    @classmethod
    def is_due(cls, sched: dict, now: datetime, last_scheduled: str | None) -> bool:
        """Fällig ist ein Termin, bis er erledigt ist – auch wenn der Server zu dieser Stunde aus war oder es sie
        nicht gab (Sommerzeit). Ohne bisherigen Lauf zählt nur ein Termin, dessen Stunde gerade läuft."""
        if not sched.get("enabled"):
            return False
        if not last_scheduled or last_scheduled > now.date().isoformat():  # in der Zukunft: die Uhr ging falsch
            last_scheduled = cls.last_slot(sched, now - timedelta(hours=1))
        return cls.last_slot(sched, now) > last_scheduled

    def local_dir(self):
        return backup.auto_dir(self.ctx.settings)

    def run(self, targets_: list[str] | None = None, reuse: str | None = None) -> dict:
        """Erstellt ein Backup und überträgt es zu allen (oder den genannten) verbundenen Zielen.
        ``reuse``: ein schon erstelltes Backup im Datenordner noch einmal übertragen."""
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("Es läuft bereits ein Backup")
        self.running = True
        started = datetime.now().isoformat(timespec="seconds")
        result = {"started": started, "ok": True, "targets": {}}
        try:
            path = self.local_dir() / reuse if reuse else backup.create_backup(self.ctx, self.local_dir())
            result["file"] = path.name
            result["size"] = path.stat().st_size
            hold = [*backup.held(self.ctx), path.name]  # das neue nie löschen, auch wenn die Uhr früher vorging
            for pid in all_ids() if targets_ is None else targets_:
                prov = self.provider(pid)
                if not prov.status()["connected"]:
                    continue
                keep = int(self.schedule_for(pid, prov).get("keep", 10))
                try:
                    prov.upload(path)
                    removed = prov.prune(keep, hold)
                    entry = {"ok": True, "at": datetime.now().isoformat(timespec="seconds"), "file": path.name,
                             "removed": removed}
                except Exception as exc:  # pro Ziel weitermachen
                    log.exception("Übertragung zu %s fehlgeschlagen", pid)
                    entry = {"ok": False, "at": datetime.now().isoformat(timespec="seconds"), "error": str(exc)[:300]}
                    result["ok"] = False
                # bleibt nach Fehlern erhalten: seit wann fehlt ein Backup?
                entry["ok_at"] = entry["at"] if entry["ok"] else last_ok(prov.config().get("last"))
                prov.save(last=entry)
                result["targets"][pid] = entry
            backup.prune_local(self.local_dir(), int(self.schedule_for(SERVER).get("keep", LOCAL_KEEP)), hold)
            if n := len(backup.backup_config(self.ctx).get("damaged") or {}):
                result.update(ok=False, damaged=n, error="1 Beleg fehlt oder ist beschädigt" if n == 1
                              else f"{n} Belege fehlen oder sind beschädigt")
        except Exception as exc:
            log.exception("Backup fehlgeschlagen")
            result.update(ok=False, error=str(exc)[:300])
        finally:
            try:
                result["ok_at"] = started if "file" in result and not reuse \
                    else last_ok(backup.backup_config(self.ctx).get("last_run"))
            finally:  # auch wenn sich die Datenbank nicht lesen lässt (Platte voll)
                self.running = False
                self.lock.release()
            self.ctx.settings_store.update(backup.SETTINGS_KEY, last_run=result)
        return result

    def run_async(self, targets_: list[str] | None = None) -> None:
        threading.Thread(target=self.run, args=(targets_,), name="backup", daemon=True).start()

    # --- Zeitplan ------------------------------------------------------------
    def start_scheduler(self) -> None:
        if self._thread:
            return
        self._thread = threading.Thread(target=self._loop, name="backup-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(60):
            try:
                self.tick()
            except Exception:
                log.exception("Zeitplan-Fehler")

    def tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        g = backup.backup_config(self.ctx)
        if not g.get("key") or self.running:
            return False
        due: dict[str, dict] = {}
        for pid in [SERVER, *all_ids()]:
            prov = None if pid == SERVER else self.provider(pid)
            if prov and not prov.status()["connected"]:
                continue
            sched, state = self.schedule_for(pid, prov), prov.config() if prov else g
            if not sched.get("enabled"):
                continue
            since = state.get("schedule_since")
            if not since or since > now.isoformat():
                since = now.isoformat(timespec="seconds")
                self._save(pid, schedule_since=since)
            last = state.get("last_scheduled") or self.last_slot(sched, datetime.fromisoformat(since) - timedelta(hours=1))
            if not self.is_due(sched, now, last):
                continue
            slot, tried = self.last_slot(sched, now), state.get("attempt") or {}
            if tried.get("slot") != slot:
                tried = {"slot": slot, "n": 0, "next": ""}
            if tried["n"] < MAX_TRIES and now.isoformat() >= tried["next"]:
                due[pid] = tried
        if not due:
            return False
        # Der Versuch wird vorher vermerkt, erledigt ist ein Termin aber erst nach einem erfolgreichen Lauf:
        # startet der Container mittendrin neu, folgt der nächste Versuch.
        for pid, t in due.items():
            wait = timedelta(hours=1) if t["n"] + 1 < HOURLY_TRIES else timedelta(days=1)
            t.update(n=t["n"] + 1, next=(now + wait).isoformat(timespec="seconds"))
        made = {t.pop("file", None) for t in due.values()}
        for pid, t in due.items():
            self._save(pid, attempt=t)
        ids = [pid for pid in due if pid != SERVER]
        reuse = made.pop() if len(made) == 1 else None
        res = (self.run(ids, reuse) if reuse and (self.local_dir() / reuse).exists() else self.run(ids)) or {}
        for pid, t in due.items():
            if "file" in res if pid == SERVER else res.get("targets", {}).get(pid, {}).get("ok"):
                self._save(pid, last_scheduled=t["slot"], attempt=None)
            elif "file" in res and t["n"] < HOURLY_TRIES:
                self._save(pid, attempt={**t, "file": res["file"]})  # gleich noch einmal übertragen statt neu erstellen
        return True
