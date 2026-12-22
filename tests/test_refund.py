"""Gutschriften zählen negativ – aber nur, wenn es sicher ist. Lieber eine übersehen als einen Einkauf umdrehen."""
import pytest

from app import ai_vision, extract


def amount(text):
    return extract.extract(text)["amount"]


@pytest.mark.parametrize("text, want", [
    # Minus direkt an der Summe
    ("OBI\nRETOURE\nzu Bon 4471 vom 02.12.2026\nLaminat -45,90 A\nLeiste -12,99 A\nSumme EUR -58,89\nAuszahlung Bankomat -58,89", "-58.89"),
    ("IKEA\nRÜCKGABE\nREGAL -49,99\nGESAMT EUR -49,99\nAuszahlung Karte -49,99", "-49.99"),
    ("Muster GmbH\nGutschrift Nr. 8\nGesamtbetrag 120,00- €", "-120.00"),
    ("Energie Muster AG\nStornorechnung\n14.12.2026\nRechnungsbetrag EUR −88,10", "-88.10"),
    ("Modehaus\nTotal -€29,99", "-29.99"),
    ("Versandhaus\nRechnungskorrektur Nr. 88-771\nzu Rechnung 77-1122 vom 12.11.2026\nBettwäsche  -49,99 EUR\nSumme -49,99 EUR", "-49.99"),
    # Umtausch mit Auszahlung: die Artikel ergeben den negativen Betrag
    ("Modehaus\nHose -50,00 A\nHemd 30,00 A\nSumme EUR -20,00\nBar -20,00", "-20.00"),
    # Überschrift ohne gedrucktes Minus
    ("Amazon EU S.à r.l.\n\nGutschrift\nMax Muster\nGutschriftsnummer: CN-2026-1\nBestellnummer: 306-1122334-5566778\n"
     "Winterstiefel 39,99 €\nGutschriftsbetrag 39,99 €", "-39.99"),
    ("Schuhversand\nGUTSCHRIFT             Gutschriftsdatum  03.12.2026\nzu Rechnung 1022 vom 20.11.2026     Bestellnummer 105\n"
     "Pullover  L  1  20 %  89,95 €\nGutschriftsbetrag   89,95 €", "-89.95"),
    ("Muster GmbH\nGutschrift Nr. 7\n14.12.2026\nGesamtbetrag 120,00 €", "-120.00"),
    ("Buchversand\nErstattung für Bestellung 302-1\n14.12.2026\nGesamterstattung: 23,99 €", "-23.99"),
    ("Sporthaus\nRÜCKNAHME / GUTSCHRIFT\nSchuhe 79,00 A\nSumme EUR 79,00\nDer Betrag wird Ihrem Konto gutgeschrieben.", "-79.00"),
    # Minus allein in der Zeile: nur mit Überschrift
    ("IKEA\nRÜCKGABE\n-49,99 €", "-49.99"),
    ("Modehaus\nGesamt EUR -29,99\nKarte -29,99", "-29.99"),
    ("Café Muster\nStorno\nKuchen 12,50-\nSumme 12,50-", "-12.50"),
    ("IKEA\nRETOURE\nVase 49,99\n-49,99 €", "-49.99"),  # Artikelpreis ohne Minus
    ("Modehaus\nHose 20,00-\nShirt 10,00-\nTotal 30,00-", "-30.00"),
])
def test_certain_refunds_are_negative(text, want):
    assert amount(text) == want


@pytest.mark.parametrize("text, want", [
    # Gutschrift oder Storno als einzelne Zeile einer gewöhnlichen Rechnung
    ("HoTel Mobil GmbH\nRechnungsdatum 05.12.2026\nTarif 9,90\nGutschrift Freunde werben -5,00\nRechnungsbetrag 4,90 EUR", "4.90"),
    ("Stadtwerke\nRechnungsdatum 02.12.2026\nGesamtkosten brutto 1.480,20\nBereits verrechnete Teilbeträge -1.320,00\n"
     "Gutschrift Strompreisbremse -44,00\nNachzahlung 116,20\nZahlungsbetrag 116,20", "116.20"),
    ("Telefon AG\nRechnung 5\nGutschriften\nBonus -5,00\nSumme -5,00\nGrundgebühr 41,90\nGesamtbetrag 36,90", "36.90"),
    ("Mobilfunk\nGutschrift Nr. 4 aus Vormonat\nTarif 20,00\nRechnungsbetrag 15,00\nwird am 5.12. abgebucht", "15.00"),
    ("Gasthof Alpenblick\nRechnung 2026-118\nStorno: bis 7 Tage vorher gratis\n2 Nächte 240,00 EUR\nGesamt 240,00 EUR", "240.00"),
    ("Pension Sonne\nBuchungsbestätigung\nStorno\nbis 24 Stunden vorher kostenlos\nGesamtpreis - EUR 410,00", "410.00"),
    ("Kursanmeldung\nRückerstattung\nbei Absage wird der Betrag nicht erstattet\nGesamt 90,00 EUR", "90.00"),
    ("BILLA\nMilch 1,49\njö Gutschrift -3,00\nSUMME EUR 27,10\nKarte -27,10", "27.10"),
    ("HOFER\nSTORNO Milch -1,49\nBrot 2,99\nSUMME EUR 12,30\nBankomat 12,30", "12.30"),
    ("SPAR\nLeergutrückgabe -4,20\nKäse 13,00\nSUMME 8,80", "8.80"),
    # Striche vor der Summe
    ("Sporthaus\nSUMME ------------- 59,90\nUmtausch und Rückgabe innerhalb von 30 Tagen", "59.90"),
    ("Sporthaus\nSUMME - - - -59,90\nUmtausch und Rückgabe innerhalb von 30 Tagen", "59.90"),
    ("Baumarkt\nGesamtbetrag – 89,00 €\nRückgaberecht 30 Tage", "89.00"),
    ("Sporthaus\nSUMME EUR 59,90\nKarte -59,90\nRückerstattung nur mit Bon", "59.90"),
    ("Sporthaus\nSchuhe 59,90 A\nSUMME EUR -59,90\nVISA 59,90", "59.90"),
    ("Sporthaus\nSchuhe 59,90 A\nSUMME EUR -59,90", "59.90"),
    ("Sporthaus\nSumme Rabatte -10,00\nEndpreis 49,90", "10.00"),
    ("Muster GmbH\nGutschrift Nr. 7\nRechnungsbetrag 120,00 €\nzahlbar bis 14.12.2026", "120.00"),
    # „Rückgabe“ und „Retoure“ als Termin, Rückzahlung als Rate, Rücksende-Hinweis im Paket
    ("Skiverleih\nAbholung: 10.12.2026\nRückgabe: 12.12.2026\nGesamtbetrag 120,00 €", "120.00"),
    ("Reisebus\nRetoure: 12.12.2026\nGesamt 48,00 €", "48.00"),
    ("Kreditgeber\nRückzahlung Nr. 5\nGesamtbetrag 200,00 €", "200.00"),
    ("Modeversand\nRetoure\nNach der Rücksendung: der Betrag wird auf Ihr Konto erstattet.\nGesamt 59,90 €", "59.90"),
    # Bank und Zahlungsdienst drucken Ausgaben mit Minus
    ("Kontoauszug\nMiete -800,00\nStrom -50,00\nSumme -850,00\nneuer Saldo 120,00", "850.00"),
    ("PayPal\nZahlung an Fahrrad Muster GmbH\nGesamt -47,80 EUR\nTransaktionscode 8XY", "47.80"),
    ("Geschäft\nGutschein Nr. 7\nGesamtbetrag 50,00 €", "50.00"),
    # Bildschirmfoto aus einer Bank-App oder Geldbörse: jede Ausgabe steht dort mit Minus
    ("Musterbank\nSUPERMARKT DANKT 1234\n-54,30 €\n12. Dezember 2026\nKategorie Lebensmittel", "54.30"),
    ("Geldbörse\nMusikdienst\n-24,99 €\n12. Dezember 2026", "24.99"),
    ("Geldbörse\nCafé Muster\n-€12.50", "12.50"),
    ("Musterbank\nGesamt\n-54,30 €\nCafé Muster", "54.30"),
    ("Musterbank\nCafé Muster\nGesamt -54,30 €\n12.12.2026", "54.30"),
    ("Musterbank\nCafé Muster\nGesamtbetrag -54,30\n12.12.2026", "54.30"),
    ("Haushaltsbuch\nEinkauf -30,00\nFriseur -24,30\nSumme -54,30", "54.30"),
    # nur ein Strich vor der Summe
    ("Friseur Muster\nHerrenhaarschnitt\nGesamt EUR -42,00\nVielen Dank für Ihren Besuch", "42.00"),
    ("Friseur Muster\nHerrenhaarschnitt\nGesamt EUR 42,00-", "42.00"),
    ("Haushaltsgeräte\nGutschrift\nUrsprünglicher Betrag 120,00\n-120,00 EUR", "120.00"),
    # Teilgutschrift: das Minus steht am Abzug, nicht an der Summe
    ("Skischule\nGutschrift\nKurs 40,00\n-20,00\nGesamt 20,00", "20.00"),
])
def test_ordinary_documents_stay_positive(text, want):
    assert amount(text) == want


def test_ai_sign_follows_the_printed_text():
    refund = "Muster GmbH\nGutschrift Nr. 7\nGesamtbetrag 120,00 €"
    assert ai_vision.validate({"total": "120.00", "text": refund})["amount"] == "-120.00"
    assert ai_vision.validate({"total": "-120.00", "text": refund})["amount"] == "-120.00"
    # Minus nur an der Kartenzahlung: gewöhnlicher Einkauf, es gilt der örtlich gelesene Betrag
    assert ai_vision.validate({"total": "-59.90", "text": "SUMME EUR 59,90\nKarte -59,90"})["amount"] is None
    # Umsatz aus einer Bank-App
    assert ai_vision.validate({"total": "54.30", "text": "Musterbank\nCafé Muster\n-54,30 €"})["amount"] == "54.30"
    # die örtliche Erkennung war sicher, die KI liefert keinen Text dazu
    out, _ = ai_vision.merge({"amount": "-120.00", "currency": "EUR"}, {"amount": "120.00", "currency": "EUR"})
    assert out["amount"] == "-120.00"
    out, _ = ai_vision.merge({"amount": "-12.00", "currency": "EUR"}, {"amount": "120.00", "currency": "EUR"})
    assert out["amount"] == "120.00"


def test_refund_date_and_type():
    found = extract.extract("OBI\nRETOURE\nzu Bon 4471 vom 02.12.2026\nLaminat -45,90 A\nSumme EUR -45,90\n09.12.2026 16:31 Kassa 5")
    assert found["date"] == "2026-12-09"  # nicht das Datum des ursprünglichen Einkaufs
    found = extract.extract("Buchversand\nGutschrift\nGutschriftsnummer: CN-1\nGutschriftsdatum: 04.12.2026\nGutschriftsbetrag 39,99 €")
    assert (found["date"], found["doc_type"], found["amount"]) == ("2026-12-04", "Rechnung", "-39.99")
