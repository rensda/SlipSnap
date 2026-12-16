"""Dokumente erfassen, ansehen, bearbeiten und löschen."""
from __future__ import annotations

import json
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from . import crypto
from .context import AppContext
from .deps import CurrentUser, ctx, current_user
from .storage import UnsupportedFile, normalize_upload

router = APIRouter(prefix="/api/docs")

DOC_TYPES = ["Kassenbon", "Rechnung", "Vertrag", "Versicherung", "Behörde", "Bank", "Garantie",
             "Gesundheit", "Urkunde", "Sonstiges"]
MAX_PAGES = 30


def _aad(doc_id: str, what: str) -> str:
    return f"doc/{doc_id}/{what}"


def _wrapping_key(c: AppContext, user: CurrentUser, row) -> bytes:
    if row["visibility"] == "shared":
        return c.family_key
    if row["owner_id"] == user.id:
        return user.key
    raise HTTPException(404, "Nicht gefunden")


def _load(c: AppContext, user: CurrentUser, conn, doc_id: str):
    row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if row is None or (row["visibility"] == "private" and row["owner_id"] != user.id):
        raise HTTPException(404, "Nicht gefunden")
    dek = crypto.decrypt(_wrapping_key(c, user, row), row["wrapped_key"], _aad(doc_id, "key"))
    return row, dek


def _text(row, dek: bytes) -> str:
    if row["ocr_text"] is None:
        return ""
    return crypto.decrypt(dek, row["ocr_text"], _aad(row["id"], "text")).decode()


def _serialize(conn, row, dek: bytes, user: CurrentUser, with_text: bool = False) -> dict:
    meta = json.loads(crypto.decrypt(dek, row["meta"], _aad(row["id"], "meta")))
    meta.pop("doc_type_auto", None)
    owner = conn.execute("SELECT display_name FROM users WHERE id=?", (row["owner_id"],)).fetchone()
    pages = conn.execute(
        "SELECT page_no, mime, size, has_thumb FROM document_pages WHERE document_id=? ORDER BY page_no", (row["id"],)
    ).fetchall()
    return {
        "id": row["id"],
        "visibility": row["visibility"],
        "owner": {"id": row["owner_id"], "name": owner["display_name"] if owner else "?"},
        "is_owner": row["owner_id"] == user.id,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "meta": meta,
        "ocr_status": row["ocr_status"],
        **({"text": _text(row, dek)} if with_text else {}),
        "pages": [dict(p) | {"has_thumb": bool(p["has_thumb"])} for p in pages],
    }


@router.get("/types")
def doc_types(_: CurrentUser = Depends(current_user)):
    return {"types": DOC_TYPES}


def _matches(doc: dict, text: str, terms: list[str]) -> bool:
    m = doc["meta"]
    hay = " ".join(str(x or "") for x in (
        m.get("title"), m.get("doc_type"), m.get("notes"), m.get("amount"), doc["owner"]["name"],
        " ".join(m.get("original_names") or []), text,
    )).lower()
    return all(t in hay for t in terms)


@router.get("")
def list_docs(q: str = "", c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    terms = [t for t in q.lower().split() if t][:10]
    out = []
    with c.db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM documents WHERE visibility='shared' OR owner_id=? ORDER BY created_at DESC", (user.id,)
        ).fetchall()
        for row in rows:
            try:
                _, dek = _load(c, user, conn, row["id"])
                doc = _serialize(conn, row, dek, user)
                if row["ocr_status"] == "pending":
                    c.ocr.enqueue(row["id"], dek)
                if terms and not _matches(doc, _text(row, dek), terms):
                    continue
                out.append(doc)
            except (crypto.DecryptionError, HTTPException):
                continue
    out.sort(key=lambda d: (d["meta"].get("doc_date") or d["created_at"][:10], d["created_at"]), reverse=True)
    return {"documents": out}


@router.post("")
async def create_doc(
    files: list[UploadFile] = File(...),
    visibility: Literal["private", "shared"] = Form(...),
    doc_type: str = Form(""),
    title: str = Form(""),
    doc_date: str = Form(""),
    notes: str = Form(""),
    c: AppContext = Depends(ctx),
    user: CurrentUser = Depends(current_user),
):
    if not files or len(files) > MAX_PAGES:
        raise HTTPException(400, f"Bitte 1 bis {MAX_PAGES} Dateien auswählen")
    limit = c.settings.max_upload_mb * 1024 * 1024
    pages = []
    for f in files:
        data = await f.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"Datei zu groß (max. {c.settings.max_upload_mb} MB)")
        try:
            pages.append((normalize_upload(data, f.content_type or ""), f.filename or ""))
        except UnsupportedFile as exc:
            raise HTTPException(415, str(exc)) from exc

    meta = _clean_meta({"title": title, "doc_type": doc_type, "doc_date": doc_date, "notes": notes})
    if not doc_type.strip():
        meta["doc_type_auto"] = True  # Art wird nach der Texterkennung vorgeschlagen
    meta["original_names"] = [name[:200] for _, name in pages]
    doc_id = secrets.token_hex(16)
    dek = crypto.random_key()
    wrap_key = c.family_key if visibility == "shared" else user.key

    for i, ((content, _mime, thumb), _name) in enumerate(pages, start=1):
        c.files.write_page(doc_id, i, dek, content, thumb)
    try:
        with c.db.transaction() as conn:
            conn.execute(
                "INSERT INTO documents(id, owner_id, visibility, wrapped_key, meta) VALUES (?,?,?,?,?)",
                (doc_id, user.id, visibility, crypto.encrypt(wrap_key, dek, _aad(doc_id, "key")),
                 crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta"))),
            )
            for i, ((content, mime, thumb), _name) in enumerate(pages, start=1):
                conn.execute(
                    "INSERT INTO document_pages(document_id, page_no, mime, size, has_thumb) VALUES (?,?,?,?,?)",
                    (doc_id, i, mime, len(content), int(thumb is not None)),
                )
            row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
            result = _serialize(conn, row, dek, user)
    except BaseException:
        c.files.delete_document(doc_id)
        raise
    c.ocr.enqueue(doc_id, dek)
    return result


def _clean_meta(m: dict) -> dict:
    out = {
        "title": (m.get("title") or "").strip()[:200],
        "doc_type": (m.get("doc_type") or "Sonstiges").strip()[:60] or "Sonstiges",
        "notes": (m.get("notes") or "").strip()[:5000],
        "doc_date": None,
        "amount": None,
        "currency": None,
    }
    if m.get("amount") not in (None, ""):
        try:
            amount = Decimal(str(m["amount"]).replace(",", ".").replace(" ", ""))
        except InvalidOperation as exc:
            raise HTTPException(400, "Ungültiger Betrag") from exc
        out["amount"] = f"{amount:.2f}"
        out["currency"] = (m.get("currency") or "EUR")[:3].upper()
    if m.get("doc_date"):
        try:
            out["doc_date"] = date.fromisoformat(m["doc_date"]).isoformat()
        except ValueError as exc:
            raise HTTPException(400, "Ungültiges Datum") from exc
    return out


@router.get("/{doc_id}")
def get_doc(doc_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        row, dek = _load(c, user, conn, doc_id)
        return _serialize(conn, row, dek, user, with_text=True)


@router.get("/{doc_id}/pages/{page_no}")
def get_page(doc_id: str, page_no: int, thumb: bool = False, c: AppContext = Depends(ctx),
             user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        _, dek = _load(c, user, conn, doc_id)
        page = conn.execute(
            "SELECT mime, has_thumb FROM document_pages WHERE document_id=? AND page_no=?", (doc_id, page_no)
        ).fetchone()
    if page is None or (thumb and not page["has_thumb"]):
        raise HTTPException(404, "Nicht gefunden")
    data = c.files.read_page(doc_id, page_no, dek, thumb=thumb)
    return Response(data, media_type="image/jpeg" if thumb else page["mime"],
                    headers={"Cache-Control": "private, max-age=3600"})


class UpdateDoc(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    doc_type: str | None = Field(default=None, max_length=60)
    doc_date: str | None = None
    notes: str | None = Field(default=None, max_length=5000)
    amount: str | None = Field(default=None, max_length=20)
    visibility: Literal["private", "shared"] | None = None


@router.patch("/{doc_id}")
def update_doc(doc_id: str, body: UpdateDoc, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.transaction() as conn:
        row, dek = _load(c, user, conn, doc_id)
        meta = json.loads(crypto.decrypt(dek, row["meta"], _aad(doc_id, "meta")))
        changes = body.model_dump(exclude_unset=True)
        visibility = changes.pop("visibility", None)
        if changes:
            meta.update(_clean_meta(meta | changes))
            if "doc_type" in changes:
                meta.pop("doc_type_auto", None)
        wrapped = row["wrapped_key"]
        if visibility and visibility != row["visibility"]:
            if row["owner_id"] != user.id:
                raise HTTPException(403, "Nur der Besitzer kann die Sichtbarkeit ändern")
            new_key = c.family_key if visibility == "shared" else user.key
            wrapped = crypto.encrypt(new_key, dek, _aad(doc_id, "key"))
        conn.execute(
            "UPDATE documents SET meta=?, wrapped_key=?, visibility=?, "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")), wrapped,
             visibility or row["visibility"], doc_id),
        )
        row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        return _serialize(conn, row, dek, user, with_text=True)


@router.post("/{doc_id}/ocr")
def rerun_ocr(doc_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Texterkennung erneut ausführen (z. B. nach einem Update)."""
    with c.db.transaction() as conn:
        _, dek = _load(c, user, conn, doc_id)
        conn.execute("UPDATE documents SET ocr_status='pending' WHERE id=?", (doc_id,))
    c.ocr.enqueue(doc_id, dek)
    return {"ok": True}


@router.delete("/{doc_id}")
def delete_doc(doc_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.transaction() as conn:
        row, _ = _load(c, user, conn, doc_id)
        if row["owner_id"] != user.id and not user.is_admin:
            raise HTTPException(403, "Nur der Besitzer oder ein Admin kann löschen")
        conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    c.files.delete_document(doc_id)
    return {"ok": True}
