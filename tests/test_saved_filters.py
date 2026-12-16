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
