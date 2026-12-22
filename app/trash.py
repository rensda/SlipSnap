"""Papierkorb: endgültiges Löschen nach Ablauf der Aufbewahrungsfrist."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from . import audit

log = logging.getLogger(__name__)
KEEP_DAYS = 30


def cutoff(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")


def purge(ctx, now: datetime | None = None) -> int:
    """Löscht alle Dokumente, die länger als KEEP_DAYS im Papierkorb liegen."""
    with ctx.db.transaction() as conn:
        rows = conn.execute(
            "SELECT id, visibility, owner_id FROM documents WHERE deleted_at IS NOT NULL AND deleted_at <= ?",
            (cutoff(now),)).fetchall()
        ids = [r["id"] for r in rows]
        for r in rows:
            conn.execute("DELETE FROM documents WHERE id=?", (r["id"],))
            audit.log(conn, None, "purge", r["id"], r["visibility"], r["owner_id"], auto=True)
        audit.prune(conn, now)
    for doc_id in ids:
        ctx.files.delete_document(doc_id)
    if ids:
        log.info("Papierkorb: %d Dokument(e) endgültig gelöscht", len(ids))
    return len(ids)


class TrashJanitor:
    def __init__(self, ctx):
        self.ctx = ctx
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, delay: float = 0) -> None:
        """delay: Sekunden bis zum ersten Löschen."""
        if not self._thread:
            self._thread = threading.Thread(target=self._loop, args=(delay,), name="trash", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self, delay: float) -> None:
        if self._stop.wait(delay):
            return
        while True:
            try:
                purge(self.ctx)
            except Exception:
                log.exception("Papierkorb-Fehler")
            if self._stop.wait(3600):
                return
