"""Zentraler Zustand der Anwendung."""
from __future__ import annotations

from dataclasses import dataclass

from . import crypto
from .config import Settings
from .db import Database
from .sessions import SessionStore
from .storage import FileStore


@dataclass
class AppContext:
    settings: Settings
    db: Database
    files: FileStore
    sessions: SessionStore
    family_key: bytes
    ocr: "object" = None
    settings_store: "object" = None
    backup: "object" = None
    virus: "object" = None
    mail: "object" = None
    trash: "object" = None
    started: bool = False  # Hintergrunddienste laufen (in Tests ausgeschaltet)

    @classmethod
    def create(cls, settings: Settings) -> "AppContext":
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        master = crypto.load_or_create_master_key(settings.master_key_file)
        db = Database(settings.db_path, master, settings.backups_dir)
        db.migrate()
        ctx = cls(
            settings=settings,
            db=db,
            files=FileStore(settings.files_dir),
            sessions=SessionStore(settings.session_days * 86400),
            family_key=crypto.hkdf(master, "slipsnap/family-key"),
        )
        from .ocr_worker import OcrWorker
        from .settings_store import SettingsStore

        ctx.settings_store = SettingsStore(db, crypto.hkdf(master, "slipsnap/settings"))

        ctx.ocr = OcrWorker(ctx)
        from .backup_service import BackupService

        ctx.backup = BackupService(ctx)
        from .virusscan import VirusScanner

        ctx.virus = VirusScanner(ctx)
        from .mail_import import MailImporter

        ctx.mail = MailImporter(ctx)
        from .trash import TrashJanitor

        ctx.trash = TrashJanitor(ctx)
        return ctx

    def start(self, trash_delay: float = 0) -> None:
        """Hintergrunddienste starten: Zeitpläne für Backup und Virenscan, E-Mail-Import, Papierkorb."""
        self.started = True
        self.backup.start_scheduler()
        self.virus.start()
        self.mail.start()
        self.trash.start(trash_delay)

    def stop(self) -> None:
        for service in (self.backup, self.virus, self.mail, self.trash):
            service.stop()
