"""Sitzungen im Arbeitsspeicher.

Der entschlüsselte Benutzerschlüssel liegt nur hier, nie auf der Platte.
Nach einem Neustart des Containers meldet man sich daher neu an.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

COOKIE = "slipsnap_sid"
PENDING_TTL = 600  # Sekunden für laufende Anmelde-/Registrierungsvorgänge


@dataclass
class Session:
    sid: str
    expires_at: float
    user_id: int | None = None
    user_key: bytes | None = None
    pending: dict[str, Any] = field(default_factory=dict)
    pending_at: float = 0.0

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
        s = Session(sid=secrets.token_urlsafe(32), expires_at=time.time() + self._lifetime)
        with self._lock:
            self._purge()
            self._items[s.sid] = s
        return s

    def rotate(self, old: Session) -> Session:
        """Neue Sitzungs-ID nach Anmeldung (Schutz vor Session Fixation)."""
        new = self.create()
        new.user_id, new.user_key = old.user_id, old.user_key
        self.delete(old.sid)
        return new

    def delete(self, sid: str) -> None:
        with self._lock:
            self._items.pop(sid, None)

    def delete_user(self, user_id: int) -> None:
        with self._lock:
            for sid in [k for k, v in self._items.items() if v.user_id == user_id]:
                del self._items[sid]

    def _purge(self) -> None:
        now = time.time()
        for sid in [k for k, v in self._items.items() if v.expires_at < now]:
            del self._items[sid]
