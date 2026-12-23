"""Gespeicherte Angaben eines Dokuments lesen."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from . import crypto, extract, textsafe


def dated_by_scan(origin: str | None, mime: str) -> bool:
    """Fotos bekommen das Datum des Tages, an dem sie gespeichert werden (Renes Vorgabe): Die Texterkennung verliest
    einzelne Ziffern, und ein falsches Jahr sortiert den Beleg weit zurück. PDFs und E-Mails behalten das Datum im Dokument."""
    return mime.startswith("image/") and origin != "mail"


def _possible(amount) -> bool:
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        return False
    return value.is_finite() and abs(value) < extract.MAX_AMOUNT


def load(blob: bytes, dek: bytes, doc_id: str) -> dict:
    """Entschlüsselt die Angaben. Ältere Versionen übernahmen manches ungeprüft: Einzelne Surrogate würden die
    ganze Liste sperren, ein unmöglicher Betrag jede Bearbeitung; er gilt deshalb als leer."""
    meta = textsafe.clean_all(json.loads(crypto.decrypt(dek, blob, f"doc/{doc_id}/meta")))
    for m in (meta, meta.get("extracted") or {}):
        if m.get("amount") and not _possible(m["amount"]):
            m["amount"] = m["currency"] = None
    return meta
