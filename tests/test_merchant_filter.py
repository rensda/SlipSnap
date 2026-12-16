"""Filter nach Händler in Übersicht und Dokumentliste."""


def test_merchant_filter(family):
    admin, anna = family

    def doc(person, vis, day, amount, title):
        d = person.upload(vis).json()
        r = person.client.patch(f"/api/docs/{d['id']}", json={"doc_date": day, "amount": amount, "title": title})
        assert r.status_code == 200, r.text
        return d["id"]

    b1 = doc(admin, "shared", "2026-03-05", "10,00", "BILLA")
    b2 = doc(admin, "shared", "2025-03-02", "20,00", " BILLA ")
    doc(admin, "shared", "2026-03-20", "5,00", "SPAR")
    doc(anna, "private", "2026-03-01", "999,00", "Billa")  # privat von Anna: für den Admin unsichtbar
    b3 = doc(anna, "shared", "2026-01-10", "3,00", "billa")

    ov = admin.client.get("/api/docs/overview").json()
    assert ov["merchants"][0] == {"name": "BILLA", "count": 3, "total": "33.00"}
    assert [m["name"] for m in ov["merchants"]] == ["BILLA", "SPAR"]

    ov = admin.client.get("/api/docs/overview", params={"merchant": "billa"}).json()
    assert ov["summary"] == {"count": 3, "total": "33.00"}
    assert [y["year"] for y in ov["years"]] == [2026, 2025]
    assert len(ov["merchants"]) == 2  # Auswahlliste bleibt vollständig

    anna_id = next(o["id"] for o in ov["owners"] if not o["is_me"])
    ov = admin.client.get("/api/docs/overview", params={"merchant": "BILLA", "owner": anna_id}).json()
    assert ov["summary"] == {"count": 1, "total": "3.00"}

    ids = {d["id"] for d in admin.client.get("/api/docs", params={"merchant": "Billa"}).json()["documents"]}
    assert ids == {b1, b2, b3}
    assert admin.client.get("/api/docs", params={"merchant": "Hofer"}).json()["documents"] == []

    # Anna sieht ihren privaten Beleg mit
    assert anna.client.get("/api/docs/overview", params={"merchant": "BILLA"}).json()["summary"]["count"] == 4
