"""Suche an erfundenen Belegen: was jemand eintippt und welche Belege er dann erwartet (heute = 22.12.2026, Dienstag)."""
from datetime import date

import pytest

from app import routes_docs, smart_search

TODAY = date(2026, 12, 22)
# Kürzel: Händler, Betrag, Datum, Art, Notiz, erkannter Text
DOCS = {
    "spar": ("SPAR", "18.40", "2026-11-14", "Kassenbon", "", "SPAR Markt\nVollmilch 1,59 K\nSUMME 18,40"),
    "eurospar": ("EUROSPAR", "72.10", "2026-12-05", "Kassenbon", "", "EUROSPAR www.spar.at\nOlivenöl 8,99\nKräutertee 2,49"),
    "interspar": ("INTERSPAR", "64.30", "2025-12-18", "Kassenbon", "", "INTERSPAR\nSUMME 64,30"),
    "billa": ("BILLA", "41.00", "2026-12-17", "Kassenbon", "", "BILLA dankt\nSie haben heute 3,20 EUR gespart\nPreis inkl. MwSt"),
    "billaplus": ("BILLA PLUS", "99.00", "2025-12-11", "Kassenbon", "", "Ihre Ersparnis 1,00\nJetzt sparen mit der Karte\nSpargel 4,99"),
    "bank": ("Sparkasse Musterstadt", "7.50", "2026-10-02", "Bank", "", "Kontoführung 3. Quartal"),
    "tmobile": ("T-Mobile Austria GmbH", "35.60", "2026-06-05", "Rechnung", "", "Rechnung Nr 900123\nMobil S PLUS"),
    "a1": ("A1", "44.00", "2026-01-15", "Rechnung", "", "A1 Telekom\nMobilfunk Tarif"),
    "drei": ("Drei", "19.90", "2026-02-15", "Rechnung", "", "Hutchison Drei"),
    "obi": ("OBI", "23.95", "2026-06-12", "Kassenbon", "", "OBI Markt\nSchrauben"),
    "tischler": ("Tischlerei Holzinger", "2480.00", "2026-06-10", "Rechnung", "", "Mobil 0676\nGesamt 2.480,00\nzahlbar bis 24.6.2026"),
    "zahnarzt": ("Dr. Müller", "150.00", "2026-03-20", "Gesundheit", "", "Zahnarztpraxis\nHonorarnote 150,00"),
    "kinderarzt": ("Dr. Berger", "120.00", "2026-05-20", "Gesundheit", "Kinderarzt", "Honorarnote"),
    "apotheke": ("Stadtapotheke", "12.34", "2026-12-21", "Kassenbon", "", "Hustensaft 12,34"),
    "haushalt": ("Uniqa", "1234.50", "2026-05-03", "Versicherung", "Haushaltsversicherung", "Prämie 1.234,50"),
    "kfz": ("Generali", "640.00", "2026-02-28", "Versicherung", "", "Kfz-Haftpflichtversicherung"),
    "tv": ("Media Markt", "499.00", "2026-08-30", "Rechnung", "", "Fernseher"),
    "schuhe": ("H&M", "50.00", "2026-09-01", "Kassenbon", "", "Straßenschuhe"),
    "burger": ("McDonald's", "21.70", "2026-07-08", "Kassenbon", "", "Pommes"),
    "regal": ("XXXLutz", "899.00", "2025-11-20", "Rechnung", "Garantie bis 2028", "Regal 899,00"),
    "strom": ("Stadtwerke Muster", "133.00", "2026-02-03", "Rechnung", "", "Strom Teilbetrag"),
    "retour": ("Zalando", "-49.90", "2026-10-20", "Rechnung", "", "Gutschrift zur Rücksendung"),
    "jet": ("JET", "60.00", "2026-12-20", "Kassenbon", "", "Diesel"),
    "omv": ("OMV", "58.20", "2026-12-14", "Kassenbon", "", "Super 95\nJetzt Punkte sammeln"),
    "pizza": ("Pizzeria Luna", "36.50", "2025-12-31", "Kassenbon", "", "Pizza Margherita"),
    "schule": ("Volksschule Süd", "85.00", "2026-09-07", "Sonstiges", "Schikurs Anzahlung", "Schulbücher"),
    "notebook": ("Amazon", "1050.00", "2026-12-10", "Rechnung", "", "Rechnungsnummer AT-2026-0815\nNotebook"),
    "urkunde": ("Standesamt", "14.30", "2019-07-01", "Urkunde", "", "Heiratsurkunde"),
    "cafe": ("Café Linde", "8.40", "2026-12-22", "Kassenbon", "", "Melange"),
}


def _between(a: str, b: str) -> set:
    return {k for k, v in DOCS.items() if a <= v[2] <= b}


def _amount(lo: float, hi: float = 1e9) -> set:
    return {k for k, v in DOCS.items() if lo <= abs(float(v[1])) <= hi}


def _type(t: str) -> set:
    return {k for k, v in DOCS.items() if v[3] == t}


Y26, Y25, DEZ = _between("2026-01-01", "2026-12-31"), _between("2025-01-01", "2025-12-31"), _between("2026-12-01", "2026-12-31")
SPAR = {"spar", "eurospar", "interspar"}
RECHNUNG = _type("Rechnung")
QUERIES = {
    # Händler
    "Spar": SPAR, "spar": SPAR, "EUROSPAR": {"eurospar"}, "interspar": {"interspar"}, "sparkasse": {"bank"}, "obi": {"obi"}, "OBI": {"obi"},
    "billa": {"billa", "billaplus"}, "BILLA PLUS": {"billaplus"}, "billa, spar": set(), "jet": {"jet"}, "omv": {"omv"}, "a1": {"a1"},
    "drei": {"drei"}, "t-mobile": {"tmobile"}, "tmobile": {"tmobile"}, "H&M": {"schuhe"}, "h & m": {"schuhe"}, "hm": {"schuhe"},
    "mcdonalds": {"burger"}, "McDonald’s": {"burger"}, "mediamarkt": {"tv"}, "Media Markt": {"tv"}, "lutz": {"regal"},
    "müller": {"zahnarzt"}, "Mueller": {"zahnarzt"}, "dr müller": {"zahnarzt"}, "Dr. Müller": {"zahnarzt"}, "cafe linde": {"cafe"}, "Café": {"cafe"},
    "Stand": {"urkunde"},
    # Teile von Wörtern
    "apoth": {"apotheke"}, "versicherung": {"haushalt", "kfz"}, "haftpflicht": {"kfz"}, "arzt": {"zahnarzt", "kinderarzt"},
    "schule": {"schule"}, "öl": {"eurospar"}, "tee": {"eurospar"}, "mobilfunk": {"a1"}, "strassenschuhe": {"schuhe"}, "schulbuecher": {"schule"},
    "kfz": {"kfz"}, "margherita": {"pizza"}, "gutschrift": {"retour"}, "900123": {"tmobile"}, "2026-0815": {"notebook"}, "AT-2026-0815": {"notebook"},
    # Arten
    "Rechnungen": RECHNUNG, "Rechnungen 2026": RECHNUNG & Y26, "rechnung dezember": {"notebook"}, "alle Rechnungen von A1": {"a1"},
    "Kassenbons Dezember unter 50": {"billa", "apotheke", "pizza", "cafe"}, "Versicherungen": {"haushalt", "kfz"}, "die Belege vom Spar": SPAR,
    "Belege 2025": Y25, "alle Dokumente": set(DOCS), "alles von Amazon": {"notebook"}, "meine Rechnungen heuer": RECHNUNG & Y26,
    # Tage und Wochen
    "heute": {"cafe"}, "gestern": {"apotheke"}, "vorgestern": {"jet"}, "seit gestern": {"cafe", "apotheke"}, "diese Woche": {"apotheke", "cafe"},
    "letzte Woche": {"billa", "jet", "omv"}, "vorige Woche": {"billa", "jet", "omv"}, "vorletzte Woche": {"notebook"},
    "seit letzter Woche": _between("2026-12-14", "2026-12-31"), "Billa letzte Woche": {"billa"}, "letzten 14 Tage": _between("2026-12-09", "2026-12-22"),
    "in den letzten 30 Tagen": _between("2026-11-23", "2026-12-22"), "letzte zwei Wochen": _between("2026-12-09", "2026-12-22"),
    "19.12.": set(), "20.12.": {"jet"}, "20.12.2026": {"jet"}, "20.12.26": {"jet"}, "am 20.12": {"jet"}, "20. Dezember": {"jet"}, "20 dezember": {"jet"},
    "31.12.": {"pizza"}, "31. Dezember 2025": {"pizza"}, "2026-12-05": {"eurospar"}, "5. Dez.": {"eurospar"}, "3. Mai 2026": {"haushalt"},
    "24.12.": set(), "5.12. und 7.12.": {"eurospar"},
    # Monate
    "Dezember": _between("2025-12-01", "2025-12-31") | DEZ, "Dezember 2026": DEZ, "dez 25": _between("2025-12-01", "2025-12-31"),
    "Spar Dezember": {"eurospar", "interspar"}, "im Feber": {"drei", "kfz", "strom"}, "Feber 2026": {"drei", "kfz", "strom"}, "Jänner": {"a1"},
    "januar": {"a1"}, "Jän. 2026": {"a1"}, "12/2026": DEZ, "12.2026": DEZ, "12/25": _between("2025-12-01", "2025-12-31"), "06/2026": {"tmobile", "obi", "tischler"},
    "letztes Monat": {"spar"}, "letzten Monat": {"spar"}, "voriges Monat spar": {"spar"}, "im vergangenen Monat": {"spar"}, "dieses Monat": DEZ,
    "diesen Monat billa": {"billa"}, "vorletztes Monat": {"bank", "retour"}, "letzte 3 Monate": _between("2026-09-22", "2026-12-22"),
    "letzten drei Monate": _between("2026-09-22", "2026-12-22"), "vom Monat Juni": {"tmobile", "obi", "tischler"}, "Oktober und November": {"bank", "retour", "spar", "regal"},
    "November/Dezember 2026": {"spar"} | DEZ, "Ende November": {"spar", "regal"},
    # Zeiträume
    "Jänner bis März 2026": _between("2026-01-01", "2026-03-31"), "jänner bis märz": _between("2026-01-01", "2026-03-31"),
    "jänner - märz": _between("2026-01-01", "2026-03-31"), "zwischen Mai und Juni": _between("2026-05-01", "2026-06-30"),
    "seit Oktober": _between("2026-10-01", "2026-12-31"), "ab Dezember": DEZ, "seit Anfang Dezember": DEZ, "bis Februar 2026": _between("0", "2026-02-28"),
    "1.12. bis 24.12.": DEZ, "vom 1.12. bis 18.12.": _between("2026-12-01", "2026-12-18"), "1.12.-18.12.": _between("2026-12-01", "2026-12-18"),
    "1.12 bis 18.12": _between("2026-12-01", "2026-12-18"), "1. bis 18. Dezember": _between("2026-12-01", "2026-12-18"),
    "zwischen 1.12. und 15.12.": _between("2026-12-01", "2026-12-15"), "vom 1. bis zum 15.12.": _between("2026-12-01", "2026-12-15"),
    "24.12.2025 bis 15.1.2026": {"pizza", "a1"}, "November bis Jänner": {"spar"} | DEZ, "Oktober 2025 bis Jänner 2026": Y25 | {"a1"},
    "seit 1.12.": DEZ, "ab dem 10.12.": _between("2026-12-10", "2026-12-31"), "bis 24.12.": set(DOCS), "bis März": _between("0", "2026-03-31"), "bis 31.1.2026": _between("0", "2026-01-31"),
    "vor dem 1.1.2026": _between("0", "2025-12-31"), "nach dem 20.12.": {"apotheke", "cafe"},
    # Jahre
    "2025": Y25, "im Jahr 2025": Y25, "heuer": Y26, "heuer Spar": {"spar", "eurospar"}, "letztes Jahr": Y25, "vorigen Jahres": Y25, "Dezember letztes Jahr": {"interspar", "billaplus", "pizza"},
    "letztes Jahr Oktober bis November": {"regal"}, "seit 2026": Y26, "ab 2026": Y26, "bis 2025": Y25 | {"urkunde"}, "vor 2025": {"urkunde"},
    "2025 bis 2026": Y25 | Y26, "2025-2026": Y25 | Y26, "seit letztem Jahr": Y25 | Y26,
    # Beträge
    "über 100": _amount(100), "über 1000": _amount(1000), "über 1.000 €": _amount(1000), "mehr als 1.000 Euro": _amount(1000), "ab 1000": _amount(1000),
    "ab 2000": {"tischler"}, "ab € 500": _amount(500), "mindestens 500": _amount(500), "> 500": _amount(500), "unter 20 €": _amount(0, 20), "bis 20": _amount(0, 20),
    "bis 20 Euro": _amount(0, 20), "bis zu 20 Euro": _amount(0, 20), "höchstens 20 €": _amount(0, 20), "max 20": _amount(0, 20), "zwischen 40 und 70 Euro": _amount(40, 70), "40-70 €": _amount(40, 70),
    "40 bis 70": _amount(40, 70), "zwischen 1.000 und 2.000 €": _amount(1000, 2000), "50 €": {"schuhe"}, "50,- €": {"schuhe"}, "50,-": {"schuhe"}, "€50": {"schuhe"},
    "EUR 50": {"schuhe"}, "12,34": {"apotheke"}, "12.34": {"apotheke"}, "12,34 €": {"apotheke"}, "€ 12,34": {"apotheke"}, "1.234,50 €": {"haushalt"},
    "1.234,50": {"haushalt"}, "1234,50": {"haushalt"}, "2.480": {"tischler"}, "2480": {"tischler"}, "49,90": {"retour"}, "49,90 €": {"retour"}, "-49,90 €": {"retour"},
    "ca. 60 €": {"interspar", "jet", "omv"}, "ungefähr 500": {"tv"},
    # alles zusammen
    "Spar Dezember über 50 €": {"eurospar", "interspar"}, "Spar unter 20 € 2026": {"spar"}, "Rechnungen heuer über 1.000 €": {"tischler", "notebook"},
    "Arzt 2026 unter 130": {"kinderarzt"}, "seit März 2026 über 500 €": {"haushalt", "tischler", "notebook"}, "billa 2025 bis 100 €": {"billaplus"},
    "Tischlerei Holzinger über 1000 Juni": {"tischler"}, "Garantie": {"regal"}, "fernseher media markt august": {"tv"}, "Ausgaben Dezember 2026": DEZ,
}


def _search(q: str) -> set:
    f = routes_docs.Filters(q=q, month=None, merchant=None)
    out = set()
    for key, (merchant, amount, day, kind, notes, text) in DOCS.items():
        doc = {"meta": {"title": merchant, "merchant": merchant, "amount": amount, "doc_date": day, "doc_type": kind, "notes": notes},
               "owner": {"name": "Kim"}}
        if f.query.match(day, amount) and routes_docs._matches(doc, text, f.terms):
            out.add(key)
    return out


@pytest.mark.parametrize("q", QUERIES)
def test_query(q, monkeypatch):
    class Day(date):
        @classmethod
        def today(cls):
            return cls(TODAY.year, TODAY.month, TODAY.day)
    monkeypatch.setattr(smart_search, "date", Day)
    assert sorted(_search(q)) == sorted(QUERIES[q])
