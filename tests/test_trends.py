"""Ausgaben-Trends mit Vorjahresvergleich."""
from datetime import date

import pytest

from app import routes_docs


@pytest.fixture
def heute(monkeypatch):
    def set_today(y, m, d):
        class Day(date):
            @classmethod
            def today(cls):
                return cls(y, m, d)
        monkeypatch.setattr(routes_docs, "date", Day)
    return set_today


def _add(person, merchant, amount, day, **meta):
    i = person.upload("shared").json()["id"]
    r = person.client.patch(f"/api/docs/{i}", json={"title": merchant, "merchant": merchant, "amount": amount, "doc_date": day, **meta})
    assert r.status_code == 200, r.text


def test_trends(family, heute):
    admin, anna = family
    heute(2026, 12, 22)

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
    assert t["summary"] == {"total": "25.50", "prev_total": "20.00", "prev_same": "20.00", "change": 28}
    assert t["months"][2] == {"month": 3, "total": "15.00", "prev_total": "20.00"}
    assert t["months"][0]["total"] == "3.00" and t["months"][11]["total"] == "7.50"
    assert t["merchants"][0] == {"name": "BILLA", "total": "13.00", "change": -35}
    assert "Geheim" not in [m["name"] for m in t["merchants"]]

    t = admin.client.get("/api/docs/trends", params={"year": 2025}).json()
    assert t["summary"] == {"total": "20.00", "prev_total": "0.00", "prev_same": "0.00", "change": "neu"}

    anna_id = next(o["id"] for o in admin.client.get("/api/docs/overview").json()["owners"] if not o["is_me"])
    t = admin.client.get("/api/docs/trends", params={"owner": anna_id}).json()
    assert t["summary"]["total"] == "3.00"  # nur Annas Belege „für alle“
    assert anna.client.get("/api/docs/trends").json()["summary"]["total"] == "1017.00"


def test_running_year_is_compared_up_to_the_same_day(admin, heute):
    for m, a, d in (("BILLA", "160", "2026-01-05"), ("Billa", "340", "2026-01-20"), ("billa  ", "500", "2026-06-15"), ("Spar", "80", "2026-12-20"),
                    ("BILLA", "100", "2027-01-08"), ("Billa", "70", "2027-01-09"), ("Spar", "30", "2027-01-02"), ("Neuladen", "4", "2027-01-03")):
        _add(admin, m, a, d)
    get = lambda **q: admin.client.get("/api/docs/trends", params=q).json()  # noqa: E731
    heute(2027, 1, 10)
    t = get()
    assert t["year"] == 2027 and t["until"] == "2026-01-10"
    assert t["summary"] == {"total": "204.00", "prev_total": "1080.00", "prev_same": "160.00", "change": 28}
    # Schreibweisen zusammen wie in der Übersicht; Spar gab es im Vorjahr, aber nicht bis 10. Jänner: weder Prozent noch „neu“
    assert t["merchants"] == [{"name": "Billa", "total": "170.00", "change": 6}, {"name": "Spar", "total": "30.00", "change": None},
                              {"name": "Neuladen", "total": "4.00", "change": "neu"}]
    assert t["merchants"][0]["name"] == admin.client.get("/api/docs/overview").json()["merchants"][0]["name"]
    assert t["categories"][0]["change"] == 28
    # abgeschlossenes Jahr: ganz gegen ganz
    t = get(year=2026)
    assert t["until"] is None and t["summary"]["prev_same"] == t["summary"]["prev_total"]
    # ein Tippfehler im Datum öffnet die Trends nicht in der Zukunft; auswählbar bleibt das Jahr
    _add(admin, "Tippfehler", "1", "2031-03-01")
    t = get()
    assert t["year"] == 2027 and t["years"] == [2031, 2027, 2026]
    heute(2024, 5, 1)
    assert get()["year"] == 2024
    heute(2028, 2, 29)  # im Vorjahr gibt es diesen Tag nicht
    assert get(year=2028)["until"] == "2027-02-28"


def test_trends_with_refunds(admin, heute):
    heute(2026, 12, 22)
    for m, a, d in (("Zalando", "50", "2026-03-01"), ("Zalando", "-80", "2026-04-01"), ("Zalando", "100", "2025-03-01"),
                    ("Finanzamt", "-900", "2025-05-01"), ("Finanzamt", "20", "2026-05-01"),
                    ("Baumarkt", "40", "2025-02-01"), ("Baumarkt", "-40", "2025-03-01"), ("Baumarkt", "10", "2026-03-01")):
        _add(admin, m, a, d)
    t = admin.client.get("/api/docs/trends").json()
    # ein Vergleich in Prozent mit einer Gutschrift oder mit null sagt nichts
    assert t["merchants"] == [{"name": "Finanzamt", "total": "20.00", "change": None}, {"name": "Baumarkt", "total": "10.00", "change": None},
                              {"name": "Zalando", "total": "-30.00", "change": None}]
    assert t["summary"] == {"total": "0.00", "prev_total": "-800.00", "prev_same": "-800.00", "change": None}
    assert t["months"][3] == {"month": 4, "total": "-80.00", "prev_total": "0.00"}
    ov = admin.client.get("/api/docs/overview").json()
    assert ov["summary"]["total"] == "-800.00" and {m["name"]: m["total"] for m in ov["merchants"]}["Baumarkt"] == "10.00"
