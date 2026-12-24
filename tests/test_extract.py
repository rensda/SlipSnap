import json
import time

import pytest

from app import extract

BILLA = """BILLA AG
Filiale 1234 Wien
UID ATU12345678
Milch 1,29
Brot 2,49
Kaffee 1.234,50
SUMME EUR 1.238,28
BAR 1.300,00
RÜCKGELD 61,72
16.12.2026 14:32 Kassa 3
"""

RECHNUNG = """Max Mustermann Installationen GmbH
Hauptstraße 1, 1010 Wien
Rechnung Nr. 2026-117
Rechnungsdatum: 3. Dezember 2026
Fällig am 17.12.2026
Netto 100,00
USt 20% 20,00
Rechnungsbetrag 120,00 EUR
"""


def test_receipt():
    r = extract.extract(BILLA)
    assert r["merchant"] == "BILLA"
    assert r["amount"] == "1238.28"
    assert r["date"] == "2026-12-16"
    assert r["doc_type"] == "Kassenbon"


def test_invoice():
    r = extract.extract(RECHNUNG)
    assert r["amount"] == "120.00"
    assert r["date"] == "2026-12-03"
    assert r["doc_type"] == "Rechnung"
    assert r["merchant"] == "Max Mustermann Installationen GmbH"


def test_nothing_found():
    r = extract.extract("")
    assert r == {"merchant": None, "date": None, "amount": None, "currency": None, "doc_type": None, "items": []}


def test_amount_fallback_euro():
    assert extract.find_amount("Artikel 3,50 €\nNoch was 12,00 €") == extract.Decimal("12.00")


def test_invalid_dates_ignored():
    assert extract.find_date("Tel 01/23/4567 am 31.02.2026") is None


def test_total_split_over_two_lines_and_card_payment():
    assert extract.find_amount("SUMME EUR\n14,46\nDanke") == extract.Decimal("14.46")
    assert extract.find_amount("Milch\nSUMME EUR\nBankomat 14,46\n12.12.2026") == extract.Decimal("14.46")


def test_merchant_skips_address_lines():
    text = "Erika-Muster-Strasse 2\n5020 Salzburg\nTel. 0662 123456\nBananen 1,99\nSUMME 61,20\n"
    assert extract.find_merchant(text) != "Erika-Muster-Strasse 2"
    assert extract.find_merchant("Hauptstraße 12\n1010 Wien\nCafé Sonne\n") == "Café Sonne"


def test_merchant_from_web_address():
    text = "Erika-Muster-Strasse 2\n5020 Salzburg\nBananen 1,99\nSUMME 61,20\nDanke! www.spar.at\n"
    assert extract.find_merchant(text) == "SPAR"


def test_merchant_logo_ocr_noise_and_house_brands():
    from app.extract import find_merchant

    assert find_merchant("EUROSPARIQ\nErika-Muster-Strasse 2\n1010 Musterau") == "EUROSPAR"
    assert find_merchant("E U R O S P A R\nErika-Muster-Strasse 2") == "EUROSPAR"
    assert find_merchant("EUR0SPAR\nErika-Muster-Strasse 2") == "EUROSPAR"
    # Logo gar nicht gelesen: Eigenmarke verrät die Kette, nie die Adresse
    text = "Erika-Muster-Strasse 2\n1010 Musterau\nTel.: 01234/5678\nSBUDGET COTTA. CHEE.  2,98"
    assert find_merchant(text) == "SPAR"
    assert find_merchant("BILLARD Café Huber\nHauptplatz 3") == "BILLARD Café Huber"


def test_inverted_logo_pass(monkeypatch):
    from PIL import Image

    from app import ocr

    seen = []

    def fake(path, psm):
        seen.append(psm)
        return "|||\n EUROSPAR @\n"
    monkeypatch.setattr(ocr, "_tesseract", fake)
    img = Image.new("L", (100, 300), 255)
    assert ocr._inverted_logo(img, __import__("pathlib").Path(__import__("tempfile").mkdtemp()),
                              "Erika-Muster-Strasse 2\n1010 Musterau") == "EUROSPAR"
    assert ocr._inverted_logo(img, __import__("pathlib").Path("/nonexistent"), "SPAR\nx") is None
    monkeypatch.setattr(ocr, "_tesseract", lambda p, s: "Zufall Text\n")
    assert ocr._inverted_logo(img, __import__("pathlib").Path(__import__("tempfile").mkdtemp()), "Adresse 2") is None


def test_merchant_from_subdomain_and_not_currency_header():
    from app.extract import find_merchant

    text = "EUR\nKassier 123456 Kassa 001\nTANN R.HUFTSTEAK 15,00\nhttps://rksv.spar.at/Beispiel_01"
    assert find_merchant(text) == "SPAR"
    assert find_merchant("EUR\nTischlerei Huber\n") == "Tischlerei Huber"


SPAR = """EUROSPAR
Erika Muster Str 2
UID ATU12345678
Milch Vollmilch 1L 1,49 A
2 x 0,99
Semmel 1,98 A
Bananen
0,812 kg x 1,99 1,62
3 Stk x 0,50 1,50
Joghurt 1,50 B
Rabatt -0,50 A
Pfand 0,25 C
ZWISCHENSUMME 6,34
SUMME EUR 6,34
BAR 10,00
RÜCKGELD 3,87
MwSt 20% 0,80
"""


def test_items():
    items = extract.find_items(SPAR)
    assert [(i["name"], i["qty"], i["price"]) for i in items] == [
        ("Milch Vollmilch 1L", 1, "1.49"), ("Semmel", 2, "1.98"), ("Bananen", 0.812, "1.62"),
        ("Joghurt", 3, "1.50"), ("Rabatt", 1, "-0.50"), ("Pfand", 1, "0.25"),
    ]
    assert sum(extract.Decimal(i["price"]) for i in items) == extract.Decimal("6.34")
    assert [i["name"] for i in extract.find_items(BILLA)] == ["Milch", "Brot", "Kaffee"]
    assert extract.extract(BILLA)["items"][0] == {"name": "Milch", "qty": 1.0, "price": "1.29"}
    assert extract.extract(RECHNUNG)["items"] == []


def test_product_stats():
    from app.routes_docs import _products
    docs = [
        {"created_at": "2026-12-01T00:00:00Z", "meta": {"doc_date": "2026-12-01", "items": [
            {"name": "Milch", "qty": 1, "price": "1.29"}, {"name": "Rabatt", "qty": 1, "price": "-0.50"}]}},
        {"created_at": "2026-12-05T00:00:00Z", "meta": {"doc_date": "2026-12-05", "items": [
            {"name": "milch ", "qty": 2, "price": "2.98"}, {"name": "Brot", "qty": 1, "price": "2.49"}]}},
    ]
    assert _products(docs) == [
        {"name": "Milch", "count": 2, "total": "4.27", "last_price": "1.49"},
        {"name": "Brot", "count": 1, "total": "2.49", "last_price": "2.49"},
    ]


def test_old_price_is_never_an_item():
    text = "SPAR\nPREMIUM WILDLACHS\nalter Preis: 20,25   15,19 B\nPHILADELPHIA 2,49 A\nalter Preis: 2,99\nAlt. Preis 9,98 7,48\nSUMME 25,16"
    items = extract.find_items(text)
    assert [(i["name"], i["price"]) for i in items] == [("PREMIUM WILDLACHS", "15.19"), ("PHILADELPHIA", "2.49")]
    assert not extract.is_item_name("alter Preis: 9,98") and extract.is_item_name("Altbier")



def test_asfinag_always_recognized():
    head = "Autobahnen- und Schnellstraßen-\nFinanzierungs-AG\nA-1030 Wien, Schnirchgasse 17\nUID: ATU 43143200\n"
    assert extract.find_merchant(head + "Kontakt:\nASFINAG Service-Center\nwww.asfinag.at\nRechnung") == "ASFINAG"
    assert extract.find_merchant(head + "Rechnung\nGesamt Brutto: 7,50 €") == "ASFINAG"  # ohne Domain
    assert extract.find_merchant("AUTOBAHNEN- UND SCHNELLSTRASSEN-FINANZIERUNGS-AKTIENGESELLSCHAFT\nRechnung") == "ASFINAG"
    assert extract.guess_category("ASFINAG", "Rechnung") == "Auto & Mobilität"


def test_totals_discounts_payment_are_never_items():
    for name in ["Zwischensumme €", "SUMME EUR", "MwSt 10%", "Bar", "Rückgeld",
                 "Bankomat", "Kreditkarte", "jö Bonus", "Gesamt", "Zu zahlen", "Total EUR", "Gegeben", "€"]:
        assert not extract.is_item_name(name), name
    for name in ["WELLNESS SCHINKEN", "Barilla Spaghetti", "Total Gel", "Bonbons", "Kartoffeln", "Ustersbacher",
                 "S-BUDGET MOZZA-RELLA"]:
        assert extract.is_item_name(name), name
    # Zwischensumme vor den Artikeln (OCR-Reihenfolge) und Rabatt zwischen den Artikeln
    text = "SPAR\nZwischensumme € 68,25\nWELLNESS SCHINKEN 2,49 A\nRabatt € 2,35\nPHILADELPHIA 2,49 A\nSUMME 68,25"
    assert [(i["name"], i["price"]) for i in extract.find_items(text)] == [
        ("WELLNESS SCHINKEN", "2.49"), ("Rabatt €", "-2.35"), ("PHILADELPHIA", "2.49")]
    # gespeicherte Belege: Zwischensumme fällt weg, Rabatt wird negativ und damit kein Produkt
    old = [{"name": "Zwischensumme €", "qty": 1, "price": "68.25"}, {"name": "Rabatt €", "qty": 1, "price": "2.35"},
           {"name": "Milch", "qty": 1, "price": "1.29"}]
    assert extract.clean_items(old) == [{"name": "Rabatt €", "qty": 1, "price": "-2.35"},
                                        {"name": "Milch", "qty": 1, "price": "1.29"}]
    from app.routes_docs import _products
    docs = [{"created_at": "2026-12-01T00:00:00Z", "meta": {"doc_date": "2026-12-01", "items": extract.clean_items(old)}}]
    assert [p["name"] for p in _products(docs)] == ["Milch"]


SALZBURG_AG = """Bei Rückfragen für uns wichtig:
Wir sind für Sie rund um die Uhr
kostenlos erreichbar:
E-Mail:        kundenservice@salzburg-ag.at
Internet:      salzburg-ag.at
Rechnung
1. Dezember 2026
Energie
50 , 00                    20 %
Netzdienstleistung
400 kWh                    40 , 00                20
%
Abgaben
10 , 00                    20 %
Gesamt Strom Preisfix Privat
100 , 00            20 , 00             120 , 00
Gesamtbetrag
100 , 00            20 , 00             120 , 00

Zahlungsbetrag
120 , 00
Den offenen Betrag werden wir zum 15. Dezember 2026 einziehen.
Detailblatt
Teilbetrag                                  30,00
www.salzburg-ag.at/informationsblatt
office@salzburg-ag.at
"""


def test_spaced_digits_and_merchant_from_domain():
    ex = extract.extract(SALZBURG_AG)
    assert ex["amount"] == "120.00"
    assert ex["merchant"] == "Salzburg AG"
    assert extract.find_merchant("kostenlos erreichbar:\\nWir sind für Sie da") is None


def test_old_documents_are_reevaluated(app, admin):
    """Verbesserte Erkennung wird auf gespeicherte Dokumente angewendet; vom Benutzer Geändertes bleibt."""
    import json
    from app import crypto
    from app.routes_docs import _aad, store_document
    ctx = app.state.ctx
    ids = []
    for n in range(2):
        doc_id, dek = store_document(ctx, 1, "shared", ctx.family_key,
                                     [((b"\x89PNG", "image/png", None), "r.png", f"hash{n}")], {})
        ctx.ocr.wait(10)
        old = {"merchant": "kostenlos erreichbar:", "date": "2026-12-01", "amount": "30.00", "currency": "EUR",
               "doc_type": "Rechnung"}
        meta = {"title": old["merchant"], "doc_date": old["date"], "amount": old["amount"], "currency": "EUR",
                "extracted": old}
        if ids:
            meta["amount"] = "99.00"  # vom Benutzer geändert
        with ctx.db.transaction() as conn:
            conn.execute("UPDATE documents SET meta=?, ocr_text=?, ocr_status='done' WHERE id=?",
                         (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")),
                          crypto.encrypt(dek, SALZBURG_AG.encode(), _aad(doc_id, "text")), doc_id))
        ids.append(doc_id)
    admin.client.get("/api/docs")
    ctx.ocr.wait(10)
    docs = {d["id"]: d["meta"] for d in admin.client.get("/api/docs").json()["documents"]}
    assert docs[ids[0]]["amount"] == "120.00" and docs[ids[0]]["title"] == "Salzburg AG"
    assert docs[ids[1]]["amount"] == "99.00" and docs[ids[1]]["extract_version"] == extract.VERSION


def test_total_word_misread_by_ocr():
    from app.extract import find_amount
    from decimal import Decimal

    assert find_amount("1 Lego 24,00\n5 besant 84,00\n20% MwSt 14,00") == Decimal("84.00")
    assert find_amount("Gesant 3,20") == Decimal("3.20")
    assert find_amount("Bankomat\n12,50\nDanke") == Decimal("12.50")
    assert find_amount("Lagerbestand 5,00") is None


def test_merchant_ignores_ocr_noise():
    from app.extract import find_merchant

    assert find_merchant("oo ar |\nx") is None
    assert find_merchant("| TandlB K6 ©\nMusterwaren") == "TandlB KG"
    assert find_merchant("TandlB Kb 5\nMuster") == "TandlB KG"


def test_invoice_recipient_is_not_merchant():
    """Vorwerk-Rechnung: Logo nur als Bild, oben der Empfänger, Firma nur in der Fußzeile."""
    from app.extract import find_merchant

    text = """Rechnung
Rechnungsadresse                                   Rechnungsdatum
                                                   02.11.2026
Max Beispiel
Musterstrasse Nummer 12                            Rechnungsnummer
1010 Musterau                                      INV12345678
Austria
Cookidoo® Konto
max@example.com
Vorwerk Home & Co. KmG | Verenastr. 39 | Postfach 685 | CH-8832 Wollerau | EU276013048"""
    assert find_merchant(text) == "Vorwerk Home & Co. KmG"
    # Benutzername ganz oben (ohne Überschrift) wird übersprungen
    assert find_merchant("Max Beispiel\nMuster Handel GmbH\nWien", ("Max Beispiel",)) == "Muster Handel GmbH"
    assert find_merchant("Max Beispiel\nMuster Handel GmbH\nWien", ("Max",)) == "Muster Handel GmbH"


def cpu_seconds(fn, *args) -> float:
    """Schnellster von höchstens drei Läufen: Ein ausgelasteter Rechner braucht für dasselbe manchmal doppelt so lang,
    quadratische Laufzeit ist dagegen in jedem Lauf zu langsam."""
    best = float("inf")
    for _ in range(3):
        start = time.thread_time()
        fn(*args)
        best = min(best, time.thread_time() - start)
        if best < 1:
            break
    return best


@pytest.mark.parametrize("text", [
    "111 " * 10000, "www." * 10000, "a b " * 10000 + "ab", "a" + "|" * 40000 + "a", "1.1.26 " * 6000,
    "Summe 1,00\n" + "a " * 20000,  # Kassenbon: Suche nach Einzelposten
    "Summe 1,00\n" + ("a " * 249 + "\n") * 5000,  # viele Zeilen statt einer langen
], ids=["Beträge", "Domain", "Buchstaben", "Rahmen", "Datum", "Posten", "Zeilen"])
def test_overlong_text_is_evaluated_quickly(text):
    """pdftotext liefert beliebig lange Zeilen, und ein einzelner Regex-Treffer hält den ganzen Server an."""
    assert cpu_seconds(extract.extract, text) < 1


def filled(*lines: str) -> str:
    """Text in der größten erlaubten Länge, zu gleichen Teilen aus den Zeilen."""
    share = extract.MAX_TEXT // len(lines)
    return "\n".join((line * (share // len(line) + 1))[:share - 1] for line in lines)


@pytest.mark.parametrize("text", [
    "Summe -1,00\n" + filled("-1,00 " * 83 + "\n"), filled("NETTO\n"), filled("netto\ndrei\n"),
    filled("summe 1,11\n", "tip 1,12\n"), filled("1.1.26\n", "rechnungsdatum\n"),
    "Zahlbetrag 0,11\n" + filled("summe 1,11\n", "skonto 3 % 2,22\n"), filled("1.1.26 " * 71 + "\n"),
    "1.1.26\n" + filled("rechnung nr" + " " * 480 + "\n"), filled("brutto" + "." * 490 + "\n"),
], ids=["Minus", "NETTO", "netto und drei", "Trinkgeld", "Rechnungsdatum", "Skonto", "viele Daten", "Rechnung vom", "Brutto"])
def test_repeated_lines_are_evaluated_quickly(text):
    """Je Zeile darf nicht noch einmal der ganze Text durchsucht werden."""
    assert cpu_seconds(extract.extract, text) < 1


def test_ai_text_in_one_line_is_evaluated_quickly():
    from app import ai_vision

    assert cpu_seconds(ai_vision.validate, {"total": "1.00", "text": "Summe " + "-1,00 " * 3300}) < 1


def test_overlong_readings_are_compared_quickly():
    from app import ocr

    assert cpu_seconds(ocr._amount_count, "111\n" * 12000) < 1
    assert cpu_seconds(ocr._vote_date, ["1.1.26 " * 6000] * 2) < 1
    assert cpu_seconds(ocr._complete, "Brot", "Summe 5,00\n" + "1.1.26 " * 6000) < 1


def test_overlong_text_keeps_amount_at_the_edge_and_last_page():
    # breite Tabelle: mit Leerzeichen aufgefüllt, der Betrag steht ganz rechts
    assert extract.extract("Rechnung\nGesamtbetrag" + " " * 3000 + "120,00")["amount"] == "120.00"
    page = "Leistung laut Vertrag 12,00\n" * 20000
    found = extract.extract("Tischlerei Huber GmbH\nRechnung\n" + page + "Gesamtbetrag 120,00 am 01.12.2026")
    assert (found["merchant"], found["amount"], found["date"]) == ("Tischlerei Huber GmbH", "120.00", "2026-12-01")


def test_item_quantity_is_always_a_usable_number():
    text = f"BILLA\nBrot 2,00\nMilch\n{'9' * 400} x 1,00 5,00\nKäse\n0 x 1,00 3,00\nSUMME 10,00"
    items = extract.find_items(text)
    json.dumps(items, allow_nan=False)
    assert items[0]["name"] == "Brot" and all(0 < i["qty"] < 100000 for i in items)
    # schon gespeicherte Belege
    old = [{"name": "Milch", "qty": float(q), "price": "5.00"} for q in ("inf", "nan", "1e9", "2")]
    assert [i["qty"] for i in extract.clean_items(old)] == [1, 1, 1, 2]


def test_impossible_amount_is_not_recognized():
    assert extract.find_amount("Summe 12345678901234,00") is None
    assert extract.find_amount("Summe 1.000.000.000,00") is None
    assert extract.find_amount("Summe 999.999.999,99") == extract.Decimal("999999999.99")
    found = extract.extract("Kassabon Musterfirma GmbH\nSumme 12345678901234,00 EUR")
    assert found["amount"] is None and found["currency"] is None


def test_padding_does_not_push_out_the_middle_pages():
    """Breite Tabelle über viele Seiten: zuerst fallen die Auffüll-Leerzeichen weg, nicht die Seiten in der Mitte."""
    page = ("Position" + " " * 100 + "1\n") * 1000
    text = f"Tischlerei Huber GmbH\n{page}Rechnungsbetrag 120,00 EUR vom 01.12.2026\n{page}"
    assert len(text) > extract.MAX_TEXT
    found = extract.extract(text)
    assert (found["amount"], found["date"]) == ("120.00", "2026-12-01")
