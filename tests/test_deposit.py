"""Pfandbons (Leergutbons): sicher erkannt, und ihr Betrag zählt immer als Minus. Alle Bons sind erfunden."""
import json
import time

import pytest

from app import ai_vision, crypto, extract, ocr, rksv
from app.db import Database
from app.routes_docs import _aad, store_document
from conftest import jpeg_bytes

SLIP = """EUROSPAR
Musterweg 2
5000 Musterort
Leergutbon
EUROSPAR
Bon 0815
€ 12,60
[91]1234567890123456789012
Flaschenteil
20x 0,20 Fl.Bier 4,00
10x 0,20 Fl.Bier 2,00
2x 0,30 Fl.Saft 0,60
--------------------------
32 6,60
Kisten
1x 3.00 Bierkiste 20-er 3,00
1x 3.00 Bierkiste 20-er 3,00
--------------------------
2 6,00
"""
PURCHASE = "SPAR\nBier 0,5l 1,19 B\nPfand 0,20 E\nLeergutbon -4,20 E\nKäse 13,00 A\nSUMME EUR 10,19\nBankomat 10,19"
SHIFTED = """EUROSPAR
Leergutbon
EUROSPAR          € 12,60
Flaschenteil
20x 0,20 Fl.Bier
10x 0,20 Fl.Bier      4,00
2x 0,30 Fl.Saft       2,00
                      0,60
32
Kisten                6,60
1x 3.00 Bierkiste 20-er
1x 3.00 Bierkiste 20-er   3,00
                      3,00
2                     6,00
"""
PIECE = "SPAR\nLeergutbon\nunlesbar"


def read(text):
    r = extract.extract(text)
    return r["doc_type"], r["amount"]


def test_slip_with_all_fields():
    """Gelesen wird, was gedruckt ist. Das Minus kommt von der Art (siehe unten „In der App“)."""
    r = extract.extract(SLIP)
    assert (r["merchant"], r["doc_type"], r["amount"], r["currency"]) == ("EUROSPAR", "Pfandbon", "12.60", "EUR")
    assert [(i["name"], i["qty"], i["price"]) for i in r["items"]] == [
        ("Fl.Bier", 20, "4.00"), ("Fl.Bier", 10, "2.00"), ("Fl.Saft", 2, "0.60"),
        ("Bierkiste 20-er", 1, "3.00"), ("Bierkiste 20-er", 1, "3.00")]


@pytest.mark.parametrize("text, want", [
    # die weiße Schrift im schwarzen Balken fehlt: Summe der Posten, nicht die höchste Zwischensumme
    (SLIP.replace("€ 12,60\n", ""), "12.60"),
    # ein Teil der Posten fehlt: der gedruckte Gesamtbetrag, nicht die gelesene Zwischensumme
    (SLIP.replace("1x 3.00 Bierkiste 20-er 3,00\n", ""), "12.60"),
    ("Markt Muster\nPfandbon\n3,25", "3.25"),
    ("Markt Muster\nPfandbon 3,25 €", "3.25"),
    ("Markt Muster\n€ 3,25\nLEERGUTBON\n04.12.2026 10:15", "3.25"),
    ("# Markt Muster\n\n**Leergutbon**\n\n| Flasche | 2,00 |\n\n€ 2,00", "2.00"),
    # Überschrift mit Nummer, Datum, Betrag, Kette oder Lesefehler
    ("Markt Muster\nPFAND-BON Nr. 0815\nEinweg 13 x 0,25 3,25\nSumme EUR 3,25", "3.25"),
    ("PENNY\nPfandbon Nr. 0815 EUR 3,25", "3.25"),
    ("HOFER\nLeergutbon 04.12.2026 10:15 Uhr\nSumme 3,25", "3.25"),
    ("INTERSPAR Leergutbon\nFlaschen 2,60\nSumme 2,60", "2.60"),
    ("EDEKA\nL E E R G U T B O N\n3,25 €", "3.25"),
    ("Markt Muster\nLeergutb0n\nGesamt 3,25", "3.25"),
    ("Markt Muster\nLeerqutbon\nGesamt 3,25", "3.25"),
    # ohne Überschrift, aber nur Rückgaben
    ("Markt Muster\nLeergutrückgabe 3,25\nSumme 3,25", "3.25"),
    ("REWE\nEUR\nLEERGUT -1,50 A\nSUMME EUR -1,50", "-1.50"),
    # mit gedrucktem Minus
    ("Markt Muster\nPfandbon\nLeergut -1,50\nSumme -1,50", "-1.50"),
    ("Lidl\nPfandbon\n13 Einweg à 0,25 -3,25 €", "-3.25"),
    ("PENNY\nLeergutbon\nRückgabe Einweg 13 -3,25\nAuszahlungsbetrag 3,25 €", "-3.25"),
    # Werbung, Grenzen, Uhrzeit, Füllmenge und Zwischensummen sind nicht der Betrag
    ("PENNY\nLeergutbon\nSumme EUR 3,25\nTipp: Bier Kiste nur 12,99 €", "3.25"),
    ("PENNY\nLeergutbon\nSumme EUR 3,25\nBarauszahlung bis 25,00 € an der Kassa", "3.25"),
    ("Markt Muster\nPfandbon\n3,25\n04.12.2026 17.45", "3.25"),
    ("Lidl\nPfandbon\n0,25\nPET 1,50 l", "0.25"),
    ("Markt Muster\nLeergutbon\n12,60\nSumme Flaschen 6,60\nSumme Kisten 6,00", "12.60"),
    # … auch wenn dabei der Name in die Nachbarzeile rutscht
    (SHIFTED.replace("1x 3.00 Bierkiste 20-er\n1x 3.00 Bierkiste 20-er   3,00\n", "1x 3.00\nBierkiste 20-er\n1x 3.00   3,00\nBierkiste 20-er\n"), "12.60"),
    # Summe mit anderem Namen oder Stückzahl, Zusätze neben der Überschrift, Hinweise
    *[("Markt Muster\nPfandbon\nPET Einweg 9 x 0,25 2,25\nDosen Einweg 4 x 0,25 1,00\n" + total, "3.25") for total in (
        "Gesamtpfand 3,25 €", "Pfand 3,25 €", "Leergutwert 3,25 €", "Bonbetrag 3,25 €", "Sie erhalten 3,25 €")],
    *[("REWE\nLeergutbon\n" + total, "3.25") for total in ("Gesamt 13 Stk. 3,25 EUR", "Summe Leergut 3,25", "Summe in €: 3,25")],
    *[(f"REWE\n{title}\nEinweg 13 x 0,25 3,25\nSumme 3,25 €", "3.25") for title in ("Leergutbon Automat 2", "Leergutbon (13 Stück)")],
    *[("REWE\nLeergutbon\nEinweg 13 x 0,25 3,25\nSumme 3,25 €\n" + note, "3.25") for note in (
        "Abgegebene Flaschen: 13", "Retour 13 Stück", "Auszahlung in bar oder Verrechnung an der Kasse")],
    # Lesefehler im Summenbegriff
    ("PENNY\nLeergutbon\nEinweg 13 x 0,25 3,25\nGesant 3,25", "3.25"),
    # Betragsspalte um eine Zeile verrutscht (schiefer Scan, manche PDFs): Menge mal Pfand je Stück geht trotzdem auf
    (SHIFTED, "12.60"),
    (SHIFTED.replace("Flaschenteil", "Flaschenteil      € 12,60").replace("EUROSPAR          € 12,60", "EUROSPAR"), "12.60"),
    # Hinweise zum Einlösen sind keine Zahlung
    ("BILLA\nLeergutbon\nSumme EUR 3,25\nNicht in bar auszahlbar", "3.25"),
    ("EDEKA Muster\nLEERGUTBON\nBetrag auszuzahlen EUR 3,25", "3.25"),
    ("REWE Markt Muster\nSteuernummer 12/345/67890\nFlascheneinzug 2\nLeergutbon\nSumme EUR 3,25", "3.25"),
])
def test_slips_are_recognized(text, want):
    assert read(text) == ("Pfandbon", want)


@pytest.mark.parametrize("text, want", [
    ("Leergutbon\nGetränke Muster\n€ 3,25", "Getränke Muster"),
    ("INTERSPAR      Leergutbon\nMusterweg 2\n€ 2,60", "INTERSPAR"),
    ("Leergutbon\nAutomat 2\nEinweg 13 3,25\nSumme 3,25", None),
    ("Pfandbon\n€ 3,25", None),
    ("Pfandbon\nREWE Automat 2\n€ 3,25", "REWE"),
    ("Leergutbon\nAnzahl Betrag\n13 3,25\nGesamt 3,25", None),
])
def test_title_is_no_merchant(text, want):
    r = extract.extract(text)
    assert (r["merchant"], r["doc_type"]) == (want, "Pfandbon")


@pytest.mark.parametrize("text, want", [
    (PURCHASE, "10.19"),
    ("SPAR\nLeergutrückgabe -4,20\nKäse 13,00\nSUMME 8,80", "8.80"),
    # eingelöster Bon als erste Zeile, auch ohne Minus oder mit dem Betrag in der nächsten Zeile
    ("REWE\nEUR\nLEERGUT 0,75 A *\nÄPFEL 2,49 B\nSUMME EUR 1,74\nGeg. BAR EUR 5,00", "1.74"),
    ("REWE\nEUR\nLEERGUT 0,75 A *\nÄPFEL 2,49 B\nSUMME EUR 1,74", "1.74"),
    ("HOFER\nEUR\nPfandrückg Bon EW -1,25 C\nTopfen 1,29 A\nEinweg Pfand 0,25 C\nSemmel 0,45 E\nTotal-EFT EUR: 0,74\nHOFER PREIS 0,74", "0.74"),
    ("EDEKA\nMüsli 4,49\nKaffee 8,99\nZWISCHENSUMME 13,48\nPFANDRUECK.\n1,25\nZU ZAHLEN 12,23", "12.23"),
    ("SPAR\nPfandbon\n-4,20\nKäse 13,00\nSUMME 8,80", "8.80"),
    ("SPAR\nPfandbon\n4,20\nKäse 13,00\nSUMME 8,80\nBankomat 8,80", "8.80"),
    ("SPAR\nKäse 13,00\nBrot 3,00\nLeergutbon\nSUMME 11,80", "11.80"),
    ("SPAR\nPfandbon - 4,20\nKäse 13,00\nBrot 3,00\nSUMME 11,80", "11.80"),
    ("SPAR\nLeergutbon\nKäse 13,00 A\nBrot 0,80 A\nSUMME 13,80", "13.80"),
    ("SPAR\nLeergutbon\n2x 1,49 Cola Flasche 2,98\nZwischensumme 2,98\nSUMME 2,48", "2.48"),
    ("SPAR\nMilch 1,49 A\nLeergutbon 0,75\nSUMME 0,74", "0.74"),
    ("SPAR\nLeergutbon 4,20\nSUMME 8,80", "8.80"),
    # nur Getränke gekauft: Die Artikel kosten mehr als die Summe, der Pfandbon ist abgezogen
    ("HOFER\nPfandbon\nKiste Märzen 19,90\nSUMME 15,70", "15.70"),
    ("HOFER\nPfandbon\nKäse\n13,00\nBrot\n3,00\nSUMME 11,80", "11.80"),
    # Artikel, deren Preis nicht in derselben Zeile steht oder einen Zusatz hat
    ("SPAR\nPfandbon\n4,20\nKäse\n13,00\nBrot\n3,00\nMilch\n5,00\nSUMME 16,80", "16.80"),
    ("REWE\nEUR\nLEERGUTBON\n0,85 A *\nMILCH 1,59 B *\nBROT 2,09 B *\nSUMME EUR 2,83", "2.83"),
    ("SPAR\nLeergutbon\nKäse 3,00 € A\nBrot 3,00 € A\nSUMME 4,80 €", "4.80"),
    ("SPAR\nKäse 3,00 € A\nBrot 3,00 € A\nLeergutbon\nSUMME 4,80 €", "4.80"),
    ("SPAR\nPfandbon\nKäse\n2x 6,50 13,00\nSUMME 13,00", "13.00"),
    ("SPAR\nPfandbon\n2x 6,50\nKäse 13,00\nSUMME 13,00", "13.00"),
    # neben oder unter dem Namen steht ein anderer Betrag als die Summe
    ("SPAR\nLeergutbon\n4,20 E\nSUMME EUR 19,43", "19.43"),
    ("SPAR\nMilch\nLeergutbon -0,75 €\nSUMME EUR 0,74", "0.74"),
    ("Leergutbon 4,20 €\nSUMME EUR 3,03", "3.03"),
    # nur der obere Teil lesbar
    ("HOFER\nMusterweg 2\nLeergutbon -4,20 B\nAlmdudler Flasche 1,79 B", None),
    ("SPAR\nMusterweg 2\nLeergutbon -4,20 E\nKä", None),
    # Pfand bezahlt
    ("BILLA\nWasser 0.89\nPFANDARTIKEL D 0.25\nSumme EUR 1.14", "1.14"),
    ("Getränkemarkt Muster\nMärzen Kiste 19,90\nPfand 3,00\nGesamt EUR 22,90", "22.90"),
    ("Markt Muster\nMärzen Dose 0,5   1,29 B\nEinwegpfand   0,25 B\nSUMME 1,54", "1.54"),
    ("BILLA\nVollmilch\n1,49\nEinwegpfand 0,25\nSUMME EUR 1,74", "1.74"),
    ("Kiosk Muster\nEnergy Dose inkl. Pfand 2,25\nWasser inkl. Pfand 1,75\nGesamt 4,00 €", "4.00"),
    ("Dorffest\nBecherpfand 2,00\nSumme 2,00", "2.00"),
    ("Baumarkt\nPfandflasche Gas 11kg 36,00\nSUMME EUR 36,00", "36.00"),
    ("Baumarkt\nLeergutbox 12,99\nSUMME EUR 12,99", "12.99"),
    # Aufdruck auf einem Einkauf
    ("Getränkemarkt\nLeergut\nCola 9,99\nSumme 9,99", "9.99"),
    ("Markt Muster\nLeergutannahme\nBrot 2,99\nMilch 1,49\nSUMME EUR 4,48", "4.48"),
])
def test_purchases_stay_positive(text, want):
    kind, amount = read(text)
    assert kind != "Pfandbon" and amount == want


def test_payout_at_the_till_is_money_back_but_no_slip():
    text = "REWE\nEUR\nLEERGUT -1,50 A\nSUMME EUR -1,50\nBAR EUR -1,50\nSteuer % Netto Steuer Brutto\nA= 19,0% -1,26 -0,24 -1,50"
    assert read(text) == ("Kassenbon", "-1.50")


@pytest.mark.parametrize("text", [
    "Pfandschein Nr. 12\nPfandleihe Muster\nDarlehen 200,00 €",
    "Newsletter\nAlles über Pfandbons\nab 3,99 €",
    "Von: Markt Muster <info@markt.example>\nBetreff: Ihre Vorteile\nPfandbon\nJetzt in der App einlösen\n€ 8,99",
    "Teilnahmebedingungen\nPfandbon\nDer Bon gilt drei Jahre. Höchstbetrag 50,00 €.",
    "Rechnung Nr. 5\nLeergutbon\nzahlbar bis 14.12.2026\nGesamtbetrag 30,00 €",
    "Bezirksgericht Musterort\nEintragung Pfandrecht 1.200,00\nGesamt EUR 1.200,00",
    "",
])
def test_other_documents_are_no_slips(text):
    assert extract.extract(text)["doc_type"] != "Pfandbon"


@pytest.mark.parametrize("text", ["leer\n" + ".\n" * 60_000, "leergutbon" + "1" * 490, ("Leergut" + "a" * 490 + "\n") * 400,
                                  "Leergutbon\n" + "1,00\n" * 39_900])
def test_long_texts_take_no_time(text):
    """Während eines Regex-Treffers steht der ganze Server."""
    start = time.process_time()
    extract.extract(text)
    assert time.process_time() - start < 3


def test_other_reading_does_not_make_a_slip():
    """Zwei Lesarten eines Einkaufs: Aus der zweiten kommt der Betrag dazu, nicht die Zeile mit der Zahlung."""
    text = ocr._complete("SPAR\nMusterweg 2\n04.12.2026\nKäse\nBrot", "SPAR\nKäse 13,00\nLeergutbon 4,20\nSUMME 8,80\nBankomat 8,80\n04.12.2026")
    assert read(text) == ("Kassenbon", "8.80")


    text = ocr._complete("SPAR\nMusterweg 2\n04.12.2026\nKäse\nLeergutbon",
                         "SPAR\nKäse 13,00\nLeergutbon 4,20\nSUMME 8,80\nPosten: 2\nBankomat 8,80\n04.12.2026")
    assert read(text) == ("Kassenbon", "8.80")


# ---------------------------------------------------------------- KI
def test_ai_reads_a_slip():
    ai = ai_vision.validate({"merchant": "EUROSPAR", "total": "-12.60", "doc_type": "Kassenbon", "text": SLIP,
                             "items": [{"name": "Fl.Bier", "qty": 20, "price": "4.00"}]})
    assert (ai["doc_type"], ai["amount"]) == ("Pfandbon", "12.60")
    out, used = ai_vision.merge(extract.extract("unlesbar"), ai, "unlesbar")
    assert (out["doc_type"], out["amount"]) == ("Pfandbon", "12.60") and "doc_type" in used


def test_ai_does_not_turn_a_purchase_into_a_slip():
    ai = ai_vision.validate({"total": "10.19", "doc_type": "Pfandbon", "text": PURCHASE})
    assert (ai["doc_type"], ai["amount"]) == (None, "10.19")
    out, _ = ai_vision.merge(extract.extract(PURCHASE), ai, PURCHASE)
    assert (out["doc_type"], out["amount"]) == ("Kassenbon", "10.19")


@pytest.mark.parametrize("local, ai_text", [(PIECE, PURCHASE), (PURCHASE, PIECE), (PIECE, "")])
def test_a_piece_of_the_receipt_does_not_make_a_slip(local, ai_text):
    """Eine Seite hat nur die Zeile mit dem eingelösten Pfandbon gelesen, die andere sieht den Einkauf."""
    ai = ai_vision.validate({"total": "10.19", "doc_type": "Kassenbon", "text": ai_text, "items": [{"name": "Käse", "price": "13.00"}]})
    out, _ = ai_vision.merge(extract.extract(local), ai, local)
    assert (out["doc_type"], out["amount"]) == ("Kassenbon", "10.19")


@pytest.mark.parametrize("local, answer", [
    ("", {"total": "11.80", "text": "SPAR\nLeergutbon", "items": [{"name": "Käse", "price": "13.00"}]}),
    ("SPAR\nKäse 13,00\nBrot 3,00\nLeergutbon -4,20\nSUMME 11,80", {"total": "11.80", "text": "SPAR\nLeergutbon"}),
    (PIECE, {"total": "11.80", "text": "SPAR\nLeergutbon -4,20\nKiste Märzen 13,00\nPfand Kiste 3,00\nSUMME 11,80"}),
])
def test_bought_items_beat_the_title(local, answer):
    out, _ = ai_vision.merge(extract.extract(local), ai_vision.validate({"doc_type": "Kassenbon"} | answer), local)
    assert (out["doc_type"], out["amount"]) == ("Kassenbon", "11.80")


def test_printed_title_beats_the_ai():
    ai = ai_vision.validate({"total": "12.60", "doc_type": "Kassenbon"})  # ohne Text
    out, used = ai_vision.merge(extract.extract(SLIP), ai, SLIP)
    assert (out["doc_type"], out["amount"]) == ("Pfandbon", "12.60") and "doc_type" not in used


def test_ai_prompt_names_the_type():
    assert "Pfandbon" in ai_vision.DOC_TYPES and "Leergutbon" in ai_vision._prompt(None)


# ---------------------------------------------------------------- In der App
@pytest.fixture
def scan(app, monkeypatch):
    """Lädt ein Foto hoch, auf dem die Texterkennung den angegebenen Text liest."""
    monkeypatch.setattr(rksv, "scan", lambda contents: None)

    def run(person, text, visibility="shared", **form):
        monkeypatch.setattr(ocr, "recognize", lambda pages, **_: text)
        doc_id = person.upload(visibility, **form).json()["id"]
        app.state.ctx.ocr.wait(30)
        return doc_id, person.client.get(f"/api/docs/{doc_id}").json()["meta"]
    return run


def _total(person):
    return person.client.get("/api/docs/overview").json()["summary"]["total"]


def test_slip_reduces_the_spending(admin, scan):
    scan(admin, "SPAR\nKäse 20,00 A\nSUMME EUR 20,00\nBankomat 20,00")
    _, m = scan(admin, SLIP)
    assert (m["title"], m["doc_type"], m["amount"], m["extracted"]["doc_type"]) == ("EUROSPAR", "Pfandbon", "-12.60", "Pfandbon")
    ov = admin.client.get("/api/docs/overview").json()
    assert ov["summary"]["total"] == "7.40"
    assert {t["name"]: t["total"] for t in ov["types"]} == {"Kassenbon": "20.00", "Pfandbon": "-12.60"}
    assert [p["name"] for p in ov["products"]] == ["Käse"]  # Leergut ist nichts Gekauftes
    assert admin.client.get("/api/docs/trends").json()["summary"]["total"] == "7.40"


def test_chosen_type_makes_any_amount_negative(admin, scan):
    """„Immer minus“ gilt auch, wenn die Erkennung den Bon nicht als Pfandbon erkannt hat."""
    text = "Markt Muster\nFlaschen 3,25\nSUMME EUR 3,25"
    doc_id, m = scan(admin, text)
    assert (m["doc_type"], m["amount"]) == ("Kassenbon", "3.25")
    url = f"/api/docs/{doc_id}"
    m = admin.client.patch(url, json={"doc_type": "Pfandbon"}).json()["meta"]
    assert (m["amount"], m["extracted"]["amount"], m["items"][0]["price"]) == ("-3.25", "-3.25", "-3.25")
    assert _total(admin) == "-3.25"
    assert admin.client.patch(url, json={"amount": "4,50"}).json()["meta"]["amount"] == "-4.50"
    assert admin.client.patch(url, json={"amount": "-4,50"}).json()["meta"]["amount"] == "-4.50"
    # doch ein Einkauf
    assert admin.client.patch(url, json={"doc_type": "Kassenbon", "amount": "4,50"}).json()["meta"]["amount"] == "4.50"
    assert _total(admin) == "4.50"
    # nur die Art zurück: Der Betrag ist noch, wie er eingetippt wurde
    admin.client.patch(url, json={"doc_type": "Pfandbon"})
    assert admin.client.patch(url, json={"doc_type": "Kassenbon"}).json()["meta"]["amount"] == "4.50"
    # beim Erfassen gewählt
    _, m = scan(admin, text, doc_type="Pfandbon")
    assert (m["doc_type"], m["amount"]) == ("Pfandbon", "-3.25")


def test_empty_and_zero_amounts(admin, scan):
    doc_id, m = scan(admin, "unlesbar", doc_type="Pfandbon")
    assert m["amount"] is None
    assert admin.client.patch(f"/api/docs/{doc_id}", json={"amount": "0"}).json()["meta"]["amount"] == "0.00"


def test_correcting_a_wrong_slip(admin, scan):
    """Doch kein Pfandbon: Mit der anderen Art stimmen Betrag und Posten wieder, ohne sie neu einzutippen."""
    doc_id, m = scan(admin, SLIP)
    assert (m["amount"], m["plain_amount"], m["items"][0]["price"]) == ("-12.60", "12.60", "-4.00")
    m = admin.client.patch(f"/api/docs/{doc_id}", json={"doc_type": "Kassenbon"}).json()["meta"]
    assert (m["amount"], m["extracted"]["amount"], m["items"][0]["price"]) == ("12.60", "12.60", "4.00") and "plain_amount" not in m


def test_a_chosen_type_stays_a_purchase(admin, scan):
    """Beim Erfassen „Rechnung“ gewählt: Dann zählt der Betrag auch dann als Ausgabe, wenn „Leergutbon“ darauf steht."""
    _, m = scan(admin, SLIP, doc_type="Rechnung")
    assert (m["doc_type"], m["amount"], m["items"][0]["price"]) == ("Rechnung", "12.60", "4.00")


@pytest.mark.parametrize("text, kind", [(PURCHASE, "Kassenbon"), ("Obsthof Muster\nÄpfel 13,00", "Sonstiges")])
def test_reading_again_takes_the_minus_back(app, admin, scan, monkeypatch, text, kind):
    doc_id, m = scan(admin, PIECE)
    assert m["doc_type"] == "Pfandbon"
    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: text)
    assert admin.client.post(f"/api/docs/{doc_id}/ocr").status_code == 200
    app.state.ctx.ocr.wait(30)
    m = admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert m["doc_type"] == kind and not (m["amount"] or "").startswith("-")


CODE = {"date": "2026-12-01", "amount": "13.80", "receipt_no": "1", "cash_register": "K", "datetime": "2026-12-01T10:11:12", "vat": {}}


@pytest.mark.parametrize("own_type", [False, True])
@pytest.mark.parametrize("later", [False, True])
def test_till_code_means_a_purchase(admin, app, monkeypatch, scan, own_type, later):
    """Auch, wenn der Code erst später dazukommt („QR-/Strichcode ergänzen“)."""
    if own_type:
        _own_type(app, admin, "Leergutbon")
    monkeypatch.setattr(rksv, "scan", lambda contents: None if later else CODE)
    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: PIECE)
    doc_id = admin.upload("shared").json()["id"]
    app.state.ctx.ocr.wait(30)
    if later:
        monkeypatch.setattr(rksv, "read_codes", lambda image: ["x"])
        monkeypatch.setattr(rksv, "parse", lambda text: dict(CODE))
        r = admin.client.post(f"/api/docs/{doc_id}/rksv", files={"file": ("qr.jpg", jpeg_bytes(), "image/jpeg")})
        assert r.status_code == 200, r.text
    m = admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert (m["doc_type"], m["amount"], m["extracted"]["doc_type"]) == ("Kassenbon", "13.80", "Kassenbon")


# ---------------------------------------------------------------- Art „Pfandbon“
def _before_13(tmp_path, monkeypatch):
    import app.db as dbmod
    all_migrations = dbmod._migrations()
    monkeypatch.setattr(dbmod, "_migrations", lambda: [m for m in all_migrations if m[0] <= 12])
    db = Database(tmp_path / "x.db", crypto.random_key(), tmp_path / "b")
    db.migrate()
    monkeypatch.setattr(dbmod, "_migrations", lambda: all_migrations)
    return db


def _deposits(db):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute("SELECT key, name FROM doc_types WHERE key IN (SELECT key FROM deposit_types) ORDER BY id")]


def test_migration_adds_the_type(tmp_path, monkeypatch):
    db = _before_13(tmp_path, monkeypatch)
    assert 13 in db.migrate()
    assert _deposits(db) == [("Pfandbon", "Pfandbon")]


@pytest.mark.parametrize("name", ["Pfandbon", "pfandbon", "Leergutbon"])
def test_migration_keeps_the_own_type(tmp_path, monkeypatch, name):
    """Schon selbst angelegt: Name und Schlüssel bleiben, sonst verlören die Dokumente ihre Art."""
    db = _before_13(tmp_path, monkeypatch)
    with db.transaction() as conn:
        conn.execute("INSERT INTO doc_types(key, name, sort) VALUES ('t-0123456789ab', ?, 11)", (name,))
    db.migrate()
    assert _deposits(db) == [("t-0123456789ab", name)]


@pytest.mark.parametrize("name", ["Pfandbon", "Leergutbon"])
def test_migration_with_a_renamed_type(tmp_path, monkeypatch, name):
    db = _before_13(tmp_path, monkeypatch)
    with db.transaction() as conn:
        conn.execute("UPDATE doc_types SET name=? WHERE key='Garantie'", (name,))
    db.migrate()
    assert _deposits(db) == [("Garantie", name)]


def _own_type(app, admin, name):
    """Installation, in der jemand die Art vor dem Update selbst angelegt hat."""
    types = {t["name"]: t["id"] for t in admin.client.get("/api/doctypes").json()["types"]}
    assert admin.client.delete(f"/api/doctypes/{types['Pfandbon']}").status_code == 200
    r = admin.client.post("/api/doctypes", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["key"]


@pytest.mark.parametrize("name", ["Pfandbon", "Leergutbon"])
def test_recognition_uses_the_own_type(app, admin, scan, name):
    key = _own_type(app, admin, name)
    assert key.startswith("t-")
    assert admin.client.get("/api/docs/types").json()["deposits"] == [name]
    _, m = scan(admin, SLIP)
    assert (m["doc_type"], m["extracted"]["doc_type"], m["amount"]) == (name, name, "-12.60")


def test_ai_gets_the_name_not_the_key(app, admin, scan, monkeypatch):
    _own_type(app, admin, "Pfandbon")
    asked = []
    monkeypatch.setattr(ai_vision, "recognize", lambda images, cfg, doc_types=None, **_: asked.append(doc_types))
    app.state.ctx.settings_store.set(ai_vision.SETTINGS_KEY, {"enabled": True})
    scan(admin, SLIP)
    assert asked and asked[0].count("Pfandbon") == 1 and not any(t.startswith("t-") for t in asked[0])


def test_without_the_type_the_amount_is_still_negative(admin, scan):
    """Art gelöscht: Das Geld kam trotzdem zurück, bei erkannten und bei selbst gewählten Pfandbons."""
    types = {t["name"]: t["id"] for t in admin.client.get("/api/doctypes").json()["types"]}
    chosen, _ = scan(admin, "Markt Muster\nFlaschen 3,25\nSUMME EUR 3,25", doc_type="Pfandbon")
    admin.client.delete(f"/api/doctypes/{types['Pfandbon']}")
    m = admin.client.get(f"/api/docs/{chosen}").json()["meta"]
    assert (m["doc_type"], m["amount"]) == ("Sonstiges", "-3.25")
    _, m = scan(admin, SLIP)
    assert (m["doc_type"], m["amount"]) == ("Sonstiges", "-12.60")


def test_renaming(admin, scan):
    types = {t["name"]: t["id"] for t in admin.client.get("/api/doctypes").json()["types"]}
    doc_id, _ = scan(admin, SLIP)
    admin.client.patch(f"/api/doctypes/{types['Pfandbon']}", json={"name": "Leergut"})
    m = admin.client.get(f"/api/docs/{doc_id}").json()["meta"]
    assert (m["doc_type"], m["amount"]) == ("Leergut", "-12.60")
    admin.client.patch(f"/api/doctypes/{types['Garantie']}", json={"name": "Pfandbon"})
    assert admin.client.get("/api/docs/types").json()["deposits"] == ["Leergut", "Pfandbon"]


def test_a_renamed_builtin_type_gets_no_purchases(admin, scan):
    """„Garantie“ heißt jetzt „Leergutbon“: Ein Einkauf mit „2 Jahre Garantie“ bleibt trotzdem eine Ausgabe."""
    types = {t["name"]: t["id"] for t in admin.client.get("/api/doctypes").json()["types"]}
    admin.client.patch(f"/api/doctypes/{types['Garantie']}", json={"name": "Leergutbon"})
    _, m = scan(admin, "Elektro Muster\nKopfhörer 49,99\n2 Jahre Garantie\nSUMME EUR 49,99\nBankomat 49,99\nMwSt 20% 8,33")
    assert (m["doc_type"], m["amount"], m["items"][0]["price"]) == ("Kassenbon", "49.99", "49.99")


@pytest.mark.parametrize("lang, words", [("de", ["Pfandbon", "Pfandbons", "Leergutbon", "Leergutbons"]),
                                         ("en", ["deposit slip", "deposit slips", "deposits", "refunds"])])
def test_search_finds_slips(admin, scan, lang, words):
    scan(admin, SLIP.replace("Leergutbon", "Pfandbon"))
    for q in words:
        found = admin.client.get("/api/docs", params={"q": q, "lang": lang}).json()
        assert len(found["documents"]) == 1, q


def test_renaming_by_mistake(admin, scan):
    """„Rechnung“ kurz in „Leergutbon“ umbenannt und zurück: Die Rechnungen zählen danach wieder als Ausgabe."""
    rename = lambda name: admin.client.patch(f"/api/doctypes/{types['Rechnung']}", json={"name": name})  # noqa: E731
    types = {t["name"]: t["id"] for t in admin.client.get("/api/doctypes").json()["types"]}
    scan(admin, "Tischlerei Muster\nRechnung Nr. 7\nGesamtbetrag 300,00 €")
    assert _total(admin) == "300.00"
    rename("Leergutbon")
    assert _total(admin) == "-300.00"
    rename("Rechnung")
    assert _total(admin) == "300.00" and admin.client.get("/api/docs/types").json()["deposits"] == ["Pfandbon"]


# ---------------------------------------------------------------- Schon gespeicherte Belege
def _refreshed(app, admin, text, ai_fields=(), kind="Kassenbon", **changes):
    """Beleg, wie ihn die vorige Erkennung gespeichert hat, nach der Neuauswertung."""
    c = app.state.ctx
    doc_id, dek = store_document(c, 1, "shared", c.family_key, [((b"%PDF-1.4", "application/pdf", None), "r.pdf", "alt")], {})
    c.ocr.wait(30)
    old = {"merchant": "EUROSPAR", "date": None, "amount": "12.60", "currency": "EUR", "doc_type": kind}
    meta = {"title": "EUROSPAR", "merchant": "EUROSPAR", "doc_type": kind or "Sonstiges", "amount": "12.60", "currency": "EUR",
            "items": [{"name": "Fl.Bier", "qty": 20.0, "price": "4.00"}], "extracted": old, "extract_version": extract.VERSION - 1} | changes
    if ai_fields:
        meta["ai"] = {"provider": "x", "model": "y", "fields": list(ai_fields)}
    with c.db.transaction() as conn:
        conn.execute("UPDATE documents SET meta=?, ocr_text=?, ocr_status='done' WHERE id=?",
                     (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")),
                      crypto.encrypt(dek, text.encode(), _aad(doc_id, "text")), doc_id))
    c.ocr._run_refresh(doc_id, dek)
    return admin.client.get(f"/api/docs/{doc_id}").json()["meta"]


AI_FIELDS = ("merchant", "amount", "currency", "doc_type", "items")


@pytest.mark.parametrize("text, ai_fields, kind", [
    (SLIP, (), "Kassenbon"),
    (SLIP, (), None),  # die Art blieb offen
    ("unlesbar" + ai_vision.AI_TEXT_MARK + SLIP, AI_FIELDS, "Kassenbon"),
])
def test_stored_slips_are_corrected(app, admin, text, ai_fields, kind):
    m = _refreshed(app, admin, text, ai_fields, kind)
    assert (m["doc_type"], m["amount"], m["merchant"]) == ("Pfandbon", "-12.60", "EUROSPAR")
    assert m["items"][0]["price"] == "-4.00"


def test_stored_purchases_stay(app, admin):
    m = _refreshed(app, admin, PIECE + ai_vision.AI_TEXT_MARK + PURCHASE, AI_FIELDS, items=[{"name": "Käse", "qty": 1.0, "price": "13.00"}])
    assert (m["doc_type"], m["amount"], m["items"][0]["price"]) == ("Kassenbon", "12.60", "13.00")


def test_a_misread_total_word_does_not_matter(app, admin):
    """Texterkennung und Neuauswertung lesen denselben Text gleich."""
    m = _refreshed(app, admin, "PENNY\nLeergutbon\nEinweg 13 x 0,25 3,25\nGesant 3,25")
    assert m["doc_type"] == "Pfandbon"


def test_a_typed_amount_is_not_turned_around(app, admin):
    """Vom Einkauf war nur der Anfang lesbar, den Betrag hat jemand eingetippt: Ein Update macht daraus kein Minus."""
    m = _refreshed(app, admin, PIECE, amount="10.19")
    assert (m["doc_type"], m["amount"]) == ("Kassenbon", "10.19")


def test_stored_choice_stays(app, admin):
    m = _refreshed(app, admin, SLIP, kind="Rechnung", doc_type_set=True)
    assert (m["doc_type"], m["amount"]) == ("Rechnung", "12.60")


def test_no_endless_reading():
    """„×“ zählt für \\W mit: Eine Reihe davon ließ sich auf unzählige Arten zerlegen und hielt den ganzen Server an."""
    start = time.process_time()
    for sign in ("×", "x", " x", " 1", "× ", " stk ", "-"):
        for n in (24, 2000):  # 24 dauert mit dem Fehler schon messbar, blockiert den Test aber nicht
            extract.GIVEN_BACK.fullmatch("Leergut " + sign * n + "a")
    assert time.process_time() - start < 1
    assert extract.GIVEN_BACK.fullmatch("Leergut 2 × 3 Stk ×")
    assert read("Leergut " + "×" * 60 + "a 0,25") is not None


def test_many_counted_lines_stay_limited():
    assert len(extract._counted(["2x 0,25 Flasche"] * 5000)) == extract.MAX_ITEMS


def test_lines_of_separators_are_evaluated_quickly():
    """Aus jedem „|“ werden drei Leerzeichen; die Suche nach Überschriften brauchte dafür quadratisch lange, je Zeile 0,1 s."""
    text = "\n".join(["Leergutbon", *["|" * 495 + "x"] * 40, "Betrag EUR 1,50"])
    runs = []
    for _ in range(3):
        start = time.perf_counter()
        found = extract.extract(text)
        runs.append(time.perf_counter() - start)
        if runs[-1] < 1:
            break
    assert min(runs) < 1
    assert found["doc_type"] == extract.DEPOSIT
