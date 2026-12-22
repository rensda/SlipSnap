"""Smarte Suche: Händler, Zeitraum und Betrag in einem Feld."""
import time
from datetime import date
from decimal import Decimal

from app.smart_search import parse

TODAY = date(2026, 12, 16)


def test_parse_examples():
    q = parse("Spar Dezember über 50 €", TODAY)
    assert q.terms == ["spar"] and q.months == {12} and q.amount_min == Decimal("50") and q.amount_max is None
    assert q.labels == ["„spar“", "ab 50,00 €", "Dezember"]

    q = parse("BILLA letzten Monat", TODAY)
    assert q.terms == ["billa"] and (q.date_from, q.date_to) == ("2026-11-01", "2026-11-30")
    q = parse("billa letzten monat", date(2026, 1, 10))
    assert (q.date_from, q.date_to) == ("2025-12-01", "2025-12-31")

    q = parse("Arzt 2025 unter 100", TODAY)
    assert q.terms == ["arzt"] and q.years == {2025} and q.amount_max == Decimal("100")

    q = parse("zwischen 20 und 10,50 €", TODAY)
    assert (q.amount_min, q.amount_max) == (Decimal("10.50"), Decimal("20")) and q.terms == []

    q = parse("10-20 €", TODAY)
    assert (q.amount_min, q.amount_max) == (Decimal("10"), Decimal("20"))

    q = parse("61,20 €", TODAY)
    assert q.amount_min == q.amount_max == Decimal("61.20")

    q = parse("Tankstelle im März 2026", TODAY)
    assert q.terms == ["tankstelle"] and q.months == {3} and q.years == {2026}

    q = parse("heuer", TODAY)
    assert q.years == {2026}
    q = parse("vorjahr", TODAY)
    assert q.years == {2025}
    q = parse("seit 2024", TODAY)
    assert q.date_from == "2024-01-01" and q.years == set()
    q = parse("am 3.5.2026", TODAY)
    assert (q.date_from, q.date_to) == ("2026-05-03", "2026-05-03")
    q = parse("heute", TODAY)
    assert q.date_from == q.date_to == "2026-12-16"
    q = parse("diese woche", TODAY)
    assert (q.date_from, q.date_to) == ("2026-12-14", "2026-12-20")


def test_parse_plain_text_unchanged():
    q = parse("Rechnung 4711 Versicherung", TODAY)
    assert q.terms == ["rechnung", "4711", "versicherung"] and not q.smart and q.labels == []
    assert parse("Mainz", TODAY).terms == ["mainz"]  # „mai“ nur als ganzes Wort
    assert parse("dez.", TODAY).months == {12}


def test_overlong_query_is_parsed_quickly():
    start = time.thread_time()
    q = parse("spar über 50 € " + "dez " * 15000, TODAY)
    assert time.thread_time() - start < 1
    assert q.terms[0] == "spar" and q.amount_min == Decimal("50") and q.months == {12}


def test_smart_search_api(family):
    admin, _ = family

    def doc(day, amount, title):
        d = admin.upload("shared").json()
        admin.client.patch(f"/api/docs/{d['id']}", json={"doc_date": day, "amount": amount, "title": title})

    doc("2025-12-05", "72,10", "EUROSPAR")
    doc("2025-12-20", "18,40", "SPAR")
    doc("2026-03-02", "61,20", "EUROSPAR")
    doc("2025-12-11", "99,00", "BILLA")

    def titles(q):
        r = admin.client.get("/api/docs", params={"q": q}).json()
        return sorted(d["meta"]["title"] for d in r["documents"]), r.get("query")

    t, info = titles("Spar Dezember über 50 €")
    assert t == ["EUROSPAR"] and info["labels"] == ["„spar“", "ab 50,00 €", "Dezember"]
    assert titles("spar")[0] == ["EUROSPAR", "EUROSPAR", "SPAR"]
    assert titles("spar")[1] is None
    assert titles("unter 20 €")[0] == ["SPAR"]
    assert titles("2026")[0] == ["EUROSPAR"]
    assert titles("dezember 2025 billa")[0] == ["BILLA"]
