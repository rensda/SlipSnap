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

        ctx.ocr = OcrWorker(ctx)
        return ctx
