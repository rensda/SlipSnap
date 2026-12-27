"""Verschlüsselte Einstellungen in der Datenbank."""
from __future__ import annotations

import json
from typing import Any

from . import crypto


class SettingsStore:
    def __init__(self, db, key: bytes):
        self.db, self.key = db, key

    def get(self, name: str, default: Any = None) -> Any:
        with self.db.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (name,)).fetchone()
        if row is None:
            return default
        return json.loads(crypto.decrypt(self.key, row["value"], f"setting/{name}"))

    def set(self, name: str, value: Any) -> None:
        with self.db.transaction() as conn:
            self._write(conn, name, value)

    def _write(self, conn, name: str, value: Any) -> None:
        blob = crypto.encrypt(self.key, json.dumps(value).encode(), f"setting/{name}")
        conn.execute("INSERT INTO settings(key, value) VALUES (?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (name, blob))

    def delete(self, name: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM settings WHERE key=?", (name,))

    def update(self, name: str, **changes: Any) -> dict:
        """Lesen und Schreiben in einer Transaktion: sonst ginge verloren, was ein anderer Thread dazwischen speichert."""
        return self._merge(name, None, changes)

    def update_if(self, name: str, expected: dict, **changes: Any) -> dict | None:
        """Wie update, aber nur, solange die Werte in ``expected`` noch gelten. Sonst None."""
        return self._merge(name, expected, changes)

    def _merge(self, name: str, expected: dict | None, changes: dict) -> dict | None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (name,)).fetchone()
            cur = (json.loads(crypto.decrypt(self.key, row["value"], f"setting/{name}")) if row else None) or {}
            if expected and any(cur.get(k) != v for k, v in expected.items()):
                return None
            cur.update(changes)
            self._write(conn, name, cur)
        return cur
