"""Smarte Suche: Händler, Zeitraum und Betrag in einem Feld."""
import time
from datetime import date
from decimal import Decimal

import pytest

from app.smart_search import fold, parse, term_finder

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

    q = parse("63,83 €", TODAY)
    assert q.amount_min == q.amount_max == Decimal("63.83")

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


@pytest.mark.parametrize("today, q, start, end", [
    # ohne Jahr: der zuletzt begonnene Zeitraum; sein Ende darf in der Zukunft liegen
    ("2026-12-22", "1.12. bis 24.12.", "2026-12-01", "2026-12-24"),
    ("2026-12-22", "24.12. bis 6.1.", "2025-12-24", "2026-01-06"),
    ("2027-01-05", "24.12. bis 6.1.", "2026-12-24", "2027-01-06"),
    ("2027-01-05", "1.12. bis 24.12.", "2026-12-01", "2026-12-24"),
    ("2027-01-05", "20.12.", "2026-12-20", "2026-12-20"),
    ("2027-02-10", "Jänner bis März", "2027-01-01", "2027-03-31"),
    ("2027-02-10", "seit Oktober", "2026-10-01", None),
    ("2027-01-05", "bis 20.12.", None, "2026-12-20"),
    ("2026-12-22", "bis 24.12.", None, "2026-12-24"),
    ("2026-12-22", "letztes Jahr Jänner bis März", "2025-01-01", "2025-03-31"),
    ("2026-12-22", "29.2.", "2024-02-29", "2024-02-29"),
    ("2027-01-05", "letztes Monat", "2026-12-01", "2026-12-31"),
    ("2026-05-31", "letzte 3 Monate", "2026-02-28", "2026-05-31"),
    ("2026-12-22", "3.5.84", "1984-05-03", "1984-05-03"),
])
def test_dates_without_year(today, q, start, end):
    p = parse(q, date.fromisoformat(today))
    assert (p.date_from, p.date_to, p.terms) == (start, end, [])


@pytest.mark.parametrize("q", [
    "Vollmilch 3,5% 1l", "Lego ab 6 Jahren", "Windeln ab 5 kg", "Garantie 24 Monate", "ab 18 Uhr", "iPhone 15 Pro", "WD-40", "30.2.", "31.4.2026",
    "Rechnung 2026-0815", "RG 2026/123", "Schuljahr 2025/26", "0664 1234567", "Mai-Tai", "Mainz", "Café Mitte", "19.12", "2.480",
])
def test_other_numbers_stay_text(q):
    p = parse(q, TODAY)
    assert p.terms and not p.smart


def test_labels_say_what_was_understood():
    today = date(2026, 12, 22)
    labels = {"1.12. bis 24.12.": ["01.12.2026 bis 24.12.2026"], "letztes Monat": ["November 2026"], "letzte Woche": ["14.12.2026 bis 20.12.2026"],
              "seit letzter Woche": ["seit 14.12.2026"], "ab 1.000": ["ab 1.000,00 €"], "Dezember 2025": ["Dezember 2025"], "bis März": ["bis März 2026"],
              "gestern Spar": ["„spar“", "Gestern"], "ca. 50 €": ["etwa 50,00 €"], "vor 2025": ["vor 2025"]}
    assert {q: parse(q, today).labels for q in labels} == labels


@pytest.mark.parametrize("term, text, hit", [
    ("spar", "SPAR", True), ("spar", "INTERSPAR", True), ("spar", "www.spar.at", True), ("spar", "SPAR24", True), ("spar", "scan_spar_1.pdf", True),
    ("spar", "gespart", False), ("spar", "Sparen Sie jetzt", False), ("spar", "Sparkasse", False), ("obi", "T-Mobile", False), ("obi", "Tobi", False),
    ("jet", "Jetzt", False), ("a1", "A1Telekom", True), ("a1", "A12", False), ("a1", "FA1", False),
    ("öl", "Olivenöl", True), ("öl", "Wölfe", False), ("versicherung", "Haushaltsversicherungsprämie", True), ("arzt", "Zahnarztpraxis", True),
    ("bücher", "Buecher", True), ("Straße", "STRASSE", True), ("cafe", "Café", True),
    ("Mu\u0308ller", "Müller", True),  # ü aus zwei Zeichen, so schreibt macOS Dateinamen
    ("1.234,50", "1234.50", True), ("12,34", "112,34", False), ("12,34", "12.34", True), ("12,3", "12,34", True), ("12,34", "12,345", False),
])
def test_where_a_word_counts(term, text, hit):
    assert term_finder(term)(fold(text)) is hit


def test_strange_input_is_fast():
    start = time.perf_counter()
    for q in ("1.111." * 60, "Jänner bis " * 100, "9.9.9.9." * 80, "€ 1." * 200, "zwischen " * 60, "1. bis " * 80, " " * 100_000 + "x", "a" * 1_000_000,
              "'", "’ ´", "\x00", "&", "- / +", "ab bis seit", "letzte 999 Jahre", "٣.١٢."):
        for t in parse(q, TODAY).terms:
            term_finder(t)("a1." * 20_000)
    assert time.perf_counter() - start < 3


def test_refund_is_found_by_its_printed_amount():
    q = parse("49,90 €", TODAY)
    assert q.match("2026-10-20", "-49.90") and q.match("2026-10-20", "49.90")
    assert not parse("unter 20 €", TODAY).match("2026-10-20", "-49.90")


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
    doc("2026-03-02", "63,83", "EUROSPAR")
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
