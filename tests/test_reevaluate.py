"""Neuauswertung gespeicherter Dokumente nach einer verbesserten Erkennung: Eigenes bleibt, Erkanntes wird besser."""
import json

import pytest

from app import ai_vision, crypto, extract
from app.routes_docs import _aad, store_document

BON = "BIPA\nNIVEA Creme 3,99 C\nSumme EUR 3,99\nBar 10,00\nZurück 6,01\nRechnung 0881/02/7712 12.12.2026 11:01\nKassa 2\n"


@pytest.fixture
def reread(app, admin):
    """Legt ein Dokument mit Metadaten einer älteren Auswertung an und liefert sie nach der Neuauswertung."""
    c = app.state.ctx
    n = iter(range(100))

    def run(text: str, meta: dict) -> dict:
        doc_id, dek = store_document(c, 1, "shared", c.family_key,
                                     [((b"%PDF-1.4", "application/pdf", None), "r.pdf", f"alt{next(n)}")], {})
        c.ocr.wait(10)
        with c.db.transaction() as conn:
            conn.execute("UPDATE documents SET meta=?, ocr_text=?, ocr_status='done' WHERE id=?",
                         (crypto.encrypt(dek, json.dumps({"extract_version": extract.VERSION - 1, **meta}).encode(),
                                         _aad(doc_id, "meta")),
                          crypto.encrypt(dek, text.encode(), _aad(doc_id, "text")), doc_id))
        c.ocr._run_refresh(doc_id, dek)
        return admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    return run


def test_type_is_reevaluated_unless_changed(reread):
    old = {"merchant": "BIPA", "date": "2026-12-12", "amount": "3.99", "currency": "EUR", "doc_type": "Rechnung"}
    m = reread(BON, {"doc_type": "Rechnung", "extracted": old})
    assert m["doc_type"] == "Kassenbon" and m["extract_version"] == extract.VERSION and len(m["items"]) == 1
    # vom Benutzer gewählt: bleibt
    assert reread(BON, {"doc_type": "Garantie", "extracted": old})["doc_type"] == "Garantie"


def test_ai_values_stay(reread):
    ai = {"merchant": "BIPA Filiale 12", "date": "2026-12-11", "amount": "3.89", "currency": "EUR", "doc_type": "Rechnung"}
    items = [{"name": "Creme", "qty": 1, "price": "3.89"}]
    m = reread(BON + ai_vision.AI_TEXT_MARK + "BIPA", {
        "title": ai["merchant"], "merchant": ai["merchant"], "doc_date": ai["date"], "amount": ai["amount"], "currency": "EUR",
        "doc_type": "Rechnung", "items": items, "extracted": ai,
        "ai": {"provider": "x", "model": "y", "fields": ["merchant", "date", "amount", "currency", "doc_type", "items"]}})
    assert (m["title"], m["doc_date"], m["amount"], m["doc_type"], m["items"]) == (
        "BIPA Filiale 12", "2026-12-11", "3.89", "Rechnung", items)


def test_currency_is_reevaluated_unless_changed(reread):
    text = "Restaurant Muster\nTotal CHF 78.00\nMastercard CHF 78.00\n"
    old = {"merchant": "Restaurant Muster", "date": None, "amount": "78.00", "currency": "EUR", "doc_type": None}
    m = reread(text, {"amount": "78.00", "currency": "EUR", "extracted": old})
    assert (m["amount"], m["currency"]) == ("78.00", "CHF")
    # nur die Währung selbst korrigiert (z. B. umgerechnet abgebucht): bleibt
    m = reread(text, {"amount": "78.00", "currency": "USD", "extracted": old})
    assert (m["amount"], m["currency"]) == ("78.00", "USD")
    m = reread(text, {"amount": "81.20", "currency": "EUR", "extracted": old})
    assert (m["amount"], m["currency"]) == ("81.20", "EUR")


def test_deleted_values_stay_deleted(reread):
    old = {"merchant": "BIPA", "date": "2026-12-12", "amount": "3.99", "currency": "EUR", "doc_type": "Kassenbon"}
    m = reread(BON, {"title": "", "merchant": "", "doc_date": None, "amount": None, "currency": None, "extracted": old})
    assert (m["title"], m["merchant"], m["doc_date"], m["amount"], m["currency"]) == ("", "", None, None, None)
