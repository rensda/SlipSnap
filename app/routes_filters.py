"""Gespeicherte Filter („Favoriten“), z. B. „Steuer 2026“. Nur für den jeweiligen Benutzer lesbar."""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import crypto
from .context import AppContext
from .deps import CurrentUser, ctx, current_user, writing_as

router = APIRouter(prefix="/api/filters")
KEYS = {"q", "year", "month", "category", "doc_type", "tag", "visibility", "owner", "merchant", "counted"}
MAX = 30


def _aad(user_id: int) -> str:
    return f"filter/{user_id}"


class SavedFilter(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    params: str = Field(max_length=1000)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name fehlt")
        return v

    @field_validator("params")
    @classmethod
    def _params(cls, v: str) -> str:
        pairs = [(k, val) for k, val in parse_qsl(v, keep_blank_values=False) if k in KEYS and val.strip()]
        if not pairs:
            raise ValueError("Keine Filter gewählt")
        return urlencode(pairs, safe="*")  # wie URLSearchParams im Browser, der den aktiven Favoriten daran erkennt


def _list(c: AppContext, user: CurrentUser, conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT id, data FROM saved_filters WHERE user_id=? ORDER BY id", (user.id,)):
        try:
            out.append({"id": r["id"], **json.loads(crypto.decrypt(user.key, r["data"], _aad(user.id)))})
        except crypto.DecryptionError:
            continue
    return out


@router.get("")
def list_filters(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        return {"filters": _list(c, user, conn)}


@router.post("")
def add_filter(body: SavedFilter, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with writing_as(c, user) as conn:
        if conn.execute("SELECT COUNT(*) FROM saved_filters WHERE user_id=?", (user.id,)).fetchone()[0] >= MAX:
            raise HTTPException(400, f"Höchstens {MAX} Favoriten")
        data = crypto.encrypt(user.key, json.dumps(body.model_dump()).encode(), _aad(user.id))
        new_id = conn.execute("INSERT INTO saved_filters(user_id, data) VALUES (?,?)", (user.id, data)).lastrowid
    return {"id": new_id, **body.model_dump()}


@router.delete("/{filter_id}")
def delete_filter(filter_id: int, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with writing_as(c, user) as conn:
        n = conn.execute("DELETE FROM saved_filters WHERE id=? AND user_id=?", (filter_id, user.id)).rowcount
    if not n:
        raise HTTPException(404, "Nicht gefunden")
    return {"ok": True}
