"""Kategorien – gemeinsam für die ganze Familie."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from .context import AppContext
from .deps import CurrentUser, ctx, current_user, writing_as

router = APIRouter(prefix="/api/categories")
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def list_categories(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT id, name, color FROM categories ORDER BY sort, name COLLATE NOCASE")]


@router.get("")
def get_categories(c: AppContext = Depends(ctx), _: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        return {"categories": list_categories(conn)}


class Category(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    color: str = "#8E8E93"

    @field_validator("color")
    @classmethod
    def _color(cls, v: str) -> str:
        if not COLOR.match(v):
            raise ValueError("Farbe als #RRGGBB")
        return v.upper()


@router.post("")
def create_category(body: Category, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with writing_as(c, user) as conn:
        if conn.execute("SELECT 1 FROM categories WHERE name=?", (body.name.strip(),)).fetchone():
            raise HTTPException(409, "Kategorie gibt es bereits")
        sort = conn.execute("SELECT COALESCE(MAX(sort),0)+1 FROM categories WHERE sort < 99").fetchone()[0]
        cur = conn.execute("INSERT INTO categories(name, color, sort) VALUES (?,?,?)", (body.name.strip(), body.color, sort))
    return {"id": cur.lastrowid, "name": body.name.strip(), "color": body.color}


@router.patch("/{cat_id}")
def update_category(cat_id: int, body: Category, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with writing_as(c, user) as conn:
        dup = conn.execute("SELECT id FROM categories WHERE name=? AND id<>?", (body.name.strip(), cat_id)).fetchone()
        if dup:
            raise HTTPException(409, "Kategorie gibt es bereits")
        if not conn.execute("UPDATE categories SET name=?, color=? WHERE id=?",
                            (body.name.strip(), body.color, cat_id)).rowcount:
            raise HTTPException(404, "Nicht gefunden")
    return {"ok": True}


@router.delete("/{cat_id}")
def delete_category(cat_id: int, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Dokumente behalten die ID in ihren (verschlüsselten) Metadaten; sie gelten dann als ohne Kategorie."""
    with writing_as(c, user) as conn:
        if not conn.execute("DELETE FROM categories WHERE id=?", (cat_id,)).rowcount:
            raise HTTPException(404, "Nicht gefunden")
    return {"ok": True}
