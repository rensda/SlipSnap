"""Eigenes Händler-Feld, unabhängig vom Titel."""
import json

from app import crypto
from app.routes_docs import _aad, store_document


def _found(merchant):
    return {"merchant": merchant, "date": None, "amount": None, "currency": None, "doc_type": None, "items": []}


def _doc_with_meta(ctx, meta: dict, n: int):
    doc_id, dek = store_document(ctx, 1, "shared", ctx.family_key,
                                 [((b"\x89PNG", "image/png", None), "r.png", f"merchant{n}")], {})
    ctx.ocr.wait(10)
    with ctx.db.transaction() as conn:
        conn.execute("UPDATE documents SET meta=?, ocr_text=?, ocr_status='done' WHERE id=?",
                     (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")),
                      crypto.encrypt(dek, b"BILLA", _aad(doc_id, "text")), doc_id))
    return doc_id, dek


def test_patch_merchant_persists(admin):
    d = admin.upload("private", title="Wocheneinkauf").json()
    r = admin.client.patch(f"/api/docs/{d['id']}", json={"merchant": "  BILLA  "})
    assert r.status_code == 200, r.text
    m = admin.client.get(f"/api/docs/{d['id']}").json()["meta"]
    assert (m["title"], m["merchant"]) == ("Wocheneinkauf", "BILLA")
    # Titel ändern lässt den Händler stehen
    admin.client.patch(f"/api/docs/{d['id']}", json={"title": "Party"})
    m = admin.client.get(f"/api/docs/{d['id']}").json()["meta"]
    assert (m["title"], m["merchant"]) == ("Party", "BILLA")
    # Suche findet den Händler
    assert [x["id"] for x in admin.client.get("/api/docs", params={"q": "billa"}).json()["documents"]] == [d["id"]]
    assert admin.client.patch(f"/api/docs/{d['id']}", json={"merchant": "x" * 201}).status_code == 422


def test_overview_and_trends_group_by_merchant(admin):
    def doc(day, amount, title, merchant=None):
        d = admin.upload("shared").json()
        body = {"doc_date": day, "amount": amount, "title": title}
        if merchant is not None:
            body["merchant"] = merchant
        assert admin.client.patch(f"/api/docs/{d['id']}", json=body).status_code == 200
        return d["id"]

    a = doc("2026-03-05", "10,00", "Wocheneinkauf", "BILLA")
    b = doc("2026-03-06", "5,00", "Party", " BILLA ")
    c = doc("2026-03-07", "2,00", "SPAR")  # ohne Händler: Titel gilt als Händler

    ov = admin.client.get("/api/docs/overview").json()
    assert ov["merchants"] == [{"name": "BILLA", "count": 2, "total": "15.00"},
                               {"name": "SPAR", "count": 1, "total": "2.00"}]
    assert ov["merchants"][0]["name"] not in ("Wocheneinkauf", "Party")
    assert admin.client.get("/api/docs/overview", params={"merchant": "BILLA"}).json()["summary"]["count"] == 2
    ids = {x["id"] for x in admin.client.get("/api/docs", params={"merchant": "billa"}).json()["documents"]}
    assert ids == {a, b}
    assert [x["id"] for x in admin.client.get("/api/docs", params={"merchant": "spar"}).json()["documents"]] == [c]

    t = admin.client.get("/api/docs/trends", params={"year": 2026}).json()
    names = [m["name"] for m in t["merchants"]]
    assert "Wocheneinkauf" not in names and "SPAR" in names
    assert "BILLA" in names


def test_legacy_doc_gets_merchant_from_title(app, admin):
    ctx = app.state.ctx
    doc_id, dek = _doc_with_meta(ctx, {"title": "Mein Bäcker", "extracted": {"merchant": "HOFER"}}, 1)
    ctx.ocr._apply(doc_id, dek, "BILLA", _found("BILLA"), None)
    m = admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert (m["title"], m["merchant"]) == ("Mein Bäcker", "Mein Bäcker")

    # ohne Titel übernimmt ein altes Dokument den erkannten Händler
    doc_id, dek = _doc_with_meta(ctx, {"title": ""}, 2)
    ctx.ocr._apply(doc_id, dek, "BILLA", _found("BILLA"), None)
    m = admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert (m["title"], m["merchant"]) == ("BILLA", "BILLA")


def test_ocr_does_not_overwrite_user_merchant(app, admin):
    ctx = app.state.ctx
    # vom Benutzer gesetzt: bleibt
    doc_id, dek = _doc_with_meta(ctx, {"title": "", "merchant": "Mein Händler", "extracted": {"merchant": "HOFER"}}, 3)
    ctx.ocr._apply(doc_id, dek, "BILLA", _found("BILLA"), None)
    m = admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert m["merchant"] == "Mein Händler"

    # leer oder noch der früher erkannte Wert: wird aktualisiert
    doc_id, dek = _doc_with_meta(ctx, {"title": "Einkauf", "merchant": "HOFER", "extracted": {"merchant": "HOFER"}}, 4)
    ctx.ocr._apply(doc_id, dek, "BILLA", _found("BILLA"), None)
    m = admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert (m["title"], m["merchant"]) == ("Einkauf", "BILLA")

    doc_id, dek = _doc_with_meta(ctx, {"title": "", "merchant": ""}, 5)
    ctx.ocr._apply(doc_id, dek, "BILLA", _found("BILLA"), None)
    assert admin.client.get(f"/api/docs/{doc_id}").json()["meta"]["merchant"] == "BILLA"
