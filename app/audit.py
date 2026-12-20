"""Protokoll der Dokument-Aktionen (nur für Admins, ohne Inhalte)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

KEEP_DAYS = 365
FIELDS = {"title": "Titel", "merchant": "Händler", "doc_type": "Art", "doc_date": "Datum", "amount": "Betrag", "currency": "Währung",
          "notes": "Notiz", "category_id": "Kategorie", "tags": "Tags",
          "uncounted": "Mitzählen"}


def log(conn, user_id: int | None, action: str, doc_id: str | None = None, visibility: str | None = None,
        owner_id: int | None = None, **detail) -> None:
    """Schreibt einen Eintrag. detail enthält nie Inhalte, nur Feldnamen, Quelle oder Anzahl."""
    name = None
    if user_id is not None:
        r = conn.execute("SELECT display_name FROM users WHERE id=?", (user_id,)).fetchone()
        name = r["display_name"] if r else None
    if visibility == "private":
        detail.pop("fields", None)  # bei privaten Dokumenten nicht einmal, was geändert wurde
    conn.execute(
        "INSERT INTO audit_log(user_id, user_name, action, doc_id, visibility, owner_id, detail) VALUES (?,?,?,?,?,?,?)",
        (user_id, name, action, doc_id, visibility, owner_id, json.dumps(detail) if detail else None),
    )


def changed_fields(old: dict, new: dict, keys) -> list[str]:
    return [FIELDS[k] for k in FIELDS if k in keys and old.get(k) != new.get(k)]


def prune(conn, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    cut = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return conn.execute("DELETE FROM audit_log WHERE at < ?", (cut,)).rowcount
