"""Konfiguration über Umgebungsvariablen."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    master_key_file: Path
    rp_id: str
    rp_name: str
    origin: str
    version: str
    max_upload_mb: int
    session_days: int
    built: str = ""  # Tag, an dem das Image gebaut wurde (JJJJ-MM-TT)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "slipsnap.db"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"


def load_settings() -> Settings:
    data_dir = Path(_env("SLIPSNAP_DATA_DIR", "/data"))
    return Settings(
        data_dir=data_dir,
        master_key_file=Path(_env("SLIPSNAP_MASTER_KEY_FILE", "/keys/master.key")),
        rp_id=_env("SLIPSNAP_RP_ID", "localhost"),
        rp_name=_env("SLIPSNAP_RP_NAME", "SlipSnap"),
        origin=_env("SLIPSNAP_ORIGIN", "https://localhost:8443").rstrip("/"),
        version=_env("SLIPSNAP_VERSION", "dev"),
        max_upload_mb=int(_env("SLIPSNAP_MAX_UPLOAD_MB", "25")),
        session_days=int(_env("SLIPSNAP_SESSION_DAYS", "30")),
        built=_env("SLIPSNAP_BUILT", ""),
    )
