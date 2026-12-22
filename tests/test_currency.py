"""Währung und Vorzeichen: Reisebelege, Eingabe in der App, Gutschriften."""
import pytest

from app import extract


def money(text):
    r = extract.extract(text)
    return r["amount"], r["currency"]


@pytest.mark.parametrize("text, want", [
    ("Restaurant Muster\n9000 St. Gallen\nTotal CHF 78.00\nMastercard CHF 78.00\n", ("78.00", "CHF")),
    ("Shop Muster\nTotal CHF23.45\nTWINT 23.45\n", ("23.45", "CHF")),
    ("Shop Rorschach\nBleifrei 66.33\nTotal CHF 68.93\nTotal EUR 73.40\nBezahlt Visa CHF 68.93\n", ("68.93", "CHF")),
    ("Hotel Muster\nGesamtbetrag CHF 320,00\nEntspricht ca. EUR 335,00\n", ("320.00", "CHF")),
    ("Restaurace\nCelkem Kč 1 298,90\nPlatba kartou 1 298,90\n", ("1298.90", "CZK")),
    ("Restaurace\nPivo 65 Kč\nCelkem 692 Kč\n", ("692.00", "CZK")),
    ("Fürdő\nÖsszesen: 11 500 Ft\nBankkártya 11 500 Ft\n", ("11500.00", "HUF")),
    ("Tesco\nTOTAL £12.80\nVISA £12.80\n", ("12.80", "GBP")),
    ("Invoice\nHosting Example Inc.\nSubtotal $1,060.00\nAmount due $1,060.00 USD\n", ("1060.00", "USD")),
    ("Sklep\nSuma PLN 12,48\nKarta 12,48\n", ("12.48", "PLN")),
    ("Butik\nAtt betala SEK 47,40\n", ("47.40", "SEK")),
    # die Währung steht nur einmal und nicht in der Summenzeile
    ("Kiosk\nTotal 3.50\nBar CHF 10.00\nRückgeld 6.50\n", ("3.50", "CHF")),
    ("Potraviny\nCelkem 692,00\nHotove 1000 Kč\n", ("692.00", "CZK")),
    ("Diner\nCoffee $4.50\n", ("4.50", "USD")),
])
def test_foreign_currency(text, want):
    assert money(text) == want


@pytest.mark.parametrize("text", [
    "BILLA\nSUMME EUR 12,34\nKurs USD 1,08\n",
    "Hosting\nZu zahlender Betrag: 12,34 €\nBei Zahlung in USD oder CHF gilt der Tageskurs.\n",
    "Gasthaus Muster\n2 Bier 9,60\nTotal 12,34\n",
    # keine Währungen: Kilometerstand, Sekunden, Namen, englische Wörter
    "Autohaus Muster\nkm 48.210 KM\nGesamtbetrag 12,34\n",
    "Telefon Muster\nTaktung 30 Sek\nGesamt 12,34\nPLEASE TRY AGAIN\n",
    # ein verlesenes Kürzel oder ein Produktname
    "Café Muster\nCappuccino 12,34\nSumme 12,34\nFilterkaffee 2 Ft\n",
    "Buchhandlung\nBuch \"A $1,00 Story\" 12,34\nSumme 12,34\n",
    "Shop Muster\nSumme 12,34\nUSD 13,50\n",
])
def test_euro_stays_euro(text):
    assert money(text) == ("12.34", "EUR")


def test_dates_on_foreign_receipts():
    assert extract.find_date("Fürdő\n2026.07.14. 10:22\n11 500 Ft").isoformat() == "2026-07-14"
    assert extract.find_date("Diner\n09/14/2026\nTotal $64.46").isoformat() == "2026-09-14"
    assert extract.find_date("Shop\n09/04/2026\nTotal 64,46 €").isoformat() == "2026-04-09"


def test_typed_amounts(admin):
    d = admin.upload("shared").json()["id"]

    def put(amount):
        r = admin.client.patch(f"/api/docs/{d}", json={"amount": amount})
        return r.json()["meta"]["amount"] if r.status_code == 200 else r.status_code
    for typed, stored in (("1.234,56", "1234.56"), ("1.234,56 €", "1234.56"), ("1 234,56", "1234.56"), ("1\u202f234,56", "1234.56"),
                          ("1.500", "1500.00"), ("12.345,6", "12345.60"), ("1,234.56", "1234.56"), ("12.34", "12.34"),
                          ("0,99", "0.99"), ("0.500", "0.50"), ("-49,90", "-49.90"), ("−49,90", "-49.90"), ("EUR 5", "5.00")):
        assert put(typed) == stored, typed
    for typed in ("-", "abc", "1,2,3", "1.23.4", "9E+99999", "NaN", "1234567890"):
        assert put(typed) == 400, typed


def test_currency_can_be_corrected(admin):
    d = admin.upload("shared").json()["id"]
    url = f"/api/docs/{d}"
    m = admin.client.patch(url, json={"amount": "60", "currency": "USD"}).json()["meta"]
    assert (m["amount"], m["currency"]) == ("60.00", "USD")
    assert admin.client.get("/api/docs").json()["summary"] == {"count": 1, "total": "0.00"}  # nicht in den Euro-Summen
    # Betrag allein ändern lässt die Währung stehen, beides zusammen macht daraus einen Euro-Beleg
    assert admin.client.patch(url, json={"amount": "61"}).json()["meta"]["currency"] == "USD"
    admin.client.patch(url, json={"amount": "55,10", "currency": "EUR"})
    assert admin.client.get("/api/docs").json()["summary"]["total"] == "55.10"
    for bad in ("Euro", "eur", "<b>", ""):
        assert admin.client.patch(url, json={"currency": bad}).status_code == 422
    assert admin.client.patch(url, json={"amount": None}).json()["meta"]["currency"] is None


def test_products_only_in_euro():
    from app.routes_docs import _products

    doc = {"created_at": "2026-12-01T00:00:00Z", "meta": {"currency": "CHF", "items": [{"name": "Gipfeli", "qty": 1, "price": "2.20"}]}}
    assert _products([doc]) == []
    doc["meta"]["currency"] = "EUR"
    assert _products([doc])[0]["total"] == "2.20"
    # Betrag auf den abgebuchten Euro-Betrag geändert: die Posten stehen weiter in Kronen auf dem Beleg
    beer = {"doc_date": "2026-08-02", "items": [{"name": "Pivo", "qty": 2, "price": "130.00"}],
            "extracted": {"amount": "692.00", "currency": "CZK"}}
    assert _products([{"meta": {**beer, "amount": "27.85", "currency": "EUR"}}]) == []
    # nur die falsch erkannte Währung berichtigt: dann sind auch die Posten in Euro
    assert _products([{"meta": {**beer, "amount": "692.00", "currency": "EUR"}}])[0]["total"] == "130.00"
