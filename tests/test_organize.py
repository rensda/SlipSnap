import shutil

import pytest

from app import extract
from test_ocr import receipt_image


def cats(client):
    return {c["name"]: c["id"] for c in client.get("/api/categories").json()["categories"]}


def test_default_categories_and_crud(admin):
    c = cats(admin.client)
    assert "Lebensmittel" in c and "Sonstiges" in c
    r = admin.client.post("/api/categories", json={"name": "Urlaub", "color": "#00aaff"})
    assert r.status_code == 200 and r.json()["color"] == "#00AAFF"
    assert admin.client.post("/api/categories", json={"name": "urlaub"}).status_code == 409
    cid = r.json()["id"]
    assert admin.client.patch(f"/api/categories/{cid}", json={"name": "Reisen", "color": "#123456"}).status_code == 200
    assert "Reisen" in cats(admin.client)
    assert admin.client.delete(f"/api/categories/{cid}").status_code == 200
    assert admin.client.post("/api/categories", json={"name": "X", "color": "blau"}).status_code == 422


def test_category_tags_and_filters(admin):
    c = cats(admin.client)
    a = admin.upload("private", doc_date="2026-03-05", category_id=str(c["Wohnen"]), tags="Steuer 2026, Garantie").json()
    b = admin.upload("shared", doc_date="2025-11-20", category_id=str(c["Lebensmittel"])).json()
    admin.client.patch(f"/api/docs/{a['id']}", json={"amount": "199,90"})
    admin.client.patch(f"/api/docs/{b['id']}", json={"amount": "10.10"})
    assert a["category"]["name"] == "Wohnen"
    assert a["meta"]["tags"] == ["Steuer 2026", "Garantie"]

    def ids(**params):
        r = admin.client.get("/api/docs", params=params).json()
        return [d["id"] for d in r["documents"]], r["summary"]

    assert ids(year=2026)[0] == [a["id"]]
    assert ids(year=2025, month=11)[0] == [b["id"]]
    assert ids(year=2025, month=10)[0] == []
    assert ids(category=c["Lebensmittel"])[0] == [b["id"]]
    assert ids(tag="garantie")[0] == [a["id"]]
    assert ids(q="steuer")[0] == [a["id"]]
    assert ids(visibility="shared")[0] == [b["id"]]
    all_ids, summary = ids()
    assert summary == {"count": 2, "total": "210.00"}
    # Kategorie entfernen
    admin.client.patch(f"/api/docs/{b['id']}", json={"category_id": None})
    assert ids(category="none")[0] == [b["id"]]
    # Anzahl ohne Kategorie für den festen Knopf, unabhängig vom aktiven Filter
    assert admin.client.get("/api/docs", params={"year": 2026}).json()["uncategorized"] == 1
    admin.client.delete(f"/api/docs/{b['id']}")
    assert admin.client.get("/api/docs").json()["uncategorized"] == 0  # Papierkorb zählt nicht


def test_overview(family):
    admin, anna = family
    c = cats(admin.client)
    d1 = admin.upload("shared", doc_date="2026-12-01", category_id=str(c["Lebensmittel"])).json()
    admin.client.patch(f"/api/docs/{d1['id']}", json={"amount": "5,00", "tags": ["Haushalt"]})
    anna.upload("private", doc_date="2026-12-02", category_id=str(c["Lebensmittel"]))
    o = admin.client.get("/api/docs/overview").json()
    assert o["summary"] == {"count": 1, "total": "5.00"}  # Annas private Belege zählen für den Admin nicht
    assert o["years"][0]["year"] == 2026 and o["years"][0]["months"][0] == {"month": 12, "count": 1, "total": "5.00"}
    assert o["categories"][0]["name"] == "Lebensmittel"
    assert o["tags"] == [{"name": "Haushalt", "count": 1}]
    assert anna.client.get("/api/docs/overview").json()["summary"]["count"] == 2


def test_guess_category():
    assert extract.guess_category("BILLA", "Kassenbon") == "Lebensmittel"
    assert extract.guess_category("dm", None) == "Drogerie"
    assert extract.guess_category("Unbekannt GmbH", "Versicherung") == "Versicherung"
    assert extract.guess_category(None, None) is None


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract fehlt")
def test_auto_category_after_ocr(admin, app):
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("bon.jpg", receipt_image(), "image/jpeg"))])
    app.state.ctx.ocr.wait(120)
    d = admin.client.get(f"/api/docs/{r.json()['id']}").json()
    assert d["category"]["name"] == "Lebensmittel"
    # Vom Benutzer gewählte Kategorie bleibt
    c = cats(admin.client)
    r = admin.client.post("/api/docs", data={"visibility": "private", "category_id": str(c["Freizeit & Essen"])},
                          files=[("files", ("bon.jpg", receipt_image() + b"\0", "image/jpeg"))])  # andere Datei
    app.state.ctx.ocr.wait(120)
    assert admin.client.get(f"/api/docs/{r.json()['id']}").json()["category"]["name"] == "Freizeit & Essen"


def test_overview_per_person(family):
    admin, anna = family
    d1 = admin.upload("shared", doc_date="2026-12-01").json()
    admin.client.patch(f"/api/docs/{d1['id']}", json={"amount": "5,00"})
    admin.upload("private", doc_date="2026-12-03")
    a1 = anna.upload("shared", doc_date="2026-11-02").json()
    anna.client.patch(f"/api/docs/{a1['id']}", json={"amount": "7,50"})
    anna.upload("private", doc_date="2026-11-03")

    o = admin.client.get("/api/docs/overview").json()
    assert o["summary"]["count"] == 3  # Annas privater Beleg fehlt
    owners = {x["name"]: x for x in o["owners"]}
    assert o["owners"][0]["is_me"]
    assert owners[o["owners"][1]["name"]]["count"] == 1 and o["owners"][1]["total"] == "7.50"
    anna_id = o["owners"][1]["id"]
    me_id = o["owners"][0]["id"]

    mine = admin.client.get(f"/api/docs/overview?owner={me_id}").json()
    assert mine["summary"] == {"count": 2, "total": "5.00"} and mine["owner"] == me_id
    other = admin.client.get(f"/api/docs/overview?owner={anna_id}").json()
    assert other["summary"] == {"count": 1, "total": "7.50"}  # nur „für alle“
    assert other["years"][0]["months"][0]["month"] == 11
    # Anna sieht ihre eigenen beiden
    assert anna.client.get(f"/api/docs/overview?owner={anna_id}").json()["summary"]["count"] == 2
    # Liste lässt sich nach Person filtern
    lst = admin.client.get(f"/api/docs?owner={anna_id}").json()
    items = lst["documents"]
    assert [d["id"] for d in items] == [a1["id"]]
    assert admin.client.get("/api/docs/overview?owner=999").json()["summary"]["count"] == 0


def test_bulk_category(family):
    admin, anna = family
    c = cats(admin.client)
    a = admin.upload("private").json()
    b = admin.upload("shared").json()
    x = anna.upload("private").json()
    hidden = admin.client.get("/api/docs", params={"category": "none"}).json()
    assert {a["id"], b["id"]} <= {d["id"] for d in hidden["documents"]}

    r = admin.client.post("/api/docs/category", json={"ids": [a["id"], b["id"], a["id"]], "category_id": c["Wohnen"]})
    assert r.status_code == 200 and r.json() == {"updated": 2}
    docs = {d["id"]: d for d in admin.client.get("/api/docs").json()["documents"]}
    assert docs[a["id"]]["category"]["name"] == docs[b["id"]]["category"]["name"] == "Wohnen"
    assert admin.client.get("/api/docs").json()["uncategorized"] == 0
    # nochmals dieselbe Kategorie: nichts geändert
    assert admin.client.post("/api/docs/category", json={"ids": [a["id"]], "category_id": c["Wohnen"]}).json() == {"updated": 0}
    # Kategorie entfernen
    assert admin.client.post("/api/docs/category", json={"ids": [b["id"]], "category_id": None}).json() == {"updated": 1}
    assert [d["id"] for d in admin.client.get("/api/docs", params={"category": "none"}).json()["documents"]] == [b["id"]]

    # Private Dokumente anderer: abgelehnt, nichts geändert (alles oder nichts)
    r = admin.client.post("/api/docs/category", json={"ids": [b["id"], x["id"]], "category_id": c["Wohnen"]})
    assert r.status_code == 404
    assert admin.client.get(f"/api/docs/{b['id']}").json()["category"] is None
    # Unbekannte Kategorie, leere Liste
    assert admin.client.post("/api/docs/category", json={"ids": [b["id"]], "category_id": 99999}).status_code == 400
    assert admin.client.post("/api/docs/category", json={"ids": [], "category_id": c["Wohnen"]}).status_code == 422
    # Anna darf ein „für alle“-Dokument einordnen
    assert anna.client.post("/api/docs/category", json={"ids": [b["id"]], "category_id": c["Wohnen"]}).json() == {"updated": 1}


@pytest.fixture()
def no_reading(monkeypatch):
    """Die Texterkennung liefert nichts, der Händler kommt aus dem Titel: hier geht es nur um die Kategorie."""
    from app import ocr, rksv, storage

    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: "")
    monkeypatch.setattr(rksv, "scan", lambda pages: None)
    monkeypatch.setattr(storage, "straighten_page", lambda data: None)


def test_category_learned_from_family(app, family, no_reading):
    """Neue Belege eines Händlers bekommen die Kategorie, die ihm zuletzt jemand von Hand gegeben hat."""
    admin, anna = family
    ocr = app.state.ctx.ocr
    cats = {x["name"]: x["id"] for x in admin.client.get("/api/categories").json()["categories"]}

    def doc(merchant, who=admin, visibility="shared", **fields):
        d = who.upload(visibility, title=merchant, **fields).json()["id"]
        ocr.wait(120)
        got = who.client.get(f"/api/docs/{d}").json()
        assert not [k for k in got["meta"] if k.startswith("category_") and k != "category_id"]  # interne Merker
        return d, (got["category"] or {}).get("name")

    def put(who, d, name, **more):
        assert who.client.patch(f"/api/docs/{d}", json={"category_id": cats[name], **more}).status_code == 200

    first, name = doc("Bäckerei Muster GmbH")
    assert name is None
    put(admin, first, "Lebensmittel")
    assert doc("Bäckerei Muster", anna)[1] == "Lebensmittel"
    # bekannte Kette: eine einzige Korrektur schlägt alle automatisch gesetzten
    bipa = [doc("BIPA")[0] for _ in range(3)]
    put(admin, bipa[0], "Gesundheit")
    newest, name = doc("BIPA")
    assert name == "Gesundheit"
    # die letzte Entscheidung zählt, auch an einem älteren Beleg und bei der Mehrfachauswahl
    put(anna, bipa[1], "Freizeit & Essen")
    assert doc("BIPA")[1] == "Freizeit & Essen"
    admin.client.post("/api/docs/category", json={"ids": bipa[:2], "category_id": cats["Haushalt"]})
    assert doc("BIPA")[1] == "Haushalt"
    # Speichern anderer Felder macht aus der automatischen Kategorie keine Entscheidung
    put(admin, newest, "Gesundheit", notes="Geschenk")
    assert doc("BIPA")[1] == "Haushalt"
    # beim Erfassen gewählt zählt ebenso
    doc("BIPA", category_id=str(cats["Drogerie"]))
    assert doc("BIPA")[1] == "Drogerie"


def test_category_learning_ignores_private_and_deleted(app, family, no_reading):
    admin, anna = family
    ocr = app.state.ctx.ocr
    cats = {x["name"]: x["id"] for x in admin.client.get("/api/categories").json()["categories"]}

    def doc(merchant, who=admin, visibility="shared", category=None):
        d = who.upload(visibility, title=merchant).json()["id"]
        ocr.wait(120)
        if category:
            who.client.patch(f"/api/docs/{d}", json={"category_id": cats[category]})
        return d, (who.client.get(f"/api/docs/{d}").json()["category"] or {}).get("name")

    doc("Notariat Muster", visibility="private", category="Versicherung")
    assert doc("Notariat Muster")[1] is None  # auch nicht beim Besitzer: der Beleg ist „für alle“
    assert doc("Notariat Muster", anna)[1] is None
    # umgekehrt darf ein privater Beleg von den gemeinsamen lernen
    shared, _ = doc("Musikschule Muster", category="Freizeit & Essen")
    assert doc("Musikschule Muster", anna, "private")[1] == "Freizeit & Essen"
    admin.client.delete(f"/api/docs/{shared}")
    assert doc("Musikschule Muster", anna)[1] is None


def test_category_learning_with_older_documents(app, family, no_reading):
    """Belege von vor dem Merker: zählt als Entscheidung, wenn die Kategorie nicht die der Kettenliste ist."""
    import json

    from app import crypto
    from app.routes_docs import _aad

    admin, _ = family
    ctx = app.state.ctx
    cats = {x["name"]: x["id"] for x in admin.client.get("/api/categories").json()["categories"]}
    for day, category in enumerate(("Gesundheit", "Drogerie", "Drogerie"), start=1):
        d = admin.upload("shared", title="BIPA").json()["id"]
        ctx.ocr.wait(120)
        with ctx.db.transaction() as conn:
            row = conn.execute("SELECT wrapped_key FROM documents WHERE id=?", (d,)).fetchone()
            dek = crypto.decrypt(ctx.family_key, row["wrapped_key"], _aad(d, "key"))
            meta = crypto.encrypt(dek, json.dumps({"title": "BIPA", "merchant": "BIPA", "category_id": cats[category]}).encode(), _aad(d, "meta"))
            conn.execute("UPDATE documents SET meta=?, created_at=? WHERE id=?", (meta, f"2026-01-0{day}T10:00:00Z", d))
    d = admin.upload("shared", title="BIPA").json()["id"]
    ctx.ocr.wait(120)
    assert admin.client.get(f"/api/docs/{d}").json()["category"]["name"] == "Gesundheit"


@pytest.mark.parametrize("merchant, category", [
    ("HOFER KG", "Lebensmittel"), ("BILLA AG", "Lebensmittel"), ("BILLA PLUS 1234", "Lebensmittel"), ("Spar Österreich", "Lebensmittel"),
    ("SPAR Markt", "Lebensmittel"), ("dm drogerie markt GmbH", "Drogerie"), ("Müller Drogeriemarkt", "Drogerie"), ("MÜLLER", "Drogerie"),
    ("OMV Tankstelle", "Auto & Mobilität"), ("OBI Bau- und Heimwerkermarkt", "Haushalt"), ("IKEA Austria GmbH", "Wohnen"),
    ("H&M Hennes & Mauritz GesmbH", "Kleidung"), ("A1 Telekom Austria AG", "Energie & Telefon"), ("Hutchison Drei Austria GmbH", "Energie & Telefon"),
    ("SPAR Bank", None), ("Spar- und Kreditbank", None), ("Shell Versicherungsmakler", None), ("A1 Taxi", None), ("Autohaus Müller GmbH", None),
    ("Müller GmbH", None), ("Müller Installationen", None), ("Drei Kronen Gasthof", None), ("Jet2 Reisen", None), ("Interspar Restaurant", None),
    ("", None), (None, None), ("GmbH", None),
])
def test_chain_names_with_legal_form(merchant, category):
    from app import extract

    assert extract.guess_category(merchant, None) == category
