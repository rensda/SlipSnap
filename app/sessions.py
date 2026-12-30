"""Sitzungen im Arbeitsspeicher.

Der entschlüsselte Benutzerschlüssel liegt nur hier, nie auf der Platte.
Nach einem Neustart des Containers meldet man sich daher neu an.
"""
from __future__ import annotations

import asyncio
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

COOKIE = "slipsnap_sid"
# So viele Anfragen einer Sitzung bearbeitet der Server gleichzeitig, weitere warten. Ein Browser öffnet höchstens 6
# Verbindungen. Ohne Grenze belegt ein Gerät alle 40 Threads, und auch Anmeldung und Healthcheck warten.
MAX_PARALLEL = 12
PENDING_TTL = 600  # Sekunden für laufende Anmelde-/Registrierungsvorgänge
MAX_ANONYMOUS = 2000  # höchstens so viele nicht angemeldete Sitzungen gleichzeitig (Schutz vor Speicherflutung)


@dataclass
class Session:
    sid: str
    expires_at: float
    user_id: int | None = None
    user_key: bytes | None = None
    pending: dict[str, Any] = field(default_factory=dict)
    pending_at: float = 0.0
    tools: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(2), repr=False, compare=False)
    exports: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2), repr=False, compare=False)
    gate: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(MAX_PARALLEL), repr=False, compare=False)

    @property
    def authenticated(self) -> bool:
        return self.user_id is not None and self.user_key is not None

    def set_pending(self, **data: Any) -> None:
        self.pending = data
        self.pending_at = time.time()

    def take_pending(self, kind: str) -> dict[str, Any] | None:
        if self.pending.get("kind") != kind or time.time() - self.pending_at > PENDING_TTL:
            return None
        data, self.pending = self.pending, {}
        return data

    def peek_pending(self, kind: str) -> dict[str, Any] | None:
        if self.pending.get("kind") != kind or time.time() - self.pending_at > PENDING_TTL:
            return None
        return self.pending


class SessionStore:
    def __init__(self, lifetime_seconds: int):
        self._lifetime = lifetime_seconds
        self._items: dict[str, Session] = {}
        self._lock = threading.Lock()

    def get(self, sid: str | None) -> Session | None:
        if not sid:
            return None
        with self._lock:
            s = self._items.get(sid)
            if s and s.expires_at < time.time():
                del self._items[sid]
                return None
            return s

    def create(self) -> Session:
        """Neue, nicht angemeldete Sitzung; sie lebt nur so lange wie ein Anmeldevorgang."""
        s = Session(sid=secrets.token_urlsafe(32), expires_at=time.time() + PENDING_TTL)
        with self._lock:
            self._purge()
            anon = [v for v in self._items.values() if v.user_id is None]
            if len(anon) >= MAX_ANONYMOUS:
                for v in sorted(anon, key=lambda v: v.expires_at)[: len(anon) - MAX_ANONYMOUS + 1]:
                    del self._items[v.sid]
            self._items[s.sid] = s
        return s

    def rotate(self, old: Session) -> Session:
        """Neue Sitzungs-ID nach Anmeldung (Schutz vor Session Fixation)."""
        new = self.create()
        new.user_id, new.user_key = old.user_id, old.user_key
        new.expires_at = time.time() + self._lifetime
        self.delete(old.sid)
        return new

    def keys(self) -> dict[int, bytes]:
        """Schlüssel der Benutzer, die gerade angemeldet sind."""
        with self._lock:
            return {s.user_id: s.user_key for s in self._items.values() if s.authenticated and s.expires_at >= time.time()}

    def delete(self, sid: str) -> None:
        with self._lock:
            self._items.pop(sid, None)

    def delete_user(self, user_id: int, keep: str | None = None) -> None:
        """Alle Sitzungen des Benutzers beenden (außer ``keep``)."""
        with self._lock:
            for sid in [k for k, v in self._items.items() if v.user_id == user_id and k != keep]:
                del self._items[sid]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def _purge(self) -> None:
        now = time.time()
        for sid in [k for k, v in self._items.items() if v.expires_at < now]:
            del self._items[sid]
