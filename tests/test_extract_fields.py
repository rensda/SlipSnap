"""Felderkennung an erfundenen Belegen: Betrag, Datum, Art und Händler üblicher Rechnungen und Bons."""
import pytest

from app import extract


def amount(text):
    return extract.extract(text)["amount"]


def test_amount_still_to_pay_beats_totals():
    schluss = "Autohaus Beispiel GmbH\nRechnungssumme brutto 1.240,00\nabzgl. Anzahlung -500,00\nOffener Betrag 740,00\n"
    assert amount(schluss) == "740.00"
    assert amount("Baumeister Muster GmbH\nAuftragssumme 24.800,00\nTeilrechnung 30 %\nGesamtbetrag brutto 7.440,00\n") == "7440.00"
    assert amount("Verein Muster\nBeitrag Kind 65,00 €\nFamilienrabatt -10,00 €\nZu überweisen 55,00 €\n") == "55.00"
    # schon bezahlt: nichts mehr offen, der Rechnungsbetrag zählt
    assert amount("Elektro Muster\nGesamtbetrag 214,80 EUR\nBereits bezahlt 214,80 EUR\nOffener Betrag 0,00 EUR\n") == "214.80"
    assert amount("Mobilfunk Muster\nOffener Betrag aus Vormonat 12,00\nRechnungsbetrag 48,77\n") == "48.77"
    # Restguthaben einer Geschenkkarte ist kein Betrag des Belegs
    assert amount("Buchhandlung Muster\nSumme 24,50\nRestbetrag Gutschein 5,50\n") == "24.50"


def test_subtotal_tip_and_gift_card():
    assert amount("Baumarkt\nZwischensumme 148,90\nPlus Card 5% -7,45\nSUMME EUR 141,45\nGirocard 141,45\n") == "141.45"
    assert amount("Gasthof Muster\nGesamt EUR 74,80\nTrinkgeld 5,20\nZahlung Bankomat 80,00\n") == "80.00"
    assert amount("Buchhandlung\nSumme 44,50\nGutscheinkarte -10,00\nRestbetrag 34,50\nVisa 34,50\n") == "34.50"
    assert amount("Garage Muster\nParkentgelt EUR 14,40\nBezahlt mit Visa kontaktlos\nUSt 20,00% 2,40\n") == "14.40"


@pytest.mark.parametrize("text", [
    "Rechnungsbetrag EUR 2.580,36\nBei Zahlung bis 11.11.2026 2% Skonto = 51,61  Zahlbetrag 2.528,75",
    "Summe 1.200,00 EUR\nabzgl. 3% Skonto Zahlungsbetrag 1.164,00 EUR bis 10.03.2026",
    "Gesamtbetrag 1.200,00 EUR\nabzüglich 3 % Skonto -36,00\nZahlungsbetrag 1.164,00",
    "Summe brutto 1.200,00 €\nZahlbar binnen 30 Tagen netto oder binnen 8 Tagen mit 3% Skonto:\nZahlbetrag 1.164,00 €",
    "Rechnungsbetrag 1.200,00 € (3 % Skonto bei Zahlung binnen 8 Tagen: 1.164,00 €)",
])
def test_cash_discount_keeps_full_amount(text):
    assert amount("Tischlerei Muster GmbH\nRechnung Nr. 5\n" + text) == ("2580.36" if "2.580" in text else "1200.00")


def test_discount_taken_at_the_till_counts():
    assert amount("Lagerhaus\nSumme 100,00\n3% Skonto -3,00\nZahlbetrag 97,00\nBankomat 97,00\n") == "97.00"


def test_dash_cents_and_foreign_grouping():
    assert amount("Musikverein\nBetrag: EUR 12,-\n") == "12.00"
    assert amount("Shop\nTotal 1,234.50\n") == "1234.50"
    assert amount("Fitness Muster\nChipkarte 10,00\nMonatsbeitrag gesamt 34,90\n") == "34.90"


def test_invoice_date_beats_order_delivery_and_due_date():
    assert extract.find_date("Bestelldatum: 24.11.2026\nRechnungsdatum: 26.11.2026\nLieferdatum: 27.11.2026").isoformat() == "2026-11-26"
    assert extract.find_date("Lieferdatum 02.11.2026    Rechnungsdatum 04.11.2026\nZahlung bis 11.11.2026").isoformat() == "2026-11-04"
    assert extract.find_date("Rechnungsdatum   Kundennummer\n03.12.2026       4711").isoformat() == "2026-12-03"
    assert extract.find_date("Auftrag vom 06.10.2026\nMusterstadt, am 8. Oktober 2026").isoformat() == "2026-10-08"
    # „Preise“ ist keine „Reise“: das Datum daneben zählt
    assert extract.find_date("Alle Preise in EUR   05.12.2026\nZeitraum bis 31.12.2026").isoformat() == "2026-12-05"


def test_receipt_titled_rechnung_is_a_receipt():
    bon = "BIPA\nNIVEA Creme 3,99 C\nSumme EUR 3,99\nBar 10,00\nZurück 6,01\nRechnung 0881/02/7712 12.12.2026 11:01\nKassa 2\n"
    ex = extract.extract(bon)
    assert ex["doc_type"] == "Kassenbon" and [i["price"] for i in ex["items"]] == ["3.99"]
    posted = "Muster GmbH\nRechnung Nr. 12\nRechnungsdatum 01.12.2026\nBetrag 50,00\nZahlbar mit Kreditkarte oder bar\n"
    assert extract.guess_type(posted) == "Rechnung"


def test_types():
    assert extract.guess_type("Dr. Muster\nHONORARNOTE Nr. 18/26\nGesamt 95,00 EUR") == "Rechnung"
    assert extract.guess_type("Finanzamt Österreich\nEinkommensteuerbescheid 2025\n") == "Behörde"
    assert extract.guess_type("Muster GmbH\nRechnung Nr. 7\nBei Fragen geben Sie uns bitte Bescheid.\n") == "Rechnung"
    footer = "Rechnung Nr. 7\nMontage\nMaterial\nGesamt 90,00\nZahlbar sofort\nMuster GmbH\nFinanzamt Musterstadt, StNr. 12 345\n"
    assert extract.guess_type(footer) == "Rechnung"
    assert extract.guess_type("Muster Versicherung AG\nIhre Polizzennummer 12/34\nFolgeprämie 512,64 EUR") == "Versicherung"
    assert extract.guess_type("Mietvertrag\nzwischen Vermieter und Mieter") == "Vertrag"


def test_hotel_and_printed_name():
    assert extract.find_merchant("Hotel Alpenblick\nDorf 12\n5700 Musterdorf\nRechnung 118\n") == "Hotel Alpenblick"
    text = "Tischlerei Grünwald\nHauptplatz 1\nwww.tischlerei-gruenwald.at\noffice@tischlerei-gruenwald.at\nRechnung\n"
    assert extract.find_merchant(text) == "Tischlerei Grünwald"
    # der kurze Firmenname bleibt, wie er bisher aus der Domain kam
    text = "Muster AG für Energie, Verkehr\nwww.muster-ag.at  service@muster-ag.at\nRechnung\n"
    assert extract.find_merchant(text) == "Muster AG"
    assert extract.find_merchant("Bestellung 306-1234567-7654321\nRechnung\nGesamtpreis 39,99 €\n") == "AMAZON"
    # Umlaute und Akzente im Namen des Empfängers
    assert extract.find_merchant("René Muster\nMuster Handel GmbH\n", ("Rene",)) == "Muster Handel GmbH"
