"""Backup-Läufe (manuell und nach Zeitplan) über alle verbundenen Ziele.

Jedes Ziel hat einen eigenen Zeitplan (täglich, wöchentlich oder monatlich zu einer Uhrzeit)
und eine eigene Aufbewahrung (wie viele Backups dort bleiben).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime

from . import backup, cloud, targets

log = logging.getLogger("slipsnap.backup")
LOCAL_KEEP = 3
FREQUENCIES = ("daily", "weekly", "monthly")
SERVER = "server"  # Backups im Datenordner des Servers (ohne externes Ziel)


def all_ids() -> list[str]:
    return list(cloud.PROVIDERS) + list(targets.TARGETS)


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

    def set_schedule(self, pid: str, sched: dict) -> None:
        if pid == SERVER:
            self.ctx.settings_store.update(backup.SETTINGS_KEY, schedule=sched)
            return
        prov = self.provider(pid)
        prov.save(schedule=sched)

    @staticmethod
    def is_due(sched: dict, now: datetime, last_scheduled: str | None) -> bool:
        if not sched.get("enabled") or now.hour != int(sched.get("hour", 3)):
            return False
        if last_scheduled == now.strftime("%Y-%m-%d"):
            return False
        freq = sched.get("freq", "daily")
        if freq == "weekly":
            return now.weekday() == int(sched.get("weekday", 0))
        if freq == "monthly":
            return now.day == int(sched.get("day", 1))
        return True

    def local_dir(self):
        return backup.auto_dir(self.ctx.settings)

    def run(self, targets_: list[str] | None = None) -> dict:
        """Erstellt ein Backup und überträgt es zu allen (oder den genannten) verbundenen Zielen."""
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("Es läuft bereits ein Backup")
        self.running = True
        started = datetime.now().isoformat(timespec="seconds")
        result = {"started": started, "ok": True, "targets": {}}
        try:
            path = backup.create_backup(self.ctx, self.local_dir())
            result["file"] = path.name
            result["size"] = path.stat().st_size
            hold = backup.held(self.ctx)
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
        today = now.strftime("%Y-%m-%d")
        server_due = self.is_due(self.schedule_for(SERVER), now, g.get("last_scheduled"))
        if server_due:
            self.ctx.settings_store.update(backup.SETTINGS_KEY, last_scheduled=today)
        due = []
        for pid in all_ids():
            prov = self.provider(pid)
            if not prov.status()["connected"]:
                continue
            if self.is_due(self.schedule_for(pid, prov), now, prov.config().get("last_scheduled")):
                prov.save(last_scheduled=today)
                due.append(pid)
        if not due and not server_due:
            return False
        self.run(due)
        return True
