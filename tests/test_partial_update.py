"""Die App sichert nur geänderte Felder: Alles andere (Texterkennung, andere Personen) bleibt stehen."""
import json

from app import crypto
from app.routes_docs import _aad, store_document

FOUND = {"merchant": "BILLA", "date": "2026-11-03", "amount": "49.90", "currency": "EUR",
         "doc_type": "Kassenbon", "items": []}


def _doc(ctx, meta: dict, n: int):
    doc_id, dek = store_document(ctx, 1, "shared", ctx.family_key,
                                 [((b"%PDF-1.4", "application/pdf", None), "r.pdf", f"partial{n}")], {})
    ctx.ocr.wait(10)
    with ctx.db.transaction() as conn:
        conn.execute("UPDATE documents SET meta=?, ocr_text=?, ocr_status='done' WHERE id=?",
                     (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")),
                      crypto.encrypt(dek, b"BILLA", _aad(doc_id, "text")), doc_id))
    return doc_id, dek


def _meta(person, doc_id):
    return person.client.get(f"/api/docs/{doc_id}").json()["meta"]


def test_cleared_fields_stay_empty_after_reevaluation(app, admin):
    """Falsch erkannten Betrag gelöscht: Die Neuauswertung nach einem Update holt ihn nicht zurück."""
    ctx = app.state.ctx
    doc_id, dek = _doc(ctx, {"title": "", "merchant": "BILLA", "doc_type_auto": True, "category_auto": True}, 1)
    ctx.ocr._apply(doc_id, dek, "BILLA", dict(FOUND), None)
    assert _meta(admin, doc_id)["amount"] == "49.90"
    assert admin.client.patch(f"/api/docs/{doc_id}", json={"amount": None, "doc_date": None}).status_code == 200

    ctx.ocr._apply(doc_id, dek, None, dict(FOUND), None)  # wie nach einem App-Update
    m = _meta(admin, doc_id)
    assert (m["amount"], m["doc_date"], m["merchant"]) == (None, None, "BILLA")
    # „Text neu“ ist ein ausdrücklicher Wunsch und füllt leere Felder wieder
    ctx.ocr._apply(doc_id, dek, "BILLA", dict(FOUND), None)
    m = _meta(admin, doc_id)
    assert (m["amount"], m["doc_date"]) == ("49.90", "2026-11-03")


def test_reevaluation_fills_field_never_recognized(app, admin):
    ctx = app.state.ctx
    doc_id, dek = _doc(ctx, {"title": "BILLA", "merchant": "BILLA", "extracted": {"merchant": "BILLA", "amount": None}}, 2)
    ctx.ocr._apply(doc_id, dek, None, dict(FOUND), None)
    m = _meta(admin, doc_id)
    assert (m["amount"], m["doc_date"]) == ("49.90", "2026-11-03")


def test_saving_one_field_keeps_automatic_type_and_category(app, admin):
    """Schlagwort gesichert, während der Text noch erkannt wird: Art und Kategorie kommen trotzdem."""
    ctx = app.state.ctx
    doc_id, dek = _doc(ctx, {"title": "", "merchant": "", "doc_type": "Sonstiges", "doc_type_auto": True,
                             "category_auto": True}, 3)
    assert admin.client.patch(f"/api/docs/{doc_id}", json={"tags": ["Steuer 2026"]}).status_code == 200
    ctx.ocr._apply(doc_id, dek, "BILLA", dict(FOUND), None)
    d = admin.client.get(f"/api/docs/{doc_id}").json()
    assert (d["meta"]["doc_type"], d["category"]["name"], d["meta"]["tags"]) == ("Kassenbon", "Lebensmittel", ["Steuer 2026"])


def test_new_title_keeps_merchant_of_old_document(app, admin):
    """Dokument von vor dem Händler-Feld: Bisher galt der Titel als Händler, ein neuer Titel ändert ihn nicht."""
    doc_id, _ = _doc(app.state.ctx, {"title": "BILLA"}, 4)
    m = admin.client.patch(f"/api/docs/{doc_id}", json={"title": "Party"}).json()["meta"]
    assert (m["title"], m["merchant"]) == ("Party", "BILLA")


def test_chosen_type_stays_after_reevaluation(app, admin, monkeypatch):
    """Art selbst gewählt, die Erkennung kam zufällig auf dieselbe: Eine bessere Auswertung ändert die Wahl nicht."""
    ctx = app.state.ctx
    monkeypatch.setattr(ctx.ocr, "enqueue", lambda *a, **k: None)  # erkannt wird nur unten in reevaluated
    invoice = FOUND | {"doc_type": "Rechnung"}

    def reevaluated(doc_id, dek):
        ctx.ocr._apply(doc_id, dek, "BILLA", dict(invoice), None)
        ctx.ocr._apply(doc_id, dek, None, dict(FOUND), None)  # wie nach einem App-Update
        m = _meta(admin, doc_id)
        assert "doc_type_set" not in m
        return m["doc_type"]
    for chosen, want in (("Rechnung", "Rechnung"), ("", "Kassenbon")):  # beim Erfassen
        d = admin.upload("shared", doc_type=chosen).json()["id"]
        with ctx.db.connect() as conn:
            row = conn.execute("SELECT wrapped_key FROM documents WHERE id=?", (d,)).fetchone()
        assert reevaluated(d, crypto.decrypt(ctx.family_key, row["wrapped_key"], _aad(d, "key"))) == want
    doc_id, dek = _doc(ctx, {"title": "BILLA", "merchant": "BILLA", "doc_type": "Garantie"}, 5)  # nachträglich
    assert admin.client.patch(f"/api/docs/{doc_id}", json={"doc_type": "Rechnung"}).status_code == 200
    assert reevaluated(doc_id, dek) == "Rechnung"


def test_currency_chosen_while_text_is_recognized_stays(app, admin, monkeypatch):
    """Nur die Währung gewählt und gesichert, bevor der Betrag erkannt ist."""
    ctx = app.state.ctx
    monkeypatch.setattr(ctx.ocr, "enqueue", lambda *a, **k: None)  # das Öffnen stellt sonst den Auftrag ein
    for n, chosen in ((6, "CHF"), (7, None)):
        doc_id, dek = _doc(ctx, {"title": "", "merchant": ""}, n)
        with ctx.db.transaction() as conn:
            conn.execute("UPDATE documents SET ocr_status='pending' WHERE id=?", (doc_id,))
        r = admin.client.patch(f"/api/docs/{doc_id}", json={"currency": chosen} if chosen else {"notes": "x"})
        assert (r.json()["meta"]["amount"], r.json()["meta"]["currency"]) == (None, chosen)
        ctx.ocr._apply(doc_id, dek, "BILLA", dict(FOUND), None)
        m = _meta(admin, doc_id)
        assert (m["amount"], m["currency"]) == ("49.90", chosen or "EUR")
