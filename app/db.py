"""SQLCipher-Datenbank mit automatischen Migrationen."""
from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Iterator

import sqlcipher3

from . import crypto


# SQLCipher: Öffnen und Schließen von Verbindungen nie gleichzeitig. Auf dem Unraid-Server
# blieben ein close() und ein connect() aus zwei Threads gegenseitig hängen (alle Threads in
# futex_wait, Python-Stacks in Database._connect bzw. connection.close). Die eigentlichen
# Abfragen laufen weiter parallel – nur Auf- und Abbau der Verbindung ist serialisiert.
_OPEN_CLOSE = threading.Lock()


def _migrations() -> list[tuple[int, str]]:
    out = []
    for entry in resources.files("app.migrations").iterdir():
        name = entry.name
        if name.endswith(".sql") and name[:4].isdigit():
            out.append((int(name[:4]), entry.read_text(encoding="utf-8")))
    return sorted(out)


def latest_version() -> int:
    return _migrations()[-1][0]


class Database:
    def __init__(self, path: Path, master_key: bytes, backups_dir: Path):
        self.path = Path(path)
        self.backups_dir = Path(backups_dir)
        self._key_hex = crypto.hkdf(master_key, "slipsnap/sqlcipher").hex()
        self.retired = False  # nach dem Einspielen eines Backups: siehe routes_backup._restore_from

    def _connect(self):
        if self.retired:
            raise sqlcipher3.OperationalError("Ein Backup wurde eingespielt")
        with _OPEN_CLOSE:
            conn = sqlcipher3.connect(str(self.path), timeout=30, isolation_level=None)
            try:
                conn.execute(f"PRAGMA key = \"x'{self._key_hex}'\"")
                conn.row_factory = sqlcipher3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA journal_mode = WAL")
            except BaseException:
                conn.close()
                raise
        return conn

    @staticmethod
    def _close(conn) -> None:
        with _OPEN_CLOSE:
            conn.close()

    @contextmanager
    def connect(self) -> Iterator["sqlcipher3.Connection"]:
        conn = self._connect()
        try:
            yield conn
        finally:
            self._close(conn)

    @contextmanager
    def transaction(self):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self.retired:  # während des Wartens eingespielt
                    raise sqlcipher3.OperationalError("Ein Backup wurde eingespielt")
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def current_version(self) -> int:
        with self.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
            return row[0] or 0

    def migrate(self) -> list[int]:
        """Spielt fehlende Migrationen ein. Vorher wird die Datei gesichert."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        current = self.current_version()
        pending = [(v, sql) for v, sql in _migrations() if v > current]
        if not pending:
            return []
        if current > 0:
            self._backup_before_migration(current)
        applied = []
        for version, sql in pending:
            with self.connect() as conn:
                # Fremdschlüssel aus, damit Tabellen umgebaut werden können (DROP TABLE würde sonst
                # ON DELETE CASCADE auslösen). Vor dem COMMIT wird die Integrität geprüft.
                conn.execute("PRAGMA foreign_keys = OFF")
                try:
                    conn.executescript(f"BEGIN;\n{sql}\nINSERT INTO schema_version(version) VALUES ({version});")
                    broken = conn.execute("PRAGMA foreign_key_check").fetchall()
                    if broken:
                        raise RuntimeError(f"Migration {version}: Fremdschlüssel verletzt ({len(broken)} Zeilen)")
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            applied.append(version)
        return applied

    def _backup_before_migration(self, version: int) -> None:
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(self.path, self.backups_dir / f"pre-migration-v{version}-{stamp}.db")


def is_plain_sqlite(path: Path) -> bool:
    """Hilfsfunktion für Tests: lässt sich die Datei ohne Schlüssel lesen?"""
    try:
        conn = sqlite3.connect(str(path))
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        conn.close()
        return True
    except sqlite3.DatabaseError:
        return False
