"""Startseite aus Widgets: alles, was sie zeigen, in einer Antwort, und welche Widgets sich der Benutzer hingelegt hat."""
from __future__ import annotations

import calendar
import logging
import re
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator

from . import backup, health, virusscan
from .backup_service import last_ok
from .context import AppContext
from .deps import CurrentUser, ctx, current_user, saving_as_user
from .routes_docs import _total, _visible, counted, doc_day, doc_merchant, merchant_key

log = logging.getLogger("slipsnap.home")
router = APIRouter(prefix="/api/home")
MONTH = r"^(?:000[1-9]|00[1-9][0-9]|0[1-9][0-9]{2}|[1-9][0-9]{3})-(?:0[1-9]|1[0-2])$"
RECENT, NAMES, NO_TEXT = 6, 3, 20  # so viele Belege bzw. Namen stehen höchstens in der Antwort


def settings_key(user_id: int) -> str:
    return f"home/{user_id}"


def _part(fn, *args):
    """Ein Teil, der nicht von den Belegen abhängt. Lässt er sich nicht lesen, fehlt nur er und nicht die ganze Seite."""
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001
        log.exception("Startseite unvollständig")
        return None


def _name(doc: dict) -> str:
    return re.sub(r"\s+", " ", doc_merchant(doc["meta"])).strip() or doc["meta"]["doc_type"]


def _public(doc: dict) -> dict:
    meta, day = doc["meta"], doc_day(doc)
    return {"id": doc["id"], "name": _name(doc), "amount": meta.get("amount"), "currency": meta.get("currency"),
            "date": day, "day": int(day[8:10]), "created_at": doc["created_at"], "category": doc["category"],
            "doc_type": meta["doc_type"], "counted": counted(doc), "visibility": doc["visibility"], "origin": doc["origin"]}


def _groups(docs: list[dict], key_fn) -> dict:
    out: dict = {}
    for d in docs:
        out.setdefault(key_fn(d), []).append(d)
    return out


def _sum(docs: list[dict]) -> dict:
    return {"count": len(docs), "total": _total(docs)}


def _days(docs: list[dict]) -> list[dict]:
    return [{"day": day, **_sum(v)} for day, v in sorted(_groups(docs, lambda d: int(doc_day(d)[8:10])).items())]


def _categories(docs: list[dict]) -> list[dict]:
    none = {"id": None, "name": "Ohne Kategorie", "color": "#C7C7CC"}
    out = [{**(v[0]["category"] or none), **_sum(v)}
           for v in _groups(docs, lambda d: (d["category"] or none)["id"]).values()]
    return sorted(out, key=lambda x: (-Decimal(x["total"]), -x["count"], x["name"].lower()))


def _uncategorized(docs: list[dict]) -> dict:
    """docs: neueste zuerst. Derselbe Händler wird nur einmal genannt."""
    open_ = [d for d in docs if not d["category"]]
    names: dict[str, str] = {}
    for d in open_:
        names.setdefault(merchant_key(_name(d)), _name(d))
    return {"count": len(open_), "names": list(names.values())[:NAMES]}


def _no_text(docs: list[dict]) -> dict:
    failed = [d for d in docs if d["ocr_status"] == "failed"]
    return {"count": len(failed), "docs": [{"id": d["id"], "name": _name(d)} for d in failed[:NO_TEXT]]}


def _mail(c: AppContext) -> dict:
    """Einträge in „Nicht übernommen“ je Postfach, nur für Administratoren."""
    accounts = [{"id": int(a["id"]), "count": n} for a in c.mail.accounts() if (n := len(a.get("skipped_log") or []))]
    return {"count": sum(a["count"] for a in accounts), "accounts": accounts}


def _backup(c: AppContext) -> dict:
    """Nur für Administratoren. Gut ist: Der letzte Lauf ist gelungen, und bei keinem Ziel ist einer überfällig."""
    cfg = backup.backup_config(c)
    run, on = cfg.get("last_run") or {}, bool(cfg.get("key"))
    overdue = any(w["id"] != "backup-unscheduled" for w in health._backups(c))
    return {"on": on, "last": last_ok(run), "ok": on and bool(run.get("ok")) and not overdue}


def _started(result: dict) -> str:
    """Beginn der letzten vollständigen Prüfung in Ortszeit, leer ohne eine."""
    return virusscan.local_time(result["started"]).isoformat(timespec="seconds") if result.get("started") else ""


def _virus(c: AppContext, user: CurrentUser) -> dict:
    """Letzte vollständige Prüfung der Belege, die der Benutzer sehen darf, also „für alle“ und seine eigenen."""
    on, results, sched = c.virus.enabled, c.virus.results(), c.virus.schedule()
    parts = [results[p] for p in (virusscan.SHARED, str(user.id)) if p in results]
    parts = [r for r in parts if r["total"] or r["error"]] or parts[:1]
    last = min((_started(r) for r in parts), default="") or None  # so aktuell ist das Ergebnis mindestens
    # Ein Fund steht bei dem Teil, zu dem der Beleg damals gehörte; es zählt, wer ihn jetzt sehen darf
    ids = {f["id"] for r in results.values() for f in r["found"]}
    with c.db.connect() as conn:
        found = sum(r["id"] in ids for r in conn.execute(
            "SELECT id FROM documents WHERE visibility='shared' OR owner_id=?", (user.id,))) if ids else 0
    # Private prüft der Zeitplan erst nach der Anmeldung ihres Besitzers, überfällig ist nur der Teil „für alle“
    shared = _started(results.get(virusscan.SHARED) or {})
    overdue = bool(shared and sched["enabled"]) and health._days_ago(shared) >= health.OVERDUE[sched["freq"]]
    ok = on and last is not None and not found and not overdue and not any(r["error"] for r in parts)
    return {"on": on, "last": last, "ok": ok, "found": found}


@router.get("")
def home(month: str | None = Query(default=None, pattern=MONTH), c: AppContext = Depends(ctx),
         user: CurrentUser = Depends(current_user)):
    """Ein Monat mit seinem Vorjahresmonat und Jahr, dazu Neues, Offenes und der Zustand des Servers.

    Wie die Übersicht: nur Dokumente, die der Benutzer sehen darf. Sie werden dafür ein einziges Mal entschlüsselt."""
    with c.db.connect() as conn:
        captured = [doc for _, _, doc in _visible(c, user, conn)]  # zuletzt erfasste zuerst
    docs = sorted(captured, key=lambda d: (doc_day(d), d["created_at"]), reverse=True)
    today = date.today()
    this_month = today.isoformat()[:7]
    month = month or this_month
    year, number = int(month[:4]), int(month[5:])
    length = calendar.monthrange(year, number)[1]
    by_month = _groups(docs, lambda d: doc_day(d)[:7])
    current, before = by_month.get(month, []), by_month.get(f"{year - 1:04d}-{number:02d}", [])
    days = _days(current)
    # Laufender Monat: bis heute, sonst sähe jeder Monatsanfang sparsam aus; ein Beleg kann aber vordatiert sein
    until = max([today.day, *(d["day"] for d in days)]) if month == this_month else length
    months = [{"month": m, **_sum(by_month.get(f"{month[:4]}-{m:02d}", []))} for m in range(1, 13)]
    return {
        "month": month, "today": today.isoformat(), "days_in_month": length, "until": until,
        "first_month": doc_day(docs[-1])[:7] if docs else None,
        **_sum(current), "days": days,
        "prev": {"year": year - 1, **_sum(before), "same": _total([d for d in before if int(doc_day(d)[8:10]) <= until]),
                 "days": _days(before)},
        "docs": [_public(d) for d in current],
        "recent": [_public(d) for d in captured[:RECENT]],
        "categories": _categories(current),
        "year": {"year": year, "total": f"{sum(Decimal(m['total']) for m in months):.2f}", "months": months},
        "todo": {"uncategorized": _uncategorized(docs), "no_text": _no_text(docs),
                 "mail": _part(_mail, c) if user.is_admin else None},
        "status": {"documents": len(docs), "backup": _part(_backup, c) if user.is_admin else None,
                   "virus": _part(_virus, c, user)},
        "widgets": _part(c.settings_store.get, settings_key(user.id)),
    }


class Widget(BaseModel):
    id: Literal["suche", "kurve", "summe", "bon", "kalender", "todo", "zuletzt", "kategorien", "jahr", "favoriten",
                "dokumente", "status"]
    size: Literal["s", "m", "l"]


class Layout(BaseModel):
    widgets: list[Widget] | None = Field(max_length=12)  # None = zurück zur Vorgabe der App, [] = alles entfernt

    @field_validator("widgets")
    @classmethod
    def _once(cls, v: list[Widget] | None) -> list[Widget] | None:
        if v and len({w.id for w in v}) < len(v):
            raise ValueError("Ungültige Anfrage")
        return v


@router.put("/widgets")
def save_widgets(body: Layout, c: AppContext = Depends(ctx), user: CurrentUser = Depends(current_user)):
    with saving_as_user(c, user):
        if body.widgets is None:
            c.settings_store.delete(settings_key(user.id))
        else:
            c.settings_store.set(settings_key(user.id), body.model_dump()["widgets"])
    return body
