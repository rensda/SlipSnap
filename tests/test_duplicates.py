"""Duplikat-Erkennung: gleiche Datei oder gleicher Beleg (Titel, Datum, Betrag)."""
from conftest import jpeg_bytes


def _up(person, color, visibility="shared"):
    r = person.client.post("/api/docs", data={"visibility": visibility},
                           files=[("files", ("bon.jpg", jpeg_bytes(color), "image/jpeg"))])
    assert r.status_code == 200, r.text
    return r.json()


def _dups(person):
    return {d["id"]: d["duplicates"] for d in person.client.get("/api/docs").json()["documents"]}


def test_same_file_is_flagged(family):
    admin, anna = family
    a = _up(admin, (10, 20, 30))
    assert a["duplicates"] == []
    b = _up(admin, (10, 20, 30))
    assert [x["id"] for x in b["duplicates"]] == [a["id"]]
    assert _dups(admin) == {a["id"]: [b["id"]], b["id"]: [a["id"]]}
    assert [x["id"] for x in admin.client.get(f"/api/docs/{a['id']}").json()["duplicates"]] == [b["id"]]

    # Annas privates Duplikat: Anna sieht den Hinweis, der Admin erfährt nichts davon
    p = _up(anna, (10, 20, 30), "private")
    assert {x["id"] for x in p["duplicates"]} == {a["id"], b["id"]}
    assert _dups(admin) == {a["id"]: [b["id"]], b["id"]: [a["id"]]}


def test_same_receipt_different_photo(admin):
    a = _up(admin, (200, 0, 0))
    b = _up(admin, (0, 200, 0))
    assert _dups(admin) == {a["id"]: [], b["id"]: []}
    for d in (a, b):
        assert admin.client.patch(f"/api/docs/{d['id']}", json={
            "title": "BILLA", "doc_date": "2026-12-01", "amount": "12,30"}).status_code == 200
    admin.client.patch(f"/api/docs/{b['id']}", json={"title": " billa "})
    assert _dups(admin) == {a["id"]: [b["id"]], b["id"]: [a["id"]]}
    admin.client.patch(f"/api/docs/{b['id']}", json={"amount": "12,31"})
    assert _dups(admin) == {a["id"]: [], b["id"]: []}
