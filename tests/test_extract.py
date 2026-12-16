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
    assert r == {"merchant": None, "date": None, "amount": None, "currency": None, "doc_type": None}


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
