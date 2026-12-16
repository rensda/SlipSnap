"""Protokoll für Admins."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query

from . import crypto
from .context import AppContext
from .deps import CurrentUser, admin_user, ctx

router = APIRouter(prefix="/api/audit")


def _shared_title(c: AppContext, conn, doc_id: str, cache: dict) -> dict | None:
    """Titel und Status eines Dokuments „für alle“ (das sieht der Admin ohnehin). Private bleiben leer."""
    if doc_id in cache:
        return cache[doc_id]
    row = conn.execute("SELECT id, visibility, wrapped_key, meta, deleted_at FROM documents WHERE id=?",
                       (doc_id,)).fetchone()
    out = None
    if row is not None and row["visibility"] == "shared":
        try:
            dek = crypto.decrypt(c.family_key, row["wrapped_key"], f"doc/{doc_id}/key")
            meta = json.loads(crypto.decrypt(dek, row["meta"], f"doc/{doc_id}/meta"))
            out = {"title": meta.get("title") or "", "deleted": row["deleted_at"] is not None}
        except crypto.DecryptionError:
            out = None
    cache[doc_id] = out
    return out


@router.get("")
def list_audit(before: int | None = None, limit: int = Query(100, ge=1, le=500),
               c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    out, cache = [], {}
    with c.db.connect() as conn:
        owners = {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE (? IS NULL OR id < ?) ORDER BY id DESC LIMIT ?",
            (before, before, limit + 1)).fetchall()
        for r in rows[:limit]:
            e = {"id": r["id"], "at": r["at"], "user": r["user_name"], "system": r["user_id"] is None,
                 "action": r["action"], "visibility": r["visibility"],
                 "owner": owners.get(r["owner_id"]), "detail": json.loads(r["detail"]) if r["detail"] else {}}
            if r["doc_id"] and r["visibility"] == "shared":
                doc = _shared_title(c, conn, r["doc_id"], cache)
                if doc:
                    e["doc"] = {"id": r["doc_id"], **doc}
            out.append(e)
    return {"entries": out, "more": len(rows) > limit}
