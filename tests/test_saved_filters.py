"""Gespeicherte Filter („Favoriten“)."""


def test_saved_filters(app, family):
    admin, anna = family
    r = admin.client.post("/api/filters", json={"name": " Steuer 2026 ", "params": "year=2026&tag=Steuer&evil=1&q="})
    assert r.status_code == 200, r.text
    fav = r.json()
    assert fav["name"] == "Steuer 2026" and fav["params"] == "year=2026&tag=Steuer"
    assert admin.client.post("/api/filters", json={"name": "Leer", "params": "q=&evil=1"}).status_code == 422
    assert admin.client.post("/api/filters", json={"name": " ", "params": "q=x"}).status_code == 422

    assert admin.client.get("/api/filters").json()["filters"] == [fav]
    assert anna.client.get("/api/filters").json()["filters"] == []  # nur eigene
    assert anna.client.delete(f"/api/filters/{fav['id']}").status_code == 404

    # verschlüsselt gespeichert
    with app.state.ctx.db.connect() as conn:
        raw = conn.execute("SELECT data FROM saved_filters").fetchone()["data"]
    assert b"Steuer" not in raw

    assert admin.client.delete(f"/api/filters/{fav['id']}").status_code == 200
    assert admin.client.get("/api/filters").json()["filters"] == []


def test_filter_keeps_merchant_and_counted(admin):
    c = admin.client
    for merchant, amount, uncounted in (("Hofer", "10", False), ("PAY*Shop & Co", "20", False), ("IKEA", "300", True)):
        d = admin.upload("shared").json()["id"]
        c.patch(f"/api/docs/{d}", json={"merchant": merchant, "amount": amount, "doc_date": "2026-05-01", "uncounted": uncounted})
    # so schreibt der Browser die Filter (URLSearchParams); gleich gespeichert erkennt er den aktiven Favoriten wieder
    for params in ("year=2026&merchant=Hofer", "merchant=PAY*Shop+%26+Co", "counted=no"):
        r = c.post("/api/filters", json={"name": "F", "params": params})
        assert r.status_code == 200, r.text
        assert r.json()["params"] == params
        assert c.get(f"/api/docs?{params}").json()["summary"]["count"] == 1


def test_new_category_does_not_inherit_documents(admin):
    c = admin.client
    old = c.post("/api/categories", json={"name": "Hund"}).json()["id"]
    doc = admin.upload("shared", category_id=str(old)).json()["id"]
    fav = c.post("/api/filters", json={"name": "Hund", "params": f"category={old}"}).json()
    c.delete(f"/api/categories/{old}")
    assert c.post("/api/categories", json={"name": "Schule"}).json()["id"] != old
    assert c.get(f"/api/docs/{doc}").json()["category"] is None
    assert c.get(f"/api/docs?{fav['params']}").json()["documents"] == []
