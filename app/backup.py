"""Backup erstellen und wiederherstellen.

Ein Backup enthält Master-Schlüssel, Datenbank und alle (bereits
verschlüsselten) Dokumentdateien. Das Ganze wird zusätzlich mit einem aus
der Backup-Passphrase abgeleiteten Schlüssel verschlüsselt. Private
Dokumente bleiben darin weiterhin mit den Benutzerschlüsseln geschützt.
"""
from __future__ import annotations

import io
import json
import os
import secrets
import shutil
import tarfile
import time
from datetime import datetime
from pathlib import Path

from . import backup_crypto as bc
from . import crypto
from .db import Database

SETTINGS_KEY = "backup"
MIN_PASSPHRASE = 12
GIB = 1024 ** 3
MAX_RESTORE_UPLOAD = 20 * GIB  # größte hochladbare Backup-Datei
MAX_RESTORE_TOTAL = 50 * GIB  # höchstens so viele Bytes werden beim Wiederherstellen entpackt
SMALL_FILES = {Path("manifest.json"), Path("keys/master.key")}  # werden ganz in den Speicher gelesen
MAX_SMALL_FILE = 1024 * 1024


def backup_config(ctx) -> dict:
    return ctx.settings_store.get(SETTINGS_KEY, {}) or {}


def set_passphrase(ctx, passphrase: str) -> None:
    if len(passphrase) < MIN_PASSPHRASE:
        raise ValueError(f"Die Backup-Passphrase braucht mindestens {MIN_PASSPHRASE} Zeichen")
    salt = secrets.token_bytes(16)
    key = bc.derive_key(passphrase, salt)
    ctx.settings_store.update(SETTINGS_KEY, salt=salt.hex(), key=key.hex(),
                              params=[bc.T_COST, bc.M_COST, bc.PAR],
                              passphrase_set_at=datetime.now().isoformat(timespec="seconds"))


def backup_name(now: datetime | None = None) -> str:
    return f"SlipSnap-Backup-{(now or datetime.now()).strftime('%Y-%m-%d_%H%M%S')}.slipsnap"


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = int(time.time())
    tar.addfile(info, io.BytesIO(data))


def create_backup(ctx, dest_dir: Path) -> Path:
    cfg = backup_config(ctx)
    if not cfg.get("key"):
        raise ValueError("Bitte zuerst eine Backup-Passphrase festlegen")
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / backup_name()
    tmp = final.with_suffix(".part")
    try:
        _write_backup(ctx, cfg, tmp)
        os.replace(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)  # sonst bliebe bei voller Platte der Rest liegen
        raise
    return final


def _write_backup(ctx, cfg: dict, tmp: Path) -> None:
    s = ctx.settings
    master = s.master_key_file.read_bytes()
    with open(tmp, "wb") as raw:
        t, m, p = cfg["params"]
        enc = bc.EncryptingWriter(raw, bytes.fromhex(cfg["key"]), bytes.fromhex(cfg["salt"]), t, m, p)
        with tarfile.open(fileobj=enc, mode="w|gz") as tar:
            # Datenbank konsistent kopieren: Schreibsperre halten, Hauptdatei + WAL sichern
            with ctx.db.transaction() as conn:
                version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
                docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
                for suffix in ("", "-wal"):
                    f = Path(str(s.db_path) + suffix)
                    if f.exists():
                        _add_bytes(tar, f"db/slipsnap.db{suffix}", f.read_bytes())
            _add_bytes(tar, "manifest.json", json.dumps({
                "format": 1, "app_version": s.version, "schema_version": version, "documents": docs,
                "created": datetime.now().isoformat(timespec="seconds"),
            }).encode())
            _add_bytes(tar, "keys/master.key", master)
            if s.files_dir.exists():
                for f in sorted(s.files_dir.rglob("*.bin")):
                    try:
                        data = f.read_bytes()
                    except FileNotFoundError:
                        continue  # während des Backups gelöscht
                    _add_bytes(tar, "files/" + f.relative_to(s.files_dir).as_posix(), data)
        enc.close()


def prune_local(dest_dir: Path, keep: int) -> None:
    files = sorted(dest_dir.glob("SlipSnap-Backup-*.slipsnap"))
    for f in files[:-keep] if keep > 0 else []:
        f.unlink(missing_ok=True)


# --- Wiederherstellen --------------------------------------------------------

def _safe_member(name: str) -> bool:
    p = Path(name)
    return not p.is_absolute() and ".." not in p.parts and p.parts and p.parts[0] in ("db", "keys", "files", "manifest.json")


class _PlainTarInfo(tarfile.TarInfo):
    """Weist Zusatzköpfe (PAX, lange Namen, Sparse) ab. SlipSnap schreibt keine, und tarfile läse sie
    ganz in den Speicher, bevor extract() die Größe prüfen kann."""

    def _proc_member(self, tar):
        if self.type in (tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.SOLARIS_XHDTYPE, tarfile.GNUTYPE_LONGNAME,
                         tarfile.GNUTYPE_LONGLINK, tarfile.GNUTYPE_SPARSE):
            raise bc.BackupError("Backup ist beschädigt (unerwarteter Eintrag)")
        return super()._proc_member(tar)


def extract(src, passphrase: str, staging: Path) -> dict:
    """Entschlüsselt und entpackt ein Backup nach staging. Gibt das Manifest zurück."""
    salt, t, m, p, header = bc.read_header(src)
    key = bc.derive_key(passphrase, salt, t, m, p)
    reader = io.BufferedReader(bc.DecryptingReader(src, key, header), buffer_size=bc.CHUNK)
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    total = 0
    # stream: gelesene Einträge nicht merken, Millionen leerer Einträge füllten sonst den Speicher
    with tarfile.open(fileobj=reader, mode="r|gz", tarinfo=_PlainTarInfo, stream=True) as tar:
        for member in tar:
            if not member.isfile() or not _safe_member(member.name):
                continue
            if member.size < 0 or total + member.size > MAX_RESTORE_TOTAL:
                raise bc.BackupError(f"Backup ist zu groß (höchstens {MAX_RESTORE_TOTAL // GIB} GB entpackt)")
            if Path(member.name) in SMALL_FILES and member.size > MAX_SMALL_FILE:
                raise bc.BackupError("Backup ist beschädigt (unerwarteter Eintrag)")
            target = staging / member.name
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with tar.extractfile(member) as fsrc, open(target, "wb") as fdst:
                while chunk := fsrc.read(bc.CHUNK):
                    written += len(chunk)
                    if written > member.size:
                        raise bc.BackupError("Backup ist beschädigt (Datei größer als angegeben)")
                    fdst.write(chunk)
            if written != member.size:
                raise bc.BackupError("Backup ist beschädigt (Datei unvollständig)")
            total += written
    if not reader.raw.done:
        raise bc.BackupError("Backup-Datei ist unvollständig")
    manifest_path = staging / "manifest.json"
    if not manifest_path.exists() or not (staging / "keys/master.key").exists() or not (staging / "db/slipsnap.db").exists():
        raise bc.BackupError("Backup ist unvollständig")
    manifest = json.loads(manifest_path.read_text())
    # Lässt sich die Datenbank mit dem enthaltenen Master-Schlüssel öffnen?
    master = bytes.fromhex((staging / "keys/master.key").read_text().strip())
    Database(staging / "db/slipsnap.db", master, staging / "tmp").current_version()
    return manifest


def prepare(settings, staging: Path) -> Path:
    """Erledigt vor apply() alles, was z. B. an einer vollen Platte scheitern kann: Schlüssel schreiben und den Ordner
    für die bisherigen Daten anlegen (Rückgabe). Bräche erst apply() ab, stünde der Server ohne Daten da."""
    aside = settings.backups_dir / f"pre-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    aside.mkdir(parents=True, exist_ok=True)
    key = settings.master_key_file
    if key.exists():
        shutil.copy2(key, key.with_name(f"master.key.{aside.name}"))
    new_key = key.with_suffix(".tmp")
    try:
        new_key.write_bytes((staging / "keys/master.key").read_bytes())
        os.chmod(new_key, 0o600)
    except BaseException:
        new_key.unlink(missing_ok=True)
        raise
    return aside


def apply(settings, staging: Path, aside: Path) -> None:
    """Ersetzt die aktuellen Daten durch das entpackte Backup. Alte Daten werden nach aside gelegt (siehe prepare)."""
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(settings.db_path) + suffix)
        if f.exists():
            shutil.move(str(f), aside / f.name)
    if settings.files_dir.exists():
        shutil.move(str(settings.files_dir), aside / "files")
    for f in (staging / "db").iterdir():
        shutil.move(str(f), Path(str(settings.db_path) + f.name[len("slipsnap.db"):]))
    if (staging / "files").exists():
        shutil.move(str(staging / "files"), settings.files_dir)
    else:
        settings.files_dir.mkdir(parents=True, exist_ok=True)
    os.replace(settings.master_key_file.with_suffix(".tmp"), settings.master_key_file)
    shutil.rmtree(staging, ignore_errors=True)
