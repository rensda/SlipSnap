"""Smarte Suche auf Englisch: dieselben Angaben wie auf Deutsch, englische Beschriftung, deutsche Suchen bleiben, wie sie sind."""
import csv
import io
import time
import zipfile
from datetime import date
from decimal import Decimal

import pytest

from app import english
from app.smart_search import parse

TODAY = date(2026, 12, 22)  # Dienstag
SAID = "terms months years date_from date_to amount_min amount_max".split()


def found(q: str, lang: str = "de") -> dict:
    """Was verstanden wurde, ohne leere Angaben"""
    p = parse(q, TODAY, lang)
    return {k: v for k in SAID if (v := getattr(p, k)) not in (None, [], set())}


def day(a: str | None, b: str | None = None) -> dict:
    return {k: v for k, v in (("date_from", a), ("date_to", b)) if v}


def eur(lo: str | None, hi: str | None = None) -> dict:
    return {k: Decimal(v) for k, v in (("amount_min", lo), ("amount_max", hi)) if v}


# Unverwechselbares gilt auch in der deutschen App: ein Favorit merkt sich die Sprache nicht
ALWAYS = {
    # Monate und Jahre
    "december": {"months": {12}}, "January": {"months": {1}}, "in december 2025": {"months": {12}, "years": {2025}}, "oct 2026": {"months": {10}, "years": {2026}},
    "may 2026": {"months": {5}, "years": {2026}}, "March, 2026": {"months": {3}, "years": {2026}}, "december last year": {"months": {12}, "years": {2025}},
    "end of november": {"months": {11}}, "october and november": {"months": {10, 11}},
    "this year": {"years": {2026}}, "last year": {"years": {2025}}, "the year before last": {"years": {2024}},
    # rund um heute
    "today": day("2026-12-22", "2026-12-22"), "yesterday": day("2026-12-21", "2026-12-21"), "the day before yesterday": day("2026-12-20", "2026-12-20"),
    "this week": day("2026-12-21", "2026-12-27"), "last week": day("2026-12-14", "2026-12-20"), "last month": day("2026-11-01", "2026-11-30"),
    "last 3 months": day("2026-09-22", "2026-12-22"), "in the past two weeks": day("2026-12-09", "2026-12-22"), "last 30 days": day("2026-11-23", "2026-12-22"),
    # Tage
    "5 december 2026": day("2026-12-05", "2026-12-05"), "December 5": day("2026-12-05", "2026-12-05"), "dec 5, 2025": day("2025-12-05", "2025-12-05"),
    "5th of december": day("2026-12-05", "2026-12-05"), "on the 1st of April 2026": day("2026-04-01", "2026-04-01"), "april 5, 2026": day("2026-04-05", "2026-04-05"),
    "december 25": day("2025-12-25", "2025-12-25"), "march 5": day("2026-03-05", "2026-03-05"),
    # Zeiträume
    "from 1 to 5 december": day("2026-12-01", "2026-12-05"), "between 1 and 5 december": day("2026-12-01", "2026-12-05"), "Dec 1-5, 2025": day("2025-12-01", "2025-12-05"),
    "from the 1st to the 5th of december": day("2026-12-01", "2026-12-05"), "1st-5th Dec": day("2026-12-01", "2026-12-05"), "december 20 to january 5": day("2026-12-20", "2027-01-05"),
    "from december 24 to jan 6": day("2025-12-24", "2026-01-06"), "january to march 2026": day("2026-01-01", "2026-03-31"), "jan-mar 2026": day("2026-01-01", "2026-03-31"),
    "2025 to 2026": day("2025-01-01", "2026-12-31"), "from 2026-12-01 to 2026-12-05": day("2026-12-01", "2026-12-05"),
    "since march 2026": day("2026-03-01"), "since may": day("2026-05-01"), "since last month": day("2026-11-01"), "from 2025": {"years": {2025}}, "from 2025 on": day("2025-01-01"), "from last month": day("2026-11-01", "2026-11-30"),
    "since the beginning of december": day("2026-12-01"), "since 2026-12-05": day("2026-12-05"), "after 24 december 2025": day("2025-12-25"),
    "before 24 december": day(None, "2026-12-23"), "until december 24": day(None, "2026-12-24"), "before 2025": day(None, "2024-12-31"),
    # Beträge
    "over 50": eur("50"), "above €50": eur("50"), "more than 1,000": eur("1000"), "at least 1,234.50 euros": eur("1234.50"), "from 100": eur("100"),
    "under 50": eur(None, "50"), "below 12.50": eur(None, "12.50"), "less than €1,000": eur(None, "1000"), "at most 50": eur(None, "50"), "up to 50 euros": eur(None, "50"),
    "no more than 50": eur(None, "50"), "about 50": eur("45", "55"), "around €50": eur("45", "55"), "€50": eur("50", "50"), "50 euros": eur("50", "50"),
    "€1,234.50": eur("1234.50", "1234.50"), "between 20 and 50": eur("20", "50"), "between €1,000 and €2,000": eur("1000", "2000"), "from 5.10 to 7.12": eur("5.10", "7.12"),
    "€20 to €50": eur("20", "50"), "up to 2,000": eur(None, "2000"), "up to 2000": eur(None, "2000"), "december 20 €": {"months": {12}} | eur("20", "20"),
    "€50 or more": eur("50"), "50 euros and up": eur("50"), "€50+": eur("50"), "€20 or less": eur(None, "20"), "over €20 and under €50": eur("20", "50"),
    "not more than €20": eur(None, "20"), "not less than €20": eur("20"), "cheaper than 20 euros": eur(None, "20"), "maximum €20": eur(None, "20"),
    "approx. €50": eur("45", "55"), "exactly €12.34": eur("12.34", "12.34"),
    "between 20-50 euros": eur("20", "50"),
    # der Betrag ist die Zahl hinter dem €
    "december 2025 €50": {"months": {12}, "years": {2025}} | eur("50", "50"), "december 5, 2025 €62.10": day("2025-12-05", "2025-12-05") | eur("62.10", "62.10"),
    "iPhone 15 €999": {"terms": ["iphone", "15"]} | eur("999", "999"),
    # noch mehr Zeiträume
    "last december": {"months": {12}, "years": {2025}}, "last may": {"months": {5}, "years": {2026}}, "this december": {"months": {12}, "years": {2026}},
    "january through march 2026": day("2026-01-01", "2026-03-31"), "in the past week": day("2026-12-16", "2026-12-22"), "year 2025": {"years": {2025}},
    "early december": {"months": {12}}, "mid june 2026": {"months": {6}, "years": {2026}}, "Friday, 18 December 2026": day("2026-12-18", "2026-12-18"),
    "black friday 2025": {"terms": ["black", "friday"], "years": {2025}},
    # alles zusammen
    "Spar december over 50": {"terms": ["spar"], "months": {12}} | eur("50"), "billa last month": {"terms": ["billa"]} | day("2026-11-01", "2026-11-30"),
    "H & M since march 2026 under €100": {"terms": ["h&m"]} | day("2026-03-01") | eur(None, "100"),
    "the body shop over 50": {"terms": ["the", "body", "shop"]} | eur("50"),
}
# Das sind auf Deutsch Namen, Wortanfänge oder etwas anderes
ONLY_ENGLISH = {
    "may": {"months": {5}}, "march": {"months": {3}}, "dec": {"months": {12}}, "april 25": day("2026-04-25", "2026-04-25"), "nov 5 2026": day("2026-11-05", "2026-11-05"),
    "till december 24": day(None, "2026-12-24"), "since 5/12/2026": day("2026-12-05"),
    "on 5.12.2026": day("2026-12-05", "2026-12-05"), "20 to 50": eur("20", "50"), "€1,000": eur("1000", "1000"),
    "last month’s receipts": day("2026-11-01", "2026-11-30"),
    "all my invoices from A1": {"terms": ["invoice", "a1"]}, "all documents": {}, "the receipts of december": {"months": {12}}, "all receipts from A1": {"terms": ["a1"]}, "Anna’s invoices": {"terms": ["anna", "invoice"]},
    "contracts and warranties": {"terms": ["contract", "warranty"]},
    # ganze Sätze
    "show me all invoices": {"terms": ["invoice"]}, "What did I spend at Spar in December?": {"terms": ["spar"], "months": {12}},
    "how much did we spend at Billa last month": {"terms": ["billa"]} | day("2026-11-01", "2026-11-30"),
    "can you show me the receipts from Lidl please": {"terms": ["lidl"]}, "find my insurance documents": {"terms": ["insurance"]},
    # Tag zuerst wie in der App; 12/25 ist der Dezember 2025
    "5/12": day("2026-12-05", "2026-12-05"), "24/12/25": day("2025-12-24", "2025-12-24"), "1/12 to 15/12": day("2026-12-01", "2026-12-15"), "last november": {"months": {11}, "years": {2026}},
    "€20-50": eur("20", "50"), "€1,000-2,000": eur("1000", "2000"), "€100-200 December": {"months": {12}} | eur("100", "200"),
}


@pytest.mark.parametrize("q", ALWAYS)
def test_english_query(q):
    expected = {k: [w for w in v if w != "the"] if k == "terms" else v for k, v in ALWAYS[q].items()}  # „the“ zählt nur auf Deutsch
    assert found(q) == ALWAYS[q]
    assert found(q, "en") == expected


@pytest.mark.parametrize("q", ONLY_ENGLISH)
def test_ambiguous_only_in_english_app(q):
    assert found(q, "en") == ONLY_ENGLISH[q] != found(q)


@pytest.mark.parametrize("q", [
    "Under Armour", "The Body Shop", "Coffee To Go", "From Austria", "Karl May", "Karl-May-Spiele", "Market", "Marc O'Polo", "Mark", "Juno", "Aprilia",
    "Sun Express", "Decathlon", "Dec", "Mayer", "Marchfeld", "Till", "On Running", "Last Minute", "This is it", "About You", "After Eight", "USA Today",
    "Pull-Over 50", "Make Up", "Octenisept", "Mar", "All documents", "9 to 5", "over 18 years", "under 3.5%", "at least 5 kg", "1,599 €", "Today’s",
])
def test_names_stay_text_in_german_app(q):
    p = parse(q, TODAY)
    assert not p.smart and " ".join(p.terms) == q.lower().strip(" €")


@pytest.mark.parametrize("q, expected", {
    "Karl May 2026": {"terms": ["karl", "may"], "years": {2026}}, "August Storck": {"terms": ["storck"], "months": {8}}, "April 25": {"months": {4}, "years": {2025}},
    "Till Mai 2026": {"terms": ["till"], "months": {5}, "years": {2026}}, "On 5. April 2026": {"terms": ["on"]} | day("2026-04-05", "2026-04-05"),
    "Under Armour über 50 €": {"terms": ["under", "armour"]} | eur("50"), "To Go unter 5 €": {"terms": ["to", "go"]} | eur(None, "5"),
    "Dr. May 5. Mai 2026": {"terms": ["dr", "may"]} | day("2026-05-05", "2026-05-05"), "2026-12-05 May": {"terms": ["may"]} | day("2026-12-05", "2026-12-05"),
    "from 2026-0815": {"terms": ["from", "2026-0815"]}, "Best of 2025": {"terms": ["best", "of"], "years": {2025}}, "nov 25, 2000 €": {"months": {11}, "years": {2025}} | eur("2000", "2000"),
    # Namen vor einem Jahr oder Tag: die March, das Meer, der OCT-Scan beim Augenarzt
    "An der March 2025": {"terms": ["an", "march"], "years": {2025}}, "An der March 12": {"terms": ["an", "march", "12"]},
    "Lloret de Mar 2025": {"terms": ["lloret", "de", "mar"], "years": {2025}}, "Augenarzt OCT 2025": {"terms": ["augenarzt", "oct"], "years": {2025}},
    "Friseur May 25,- €": {"terms": ["friseur", "may"]} | eur("25", "25"), "Friseur May 10 bis 20 €": {"terms": ["friseur", "may"]} | eur("10", "20"),
    "October 20,- €": {"months": {10}} | eur("20", "20"), "Billa May 5th": {"terms": ["billa"]} | day("2026-05-05", "2026-05-05"),
    "Under 18 Karte": {"terms": ["under", "18", "karte"]}, "Fit over 50 Kurs": {"terms": ["fit", "over", "50", "kurs"]},
    "Game Over 2025": {"terms": ["game", "over"], "years": {2025}}, "Pull Over 50 €": {"terms": ["pull", "over"]} | eur("50", "50"),
}.items())
def test_german_queries_with_english_words(q, expected):
    assert found(q) == expected


@pytest.mark.parametrize("lang", ["de", "en"])
def test_glued_words_stay_as_typed(lang):
    assert found("Angern/March 2025", lang) == {"terms": ["angern/march"], "years": {2025}}
    assert found("July/August 2025", lang) == found("July, August 2025", lang) == {"months": {7, 8}, "years": {2025}}
    for q in ("INV/2025/December/0042", "05/December/2025", "www.today.at"):
        assert found(q, lang) == {"terms": [q.lower()]}


def test_english_labels():
    labels = {
        "5 december 2026": ["5 Dec 2026"], "december 2026": ["December 2026"], "march": ["March"], "2025": ["2025"], "last month": ["November 2026"],
        "last week": ["14 Dec 2026 to 20 Dec 2026"], "from 1 to 5 december": ["1 Dec 2026 to 5 Dec 2026"], "january to march 2026": ["January 2026 to March 2026"],
        "€1,234.50": ["€1,234.50"], "between 20 and 50": ["€20.00 to €50.00"], "over 50": ["from €50.00"], "under 50": ["up to €50.00"], "about 50": ["about €50.00"],
        "since march 2026": ["since March 2026"], "from 2025": ["2025"], "from 2025 on": ["since 2025"], "before 5 december": ["before 5 Dec 2026"], "after 2024": ["after 2024"],
        "until 24 december": ["until 24 Dec 2026"], "last 3 months": ["Last 3 months"], "past two weeks": ["Last 2 weeks"], "today": ["Today"], "yesterday": ["Yesterday"],
        "Spar Dezember über 50 €": ["“spar”", "from €50.00", "December"],  # ein deutscher Favorit in der englischen App
    }
    assert {q: parse(q, TODAY, "en").labels for q in labels} == labels
    assert parse("spar december over €50", TODAY).labels == ["„spar“", "ab 50,00 €", "Dezember"]


@pytest.mark.parametrize("lang", ["de", "en"])
def test_strange_input_is_fast(lang):
    start = time.thread_time()
    for q in ("dec " * 75, "may to " * 45, "dec 1-5 " * 40, "between 1 and " * 25, "from 1 to 5 december " * 15, "1,000," * 50, "over €1,000 " * 25, "the last " * 35,
              "2026-12-05 to " * 22, "jan–" * 75, "on the 5th " * 28, "last 999 years", "february 30", "€", "from to", "over", "٣ may"):
        parse(q, TODAY, lang)
    assert time.thread_time() - start < 1


def test_names_come_from_the_app():
    assert english.name("Lebensmittel") == "Groceries" and english.name("Lebensmittel", "de") == "Lebensmittel"
    assert english.name("Urlaub") == "Urlaub" and english.name(None) == ""


def test_search_and_export_in_english(admin):
    cats = {c["name"]: c["id"] for c in admin.client.get("/api/categories").json()["categories"]}
    for visibility, title, amount, category, kind in (("shared", "BILLA", "72,10", "Lebensmittel", "Kassenbon"),
                                                      ("private", "", "1234,50", "Gesundheit", "Rechnung")):
        d = admin.upload(visibility, doc_date="2025-12-05", category_id=str(cats[category])).json()
        body = {"title": title, "amount": amount, "doc_type": kind, "merchant": title}
        assert admin.client.patch(f"/api/docs/{d['id']}", json=body).status_code == 200

    def amounts(q, **params):
        r = admin.client.get("/api/docs", params={"q": q, **params}).json()
        return sorted(d["meta"]["amount"] for d in r["documents"]), (r["query"] or {}).get("labels")
    assert amounts("groceries", lang="en") == (["72.10"], None) and amounts("groceries") == ([], None)
    assert amounts("health", lang="en")[0] == amounts("invoices", lang="en")[0] == amounts("Gesundheit", lang="en")[0] == ["1234.50"]
    assert amounts("receipts december 2025 over €1,000", lang="en") == (["1234.50"], ["from €1,000.00", "December 2025"])
    assert amounts("grocery", lang="en")[0] == ["72.10"] and amounts("bills", lang="en")[0] == ["1234.50"]
    assert amounts("december 2025 over €1,000") == (["1234.50"], ["ab 1.000,00 €", "Dezember 2025"])
    assert admin.client.get("/api/docs", params={"lang": "fr"}).status_code == 422

    def export(**params):
        r = admin.client.get("/api/docs/export.zip", params=params)
        z = zipfile.ZipFile(io.BytesIO(r.content))
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        rows = list(csv.reader(io.StringIO(z.read(name).decode("utf-8-sig")), delimiter=";"))
        return r.headers["content-disposition"], name, rows[0], sorted(rows[1:])
    head, name, columns, rows = export(lang="en")
    assert "SlipSnap-all.zip" in head and name == "Overview.csv"
    assert columns == ["File", "Date", "Title", "Merchant", "Type", "Category", "Amount", "Currency", "Tags", "Visibility", "Owner", "Notes", "Counted"]
    assert rows == [
        ["2025-12-05 BILLA.pdf", "2025-12-05", "BILLA", "BILLA", "Receipt", "Groceries", "72,10", "EUR", "", "everyone", "Rene", "", "yes"],
        ["2025-12-05 Invoice.pdf", "2025-12-05", "", "", "Invoice", "Health", "1234,50", "EUR", "", "only me", "Rene", "", "yes"]]
    head, name, columns, rows = export()
    assert "SlipSnap-alle.zip" in head and name == "Übersicht.csv" and columns[:2] == ["Datei", "Datum"] and columns[-1] == "Mitgezählt"
    assert rows[1] == ["2025-12-05 Rechnung.pdf", "2025-12-05", "", "", "Rechnung", "Gesundheit", "1234,50", "EUR", "", "nur für mich", "Rene", "", "ja"]
    for params, name in (({"lang": "en"}, "Invoice"), ({}, "Rechnung")):
        assert f"{name}.pdf" in admin.client.get(f"/api/docs/{d['id']}/export.pdf", params=params).headers["content-disposition"]
