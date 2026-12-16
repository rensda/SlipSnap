"""Dokumente erfassen, ansehen, bearbeiten und löschen."""
from __future__ import annotations

import json
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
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


def _serialize(conn, row, dek: bytes, user: CurrentUser, with_text: bool = False, cats: dict | None = None) -> dict:
    meta = json.loads(crypto.decrypt(dek, row["meta"], _aad(row["id"], "meta")))
    meta.pop("doc_type_auto", None)
    meta.pop("category_auto", None)
    if cats is None:
        cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color FROM categories")}
    category = cats.get(meta.get("category_id"))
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
        "category": category,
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
        (doc.get("category") or {}).get("name"), " ".join(m.get("tags") or []),
        " ".join(m.get("original_names") or []), text,
    )).lower()
    return all(t in hay for t in terms)


def doc_day(doc: dict) -> str:
    return doc["meta"].get("doc_date") or doc["created_at"][:10]


def _visible(c: AppContext, user: CurrentUser, conn):
    """Alle Dokumente, die der Benutzer sehen und entschlüsseln kann."""
    cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color FROM categories")}
    rows = conn.execute(
        "SELECT * FROM documents WHERE visibility='shared' OR owner_id=? ORDER BY created_at DESC", (user.id,)
    ).fetchall()
    for row in rows:
        try:
            _, dek = _load(c, user, conn, row["id"])
            doc = _serialize(conn, row, dek, user, cats=cats)
        except (crypto.DecryptionError, HTTPException):
            continue
        if row["ocr_status"] == "pending":
            c.ocr.enqueue(row["id"], dek)
        yield row, dek, doc


def _total(docs: list[dict]) -> str:
    total = sum((Decimal(d["meta"]["amount"]) for d in docs
                 if d["meta"].get("amount") and (d["meta"].get("currency") or "EUR") == "EUR"), Decimal(0))
    return f"{total:.2f}"


@router.get("")
def list_docs(
    q: str = "",
    year: int | None = None,
    month: int | None = Query(default=None, ge=1, le=12),
    category: str | None = None,
    doc_type: str | None = None,
    tag: str | None = None,
    visibility: Literal["private", "shared"] | None = None,
    c: AppContext = Depends(ctx),
    user: CurrentUser = Depends(current_user),
):
    terms = [t for t in q.lower().split() if t][:10]
    out = []
    with c.db.connect() as conn:
        for row, dek, doc in _visible(c, user, conn):
            day = doc_day(doc)
            if year and int(day[:4]) != year:
                continue
            if month and int(day[5:7]) != month:
                continue
            if category is not None:
                cid = (doc.get("category") or {}).get("id")
                if (category == "none" and cid is not None) or (category != "none" and str(cid) != category):
                    continue
            if doc_type and doc["meta"].get("doc_type") != doc_type:
                continue
            if tag and tag.lower() not in [t.lower() for t in doc["meta"].get("tags") or []]:
                continue
            if visibility and doc["visibility"] != visibility:
                continue
            if terms and not _matches(doc, _text(row, dek), terms):
                continue
            out.append(doc)
    out.sort(key=lambda d: (doc_day(d), d["created_at"]), reverse=True)
    return {"documents": out, "summary": {"count": len(out), "total": _total(out)}}


@router.get("/overview")
def overview(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Anzahl und Summen nach Jahr/Monat, Kategorie, Art und Schlagwort."""
    with c.db.connect() as conn:
        docs = [doc for _, _, doc in _visible(c, user, conn)]
        cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color, sort FROM categories")}
    years: dict[int, dict[int, list]] = {}
    by_cat: dict = {}
    by_type: dict = {}
    by_tag: dict = {}
    for d in docs:
        day = doc_day(d)
        years.setdefault(int(day[:4]), {}).setdefault(int(day[5:7]), []).append(d)
        cid = (d.get("category") or {}).get("id")
        by_cat.setdefault(cid, []).append(d)
        by_type.setdefault(d["meta"].get("doc_type") or "Sonstiges", []).append(d)
        for t in d["meta"].get("tags") or []:
            by_tag.setdefault(t, []).append(d)
    return {
        "years": [
            {"year": y, "count": sum(len(v) for v in months.values()), "total": _total([x for v in months.values() for x in v]),
             "months": [{"month": m, "count": len(v), "total": _total(v)} for m, v in sorted(months.items(), reverse=True)]}
            for y, months in sorted(years.items(), reverse=True)
        ],
        "categories": sorted(
            [{"id": cid, "name": cats[cid]["name"] if cid in cats else "Ohne Kategorie",
              "color": cats[cid]["color"] if cid in cats else "#C7C7CC", "count": len(v), "total": _total(v),
              "_sort": cats[cid]["sort"] if cid in cats else 1000}
             for cid, v in by_cat.items()], key=lambda x: x["_sort"]),
        "types": [{"name": k, "count": len(v), "total": _total(v)} for k, v in sorted(by_type.items())],
        "tags": [{"name": k, "count": len(v)} for k, v in sorted(by_tag.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))],
        "summary": {"count": len(docs), "total": _total(docs)},
    }


@router.post("")
async def create_doc(
    files: list[UploadFile] = File(...),
    visibility: Literal["private", "shared"] = Form(...),
    doc_type: str = Form(""),
    title: str = Form(""),
    doc_date: str = Form(""),
    notes: str = Form(""),
    category_id: str = Form(""),
    tags: str = Form(""),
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

    meta = _clean_meta({"title": title, "doc_type": doc_type, "doc_date": doc_date, "notes": notes,
                        "category_id": category_id or None, "tags": tags.split(",")})
    if not category_id.strip():
        meta["category_auto"] = True  # Kategorie wird nach der Texterkennung vorgeschlagen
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
        "category_id": None,
        "tags": [],
    }
    if m.get("category_id") not in (None, ""):
        try:
            out["category_id"] = int(m["category_id"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "Ungültige Kategorie") from exc
    seen = set()
    for t in m.get("tags") or []:
        t = str(t).strip().lstrip("#")[:30]
        if t and t.lower() not in seen and len(out["tags"]) < 20:
            seen.add(t.lower())
            out["tags"].append(t)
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
    category_id: int | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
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
            if "category_id" in changes:
                meta.pop("category_auto", None)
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
