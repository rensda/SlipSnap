"""Dokumentarten ("Art") – gemeinsam für die ganze Familie.

Dokumente speichern den festen Schlüssel der Art in ihren verschlüsselten Metadaten.
Umbenennen ändert nur den Namen hier und wirkt damit auch auf private Dokumente,
die der Server selbst nicht entschlüsseln darf.
"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import extract
from .context import AppContext
from .deps import CurrentUser, ctx, current_user

router = APIRouter(prefix="/api/doctypes")
FALLBACK = "Sonstiges"  # Schlüssel der Art, die nicht gelöscht werden kann


class Names(dict):
    """Schlüssel → Anzeigename."""
    deposits: frozenset[str] = frozenset()  # Schlüssel der Arten, deren Betrag immer als Minus zählt (Pfandbon)


def list_types(conn) -> list[dict]:
    return [dict(r) | {"fixed": r["key"] == FALLBACK}
            for r in conn.execute("SELECT id, key, name FROM doc_types ORDER BY sort, name COLLATE NOCASE")]


def names(conn) -> Names:
    rows = conn.execute("SELECT key, name, deposit FROM doc_types").fetchall()
    out = Names((r["key"], r["name"]) for r in rows)
    out.deposits = frozenset(r["key"] for r in rows if r["deposit"])
    return out


def display(types: dict[str, str], key: str | None) -> str:
    """Name zum gespeicherten Schlüssel; gelöschte/unbekannte Arten gelten als „Sonstiges“."""
    return types.get(key or FALLBACK) or types.get(FALLBACK) or FALLBACK


def key_for(conn, name: str | None) -> str:
    """Anzeigename (oder Schlüssel) aus der Eingabe → Schlüssel. Leer = „Sonstiges“."""
    name = (name or "").strip()
    if not name:
        return FALLBACK
    row = conn.execute("SELECT key FROM doc_types WHERE name=?", (name,)).fetchone() \
        or conn.execute("SELECT key FROM doc_types WHERE key=?", (name,)).fetchone()
    if row is None:
        raise HTTPException(422, f"Unbekannte Art: {name[:60]}")
    return row["key"]


@router.get("")
def get_types(c: AppContext = Depends(ctx), _: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        return {"types": list_types(conn)}


class DocType(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@router.post("")
def create_type(body: DocType, c: AppContext = Depends(ctx), _: CurrentUser = Depends(current_user)):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Name fehlt")
    with c.db.transaction() as conn:
        if conn.execute("SELECT 1 FROM doc_types WHERE name=? OR key=?", (name, name)).fetchone():
            raise HTTPException(409, "Art gibt es bereits")
        sort = conn.execute("SELECT COALESCE(MAX(sort),0)+1 FROM doc_types WHERE sort < 99").fetchone()[0]
        key = "t-" + secrets.token_hex(6)
        cur = conn.execute("INSERT INTO doc_types(key, name, sort, deposit) VALUES (?,?,?,?)",
                           (key, name, sort, extract.is_deposit_name(name)))
    return {"id": cur.lastrowid, "key": key, "name": name, "fixed": False}


@router.patch("/{type_id}")
def rename_type(type_id: int, body: DocType, c: AppContext = Depends(ctx), _: CurrentUser = Depends(current_user)):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Name fehlt")
    with c.db.transaction() as conn:
        if conn.execute("SELECT 1 FROM doc_types WHERE name=? AND id<>?", (name, type_id)).fetchone():
            raise HTTPException(409, "Art gibt es bereits")
        if not conn.execute("UPDATE doc_types SET name=?, deposit=deposit OR ? WHERE id=?",
                            (name, extract.is_deposit_name(name), type_id)).rowcount:
            raise HTTPException(404, "Nicht gefunden")
    return {"ok": True}


@router.delete("/{type_id}")
def delete_type(type_id: int, c: AppContext = Depends(ctx), _: CurrentUser = Depends(current_user)):
    """Dokumente dieser Art gelten danach als „Sonstiges“."""
    with c.db.transaction() as conn:
        row = conn.execute("SELECT key FROM doc_types WHERE id=?", (type_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Nicht gefunden")
        if row["key"] == FALLBACK:
            raise HTTPException(400, "„Sonstiges“ kann nicht gelöscht werden")
        conn.execute("DELETE FROM doc_types WHERE id=?", (type_id,))
    return {"ok": True}
