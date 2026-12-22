"""Gespeicherte Angaben eines Dokuments lesen."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from . import crypto, extract, textsafe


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
