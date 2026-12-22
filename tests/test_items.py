"""Einzelposten von Kassenbons (erfundene Bons in der Schreibweise der Ketten)."""
import time

import pytest

from app import ai_vision, extract


def items(text):
    return [(i["name"], i["qty"], i["price"]) for i in extract.find_items(text)]


@pytest.mark.parametrize("text, want", [
    # SPAR: Steuerkennzeichen K, Menge über „alter Preis“, Gutschein ohne Kennzeichen
    ("""EUROSPAR
VOLLMILCH 1L 1,59 K
HAFERDRINK
2 x 2,19 4,38 B
FRISCHKAESE
2 x 1,45
alter Preis: 2,90 2,30 A
GEMUESEMIX TK 5,12 K
Gutscheinrabatt -1,56
SUMME: 11,83""", [("VOLLMILCH 1L", 1, "1.59"), ("HAFERDRINK", 2, "4.38"), ("FRISCHKAESE", 2, "2.30"),
                  ("GEMUESEMIX TK", 1, "5.12"), ("Gutscheinrabatt", 1, "-1.56")]),
    # die Texterkennung verschluckt das „x“ und klebt das Kennzeichen an den Preis
    ("SPAR\nHAFERDRINK\n2 2,19 4,38B\nSUMME 4,38", [("HAFERDRINK", 2, "4.38")]),
    # BILLA: Dezimalpunkt, Kennzeichen vor dem Preis
    ("BILLA\nApfelsaft klar C 0.89\nPFANDFLASCHE D 0.30\nMarmelade B 2.79\nSumme EUR 3.98",
     [("Apfelsaft klar", 1, "0.89"), ("PFANDFLASCHE", 1, "0.30"), ("Marmelade", 1, "2.79")]),
    ("BILLA\nTomaten 0.812 kg 1.62 B\nRabattsammler -25% -0.37 A\nSumme EUR 1.25",
     [("Tomaten 0.812 kg", 1, "1.62"), ("Rabattsammler -25%", 1, "-0.37")]),
    # dm: Menge und Einzelpreis vor dem Namen, Ziffer als Kennzeichen
    ("dm\nDuschgel 300ml 0,95 1\n2x 1,65 Feuchttücher 3,30 1\nSUMME EUR 4,25",
     [("Duschgel 300ml", 1, "0.95"), ("Feuchttücher", 2, "3.30")]),
    # Lidl: Einzelpreis x Menge hinter dem Namen
    ("LIDL\nJoghurt Natur 0,85 x 3 2,55 B\nPreisvorteil -0,50\nzu zahlen 2,05", [("Joghurt Natur", 3, "2.55"), ("Preisvorteil", 1, "-0.50")]),
    # Rabatt nach der Zwischensumme; danach zählt nichts Positives mehr
    ("BAUHAUS\nSchrauben 9,95 1\nZwischensumme 9,95\nPLUS CARD 5% -0,50\nMwSt-Basis 9,45\nSUMME EUR 9,45",
     [("Schrauben", 1, "9.95"), ("PLUS CARD 5%", 1, "-0.50")]),
    ("Diner\n2 Burger 27.90\n1 Lemonade 4.50\nSubtotal 32.40\nTax 3.32\nTotal $35.72", [("Burger", 2, "27.90"), ("Lemonade", 1, "4.50")]),
    # Menge vor dem Namen, Preis in der Zeile darunter
    ("Spielwaren Muster\n1 Bausteine\n21,90\n1 Puzzle 11,50\n2 Malbuch 7,80\nGesamt 41,20",
     [("Bausteine", 1, "21.90"), ("Puzzle", 1, "11.50"), ("Malbuch", 2, "7.80")]),
    # Ziffer gehört zum Namen, wenn nur ein Artikel so beginnt
    ("SPAR\n7 Days Croissant 1,29 A\nMilch 1,59 K\nBrot 2,99 A\nSUMME 5,87",
     [("7 Days Croissant", 1, "1.29"), ("Milch", 1, "1.59"), ("Brot", 1, "2.99")]),
    ("SPAR\n7 Days Croissant 1,29 A\nSUMME 1,29", [("7 Days Croissant", 1, "1.29")]),
    ("SPAR\n10 er Eier 3,49 A\n2 kg Kartoffeln 3,99 A\nSUMME 7,48", [("10 er Eier", 1, "3.49"), ("2 kg Kartoffeln", 1, "3.99")]),
    ("Gasthaus\n1 Suppe 4,50\n2 Kaffee 3,50 7,00\nGesamt 11,50", [("Suppe", 1, "4.50"), ("Kaffee", 2, "7.00")]),
    ("Tankstelle\nDiesel 42,31 l x 1,599 67,65 A\nSUMME 67,65", [("Diesel", 42.31, "67.65")]),
    # Uhrzeit und Datum mit Punkt sind keine Preise, wenn der Bon Kommas druckt
    ("Gasthaus\nTisch 4 18.30\nBonus bis 31.12\nSuppe 4,50\nGesamt 4,50", [("Suppe", 1, "4.50")]),
    ("Outlet\nSakko 199,99\nstatt 249,99\nSUMME 199,99", [("Sakko", 1, "199.99")]),
])
def test_chain_formats(text, want):
    assert items(text) == want


def test_no_items_after_the_total():
    text = "Konditorei\nTorte 4,20\nSumme 4,20\nTrinkgeld 0,80\nBankomat 5,00\nNetto 3,50 0,70 4,20\n"
    assert items(text) == [("Torte", 1, "4.20")]


def test_ai_keeps_discount_items():
    out = ai_vision.validate({"total": "8.00", "items": [
        {"name": "Kaffee", "qty": 1, "price": "8.99"}, {"name": "Rabatt 20%", "qty": 1, "price": "-1.99"},
        {"name": "Milch", "qty": 1, "price": -0.0}, {"name": "x", "price": "-1e30"}]})
    assert [(i["name"], i["price"]) for i in out["items"]] == [("Kaffee", "8.99"), ("Rabatt 20%", "-1.99"), ("Milch", "0.00")]
    assert ai_vision.validate({"total": "-8.00"})["amount"] is None


def test_very_long_lines_are_fast():
    start = time.monotonic()
    extract.extract("SPAR\nSumme 1,00\n" + "1,23 " * 20000 + "a")
    assert time.monotonic() - start < 2
