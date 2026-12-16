"""Ausgaben-Trends mit Vorjahresvergleich."""


def test_trends(family):
    admin, anna = family

    def doc(person, vis, day, amount, title):
        d = person.upload(vis).json()
        r = person.client.patch(f"/api/docs/{d['id']}", json={"doc_date": day, "amount": amount, "title": title})
        assert r.status_code == 200, r.text

    doc(admin, "shared", "2026-03-05", "10,00", "BILLA")
    doc(admin, "shared", "2026-03-20", "5,00", "SPAR")
    doc(admin, "shared", "2025-03-02", "20,00", "BILLA")
    doc(admin, "private", "2026-12-01", "7,50", "dm")
    doc(anna, "private", "2026-03-01", "999,00", "Geheim")  # darf beim Admin nicht auftauchen
    doc(anna, "shared", "2026-01-10", "3,00", "BILLA")

    t = admin.client.get("/api/docs/trends").json()
    assert t["year"] == 2026 and t["years"] == [2026, 2025]
    assert t["summary"] == {"total": "25.50", "prev_total": "20.00"}
    assert t["months"][2] == {"month": 3, "total": "15.00", "prev_total": "20.00"}
    assert t["months"][0]["total"] == "3.00" and t["months"][11]["total"] == "7.50"
    assert t["merchants"][0] == {"name": "BILLA", "total": "13.00", "prev_total": "20.00"}
    assert "Geheim" not in [m["name"] for m in t["merchants"]]

    t = admin.client.get("/api/docs/trends", params={"year": 2025}).json()
    assert t["summary"] == {"total": "20.00", "prev_total": "0.00"}

    anna_id = next(o["id"] for o in admin.client.get("/api/docs/overview").json()["owners"] if not o["is_me"])
    t = admin.client.get("/api/docs/trends", params={"owner": anna_id}).json()
    assert t["summary"]["total"] == "3.00"  # nur Annas Belege „für alle“
    assert anna.client.get("/api/docs/trends").json()["summary"]["total"] == "1017.00"
