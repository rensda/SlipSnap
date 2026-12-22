"""Belege, die nicht in Summen und Statistiken zählen (z. B. ausgelegtes Geld)."""


def _doc(person, vis, day, amount, title, items=None):
    d = person.upload(vis).json()
    r = person.client.patch(f"/api/docs/{d['id']}", json={"doc_date": day, "amount": amount, "title": title})
    assert r.status_code == 200, r.text
    return d["id"]


def test_uncounted_doc_left_out_of_sums(family):
    admin, anna = family
    _doc(admin, "shared", "2026-03-05", "10,00", "BILLA")
    lent = _doc(admin, "shared", "2026-03-06", "200,00", "MediaMarkt")
    _doc(admin, "shared", "2025-03-02", "20,00", "BILLA")

    r = admin.client.patch(f"/api/docs/{lent}", json={"uncounted": True})
    assert r.status_code == 200 and r.json()["meta"]["uncounted"] is True
    # Andere Änderungen lassen die Markierung stehen
    r = admin.client.patch(f"/api/docs/{lent}", json={"notes": "für Mama ausgelegt"})
    assert r.json()["meta"]["uncounted"] is True

    lst = admin.client.get("/api/docs").json()
    assert lst["summary"] == {"count": 3, "total": "30.00"}  # Dokument bleibt sichtbar, Betrag zählt nicht

    ov = admin.client.get("/api/docs/overview").json()
    assert ov["summary"] == {"count": 3, "total": "30.00"}
    assert ov["uncounted"] == {"count": 1, "total": "200.00"}
    y2026 = next(y for y in ov["years"] if y["year"] == 2026)
    assert y2026["total"] == "10.00" and y2026["months"][0]["total"] == "10.00"
    assert {m["name"]: m["total"] for m in ov["merchants"]}["MediaMarkt"] == "0.00"
    assert ov["owners"][0]["total"] == "30.00"

    t = admin.client.get("/api/docs/trends").json()
    assert (t["summary"]["total"], t["summary"]["prev_total"]) == ("10.00", "20.00")
    assert "MediaMarkt" not in [m["name"] for m in t["merchants"]]

    only = admin.client.get("/api/docs", params={"counted": "no"}).json()["documents"]
    assert [d["id"] for d in only] == [lent]
    assert lent not in [d["id"] for d in admin.client.get("/api/docs", params={"counted": "yes"}).json()["documents"]]

    # Anna sieht den Beleg „für alle“ – auch bei ihr zählt er nicht
    assert anna.client.get("/api/docs/overview").json()["summary"]["total"] == "30.00"

    r = admin.client.patch(f"/api/docs/{lent}", json={"uncounted": False})
    assert admin.client.get("/api/docs").json()["summary"]["total"] == "230.00"


def test_bulk_counted(family):
    admin, anna = family
    a = _doc(admin, "shared", "2026-01-01", "5,00", "A")
    b = _doc(admin, "private", "2026-01-02", "7,00", "B")
    secret = _doc(anna, "private", "2026-01-03", "9,00", "C")

    r = admin.client.post("/api/docs/counted", json={"ids": [a, b], "uncounted": True})
    assert r.status_code == 200 and r.json() == {"updated": 2}
    assert admin.client.get("/api/docs").json()["summary"]["total"] == "0.00"
    assert admin.client.post("/api/docs/counted", json={"ids": [a], "uncounted": True}).json() == {"updated": 0}

    # Fremde private Belege: nicht gefunden, nichts geändert (alles oder nichts)
    r = admin.client.post("/api/docs/counted", json={"ids": [a, secret], "uncounted": False})
    assert r.status_code == 404
    assert admin.client.get(f"/api/docs/{a}").json()["meta"]["uncounted"] is True
    assert anna.client.get(f"/api/docs/{secret}").json()["meta"].get("uncounted") is not True


def test_export_csv_marks_uncounted(family):
    import io
    import zipfile
    admin, _ = family
    d = _doc(admin, "private", "2026-02-02", "12,00", "Ausgelegt")
    admin.client.patch(f"/api/docs/{d}", json={"uncounted": True})
    z = zipfile.ZipFile(io.BytesIO(admin.client.get("/api/docs/export.zip").content))
    csv = z.read("Übersicht.csv").decode("utf-8-sig").splitlines()
    assert csv[0].endswith(";Mitgezählt") and csv[1].endswith(";nein")
