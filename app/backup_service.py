"""Backup-Läufe (manuell und täglich) über alle verbundenen Ziele."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from . import backup, cloud

log = logging.getLogger("slipsnap.backup")
LOCAL_KEEP = 3


class BackupService:
    def __init__(self, ctx, transport=None):
        self.ctx = ctx
        self.transport = transport
        self.lock = threading.Lock()
        self.running = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def provider(self, pid: str) -> cloud.Provider:
        if pid not in cloud.PROVIDERS:
            raise KeyError(pid)
        return cloud.PROVIDERS[pid](self.ctx.settings_store, self.transport)

    def schedule(self) -> dict:
        cfg = backup.backup_config(self.ctx)
        return {"enabled": bool(cfg.get("schedule_enabled")), "hour": int(cfg.get("schedule_hour", 3)),
                "keep": int(cfg.get("keep", 10))}

    def local_dir(self):
        return self.ctx.settings.backups_dir / "auto"

    def run(self, targets: list[str] | None = None) -> dict:
        """Erstellt ein Backup und lädt es zu allen (oder den genannten) verbundenen Zielen hoch."""
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("Es läuft bereits ein Backup")
        self.running = True
        started = datetime.now().isoformat(timespec="seconds")
        result = {"started": started, "ok": True, "targets": {}}
        try:
            path = backup.create_backup(self.ctx, self.local_dir())
            result["file"] = path.name
            result["size"] = path.stat().st_size
            keep = self.schedule()["keep"]
            for pid in targets or list(cloud.PROVIDERS):
                prov = self.provider(pid)
                if not prov.status()["connected"]:
                    continue
                try:
                    prov.upload(path)
                    removed = prov.prune(keep)
                    entry = {"ok": True, "at": datetime.now().isoformat(timespec="seconds"), "file": path.name,
                             "removed": removed}
                except Exception as exc:  # pro Ziel weitermachen
                    log.exception("Upload zu %s fehlgeschlagen", pid)
                    entry = {"ok": False, "at": datetime.now().isoformat(timespec="seconds"), "error": str(exc)[:300]}
                    result["ok"] = False
                prov.save(last=entry)
                result["targets"][pid] = entry
            backup.prune_local(self.local_dir(), LOCAL_KEEP)
        except Exception as exc:
            log.exception("Backup fehlgeschlagen")
            result.update(ok=False, error=str(exc)[:300])
        finally:
            self.running = False
            self.lock.release()
            self.ctx.settings_store.update(backup.SETTINGS_KEY, last_run=result)
        return result

    def run_async(self) -> None:
        threading.Thread(target=self.run, name="backup", daemon=True).start()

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
        sched = self.schedule()
        cfg = backup.backup_config(self.ctx)
        if not sched["enabled"] or not cfg.get("key") or now.hour != sched["hour"]:
            return False
        if cfg.get("last_scheduled") == now.strftime("%Y-%m-%d"):
            return False
        self.ctx.settings_store.update(backup.SETTINGS_KEY, last_scheduled=now.strftime("%Y-%m-%d"))
        self.run()
        return True
