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


@pytest.mark.parametrize("text, want", [
    # Rest eines Ratenplans auf der Handyrechnung, kein Rest dieser Rechnung
    ("Gesamtbetrag inkl. 20% USt 42,90\nRestbetrag Ihrer Geräteraten 285,00", "42.90"),
    ("Zu zahlender Betrag 42,90\nOffener Restbetrag nach dieser Rate 28,50", "42.90"),
    ("Rechnungsbetrag 42,90\nIhr Gerätevertrag\nOffener Restbetrag 285,00", "42.90"),
    ("Gesamtbetrag 1.240,00\nAnzahlung -500,00\nRestbetrag 740,00", "740.00"),
    ("Reisepreis gesamt 1.890,00\nAnzahlung 378,00 fällig sofort\nRestbetrag 1.512,00 fällig 12.06.2026", "1890.00"),
    # „Brutto“ als Gewicht oder Listenpreis …
    ("Bruttogewicht 125,50 kg\nGesamt 9,90", "9.90"),
    ("Brutto 1.250,00 kg\nTara 900,00 kg\nBetrag 36,00", "36.00"),
    ("Brutto 125,50 to\nBetrag 36,00", "36.00"),
    ("Fahrradservice brutto 100,00\nRabatt -10,00\nTotal 90,00", "90.00"),
    ("Summe 100,00\nUVP brutto 180,00", "100.00"),
    ("Brutto-Listenpreis 48.000,00\nGesamt 389,00", "389.00"),
    ("Brutto 3.000,00\nLohnsteuer 900,00\nAuszahlungsbetrag 2.100,00", "2100.00"),
    # … und als Rechnungssumme
    ("Nettobetrag 1.000,00\nUSt 200,00\nBrutto 1.200,00", "1200.00"),
    ("Summe 1.000,00\nUSt 200,00\nBrutto: 1.200,00 €\nUmsatzsteuer gesamt 200,00", "1200.00"),
    ("Nettobetrag 83,33 €\nUSt 20 % 16,67 €\nBrutto 100,00 €\nbezahlt mit PayPal\nOffener Betrag 0,00 €", "100.00"),
    ("Zwischensumme 83,33 €\nUSt 20 % 16,67 €\nBrutto 100,00 €\nGesamtgewicht 12,50 kg", "100.00"),
    ("Netto gesamt 83,33 €\nBrutto 100,00 €\nIhre Ersparnis gesamt 30,00 €", "100.00"),
    ("Nettobetrag 83,33 €\nBrutto 100,00 €\nIm Betrag enthaltene Arbeitskosten 60,00 €", "100.00"),
    ("Nettosumme 83,33 €\nUSt 16,67\nBrutto in EUR 100,00", "100.00"),
    ("Fahrpreis 23,40\nBarzahlung 23,40\nOffener Betrag 0,00", "23.40"),
    ("Zwischensumme 84,00 €\nVersand 5,90 €\nRechnungsbetrag 89,90 € - Versand nach Zahlung", "89.90"),
    # Anzahlung schon bezahlt: Der Rest gilt, auch wenn irgendwo „fällig“ steht
    ("Gesamtbetrag 500,00\nBereits bezahlte Anzahlung 200,00\nRestbetrag 300,00\nDie Anzahlung ist bei Auftragserteilung fällig.",
     "300.00"),
    ("Gesamtbetrag 500,00\nIhre Anzahlung 200,00 (war fällig am 01.03.2026)\nRestbetrag 300,00", "300.00"),
    ("Gesamtbetrag 500,00\nabzgl. Anzahlung (zahlbar bei Auftrag) 200,00\nnoch zu zahlender Restbetrag 300,00", "300.00"),
    # die einzige Summe des Belegs, ohne Euro-Zeichen
    ("Auftragsbestätigung\nAuftragssumme 1.234,00", "1234.00"),
    ("Der Rechnungsbetrag von 89,90 wurde bereits bezahlt.", "89.90"),
    ("Rechnungsbetrag 89,90 bereits bezahlt\nOffener Betrag 0,00", "89.90"),
    ("Fahrpreis 23,40\nBarzahlung 23,40", "23.40"),
    ("Barumsatz 100,00", "100.00"),
    ("Barverkauf 100,00", "100.00"),
    ("Kartenpreis 14,00", "14.00"),
    ("Gesamtbetrag 500,00\nbereits bezahlt 200,00\nOffener Betrag 300,00", "300.00"),
])
def test_only_the_real_total_counts(text, want):
    assert amount("Muster GmbH\n" + text) == want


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


@pytest.mark.parametrize("text, want", [
    # eine andere Rechnung wird nur erwähnt
    ("Schlussrechnung Nr. 77\nDatum: 30.06.2026\nabzgl. Anzahlungsrechnung 2026/021 vom 12.03.2026 -4.800,00", "2026-06-30"),
    ("30.06.2026\nSchlussrechnung\nabzüglich\nRechnung 21 vom 12.03.2026     -4.800,00", "2026-06-30"),
    ("Mahnung\nDatum: 03.12.2026\nUnsere Rechnung Nr. 5512 vom 10.10.2026 ist noch offen", "2026-12-03"),
    ("03.12.2026\nMahnung\nRechnung Nr. 5512 vom 10.10.2026", "2026-12-03"),
    ("1. Teilrechnung vom 01.05.2026\nMusterdorf, 31. August 2026", "2026-08-31"),
    ("Teilrechnung 2 vom 12.03.2026\nRechnungsdatum 05.12.2026", "2026-12-05"),
    # die Überschrift der Rechnung selbst
    ("Angebot vom 01.09.2026\nRechnung Nr. 12/26 vom 02.11.2026", "2026-11-02"),
    ("Angebot 01.09.2026      Rechnung 12 vom 2. November 2026", "2026-11-02"),
    # nur ein schwach bezeichnetes Datum: besser als das einer Veranstaltung oder eines Angebots
    ("Bestelldatum 09.09.2026\nKonzert am 12.12.2026", "2026-09-09"),
    ("Bestellung vom 09.09.2026\nKonzert am 12.12.2026", "2026-09-09"),
    ("Angebot vom 12.03.2026\nDatum / Leistungsdatum: 05.12.2026", "2026-12-05"),
    ("Vorstellung 20.12.2026 15:00\nGekauft: 18.12.2026 20:14", "2026-12-18"),
    ("Reparatur\nDatum: 02.11.2026\nGerät gekauft am 12.03.2026", "2026-11-02"),
    ("20.12.2026\nReisedatum 12.07.2027", "2026-12-20"),
    ("20.12.2026\nGültigkeitsdatum 31.12.2027", "2026-12-20"),
    ("20.12.2026\nDatum Erstzulassung 03.04.2019", "2026-12-20"),
    ("Rechnung Nr.: 4711 vom 02.11.2026\nBestelldatum 28.10.2026", "2026-11-02"),
    ("Rechnung Nr. 4711 vom 02.11.2026\nBestelldatum 28.10.2026\nBei Mahnung 10,- Spesen", "2026-11-02"),
    ("20.12.2026\nGutschrift Nr. 3\nRechnung 12 vom 12.10.2026", "2026-12-20"),
    ("20.12.2026\nZahlungsbestätigung\nRechnung Nr. 12 vom 12.10.2026", "2026-12-20"),
    ("Angebot vom 01.09.2026\nRechnung Nr. 12 vom 02.11.2026\nGutschrift Bonus 3,00", "2026-11-02"),
])
def test_other_dates_do_not_replace_the_document_date(text, want):
    assert extract.find_date("Muster GmbH\n" + text + "\nBetrag 50,00\n").isoformat() == want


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


@pytest.mark.parametrize("text, want", [
    ("Dr. Muster\nRechnung Nr. 5\nEinreichung bei Ihrer Versicherung (Polizze) möglich", "Rechnung"),
    ("Dr. Muster\nHonorarnote\nEinreichung bei Ihrer Versicherung (Polizze) möglich", "Rechnung"),
    ("Autohaus Muster\nRechnungsnummer: 55\nKasko Polizzennummer 12/34", "Rechnung"),
    ("Autohaus Muster\nRechnung-Nr. 55\nPolizze: 55", "Rechnung"),
    ("Autohaus Muster\nRechnung: 55\nPolizze: 55", "Rechnung"),
    ("Autohaus Muster\nRechnung vom 5.5.2026\nPolizze: 55", "Rechnung"),
    ("Muster Versicherung AG\nPrämienvorschreibung\nRechnungsnummer 5\nPolizze 12/34", "Versicherung"),
])
def test_invoice_that_mentions_a_policy(text, want):
    assert extract.guess_type(text) == want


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


@pytest.mark.parametrize("line, want", [
    ("Vielen Dank für deine Bestellung bei Schuhwelt", "Schuhwelt"),
    ("Deine Bestellung von Schuhwelt", "Schuhwelt"),
    ("Bestellbestätigung Schuhwelt", "Schuhwelt"),
    ("Ihre Rechnung von schuhwelt", "Schuhwelt"),
    ("Dein Abo bei Schuhwelt", "Schuhwelt"),
    ("Dein Schuhwelt", "Schuhwelt"),
    ("Hallo von Schuhwelt", "Schuhwelt"),
    ("Online-Shop Schuhwelt", "Schuhwelt"),
    ("Neues auf Schuhwelt", "Schuhwelt"),
    ("Rechnungsadresse\nEva Schuhwelt", "Schuhwelt"),  # Empfänger
    ("Lieferschein Schuhwelt", "Schuhwelt"),
    ("Kundeninformation Schuhwelt", "Schuhwelt"),
    ("Tischlerei Schuhwelt", "Tischlerei Schuhwelt"),
    ("Haus zur Schuhwelt", "Haus zur Schuhwelt"),
])
def test_sentence_ending_with_the_domain_is_not_the_name(line, want):
    assert extract.find_merchant(f"{line}\nwww.schuhwelt.at\nservice@schuhwelt.at\nSumme 50,00\n") == want
