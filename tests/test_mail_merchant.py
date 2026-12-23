"""Händler von Rechnungen aus dem Mailtext (SlipSnap setzt „Von/Datum/Betreff“ darüber) und das Wort „netto“."""
import time

import pytest
from PIL import Image

from app import extract, ocr

PEOPLE = ("Anna", "Paul")


def mail(sender, body, subject="Ihre Rechnung", logo=""):
    return f"{logo}Von            {sender}\nDatum          5. Dezember 2026 um 18:41:02 MEZ\nBetreff        {subject}\n\n\n{body}"


@pytest.mark.parametrize("sender, name", [
    ("Streamio <no-reply@mail.streamio.com>", "Streamio"),
    ("Liefermax.at <noreply@liefermax.at>", "Liefermax"),
    ("Spielwelt-Support <noreply@spielwelt.com>", "Spielwelt"),
    ('"Bergbahn Tickets" <tickets@bergbahn.at>', "Bergbahn"),
    ("rechnung@christbaum-shop.at <rechnung@christbaum-shop.at>", "Christbaum Shop"),
    ("rechnung@christbaum-shop.at", "Christbaum Shop"),
    ("Rechnung <rechnung@musterbau.co.at>", "Musterbau"),
    ("Decathlon Österreich <service@decathlon.at>", "DECATHLON"),
    ("A1 Rechnung <rechnung@a1.net>", "A1"),
    ("Gasthof Drei Kronen <info@dreikronen.at>", "Gasthof Drei Kronen"),
])
def test_sender_is_the_merchant(sender, name):
    text = mail(sender, "Preis netto     45,44 €\nUSt 10%    4,54 €\nGesamt    49,98 €\nwww.spar.at")
    assert extract.find_merchant(text, PEOPLE) == name
    # ältere gespeicherte Texte: „netto“ aus der Preisspalte steht als Logo darüber
    assert extract.find_merchant("NETTO\n" + text, PEOPLE) == name


def test_parking_receipt_by_mail_is_no_netto_receipt():
    body = "Beleg\nParkdauer 2 h\nPreis netto 2,33\nBezahlt mit Visa 2,79 €\n"
    assert extract.find_merchant("NETTO\n" + mail("Parkfix <beleg@parkfix.net>", body), PEOPLE) == "Parkfix"


def test_family_member_in_the_header_is_skipped():
    body = "Musikschule Sonnberg\nRechnung Nr. 881 vom 01.12.2026\nGesamtbetrag 240,00 €\n"
    assert extract.find_merchant(mail("Anna Muster <anna@muster-familie.at>", body), PEOPLE) == "Musikschule Sonnberg"
    # weitergeleitet aus Outlook: darunter steht der Kopf der ursprünglichen Mail
    inner = "Von: Parkfix <beleg@parkfix.net>\nGesendet: 18. Dezember 2026\nAn: Paul Muster <paul@example.org>\nBetreff: Beleg\n\nDanke!\nSumme 2,79 €"
    assert extract.find_merchant(mail("Paul Muster <paul@example.org>", inner), PEOPLE) == "Parkfix"
    # private Adresse einer Person ohne SlipSnap-Konto: der Name nur, wenn im Text kein Händler steht
    assert extract.find_merchant(mail("Oma Muster <oma.muster@gmx.at>", body), PEOPLE) == "Musikschule Sonnberg"
    assert extract.find_merchant(mail("Tischlerei Huber <tischlerei.huber@gmx.at>", "3 Std.  240,00\n"), PEOPLE) == "Tischlerei Huber"
    assert extract.find_merchant(mail("Anna Muster <anna@example.org>", "240,00\n"), PEOPLE) is None


def test_payment_service_names_the_merchant():
    body = "Sie haben 47,80 € gesendet.\nHändler              {}\nSumme     47,80 €\n"
    sender = "service@paypal.at <service@paypal.at>"
    assert extract.find_merchant(mail(sender, body.format("Fahrrad Muster GmbH")), PEOPLE) == "Fahrrad Muster GmbH"
    assert extract.find_merchant(mail(sender, body.format("Paul Muster")), PEOPLE) == "Paypal"
    for other in ("Nr. 4711", "\nTransaktionscode    8XY12345", "    Hinweise an Käufer     keine"):
        assert extract.find_merchant(mail(sender, body.format(other)), PEOPLE) == "Paypal"


@pytest.mark.parametrize("text, name", [
    ("Preis netto 45,44\nMuster Handel GmbH\n", "Muster Handel GmbH"),
    ("NETTO\nMuster Handel GmbH\nBetrag netto 20,00\n", "Muster Handel GmbH"),
    ("Hotel Drei Mohren\nRechnung\n", "Hotel Drei Mohren"),
    ("Drei Kronen Gasthof\nRechnung\n", "Drei Kronen Gasthof"),
    ("NETTO\nFiliale 12\nMilch 1,19\nSUMME 1,19\n", "NETTO"),
    ("NETTO Marken-Discount\nMilch 1,19 B\nNetto 1,11 MwSt 0,08\n", "NETTO"),
    ("NETTO\nMarken-Discount AG & Co. KG\nMilch 1,19 B\nNetto 1,11 MwSt 0,08\n", "NETTO"),
    # Kassenbon mit Steuertabelle
    ("NETTO\nHauptstraße 5\n12345 Musterstadt\nMilch 1,19 B\nSumme 1,19\nBar 2,00\nRückgeld 0,81\nNetto MwSt Brutto\n1,11 0,08 1,19\n", "NETTO"),
    ("NETTO\nHauptstraße 5\n12345 Musterstadt\nMilch 1,19\nSumme 1,19\nVisa 1,19\nNetto MwSt Brutto\n1,11 0,08 1,19\n", "NETTO"),
    # Steuertabelle auf dem Bon eines anderen Ladens, auch wenn „NETTO“ schon als Logo davorgesetzt wurde
    ("Muster Handel GmbH\nMusterweg 5\nPreis\nNetto\nNetto 5,00\nBar 10,00\nRückgeld 5,00\n", "Muster Handel GmbH"),
    ("NETTO\nMuster Handel GmbH\nMusterweg 5\n5020 Musterstadt\nRechnung Nr. 7\nPreis netto 5,00\n", "Muster Handel GmbH"),
    ("Hutchison Drei Austria GmbH\nRechnung\n", "DREI"),
    ("Drei\nwww.drei.at\nRechnung netto 20,00\n", "DREI"),
])
def test_netto_and_drei_only_as_shop(text, name):
    assert extract.find_merchant(text, PEOPLE) == name


def test_netto_column_is_no_logo(monkeypatch, tmp_path):
    img = Image.new("L", (200, 200), 255)
    monkeypatch.setattr(ocr, "_tesseract", lambda src, psm: "Netto\nUSt\n")
    assert ocr._inverted_logo(img, tmp_path, "Muster Handel\nBetrag netto 20,00") is None
    assert ocr._inverted_logo(img, tmp_path, "Filiale 12\nMilch 1,19") == "NETTO"


@pytest.mark.parametrize("lines", [
    ["Von:" + " " * 490 + "x"] * 13,
    ["Händler" + " " * 240 + "x" + " " * 245 + "y"] * 385,
    ["Händler" + "\t" * 200 + "x" + "\t " * 145 + "y"] * 385,
    ["Von: a@gmail.com"] * 11_000,
], ids=["absender", "händler", "händler-tabs", "nur-absender"])
def test_long_gaps_do_not_freeze_the_server(lines):
    """Ein regulärer Ausdruck hält alle anderen Anfragen auf, solange er sucht."""
    start = time.monotonic()
    extract.find_merchant(extract.bounded("\n".join(["Von: x@gmail.com", *lines])), PEOPLE)
    assert time.monotonic() - start < 1


@pytest.mark.parametrize("line, name", [
    ("Händler Muster Shop GmbH", "Muster Shop GmbH"),
    ("  Händler:   Muster Shop GmbH   ", "Muster Shop GmbH"),
    ("Händler\t:\tMuster Shop", "Muster Shop"),
])
def test_payment_service_names_the_merchant(line, name):
    assert extract.find_merchant(f"Von: Zahlfix <beleg@zahlfix.example>\n\n{line}\nBetrag 12,00 €", PEOPLE) == name
