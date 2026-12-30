"""Dokumente erfassen, ansehen, bearbeiten und löschen."""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import re
import secrets
import threading
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from contextlib import contextmanager
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile as StarletteUploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from . import ai_vision, crypto, docmeta, english, export, extract, ocr, ocr_worker, rksv
from . import audit, pdfsafe, smart_search, textsafe, virusscan
from . import trash as trash_mod
from . import routes_doc_types as dt
from .context import AppContext
from .deps import CurrentUser, ctx, current_user, still_active, still_signed_in, writing_as
from .limits import OWN_BODY
from .storage import PDF_MIME, UnsupportedFile, finish_page, normalize_upload, open_image, quick_store

router = APIRouter(prefix="/api/docs")
log = logging.getLogger("slipsnap.docs")

MAX_PAGES = 30


def _aad(doc_id: str, what: str) -> str:
    return f"doc/{doc_id}/{what}"


def _wrapping_key(c: AppContext, user: CurrentUser, row) -> bytes:
    if row["visibility"] == "shared":
        return c.family_key
    if row["owner_id"] == user.id:
        return user.key
    raise HTTPException(404, "Nicht gefunden")


def _load(c: AppContext, user: CurrentUser, conn, doc_id: str, deleted: bool | None = False):
    """deleted: False = nur aktive, True = nur Papierkorb, None = beides."""
    row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if row is None or (row["visibility"] == "private" and row["owner_id"] != user.id):
        raise HTTPException(404, "Nicht gefunden")
    if deleted is not None and (row["deleted_at"] is not None) != deleted:
        raise HTTPException(404, "Nicht gefunden")
    dek = crypto.decrypt(_wrapping_key(c, user, row), row["wrapped_key"], _aad(doc_id, "key"))
    return row, dek


# Alle Spalten außer dem erkannten Text: Der ist das Größte an einem Beleg, und Listen brauchen ihn nicht
_COLUMNS = ("id, owner_id, visibility, wrapped_key, meta, created_at, updated_at, ocr_status, deleted_at, deleted_by, "
            "file_gen, origin")


def _text(row, dek: bytes) -> str:
    if row["ocr_text"] is None:
        return ""
    return crypto.decrypt(dek, row["ocr_text"], _aad(row["id"], "text")).decode()


def _stored_text(conn, doc_id: str, dek: bytes) -> str:
    """Text eines Belegs aus der Liste; leer, wenn er seit dem Lesen der Liste gelöscht oder umgeschlüsselt wurde."""
    row = conn.execute("SELECT id, ocr_text FROM documents WHERE id=?", (doc_id,)).fetchone()
    try:
        return _text(row, dek) if row else ""
    except crypto.DecryptionError:
        return ""


ORIGINS = ("camera", "photo", "pdf", "share", "mail")


def _origin(row, meta: dict, pages) -> str | None:
    """Wie das Dokument ins System kam. Ältere Dokumente ohne gespeicherte Herkunft:
    E-Mail-Import erkennbar an seiner Notiz, sonst PDF am Dateityp. Ältere Bilder gelten als
    Kamera (Renes Wahl 2026-12-19); falsche lassen sich in der Detailansicht korrigieren."""
    if "origin" in row.keys() and row["origin"] in ORIGINS:
        return row["origin"]
    if (meta.get("notes") or "").startswith("Per E-Mail von "):
        return "mail"
    if pages and pages[0]["mime"] == "application/pdf":
        return "pdf"
    return "camera" if pages else None


def _app_origin(value: str, pages: list) -> str:
    """Herkunft beim Erfassen in der App. Ob Bild oder PDF, sagt der Dateityp der ersten Seite: Die erste gesendete Datei
    kann schon gespeichert und deshalb weggelassen sein."""
    if value in ("camera", "share"):
        return value
    return "pdf" if pages and pages[0][0][1] == "application/pdf" else "photo"


def _category_chosen(meta: dict) -> None:
    """Von Hand gewählt: neue Belege dieses Händlers übernehmen die Kategorie mit dem jüngsten Zeitpunkt."""
    meta.pop("category_auto", None)
    meta["category_set"] = datetime.now(timezone.utc).isoformat()


def _serialize(conn, row, dek: bytes, user: CurrentUser, with_text: bool = False, cats: dict | None = None,
               types: dict | None = None, owners: dict | None = None, pages: list | None = None, items: bool = True) -> dict:
    meta = docmeta.load(row["meta"], dek, row["id"])
    meta.pop("doc_type_auto", None)
    meta.pop("unfinished", None)
    if not items:
        meta.pop("items", None)
    elif meta.get("items"):  # ältere Erkennung hielt „alter Preis: …“ für einen Artikel
        meta["items"] = extract.clean_items(meta["items"])
    for marker in ("category_auto", "category_set", "doc_type_set"):
        meta.pop(marker, None)
    if cats is None:
        cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color FROM categories")}
    if types is None:
        types = dt.names(conn)
    ex = meta.get("extracted")
    if meta.get("doc_type") in types.deposits:
        # Pfandbon: Geld zurück, egal wie der Betrag gelesen oder eingetippt wurde. Gespeichert bleibt er, wie er ist,
        # damit er stimmt, falls es doch kein Pfandbon ist („plain_amount“, für die Dokumentansicht).
        for m in (meta, ex or {}):
            m["plain_amount"] = m.get("amount")
            extract.money_back(m)
    meta["doc_type"] = dt.display(types, meta.get("doc_type"))  # gespeichert ist der Schlüssel
    if isinstance(ex, dict) and ex.get("doc_type"):
        ex["doc_type"] = types.get(ex["doc_type"])
    category = cats.get(meta.get("category_id"))
    if owners is None:
        owners = _owner_names(conn)
    if pages is None:
        pages = conn.execute(
            "SELECT page_no, mime, size, has_thumb FROM document_pages WHERE document_id=? ORDER BY page_no", (row["id"],)
        ).fetchall()
    return {
        "id": row["id"],
        "visibility": row["visibility"],
        "owner": {"id": row["owner_id"], "name": owners.get(row["owner_id"], "?")},
        "is_owner": row["owner_id"] == user.id,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "meta": meta,
        "category": category,
        "ocr_status": row["ocr_status"],
        "origin": _origin(row, meta, pages),
        **({"text": _text(row, dek)} if with_text else {}),
        "pages": [{"page_no": p["page_no"], "mime": p["mime"], "size": p["size"], "has_thumb": bool(p["has_thumb"])}
                  for p in pages],
    }


def _owner_names(conn) -> dict[int, str]:
    return {r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")}


@router.get("/types")
def doc_types(c: AppContext = Depends(ctx), _: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        types, deposits = dt.list_types(conn), dt.deposits(conn)
        return {"types": [t["name"] for t in types], "deposits": [t["name"] for t in types if t["key"] in deposits]}


Lang = Literal["de", "en"]  # Sprache der App: für Suchwörter, Beschriftungen und Dateinamen


def _matches(doc: dict, text: str, terms: list, lang: Lang = "de") -> bool:
    m = doc["meta"]
    kind, category = m.get("doc_type"), (doc.get("category") or {}).get("name")
    hay = smart_search.fold(" ".join(str(x or "") for x in (
        m.get("title"), m.get("merchant"), re.sub(r"\W", "", m.get("merchant") or ""),  # „mediamarkt“ findet Media Markt
        kind, "Pfandbon Leergutbon" if "plain_amount" in m else "",  # zwei Wörter für dasselbe
        m.get("notes"), m.get("amount"), doc["owner"]["name"],
        category, " ".join(m.get("tags") or []),
        " ".join(m.get("original_names") or []), text,
        *((english.search_words(kind), english.search_words(category)) if lang == "en" else ()),  # so heißen sie in der App
    )))
    return all(found(hay) for found in terms)


def doc_day(doc: dict) -> str:
    return doc["meta"].get("doc_date") or doc["created_at"][:10]


_VISIBLE = "deleted_at IS NULL AND (visibility='shared' OR owner_id=?)"


_decrypting = threading.Lock()


def _visible(c: AppContext, user: CurrentUser, conn, items: bool = False) -> list[tuple]:
    """Alle Dokumente, die der Benutzer sehen und entschlüsseln kann, als (Zeile, Schlüssel, Dokument).

    items: mit den einzelnen Artikeln; sie zu prüfen kostet bei vielen Belegen ein Drittel der Zeit.
    Es entschlüsselt immer nur eine Anfrage: Mehrere gleichzeitig nehmen sich gegenseitig den Interpreter weg, dann dauert
    es für alle zusammen ein Mehrfaches und auch Vorschaubilder warten."""
    with _decrypting:
        cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color FROM categories")}
        types = dt.names(conn)
        owners = _owner_names(conn)
        rows = conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE {_VISIBLE} ORDER BY created_at DESC", (user.id,)).fetchall()
        pages: dict[str, list] = {}  # alle Seiten auf einmal statt einer Abfrage je Dokument
        for p in conn.execute("SELECT document_id, page_no, mime, size, has_thumb FROM document_pages WHERE document_id IN "
                              f"(SELECT id FROM documents WHERE {_VISIBLE}) ORDER BY page_no", (user.id,)):
            pages.setdefault(p["document_id"], []).append(p)
        out = []
        for row in rows:
            try:
                dek = crypto.decrypt(_wrapping_key(c, user, row), row["wrapped_key"], _aad(row["id"], "key"))
                doc = _serialize(conn, row, dek, user, cats=cats, types=types, owners=owners, pages=pages.get(row["id"], []),
                                 items=items)
            except (crypto.DecryptionError, HTTPException):
                continue
            if row["ocr_status"] == "pending":
                c.ocr.enqueue(row["id"], dek)
            elif row["ocr_status"] == "done" and doc["meta"].get("extract_version", 1) < extract.VERSION:
                c.ocr.refresh(row["id"], dek)  # verbesserte Erkennung nachträglich anwenden
            out.append((row, dek, doc))
    return out


def merchant_key(value: str | None) -> str:
    """Händlername vergleichbar machen: Groß-/Kleinschreibung und Leerzeichen egal."""
    return re.sub(r"\s+", " ", value or "").strip().lower()


def doc_merchant(meta: dict) -> str:
    """Händler des Dokuments; ältere Dokumente ohne eigenes Händler-Feld verwenden den Titel."""
    return meta.get("merchant") or meta.get("title") or ""


def _merchants(docs: list[dict]) -> list[dict]:
    """Händler mit Anzahl und Summe; angezeigt wird die häufigste Schreibweise."""
    agg: dict[str, dict] = {}
    for d in docs:
        key = merchant_key(doc_merchant(d["meta"]))
        if not key:
            continue
        m = agg.setdefault(key, {"docs": [], "names": {}})
        m["docs"].append(d)
        name = re.sub(r"\s+", " ", doc_merchant(d["meta"])).strip()
        m["names"][name] = m["names"].get(name, 0) + 1
    out = [{"name": max(m["names"].items(), key=lambda kv: (kv[1], kv[0]))[0],
            "count": len(m["docs"]), "total": _total(m["docs"])} for m in agg.values()]
    return sorted(out, key=lambda m: (-m["count"], -Decimal(m["total"]), m["name"].lower()))


def counted(doc: dict) -> bool:
    """Zählt der Betrag in Summen und Statistiken? Rene markiert Belege, die er nur aufbewahrt
    (z. B. ausgelegtes Geld, das er zurückbekommt) – sie bleiben Dokumente, aber ohne Ausgabe."""
    return not doc["meta"].get("uncounted")


def _eur_sum(docs: list[dict]) -> str:
    total = sum((Decimal(d["meta"]["amount"]) for d in docs
                 if d["meta"].get("amount") and (d["meta"].get("currency") or "EUR") == "EUR"), Decimal(0))
    return f"{total:.2f}"


def _total(docs: list[dict]) -> str:
    """Summe in EUR, ohne Belege, die nicht mitzählen."""
    return _eur_sum([d for d in docs if counted(d)])


class Filters:
    def __init__(
        self,
        q: str = "",
        year: int | None = None,
        month: int | None = Query(default=None, ge=1, le=12),
        category: str | None = None,
        doc_type: str | None = None,
        tag: str | None = None,
        visibility: Literal["private", "shared"] | None = None,
        owner: int | None = None,
        merchant: str | None = Query(default=None, max_length=200),
        counted: Literal["yes", "no"] | None = None,
        lang: Lang = "de",
    ):
        self.counted = counted
        self.lang = lang
        self.query = smart_search.parse(q, lang=lang)
        self.merchant = merchant_key(merchant)
        self.terms = [smart_search.term_finder(t) for t in self.query.terms]
        self.year, self.month, self.category = year, month, category
        self.doc_type, self.tag, self.visibility = doc_type, tag, visibility
        self.owner = owner

    def match(self, conn, row, dek, doc) -> bool:
        day = doc_day(doc)
        if self.year and int(day[:4]) != self.year:
            return False
        if self.month and int(day[5:7]) != self.month:
            return False
        if self.query.smart and not self.query.match(day, doc["meta"].get("amount")):
            return False
        if self.category is not None and self.category != "":
            cid = (doc.get("category") or {}).get("id")
            if (self.category == "none" and cid is not None) or (self.category != "none" and str(cid) != self.category):
                return False
        if self.doc_type and doc["meta"].get("doc_type") != self.doc_type:
            return False
        if self.tag and self.tag.lower() not in [t.lower() for t in doc["meta"].get("tags") or []]:
            return False
        if self.visibility and doc["visibility"] != self.visibility:
            return False
        if self.owner is not None and doc["owner"]["id"] != self.owner:
            return False
        if self.merchant and merchant_key(doc_merchant(doc["meta"])) != self.merchant:
            return False
        if self.counted and counted(doc) != (self.counted == "yes"):
            return False
        if self.terms and not _matches(doc, _stored_text(conn, row["id"], dek), self.terms, self.lang):
            return False
        return True


def _filtered(c: AppContext, user: CurrentUser, conn, f: Filters, everything: list | None = None) -> list[tuple]:
    src = everything if everything is not None else _visible(c, user, conn)
    out = [(row, dek, doc) for row, dek, doc in src if f.match(conn, row, dek, doc)]
    out.sort(key=lambda t: (doc_day(t[2]), t[2]["created_at"]), reverse=True)
    return out


def known_files(c: AppContext, raw: list[tuple[bytes, str, str]], user_id: int | None = None,
                user_key: bytes | None = None) -> dict[str, dict]:
    """Welche dieser Dateien gibt es schon (gleicher SHA-256 des Originals)? Prüfsumme → Dokument, älteste zuerst.

    Gesucht wird nur, was der Erfassende sehen darf: mit Benutzer dessen eigene und alle „für alle“-Dokumente,
    ohne Benutzer (E-Mail-Import) nur „für alle“-Dokumente. Papierkorb zählt nicht."""
    wanted = {hashlib.sha256(data).hexdigest() for data, _, _ in raw}
    found: dict[str, dict] = {}
    with c.db.connect() as conn:
        if user_id is not None:
            rows = conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE deleted_at IS NULL AND (visibility='shared' OR owner_id=?) "
                                "ORDER BY created_at", (user_id,)).fetchall()
        else:
            rows = conn.execute(f"SELECT {_COLUMNS} FROM documents WHERE deleted_at IS NULL AND visibility='shared' "
                                "ORDER BY created_at").fetchall()
        for row in rows:
            try:
                wrap = c.family_key if row["visibility"] == "shared" else user_key
                if wrap is None:
                    continue
                dek = crypto.decrypt(wrap, row["wrapped_key"], _aad(row["id"], "key"))
                meta = docmeta.load(row["meta"], dek, row["id"])
            except crypto.DecryptionError:
                continue
            for h in wanted & set(meta.get("hashes") or []):
                day = meta.get("doc_date") or row["created_at"][:10]
                title = meta.get("title") or "Dokument"
                found[h] = {"id": row["id"], "title": title, "date": day,
                            "message": f"Diese Datei ist schon gespeichert: {title} vom {day[8:10]}.{day[5:7]}.{day[:4]}"}
                wanted.remove(h)
            if not wanted:
                break
    return found


def find_same_file(c: AppContext, raw: list[tuple[bytes, str, str]], user_id: int | None = None,
                   user_key: bytes | None = None) -> dict | None:
    """Das älteste Dokument, das eine dieser Dateien schon enthält (siehe known_files)."""
    return next(iter(known_files(c, raw, user_id, user_key).values()), None)


def leave_out_known(c: AppContext, raw: list[tuple[bytes, str, str]], user_id: int, user_key: bytes) -> tuple[list, list]:
    """Teilt in neue und schon gespeicherte Dateien; 409, wenn es alle schon gibt.

    Verteilen sie sich auf mehrere Dokumente, nennt die Antwort das jüngste: Nach einer verlorenen Antwort ist das der
    Beleg aus dem ersten Versuch."""
    known = known_files(c, raw, user_id, user_key)
    new, old = [], []
    for f in raw:
        (old if hashlib.sha256(f[0]).hexdigest() in known else new).append(f)
    if not new:
        raise HTTPException(409, list(known.values())[-1])
    return new, old


def left_out_note(c: AppContext, files: list[tuple[bytes, str, str]]) -> str:
    """Notiz wie beim E-Mail-Import, aber nur mit Dateien, die auch in einem Beleg „für alle“ stecken: Sonst erführe die
    Familie von einem Beleg „Nur für mich“, auch wenn dieser hier erst später „für alle“ wird."""
    shown = known_files(c, files)
    files = [f for f in files if hashlib.sha256(f[0]).hexdigest() in shown]
    names = ", ".join(f"{textsafe.clean(name[:200])} (schon gespeichert)" for _, _, name in files)
    return f"Nicht übernommen: {names}" if names else ""


def left_out_text(files: list[tuple[bytes, str, str]]) -> str:
    """Meldung nach dem Sichern, nur für den, der gerade gesichert hat."""
    if len(files) == 1:
        return f"Gesichert ohne „{textsafe.clean(files[0][2][:60])}“: Die Datei ist schon gespeichert"
    return f"Gesichert ohne {len(files)} Dateien: Sie sind schon gespeichert"


def _dup_map(docs: list[dict], same_file: set | None = None) -> dict[str, list[str]]:
    """Dokument-ID → IDs der Dokumente mit derselben Datei (gleicher SHA-256).

    Nur der Datei-Hash zählt (Renes Vorgabe): gleicher Händler, Datum und Betrag sind oft verschiedene
    Belege. same_file sammelt alle betroffenen IDs."""
    groups: dict = {}
    for d in docs:
        for h in d["meta"].get("hashes") or []:
            groups.setdefault(("h", h), set()).add(d["id"])
    out: dict[str, set] = {}
    for key, ids in groups.items():
        if len(ids) > 1:
            for i in ids:
                out.setdefault(i, set()).update(ids - {i})
            if same_file is not None and key[0] == "h":
                same_file.update(ids)
    return {i: sorted(v) for i, v in out.items()}


def _dup_refs(c: AppContext, user: CurrentUser, conn, doc: dict) -> list[dict]:
    """Andere sichtbare Dokumente mit derselben Datei; vollständig ausgewertet werden nur Treffer."""
    mine = doc["meta"].get("hashes") or []
    out: list[dict] = []
    if not mine:
        return out
    for row in conn.execute("SELECT id, owner_id, visibility, wrapped_key, meta, created_at FROM documents "
                            f"WHERE {_VISIBLE} ORDER BY created_at DESC", (user.id,)).fetchall():
        try:
            dek = crypto.decrypt(_wrapping_key(c, user, row), row["wrapped_key"], _aad(row["id"], "key"))
            raw = crypto.decrypt(dek, row["meta"], _aad(row["id"], "meta"))
        except (crypto.DecryptionError, HTTPException):
            continue
        if row["id"] == doc["id"] or not any(h.encode() in raw for h in mine):
            continue
        meta = docmeta.load(row["meta"], dek, row["id"])
        if set(mine) & set(meta.get("hashes") or []):
            out.append({"id": row["id"], "title": meta.get("title") or "", "doc_type": dt.display(dt.names(conn), meta.get("doc_type")),
                        "date": meta.get("doc_date") or row["created_at"][:10], "same_file": True})
    return out


# Braucht nur die Detailansicht; ohne sie ist die Antwort der Liste halb so groß
_DETAIL_ONLY = ("items", "extracted", "hashes", "rksv", "ai")


@router.get("")
def list_docs(f: Filters = Depends(), c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        everything = _visible(c, user, conn)
        same_file: set = set()
        dups = _dup_map([d for _, _, d in everything], same_file)
        out = [doc for _, _, doc in _filtered(c, user, conn, f, everything)]
    for d in out:
        d["duplicates"] = dups.get(d["id"], [])
        d["same_file"] = d["id"] in same_file
        for key in _DETAIL_ONLY:
            d["meta"].pop(key, None)
    uncategorized = sum(1 for _, _, d in everything if not (d.get("category") or {}).get("id"))
    # direkt als JSON: die allgemeine Umwandlung von FastAPI braucht bei langen Listen länger als alles andere
    return JSONResponse({"documents": out, "summary": {"count": len(out), "total": _total(out)},
                         "uncategorized": uncategorized,
                         "query": {"labels": f.query.labels} if f.query.smart else None})


def _export_name(doc: dict, lang: Lang = "de") -> str:
    title = doc["meta"].get("title") or english.name(doc["meta"].get("doc_type"), lang) or ("Document" if lang == "en" else "Dokument")
    return export.safe_filename(f"{doc_day(doc)} {title}")


def _doc_pdf(c: AppContext, conn, row, dek, doc) -> bytes:
    pages = conn.execute(
        "SELECT page_no, mime FROM document_pages WHERE document_id=? ORDER BY page_no", (row["id"],)
    ).fetchall()
    if not pages:  # seit dem Laden endgültig gelöscht: kein leeres PDF
        raise HTTPException(404, "Nicht gefunden")
    contents = [(p["mime"], c.files.read_page(row["id"], p["page_no"], dek, gen=row["file_gen"])) for p in pages]
    if row["ocr_status"] != "done":  # gleich nach dem Sichern geteilt: Foto noch nicht gedreht und zugeschnitten
        todo = docmeta.load(row["meta"], dek, row["id"]).get("unfinished") or []
        contents = [(mime, finish_page(data)[0] if p["page_no"] in todo else data) for p, (mime, data) in zip(pages, contents)]
    m = doc["meta"]
    return export.build_pdf(
        contents, title=m.get("title") or m.get("doc_type") or "Dokument",
        subject=" · ".join(x for x in (m.get("doc_type"), (doc.get("category") or {}).get("name"), doc_day(doc)) if x),
        keywords=", ".join(m.get("tags") or []),
        text=_text(row, dek).split(ai_vision.AI_TEXT_MARK, 1)[0] if row["ocr_status"] == "done" else None,
    )


_NUMBER = re.compile(r"^-?\d+([.,]\d+)?$")
_FORMULA = re.compile(r'[,;|\t\r\n][ "]*+(?=([=@])|[+-])')
# + und - nur, wenn danach etwas folgt, das mehr kann als rechnen (Funktion, anderes Blatt, anderes Programm):
# „Milch, -20%“ und „Hut 5,- (bar)“ bleiben, wie sie sind
_RISKY = re.compile(r"\||\w\(|\( *+(?:[\"'$]|[A-Za-z]{1,3}\$?\d)|!\$?\w")


def csv_cell(value) -> str:
    """Schutz vor Formel-Injektion in Excel: Text, der mit =, +, -, @ beginnt, wird entschärft. Auch nach einem
    Komma, Strichpunkt, Tabulator oder Zeilenumbruch: Je nach Einstellung trennt die Tabellenkalkulation dort."""
    text = "" if value is None else str(value)
    risky = max((m.start() for m in _RISKY.finditer(text)), default=-1)
    text = _FORMULA.sub(lambda m: m[0] + "'" * bool(m[1] or m.end() < risky), text)
    if text and text[0] in "=+-@\t\r" and not _NUMBER.match(text):
        return "'" + text
    return text


class _SafeCsv:
    def __init__(self, writer):
        self.writer = writer

    def writerow(self, row):
        self.writer.writerow([csv_cell(v) for v in row])


class _ZipBuffer:
    """Nimmt entgegen, was zipfile schreibt, und gibt es stückweise weiter (ohne seek und tell, wie eine Leitung)."""

    def __init__(self):
        self._parts: list[bytes] = []

    def write(self, data) -> int:
        self._parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data, self._parts = b"".join(self._parts), []
        return data


_tools = threading.Semaphore(3)


@contextmanager
def _tool_slot(user: CurrentUser):
    """Für Poppler und Tesseract auf Knopfdruck: Jeder Aufruf darf 2 GB belegen, 20 gleichzeitige aus einem 1-KB-PDF
    legten den Server lahm. Je Gerät höchstens 2, damit für die anderen immer einer frei bleibt."""
    with user.session.tools, _tools:
        yield


class _SignedOut(Exception):
    """Während des Exports wurde die Sitzung beendet oder der Benutzer gesperrt."""


def _export_now(c: AppContext, user: CurrentUser, doc: dict) -> tuple[dict, bytes | None, list]:
    """(Beleg, PDF, einzelne Dateien statt des PDFs), so wie der Beleg jetzt ist: Ein Export dauert Minuten.
    404, wenn ihn der Benutzer nicht mehr sehen darf; weder PDF noch Dateien, wenn er sich nicht lesen lässt."""
    for last_try in (False, True):
        try:
            if c.sessions.get(user.session.sid) is not user.session:
                raise _SignedOut  # auch nach dem Einspielen eines Backups, dann ist die Datenbank nicht mehr zu öffnen
            with _tool_slot(user), c.db.connect() as conn:  # je Beleg: Starlette holt jedes Stück in einem anderen Thread
                try:
                    still_active(c, conn, user.session)
                except HTTPException as exc:
                    raise _SignedOut from exc
                row, dek = _load(c, user, conn, doc["id"])
                doc = _serialize(conn, row, dek, user)
                return doc, _doc_pdf(c, conn, row, dek, doc), []
        except export.Failed as exc:
            return doc, None, exc.pages
        except (HTTPException, _SignedOut):
            raise
        except Exception:  # noqa: BLE001 – beim ersten Mal kann er gerade umgeschlüsselt worden sein
            if last_try:
                log.exception("Export von %s fehlgeschlagen", doc["id"])
    return doc, None, []


@router.get("/export.zip")
def export_zip(f: Filters = Depends(), c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Alle gefilterten Dokumente als ZIP mit PDFs und einer CSV-Übersicht."""
    with c.db.connect() as conn:
        docs = _filtered(c, user, conn, f)
    label = "-".join(str(x) for x in (f.year, f"{f.month:02d}" if f.month else None) if x) or ("all" if f.lang == "en" else "alle")
    parts = _zip(c, user, [doc for _, _, doc in docs], f.lang)
    return StreamingResponse(_in_turn(user, parts), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="SlipSnap-{label}.zip"'})


async def _in_turn(user: CurrentUser, parts):
    """Je Gerät arbeiten höchstens 2 Exporte gleichzeitig, die anderen warten hier, ohne einen der 40 Threads zu belegen.
    Die Grenze je Sitzung in main.py hilft nicht: Sie gilt nur, bis die Antwort beginnt."""
    while True:
        async with user.session.exports:
            part = await run_in_threadpool(next, parts, None)
        if part is None:
            return
        yield part


def _zip(c: AppContext, user: CurrentUser, docs: list[dict], lang: Lang):
    """Die ZIP entsteht erst beim Herunterladen, Beleg für Beleg. Eine fertige Datei in /tmp (Arbeitsspeicher, 2 GB) ließe
    bei großen Exporten keinen Platz mehr für Uploads und Texterkennung und läge dort entschlüsselt.

    Ein Fehler darf hier nie nach außen: Der Download endete dann wie ein fertiger, der ZIP fehlten aber die übrigen
    Belege und das Inhaltsverzeichnis. Ein Beleg, der sich nicht lesen lässt, steht deshalb nur in der Übersicht.
    Endet die Anmeldung vorher (Gerät entfernt, Benutzer gesperrt), kommt kein Beleg mehr dazu, und die ZIP sagt das."""
    en = lang == "en"
    used: set[str] = set()

    def free_name(name: str, ext: str) -> str:
        fn, n = f"{name}{ext}", 2
        while fn.lower() in used:
            fn, n = f"{name} ({n}){ext}", n + 1
        used.add(fn.lower())
        return fn

    rows_csv = io.StringIO()
    w = _SafeCsv(csv.writer(rows_csv, delimiter=";"))
    w.writerow(["File", "Date", "Title", "Merchant", "Type", "Category", "Amount", "Currency", "Tags", "Visibility", "Owner", "Notes",
                "Counted"] if en else
               ["Datei", "Datum", "Titel", "Händler", "Art", "Kategorie", "Betrag", "Währung", "Schlagwörter", "Sichtbarkeit", "Besitzer", "Notizen",
                "Mitgezählt"])
    private, shared, yes, no = ("only me", "everyone", "yes", "no") if en else ("nur für mich", "für alle", "ja", "nein")
    out = _ZipBuffer()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for doc in docs:
            try:
                doc, pdf, single = _export_now(c, user, doc)
            except HTTPException:
                continue  # inzwischen gelöscht oder „nur für mich“
            except _SignedOut:
                note = "INCOMPLETE - signed out during the export" if en else "UNVOLLSTÄNDIG - während des Exports abgemeldet"
                z.writestr(f"{note}.txt", note)
                w.writerow([note])
                break
            name = _export_name(doc, lang)
            if pdf:
                fn = free_name(name, ".pdf")
                z.writestr(fn, pdf)
            elif not single:
                fn = "NOT EXPORTED (file damaged)" if en else "NICHT EXPORTIERT (Datei beschädigt)"
            else:  # die Dateien einzeln, der Rest der ZIP hängt nicht davon ab
                parts = [(free_name(f"{name} - {i}", ".pdf" if mime == PDF_MIME else ".jpg"), data)
                         for i, (mime, data) in enumerate(single, 1)]
                for fn, data in parts:
                    z.writestr(fn, data)
                fn = ", ".join(fn for fn, _ in parts)
            m = doc["meta"]
            w.writerow([fn, doc_day(doc), m.get("title") or "", doc_merchant(m), english.name(m.get("doc_type"), lang),
                         english.name((doc.get("category") or {}).get("name"), lang),
                         (m.get("amount") or "").replace(".", ","), m.get("currency") or "",
                         ", ".join(m.get("tags") or []), private if doc["visibility"] == "private" else shared,
                         doc["owner"]["name"], (m.get("notes") or "").replace("\n", " "),
                         yes if counted(doc) else no])
            yield out.take()
        z.writestr("Overview.csv" if en else "Übersicht.csv", "\ufeff" + rows_csv.getvalue())
    yield out.take()


@router.get("/overview")
def overview(owner: int | None = None, merchant: str | None = Query(default=None, max_length=200),
             c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Anzahl und Summen nach Jahr/Monat, Kategorie, Art und Schlagwort – gesamt oder für eine Person.

    Gezählt wird nur, was der Benutzer sehen darf: bei anderen Personen also nur ihre Dokumente „für alle“."""
    with c.db.connect() as conn:
        visible = [doc for _, _, doc in _visible(c, user, conn, items=True)]
        cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color, sort FROM categories")}
    by_owner: dict[int, list] = {}
    for d in visible:
        by_owner.setdefault(d["owner"]["id"], []).append(d)
    owners = sorted(
        [{"id": oid, "name": v[0]["owner"]["name"], "is_me": oid == user.id, "count": len(v), "total": _total(v)}
         for oid, v in by_owner.items()],
        key=lambda o: (not o["is_me"], o["name"].lower()))
    docs = visible if owner is None else by_owner.get(owner, [])
    merchants = _merchants(docs)
    if merchant_key(merchant):
        docs = [d for d in docs if merchant_key(doc_merchant(d["meta"])) == merchant_key(merchant)]
    skipped = [d for d in docs if not counted(d)]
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
        "products": _products(docs),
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
        "uncounted": {"count": len(skipped), "total": _eur_sum(skipped)},
        "owners": owners,
        "owner": owner,
        "merchants": merchants,
        "merchant": merchant or None,
    }


def _may_delete(user: CurrentUser, row) -> bool:
    return row["owner_id"] == user.id or (user.is_admin and row["visibility"] == "shared")


@router.get("/trash")
def trash(c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Papierkorb: eigene Dokumente, für Admins zusätzlich alle „für alle“-Dokumente."""
    keep = timedelta(days=trash_mod.KEEP_DAYS)
    out = []
    with c.db.connect() as conn:
        cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color FROM categories")}
        types = dt.names(conn)
        rows = conn.execute(
            f"SELECT {', '.join('d.' + col for col in _COLUMNS.split(', '))}, u.display_name AS deleted_by_name FROM documents d "
            "LEFT JOIN users u ON u.id=d.deleted_by "
            "WHERE d.deleted_at IS NOT NULL AND (d.owner_id=? OR (d.visibility='shared' AND ?)) "
            "ORDER BY d.deleted_at DESC", (user.id, 1 if user.is_admin else 0)).fetchall()
        for row in rows:
            try:
                _, dek = _load(c, user, conn, row["id"], deleted=True)
                doc = _serialize(conn, row, dek, user, cats=cats, types=types)
            except (crypto.DecryptionError, HTTPException):
                continue
            deleted = datetime.strptime(row["deleted_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            doc["deleted_at"] = row["deleted_at"]
            doc["deleted_by"] = row["deleted_by_name"]
            doc["purge_at"] = (deleted + keep).strftime("%Y-%m-%dT%H:%M:%SZ")
            out.append(doc)
    return {"docs": out, "keep_days": trash_mod.KEEP_DAYS}


@router.get("/trends")
def trends(year: int | None = Query(default=None, ge=1900, le=2200), owner: int | None = None,
           c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Ausgaben pro Monat, Händler und Kategorie im Vergleich zum Vorjahr (nur Beträge in EUR).

    Wie die Übersicht: nur Dokumente, die der Benutzer sehen darf."""
    with c.db.connect() as conn:
        docs = [d for _, _, d in _visible(c, user, conn)]
        cats = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, color, sort FROM categories")}
    if owner is not None:
        docs = [d for d in docs if d["owner"]["id"] == owner]
    docs = [d for d in docs if counted(d) and d["meta"].get("amount") and (d["meta"].get("currency") or "EUR") == "EUR"]
    years = sorted({int(doc_day(d)[:4]) for d in docs}, reverse=True)
    today = date.today()
    year = year or next((y for y in years if y <= today.year), today.year)  # Tippfehler im Datum: nicht in der Zukunft öffnen
    # Laufendes Jahr: beide Jahre nur bis zum heutigen Tag vergleichen, sonst zeigt der Jänner überall „−97 %“
    last = today.isoformat()[5:].replace("02-29", "02-28") if year == today.year else "12-31"

    def bucket(key_fn) -> dict:
        """Schlüssel → Jahr, Vorjahr, Jahr bis last, Vorjahr bis last, Belege im Vorjahr"""
        out: dict = {}
        for d in docs:
            y = int(doc_day(d)[:4])
            if y not in (year, year - 1):
                continue
            e = out.setdefault(key_fn(d), [Decimal(0), Decimal(0), Decimal(0), Decimal(0), 0])
            prev, amount = int(y != year), Decimal(d["meta"]["amount"])
            e[prev] += amount
            if doc_day(d)[5:] <= last:
                e[2 + prev] += amount
            e[4] += prev
        return out

    def change(v) -> int | str | None:
        """Veränderung in Prozent im selben Zeitraum; None, wenn Prozent nichts sagt (Vergleich mit null oder Gutschrift)."""
        if not v[4]:
            return "neu" if v[0] > 0 else None
        if v[3] <= 0 or v[2] < 0:
            return None
        return int(((v[2] - v[3]) / v[3] * 100).to_integral_value(ROUND_HALF_UP))

    def merchant_name(d) -> str:
        return re.sub(r"\s+", " ", doc_merchant(d["meta"]) or d["meta"].get("doc_type") or "Ohne Titel").strip()

    names: dict[str, dict] = {}  # wie die Übersicht: „Billa“ und „BILLA“ zusammen unter der häufigsten Schreibweise
    for n in map(merchant_name, docs):
        spellings = names.setdefault(merchant_key(n), {})
        spellings[n] = spellings.get(n, 0) + 1
    months = bucket(lambda d: int(doc_day(d)[5:7]))
    merchants = bucket(lambda d: merchant_key(merchant_name(d)))
    by_cat = bucket(lambda d: (d.get("category") or {}).get("id"))
    total = bucket(lambda d: 0).get(0) or [Decimal(0)] * 4 + [0]
    fmt = lambda v: f"{v:.2f}"  # noqa: E731
    top = sorted(((k, v) for k, v in merchants.items() if v[0]), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))[:10]
    return {
        "year": year, "years": years, "until": f"{year - 1}-{last}" if last != "12-31" else None,
        "summary": {"total": fmt(total[0]), "prev_total": fmt(total[1]), "prev_same": fmt(total[3]), "change": change(total)},
        "months": [{"month": m, "total": fmt(months.get(m, [0, 0])[0]), "prev_total": fmt(months.get(m, [0, 0])[1])}
                   for m in range(1, 13)],
        "merchants": [{"name": max(names[k].items(), key=lambda kv: (kv[1], kv[0]))[0], "total": fmt(v[0]), "change": change(v)}
                      for k, v in top],
        "categories": sorted(
            [{"id": cid, "name": cats[cid]["name"] if cid in cats else "Ohne Kategorie",
              "color": cats[cid]["color"] if cid in cats else "#C7C7CC", "total": fmt(v[0]), "change": change(v)}
             for cid, v in by_cat.items()], key=lambda x: -Decimal(x["total"])),
    }


def _items_currency(meta: dict) -> str:
    """Währung der Einzelposten: die des Belegs, auch wenn als Betrag der umgerechnete Euro-Betrag eingetragen wurde."""
    ex = meta.get("extracted") or {}
    return (ex.get("currency") if ex.get("amount") != meta.get("amount") else None) or meta.get("currency") or "EUR"


def _products(docs: list[dict], limit: int = 15) -> list[dict]:
    """Einzelposten der Kassenbons zusammengefasst: wie oft gekauft, wie viel ausgegeben."""
    agg: dict[str, dict] = {}
    for d in docs:
        if not counted(d) or _items_currency(d["meta"]) != "EUR":
            continue
        for it in d["meta"].get("items") or []:
            try:
                price = Decimal(it["price"])
            except (KeyError, InvalidOperation, TypeError):
                continue
            if price <= 0:
                continue  # Rabatte, Pfandrückgabe, Pfandbons
            key = re.sub(r"\s+", " ", str(it.get("name", ""))).strip().lower()
            if not key:
                continue
            p = agg.setdefault(key, {"name": it["name"], "count": 0, "total": Decimal(0), "last": None, "_day": ""})
            p["count"] += 1
            p["total"] += price
            day = doc_day(d)
            if day >= p["_day"]:
                p["_day"], p["last"] = day, f"{price / Decimal(str(it.get('qty') or 1)):.2f}"
    top = sorted(agg.values(), key=lambda p: (-p["total"], p["name"].lower()))[:limit]
    return [{"name": p["name"], "count": p["count"], "total": f"{p['total']:.2f}", "last_price": p["last"]} for p in top]


# Hochladen: Virenscan, PDF-Entschärfung, Bildumwandlung und Verschlüsselung blockieren und
# brauchen viel Speicher. Sie laufen im Threadpool, höchstens UPLOAD_SLOTS gleichzeitig.
UPLOAD_SLOTS = 2
PDF_CHECK_TIME = 120  # Sekunden für alle PDFs eines Uploads oder einer Mail zusammen
IMAGE_TIME = 300  # Sekunden für alle Bilder eines Uploads zusammen
UPLOAD_IDLE, UPLOAD_TIME = 120, 1800  # Sekunden ohne neue Daten und insgesamt, bis ein Upload abgebrochen wird
FORM_FIELD_LIMIT = 64 * 1024  # Textfelder (Titel, Notizen …) eines Uploads
_upload_sems: dict = {}
_store_lock = threading.Lock()  # Prüfung auf gleiche Datei und Speichern gehören zusammen


def _upload_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _upload_sems.get(loop)
    if sem is None:
        for old in [k for k in _upload_sems if k.is_closed()]:
            del _upload_sems[old]
        sem = _upload_sems[loop] = asyncio.Semaphore(UPLOAD_SLOTS)
    return sem


async def _in_upload_slot(fn, *args, **kwargs):
    async with _upload_semaphore():
        return await run_in_threadpool(fn, *args, **kwargs)


class _Room:
    """Zählt, wie viel gerade hochgeladen und verarbeitet wird. Dateien liegen dabei in /tmp (auf Unraid 2 GB im
    Arbeitsspeicher): Drei Uploads, die nie fertig werden, ließen dort für niemanden mehr Platz.

    ``who`` (Sitzung oder Upload-Schlüssel) darf so viel wie ein größtmöglicher Upload, alle zusammen das Doppelte.
    Nur in der Ereignisschleife verwenden, deshalb ohne Sperre."""
    used: dict[str, int] = {}

    def __init__(self, c: AppContext, who: str):
        self.cap = MAX_PAGES * c.settings.max_upload_mb * 1024 * 1024 + 1024 * 1024
        self.who, self.size = who, 0

    def __enter__(self):
        return self

    def add(self, n: int) -> None:
        if self.used.get(self.who, 0) + n > self.cap or sum(self.used.values()) + n > 2 * self.cap:
            raise HTTPException(503, "Gerade laufen zu viele Uploads, bitte gleich noch einmal versuchen")
        self.size += n
        self.used[self.who] = self.used.get(self.who, 0) + n

    def __exit__(self, *exc) -> None:
        if left := self.used.pop(self.who, 0) - self.size:
            self.used[self.who] = left


async def _limited_body(stream, cap: int, exc: HTTPException, room: _Room):
    n, end = 0, time.monotonic() + UPLOAD_TIME
    chunks = aiter(stream)
    while True:
        try:
            async with asyncio.timeout(max(min(UPLOAD_IDLE, end - time.monotonic()), 0)):
                chunk = await anext(chunks)
        except StopAsyncIteration:
            return
        except TimeoutError:
            raise HTTPException(408, "Upload abgebrochen: Es kamen keine Daten mehr oder er dauerte zu lange") from None
        n += len(chunk)
        if n > cap:
            raise exc
        room.add(len(chunk))
        yield chunk


async def _read_upload_form(request: Request, c: AppContext, room: _Room):
    """Liest das Formular mit Grenzen für Dateizahl, Feldgröße und Gesamtgröße.

    Gibt (Textfelder, [(Daten, MIME, Dateiname)]) zurück."""
    limit = c.settings.max_upload_mb * 1024 * 1024
    too_big = HTTPException(413, f"Datei zu groß (max. {c.settings.max_upload_mb} MB)")
    try:
        length = int(request.headers.get("content-length", "0"))
    except ValueError as exc:
        raise HTTPException(400, "Ungültige Anfrage") from exc
    cap = room.cap
    if length > cap:
        raise too_big
    form = FormData()
    if request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        # Gesamtgröße beim Lesen zählen: ohne (oder mit falscher) Content-Length, z. B. chunked,
        # würde sonst jede Datei vollständig zwischengespeichert, bevor ein Limit greift.
        try:
            form = await MultiPartParser(request.headers, _limited_body(request.stream(), cap, too_big, room),
                                         max_files=MAX_PAGES, max_fields=20,
                                         max_part_size=FORM_FIELD_LIMIT).parse()
        except MultiPartException as exc:
            raise HTTPException(400, exc.message) from exc
    fields: dict[str, str] = {}
    raw = []
    try:
        for name, f in form.multi_items():
            if isinstance(f, StarletteUploadFile):
                data = await f.read(limit + 1)
                if len(data) > limit:
                    raise too_big
                raw.append((data, f.content_type or "", f.filename or ""))
            else:
                fields.setdefault(name, f)
    finally:
        await form.close()
    return fields, raw


@router.post("", max_body_size=OWN_BODY)
async def create_doc(request: Request, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with _Room(c, user.session.sid) as room:
        fields, raw = await _read_upload_form(request, c, room)
        if not raw or len(raw) > MAX_PAGES:
            raise HTTPException(400, f"Bitte 1 bis {MAX_PAGES} Dateien auswählen")
        visibility = fields.get("visibility")
        if visibility not in ("private", "shared"):
            raise HTTPException(422, "Sichtbarkeit fehlt oder ist ungültig")
        return await _in_upload_slot(_create_doc, c, user, raw, visibility, fields)


def _create_doc(c: AppContext, user: CurrentUser, raw: list, visibility: str, fields: dict) -> dict:
    doc_type, category_id = fields.get("doc_type", ""), fields.get("category_id", "")
    notes = fields.get("notes", "")
    raw, known = leave_out_known(c, raw, user.id, user.key)
    removed: list[str] = []
    pages = prepare_pages(raw, c, removed, source="app", quick=True)
    if removed:
        notes = "\n".join(x for x in (notes.strip(), security_note(removed)) if x)

    if doc_type.strip():
        with c.db.connect() as conn:
            doc_type = dt.key_for(conn, doc_type)
    meta = _clean_meta({"title": fields.get("title", ""), "doc_type": doc_type, "doc_date": fields.get("doc_date", ""),
                        "notes": notes, "category_id": category_id or None,
                        "tags": fields.get("tags", "").split(",")}
                       | ({"merchant": fields["merchant"]} if "merchant" in fields else {}))
    doc_id, dek, known = _store_new(c, user.id, user.key, raw, known, visibility, pages, meta,
                                    auto_type=not doc_type.strip(), auto_category=not category_id.strip(),
                                    origin=_app_origin(fields.get("origin", ""), pages),
                                    check=lambda conn: still_signed_in(c, user.session))
    with c.db.connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        result = _serialize(conn, row, dek, user)
        result["duplicates"] = _dup_refs(c, user, conn, result)
    if known:
        result["left_out"] = left_out_text(known)
    return result


def _store_new(c: AppContext, user_id: int, user_key: bytes, raw: list, known: list, visibility: str, pages: list,
               meta: dict, **options) -> tuple[str, bytes, list]:
    """Speichert die Seiten der Dateien aus raw. known: schon vorher weggelassene Dateien, zurück kommen (ID, Schlüssel,
    alle weggelassenen).

    „Nochmal“ nach abgebrochener Verbindung oder zweimal geteilt: Der erste Versuch kann inzwischen fertig geworden sein,
    deshalb gehört eine zweite Prüfung unter dieselbe Sperre wie das Speichern."""
    with _store_lock:
        new, late = leave_out_known(c, raw, user_id, user_key)
        if known := known + late:
            meta["notes"] = "\n".join(x for x in (meta["notes"], left_out_note(c, known)) if x)[:5000]
        doc_id, dek = store_document(c, user_id, visibility, c.family_key if visibility == "shared" else user_key,
                                     [p for p, f in zip(pages, raw) if f in new], meta, quick=True, **options)
    return doc_id, dek, known


inbox_router = APIRouter()


@inbox_router.post("/api/inbox", max_body_size=OWN_BODY)
async def inbox(request: Request, visibility: Literal["private", "shared"] = "shared", c: AppContext = Depends(ctx)):
    """Dateien vom iPhone-Kurzbefehl (Teilen-Menü). Anmeldung per persönlichem Upload-Schlüssel."""
    from .routes_auth import user_from_upload_token

    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    found = await run_in_threadpool(user_from_upload_token, c, token) if token else None
    if found is None:
        await asyncio.sleep(1)
        raise HTTPException(401, "Upload-Schlüssel ungültig")
    user_id, user_key = found

    def still_valid(conn) -> None:
        if user_from_upload_token(c, token, conn) is None:
            raise HTTPException(401, "Upload-Schlüssel ungültig")

    try:
        with _Room(c, token) as room:
            _, raw = await _read_upload_form(request, c, room)
            if not raw:
                raise HTTPException(400, "Keine Datei erhalten")
            doc_id, known = await _in_upload_slot(_inbox_store, c, user_id, user_key, raw, visibility, still_valid)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        # Wer nur den Upload-Schlüssel hat (z. B. gestohlenes Handy), erfährt nichts über vorhandene Belege
        raise HTTPException(409, {"message": "Diese Datei ist schon gespeichert"}) from None
    return {"ok": True, "id": doc_id, "message": "In SlipSnap gesichert",
            **({"left_out": left_out_text(known)} if known else {})}


def _inbox_store(c: AppContext, user_id: int, user_key: bytes, raw: list, visibility: str, check) -> tuple[str, list]:
    raw, known = leave_out_known(c, raw, user_id, user_key)
    removed: list[str] = []
    pages = prepare_pages(raw, c, removed, source="share", quick=True)
    meta = _clean_meta({"tags": [], "notes": security_note(removed)})
    doc_id, _, known = _store_new(c, user_id, user_key, raw, known, visibility, pages, meta, source="share", origin="share",
                                  check=check)
    return doc_id, known


def prepare_pages(raw: list[tuple[bytes, str, str]], c: AppContext | None = None,
                  removed: list[str] | None = None, source: str = "app", quick: bool = False) -> list:
    """(Daten, MIME, Dateiname) → geprüfte, normalisierte Seiten mit Prüfsumme des Originals.

    Sicherheit (nur hier, also nur beim Erfassen und Importieren):
    - Virenscan aller Dateien, wenn eingerichtet und für diese Quelle (app/share/mail) eingeschaltet
      (422 bei Fund, 503 wenn der Dienst fehlt)
    - PDFs werden entschärft; was entfernt wurde, landet in `removed`

    quick: Fotos nur dekodieren und ablegen, weil jemand auf die Antwort wartet; Lage und Zuschnitt macht dann
    der OCR-Auftrag (store_document muss dafür ebenfalls quick bekommen).
    """
    if c is not None:
        try:
            c.virus.check(raw, source)
        except virusscan.Infected as exc:
            raise HTTPException(422, f"{exc} – nicht gespeichert") from exc
        except virusscan.Unavailable as exc:
            raise HTTPException(503, str(exc)) from exc
    pages = []
    deadline, images = time.monotonic() + PDF_CHECK_TIME, 0.0
    for data, mime, name in raw:
        content = data
        if data[:5] == b"%PDF-":
            try:
                content, found = pdfsafe.sanitize_apart(data, min(pdfsafe.TIMEOUT, deadline - time.monotonic()))
            except pdfsafe.Unreadable as exc:
                raise HTTPException(415, f"{exc}, kann nicht auf Schadcode geprüft werden") from exc
            if removed is not None:
                removed.extend(f for f in found if f not in removed)
        if images > IMAGE_TIME:
            raise HTTPException(415, "Die Bilder brauchen zu lange, bitte auf mehrere Dokumente aufteilen")
        start = time.monotonic()
        try:
            page = quick_store(content) if quick else normalize_upload(content, mime)
            images += time.monotonic() - start
            pages.append((page, name, hashlib.sha256(data).hexdigest()))
        except UnsupportedFile as exc:
            raise HTTPException(415, str(exc)) from exc
    return pages


def security_note(removed: list[str]) -> str:
    return f"Sicherheit: aus dem PDF entfernt: {', '.join(removed)}" if removed else ""


def store_document(c: AppContext, owner_id: int, visibility: str, wrap_key: bytes, pages: list, meta: dict,
                   auto_type: bool = True, auto_category: bool = True, source: str = "app",
                   actor_id: int | None = -1, origin: str | None = None, quick: bool = False,
                   check=None) -> tuple[str, bytes]:
    """Speichert ein neues Dokument verschlüsselt und stellt es in die Texterkennung.

    check(conn): läuft in der Transaktion und wirft, wenn der Zugang während des Hochladens entzogen wurde."""
    if not pages or len(pages) > MAX_PAGES:
        raise HTTPException(400, f"Bitte 1 bis {MAX_PAGES} Dateien auswählen")
    if auto_category:
        meta["category_auto"] = True  # Kategorie wird nach der Texterkennung vorgeschlagen
    elif meta.get("category_id"):
        _category_chosen(meta)
    if auto_type:
        meta["doc_type_auto"] = True  # Art wird nach der Texterkennung vorgeschlagen
    else:
        meta["doc_type_set"] = True  # selbst gewählt: bleibt auch bei einer Neuauswertung
    meta["original_names"] = [textsafe.clean(name[:200]) for _, name, _ in pages]
    meta["hashes"] = [h for _, _, h in pages]
    if quick:  # diese Seiten muss der OCR-Auftrag noch drehen und zuschneiden
        meta["unfinished"] = [i for i, ((_, mime, _), _, _) in enumerate(pages, start=1) if mime != PDF_MIME]
    origin = origin if origin in ORIGINS else ("mail" if source == "mail" else None)
    if not meta.get("doc_date") and docmeta.dated_by_scan(origin, pages[0][0][1]):
        meta["doc_date"] = date.today().isoformat()
    doc_id = secrets.token_hex(16)
    dek = crypto.random_key()

    try:
        for i, ((content, _mime, thumb), _name, _h) in enumerate(pages, start=1):
            c.files.write_page(doc_id, i, dek, content, thumb)
        with c.db.transaction() as conn:
            if check:
                check(conn)
            conn.execute(
                "INSERT INTO documents(id, owner_id, visibility, wrapped_key, meta, origin) VALUES (?,?,?,?,?,?)",
                (doc_id, owner_id, visibility, crypto.encrypt(wrap_key, dek, _aad(doc_id, "key")),
                 crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")),
                 origin),
            )
            for i, ((content, mime, thumb), _name, _h) in enumerate(pages, start=1):
                conn.execute(
                    "INSERT INTO document_pages(document_id, page_no, mime, size, has_thumb) VALUES (?,?,?,?,?)",
                    (doc_id, i, mime, len(content), int(thumb is not None)),
                )
            audit.log(conn, owner_id if actor_id == -1 else actor_id, "create", doc_id, visibility, owner_id,
                      source=source, pages=len(pages))
    except BaseException:
        c.files.delete_document(doc_id)
        raise
    c.ocr.enqueue(doc_id, dek)
    return doc_id, dek


def _plain_number(s: str) -> str:
    """Eingegebener Betrag, auch wie ihn die App anzeigt: „1.234,56 €“, „1.500“, „−49,90“ → „1234.56“, „1500“, „-49.90“."""
    s = re.sub(r"\s|€|EUR", "", s).replace("−", "-")
    if re.fullmatch(r"-?[1-9]\d{0,2}(\.\d{3})+(,\d+)?", s):
        s = s.replace(".", "")
    elif re.fullmatch(r"-?[1-9]\d{0,2}(,\d{3})+\.\d+", s):
        s = s.replace(",", "")
    return s.replace(",", ".")


MAX_AMOUNT_DIGITS = 9  # Beträge ab 1.000.000.000 sind Tippfehler oder Angriffe

def _clean_meta(m: dict) -> dict:
    m = textsafe.clean_all(m)
    out = {
        "title": (m.get("title") or "").strip()[:200],
        # ohne eigenes Händler-Feld (ältere Dokumente) gilt wie bisher der Titel als Händler
        "merchant": ((m["merchant"] if "merchant" in m else m.get("title")) or "").strip()[:200],
        "doc_type": (m.get("doc_type") or "Sonstiges").strip()[:60] or "Sonstiges",
        "notes": (m.get("notes") or "").strip()[:5000],
        "doc_date": None,
        "amount": None,
        "currency": None,
        "category_id": None,
        "tags": [],
        "uncounted": bool(m.get("uncounted")),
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
            amount = Decimal(_plain_number(str(m["amount"])))
        except InvalidOperation as exc:
            raise HTTPException(400, "Ungültiger Betrag") from exc
        # Exponenten wie 9E+999999999 würden beim Formatieren Gigabytes belegen, NaN bricht Sortierungen
        if not amount.is_finite() or (amount and amount.adjusted() >= MAX_AMOUNT_DIGITS):
            raise HTTPException(400, "Ungültiger Betrag")
        out["amount"] = f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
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
        doc = _serialize(conn, row, dek, user, with_text=True)
        doc["duplicates"] = _dup_refs(c, user, conn, doc)
    if row["ocr_status"] == "pending":  # z. B. nach einem Neustart des Servers
        c.ocr.enqueue(doc_id, dek)
    return doc


def _page_cache(row) -> str:
    """„Nur für mich“-Seiten nie im Browser ablegen: aus dessen Cache kämen sie auch nach dem Abmelden noch."""
    return "no-store" if row["visibility"] == "private" else "private, max-age=3600"


@router.get("/{doc_id}/pages/{page_no}")
def get_page(doc_id: str, page_no: int, thumb: bool = False, c: AppContext = Depends(ctx),
             user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        row, dek = _load(c, user, conn, doc_id, deleted=None)
        # Papierkorb: nur wer das Dokument wiederherstellen/löschen darf, sieht die Seiten
        if row["deleted_at"] is not None and not _may_delete(user, row):
            raise HTTPException(404, "Nicht gefunden")
        page = conn.execute(
            "SELECT mime, has_thumb FROM document_pages WHERE document_id=? AND page_no=?", (doc_id, page_no)
        ).fetchone()
    if page is None or (thumb and not page["has_thumb"]):
        raise HTTPException(404, "Nicht gefunden")
    data = c.files.read_page(doc_id, page_no, dek, thumb=thumb, gen=row["file_gen"])
    return Response(data, media_type="image/jpeg" if thumb else page["mime"],
                    headers={"Cache-Control": _page_cache(row)})


@router.get("/{doc_id}/pages/{page_no}/render")
def render_page(doc_id: str, page_no: int, p: int = Query(1, ge=1, le=500), c: AppContext = Depends(ctx),
                user: CurrentUser = Depends(current_user)):
    """PDF-Seite p als Bild. X-Page-Count nennt die Seitenzahl des PDFs."""
    with c.db.connect() as conn:
        row, dek = _load(c, user, conn, doc_id)
        page = conn.execute(
            "SELECT mime FROM document_pages WHERE document_id=? AND page_no=?", (doc_id, page_no)
        ).fetchone()
    if page is None or page["mime"] != "application/pdf":
        raise HTTPException(404, "Nicht gefunden")
    data = c.files.read_page(doc_id, page_no, dek, gen=row["file_gen"])
    with _tool_slot(user):
        count = ocr.pdf_page_count(data)
        if p > count:
            raise HTTPException(404, "Nicht gefunden")
        img = ocr.render_pdf_page(data, p)
    if img is None:
        raise HTTPException(500, "Seite konnte nicht dargestellt werden")
    return Response(img, media_type="image/jpeg",
                    headers={"Cache-Control": _page_cache(row), "X-Page-Count": str(count)})


@router.get("/{doc_id}/export.pdf")
def export_pdf(doc_id: str, download: bool = False, lang: Lang = "de", c: AppContext = Depends(ctx),
               user: CurrentUser = Depends(current_user)):
    with c.db.connect() as conn:
        row, dek = _load(c, user, conn, doc_id)
        doc = _serialize(conn, row, dek, user)
        try:
            with _tool_slot(user):
                pdf = _doc_pdf(c, conn, row, dek, doc)
        except export.Failed as exc:
            raise HTTPException(422, str(exc)) from exc
    from urllib.parse import quote

    fn = f"{_export_name(doc, lang)}.pdf"
    disp = "attachment" if download else "inline"
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f"{disp}; filename=\"export.pdf\"; filename*=UTF-8''{quote(fn)}",
        "Cache-Control": "private, no-store",
    })


class UpdateDoc(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    merchant: str | None = Field(default=None, max_length=200)
    doc_type: str | None = Field(default=None, max_length=60)
    doc_date: str | None = None
    notes: str | None = Field(default=None, max_length=5000)
    amount: str | None = Field(default=None, max_length=20)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    category_id: int | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
    visibility: Literal["private", "shared"] | None = None
    origin: Literal["camera", "photo", "pdf", "share", "mail"] | None = None
    uncounted: bool | None = None


class BulkCategory(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    category_id: int | None = None


@router.post("/category")
def set_category(body: BulkCategory, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Mehreren Dokumenten auf einmal dieselbe Kategorie geben (oder sie entfernen).
    Gleiche Rechte wie beim Bearbeiten einzelner Dokumente; alles oder nichts."""
    with writing_as(c, user) as conn:
        if body.category_id is not None and conn.execute(
                "SELECT 1 FROM categories WHERE id=?", (body.category_id,)).fetchone() is None:
            raise HTTPException(400, "Ungültige Kategorie")
        changed = 0
        for doc_id in dict.fromkeys(body.ids):
            row, dek = _load(c, user, conn, doc_id)
            meta = docmeta.load(row["meta"], dek, doc_id)
            had_auto = meta.pop("category_auto", None) is not None
            if meta.get("category_id") == body.category_id and not had_auto:
                continue
            before = dict(meta)
            meta["category_id"] = body.category_id
            _category_chosen(meta)
            conn.execute(
                "UPDATE documents SET meta=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")), doc_id),
            )
            fields = audit.changed_fields(before, meta, ["category_id"])
            if fields:
                audit.log(conn, user.id, "update", doc_id, row["visibility"], row["owner_id"], fields=fields)
                changed += 1
    return {"updated": changed}


class BulkCounted(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    uncounted: bool


@router.post("/counted")
def set_counted(body: BulkCounted, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Mehrere Dokumente auf einmal aus Summen und Statistiken nehmen (oder wieder mitzählen).
    Gleiche Rechte wie beim Bearbeiten einzelner Dokumente; alles oder nichts."""
    with writing_as(c, user) as conn:
        changed = 0
        for doc_id in dict.fromkeys(body.ids):
            row, dek = _load(c, user, conn, doc_id)
            meta = docmeta.load(row["meta"], dek, doc_id)
            if bool(meta.get("uncounted")) == body.uncounted:
                continue
            before = dict(meta)
            meta["uncounted"] = body.uncounted
            conn.execute(
                "UPDATE documents SET meta=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")), doc_id),
            )
            audit.log(conn, user.id, "update", doc_id, row["visibility"], row["owner_id"],
                      fields=audit.changed_fields(before, meta, ["uncounted"]))
            changed += 1
    return {"updated": changed}


@router.patch("/{doc_id}")
def update_doc(doc_id: str, body: UpdateDoc, response: Response, c: AppContext = Depends(ctx),
               user: CurrentUser = Depends(current_user)):
    rekeyed: tuple[int, int, list[int]] | None = None  # (alte Generation, neue Generation, Seiten)
    try:
        with writing_as(c, user) as conn:
            row, dek = _load(c, user, conn, doc_id)
            meta = docmeta.load(row["meta"], dek, row["id"])
            changes = body.model_dump(exclude_unset=True)
            visibility = changes.pop("visibility", None)
            origin = changes.pop("origin", None) or row["origin"]
            before = dict(meta)
            if changes:
                meta.setdefault("merchant", meta.get("title") or "")  # ältere Dokumente: bisher galt der Titel
            if "doc_type" in changes:
                changes["doc_type"] = dt.key_for(conn, changes["doc_type"])
            if changes:
                meta.update(_clean_meta(meta | changes))
                if "doc_type" in changes:
                    meta.pop("doc_type_auto", None)
                    meta["doc_type_set"] = True
                if changes.get("currency") and not meta["amount"] and row["ocr_status"] == "pending":
                    meta["currency"] = changes["currency"]  # der Betrag dazu kommt erst mit der Texterkennung
                if "category_id" in changes and not (meta["category_id"] and meta["category_id"] == before.get("category_id")):
                    _category_chosen(meta)
            wrapped = row["wrapped_key"]
            ocr_text = row["ocr_text"]
            gen = row["file_gen"]
            if visibility and visibility != row["visibility"]:
                if row["owner_id"] != user.id:
                    raise HTTPException(403, "Nur der Besitzer kann die Sichtbarkeit ändern")
                if visibility == "private":
                    # Der alte Belegschlüssel ist mit dem Familienschlüssel eingepackt, also aus dem
                    # Master-Schlüssel ableitbar (z. B. mit einem älteren Datenbank-Backup). Deshalb
                    # bekommt das Dokument einen neuen Schlüssel und wird vollständig neu verschlüsselt.
                    new_dek = crypto.random_key()
                    gen = row["file_gen"] + 1
                    page_nos = _reencrypt_files(c, conn, doc_id, dek, new_dek, row["file_gen"], gen)
                    rekeyed = (row["file_gen"], gen, page_nos)
                    if ocr_text is not None:
                        ocr_text = crypto.encrypt(new_dek, _text(row, dek).encode(), _aad(doc_id, "text"))
                    dek = new_dek
                new_key = c.family_key if visibility == "shared" else user.key
                wrapped = crypto.encrypt(new_key, dek, _aad(doc_id, "key"))
            conn.execute(
                "UPDATE documents SET meta=?, wrapped_key=?, visibility=?, ocr_text=?, file_gen=?, origin=?, "
                "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")), wrapped,
                 visibility or row["visibility"], ocr_text, gen, origin, doc_id),
            )
            new_vis = visibility or row["visibility"]
            fields = audit.changed_fields(before, meta, changes.keys()) + (["Herkunft"] if origin != row["origin"] else [])
            if fields:
                audit.log(conn, user.id, "update", doc_id, new_vis, row["owner_id"], fields=fields)
            if new_vis != row["visibility"]:
                audit.log(conn, user.id, "visibility", doc_id, new_vis, row["owner_id"], to=new_vis)
            row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
            result = _serialize(conn, row, dek, user, with_text=True)
    except BaseException:
        if rekeyed:  # Datenbank unverändert: die neu geschriebenen Dateien wieder entfernen
            c.files.delete_generation(doc_id, rekeyed[1], rekeyed[2])
        raise
    if rekeyed:
        response.headers["Clear-Site-Data"] = '"cache"'  # als „für alle“ geöffnete Seiten nicht im Browser lassen
        # Erst nach dem Commit: die mit dem alten Schlüssel verschlüsselten Dateien löschen
        c.files.delete_generation(doc_id, rekeyed[0], rekeyed[2])
        if row["ocr_status"] == "pending":
            c.ocr.enqueue(doc_id, dek)
    return result


def _reencrypt_files(c: AppContext, conn, doc_id: str, old_dek: bytes, new_dek: bytes,
                     old_gen: int, new_gen: int) -> list[int]:
    """Schreibt alle Seiten und Vorschaubilder mit new_dek als neue Generation. Gibt die Seiten zurück."""
    pages = conn.execute("SELECT page_no, has_thumb FROM document_pages WHERE document_id=? ORDER BY page_no",
                         (doc_id,)).fetchall()
    page_nos = [p["page_no"] for p in pages]
    try:
        for p in pages:
            data = c.files.read_page(doc_id, p["page_no"], old_dek, gen=old_gen)
            thumb = c.files.read_page(doc_id, p["page_no"], old_dek, thumb=True, gen=old_gen) \
                if p["has_thumb"] else None
            c.files.write_page(doc_id, p["page_no"], new_dek, data, thumb, gen=new_gen)
    except BaseException:
        c.files.delete_generation(doc_id, new_gen, page_nos)
        raise
    return page_nos


@router.post("/{doc_id}/ocr")
def rerun_ocr(doc_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Texterkennung erneut ausführen (z. B. nach einem Update). Bilder, die eine ältere Version quer, schief oder mit
    Tisch rundherum gespeichert hat, werden dabei aufrecht gedreht, begradigt und zugeschnitten."""
    with writing_as(c, user) as conn:
        _, dek = _load(c, user, conn, doc_id)
        conn.execute("UPDATE documents SET ocr_status='pending' WHERE id=?", (doc_id,))
    c.ocr.enqueue(doc_id, dek, turn=True)
    return {"ok": True}


@router.post("/{doc_id}/pages/{page_no}/crop")
async def crop_page(doc_id: str, page_no: int, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Foto neu zuschneiden und gerade richten. Text und Felder bleiben, wie sie sind."""
    with c.db.connect() as conn:
        row, dek = _load(c, user, conn, doc_id)
    busy = HTTPException(409, "Der Beleg wird gerade noch verarbeitet. Bitte gleich nochmals versuchen.")
    if row["ocr_status"] == "pending":  # die Texterkennung schneidet gerade selbst zu
        raise busy
    try:
        changed = await _in_upload_slot(c.ocr.crop, doc_id, dek, page_no, user.id,
                                        lambda conn: still_active(c, conn, user.session))
    except ocr_worker.Outdated:
        raise busy from None
    if changed:
        await run_in_threadpool(_log_photo, c, user, row)
    return {"changed": changed}


@router.post("/{doc_id}/pages/{page_no}/uncrop")
async def uncrop_page(doc_id: str, page_no: int, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Zuschneiden rückgängig machen."""
    with c.db.connect() as conn:
        row, dek = _load(c, user, conn, doc_id)
    if not await _in_upload_slot(c.ocr.uncrop, doc_id, dek, page_no, user.id,
                                 lambda conn: still_active(c, conn, user.session)):
        raise HTTPException(404, "Das alte Foto ist nicht mehr gespeichert")
    await run_in_threadpool(_log_photo, c, user, row)
    return {"ok": True}


def _log_photo(c: AppContext, user: CurrentUser, row) -> None:
    """Wartet auf die Datenbank: aus async-Routen nur über run_in_threadpool, sonst steht solange der ganze Server."""
    with c.db.transaction() as conn:
        audit.log(conn, user.id, "update", row["id"], row["visibility"], row["owner_id"], fields=["Foto"])


@router.post("/{doc_id}/rksv", max_body_size=OWN_BODY)
async def add_rksv(doc_id: str, request: Request, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """QR-Code der Registrierkasse nachträglich ergänzen (z. B. wenn er auf dem Bonfoto fehlt).

    Das Foto wird nur ausgelesen und nicht gespeichert."""
    with c.db.connect() as conn:
        _load(c, user, conn, doc_id)  # erst prüfen, ob das Dokument sichtbar ist
    with _Room(c, user.session.sid) as room:
        _, raw = await _read_upload_form(request, c, room)
        if len(raw) != 1:
            raise HTTPException(400, "Bitte genau ein Foto des QR-Codes senden")
        return await _in_upload_slot(_add_rksv, c, user, doc_id, raw[0][0])


def _add_rksv(c: AppContext, user: CurrentUser, doc_id: str, data: bytes) -> dict:
    other: list[str] = []
    if data[:5] == b"%PDF-":
        receipt = rksv.scan([("application/pdf", data)])
    else:
        try:
            other = rksv.read_codes(open_image(data))
        except UnsupportedFile as exc:
            raise HTTPException(415, str(exc)) from exc
        receipt = next((r for r in map(rksv.parse, other) if r), None)
    if not receipt:
        if other:  # Code gelesen, aber ohne Kassendaten (z. B. Strichcode des Händlers für Umtausch)
            shown = other[0] if len(other[0]) <= 60 else other[0][:57] + "…"
            raise HTTPException(422, f"Code gelesen („{shown}“), er enthält aber keine Kassendaten "
                                     "(Datum, Betrag)")
        raise HTTPException(422, "Kein QR- oder Strichcode der Registrierkasse gefunden – "
                                 "bitte näher und scharf fotografieren")
    with writing_as(c, user) as conn:
        row, dek = _load(c, user, conn, doc_id)
        meta = docmeta.load(row["meta"], dek, doc_id)
        before = dict(meta)
        found = dict(meta.get("extracted") or {})

        def untouched(field: str, key: str) -> bool:
            """Leer oder noch der erkannte Wert – vom Benutzer Geändertes bleibt."""
            return not meta.get(field) or (bool(found.get(key)) and meta.get(field) == found.get(key))

        page = conn.execute("SELECT mime FROM document_pages WHERE document_id=? ORDER BY page_no", (doc_id,)).fetchone()
        set_date = not docmeta.dated_by_scan(row["origin"], page["mime"]) and untouched("doc_date", "date")
        set_amount = untouched("amount", "amount")
        deposits = dt.deposits(conn)
        if found.get("doc_type") in deposits:
            found["doc_type"] = extract.DEPOSIT
        rksv.prefer(found, receipt)
        # Der Code beweist einen Einkauf: Die erkannte Art „Pfandbon“ war falsch, eine selbst gewählte bleibt
        no_slip = meta.get("doc_type") in deposits and not meta.get("doc_type_set") and found["doc_type"] != extract.DEPOSIT
        if found["doc_type"] == extract.DEPOSIT:
            found["doc_type"] = dt.deposit_key(conn)
        has_type = conn.execute("SELECT 1 FROM doc_types WHERE key='Kassenbon'").fetchone() is not None
        set_type = meta.get("doc_type") in (None, "", dt.FALLBACK) and has_type or no_slip
        meta["rksv"] = receipt
        meta["extracted"] = found
        if set_date:
            meta["doc_date"] = receipt["date"]
        if set_amount:
            meta["amount"], meta["currency"] = receipt["amount"], "EUR"
        if set_type:
            meta["doc_type"] = "Kassenbon" if has_type else dt.FALLBACK
        conn.execute("UPDATE documents SET meta=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                     (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")), doc_id))
        audit.log(conn, user.id, "update", doc_id, row["visibility"], row["owner_id"],
                  fields=audit.changed_fields(before, meta, audit.FIELDS) + ["QR-Code"])
        row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        return _serialize(conn, row, dek, user, with_text=True)


@router.delete("/{doc_id}")
def delete_doc(doc_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Verschiebt in den Papierkorb (KEEP_DAYS Tage wiederherstellbar)."""
    with writing_as(c, user) as conn:
        row, _ = _load(c, user, conn, doc_id)
        if not _may_delete(user, row):
            raise HTTPException(403, "Nur der Besitzer oder ein Admin kann löschen")
        conn.execute("UPDATE documents SET deleted_at=strftime('%Y-%m-%dT%H:%M:%SZ','now'), deleted_by=? WHERE id=?",
                     (user.id, doc_id))
        audit.log(conn, user.id, "delete", doc_id, row["visibility"], row["owner_id"])
    return {"ok": True, "trash": True}


@router.post("/{doc_id}/restore")
def restore_doc(doc_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with writing_as(c, user) as conn:
        row, _ = _load(c, user, conn, doc_id, deleted=True)
        if not _may_delete(user, row):
            raise HTTPException(403, "Nur der Besitzer oder ein Admin kann wiederherstellen")
        conn.execute("UPDATE documents SET deleted_at=NULL, deleted_by=NULL WHERE id=?", (doc_id,))
        audit.log(conn, user.id, "restore", doc_id, row["visibility"], row["owner_id"])
    return {"ok": True}


@router.delete("/{doc_id}/purge")
def purge_doc(doc_id: str, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    """Endgültig löschen (nur aus dem Papierkorb)."""
    with writing_as(c, user) as conn:
        row, _ = _load(c, user, conn, doc_id, deleted=True)
        if not _may_delete(user, row):
            raise HTTPException(403, "Nur der Besitzer oder ein Admin kann löschen")
        conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))
        audit.log(conn, user.id, "purge", doc_id, row["visibility"], row["owner_id"])
    c.files.delete_document(doc_id)
    return {"ok": True}
