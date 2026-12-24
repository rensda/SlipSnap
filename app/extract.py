"""Erkennung von Händler, Datum, Betrag und Dokumentart aus OCR-Text."""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from datetime import date
from decimal import Decimal, InvalidOperation

MONTHS = {
    "jan": 1, "jän": 1, "jänner": 1, "januar": 1, "feb": 2, "februar": 2, "mär": 3, "märz": 3, "maerz": 3,
    "apr": 4, "april": 4, "mai": 5, "jun": 6, "juni": 6, "jul": 7, "juli": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "okt": 10, "oktober": 10, "nov": 11, "november": 11,
    "dez": 12, "dezember": 12,
}

KNOWN_MERCHANTS = [
    "BILLA PLUS", "BILLA", "SPAR", "EUROSPAR", "INTERSPAR", "HOFER", "LIDL", "PENNY", "MPREIS", "UNIMARKT",
    "ALDI", "REWE", "EDEKA", "NETTO", "KAUFLAND", "dm", "BIPA", "MÜLLER", "IKEA", "OBI", "BAUHAUS", "HORNBACH",
    "LAGERHAUS", "MEDIAMARKT", "MEDIA MARKT", "SATURN", "LIBRO", "THALIA", "XXXLUTZ", "MÖBELIX", "KIKA", "LEINER",
    "H&M", "ZARA", "C&A", "DEICHMANN", "HERVIS", "INTERSPORT", "DECATHLON", "SHELL", "OMV", "BP", "ENI", "JET",
    "TURMÖL", "AVIA", "MCDONALD'S", "BURGER KING", "STARBUCKS", "AMAZON", "APOTHEKE", "ÖBB", "A1", "MAGENTA",
    "DREI", "WIEN ENERGIE", "EVN", "VERBUND", "ASFINAG",
]

# Adresszeilen sind kein Händlername: Straße + Hausnummer oder PLZ + Ort
ADDRESS = re.compile(
    r"(stra(ss|ß)e|str\.|gasse|weg|platz|allee|ring|ufer|zeile|g(ü|ue)rtel|kai|damm|chaussee)\s*\d"
    r"|^\s*(a-|d-|at-|de-)?\d{4,5}\s+[a-zäöü]",
    re.I,
)
# Eigenmarken, die eindeutig auf eine Kette hinweisen (wenn das Logo nicht lesbar ist)
HOUSE_BRANDS = [
    (re.compile(r"\bS[- ]?BUDGET\b|\bSPAR ?(NATUR|BIO|PREMIUM|VITAL|VEGGIE|ENJOY)", re.I), "SPAR"),
    (re.compile(r"\bAmazon (EU|Media|Services)\b|\b\d{3}-\d{7}-\d{7}\b"), "AMAZON"),  # Firmenname bzw. Bestellnummer
    # Firmenname der ASFINAG, wenn das Logo nur als Bild vorliegt
    (re.compile(r"Autobahnen[-\s]*und\s*Schnellstra(ß|ss)en", re.I), "ASFINAG"),
]
WEB_DOMAIN = re.compile(r"(?:www\.|@|https?://)(?:[a-z0-9äöü-]+\.){0,5}?([a-z0-9äöü-]+)\.(?:at|de|com|eu|ch)\b", re.I)

TOTAL_WORDS = re.compile(
    r"(?=[zgrestbkcöu])"  # Anfangsbuchstaben: überspringt alles andere viel schneller
    r"(zu\s*(?:be)?zahlen|gesamtbetrag|rechnungsbetrag|endbetrag|gesamtsumme|summe|gesamt|total|betrag|zahlbetrag|"
    r"\bbar(?:zahlung|verkauf|umsatz)?\b|(?<!chip)(?<!speise)(?<!straßen)karte(?:n(?:preis)?)?\b|brutto|"
    r"celkem|összesen|ukupno|skupaj|\bsuma\b)",
    re.I,
)
# Was tatsächlich zu zahlen ist, schlägt jede Zwischen- und Gesamtsumme (Schlussrechnung nach Anzahlung)
PAYABLE = re.compile(r"noch\s*(?:offen\b|zu\s*(?:be)?zahlen)|zu\s*(?:be)?zahlender|zu\s*überweisen|restbetrag|offener\s*betrag|"
                     r"zahlungsbetrag|zahlbetrag|vorschreibungsbetrag|amount\s*due", re.I)
SKONTO = re.compile(r"skonto|bei\s*zahlung\s*(?:bis|binnen|innerhalb)", re.I)
# Summen, die nie der Rechnungsbetrag sind
NO_TOTAL = re.compile(r"(versicherungs|deckungs|bau)summe|versicherungswert|gutschrift aus|vormonat|vorperiode|"
                      r"(?:restbetrag|offen).*nach\s*(?:dieser\s*)?zahlung\b|\bbrutto-?\s?gewicht|\bbrutto\W*\d[\d.,]*\s*(?:kg|to?)\b|"
                      r"^(?=.*(?:gutschein|geschenk|guthaben|\brate|raten|finanzierung)).*restbetrag", re.I)
# „Brutto 1.200,00“ ist eine Summe, „UVP brutto 180,00“ und „Brutto-Listenpreis 180,00“ nur ein Preis
GROSS = re.compile(r"\W*brutto\W*(?:(?:in\W+)?eur\W*|\(?ink?c?l\D*(?:\d{1,2}\s*%\D*)?)?(?:\d|$)", re.I)
# solche Zeilen kommen auch nach der Bruttosumme noch, ohne sie zu ersetzen
NO_GROSS = re.compile(r"steuer|enthalten|ersparnis|sparen|\d\s*(?:kg|h|std|stk)\b", re.I)
PAYMENT_WORDS = re.compile(r"(bankomat|kreditkarte|maestro|visa|mastercard|debitkarte|kartenzahlung|ec-karte|girocard)", re.I)
# höchstens drei Tausendergruppen, sonst quadratische Laufzeit bei „111 111 111 …“
AMOUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.\s]\d{3}){1,3}|\d{1,3}(?:[,'’]\d{3}){1,3}(?=\.)|\d+)[,.](\d{2})"
                    r"(?![.,]?\d|\s*%)")  # nicht in Datumsangaben wie 14.11.2026, kein Steuersatz wie 20,00 %
DATE_NUM = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)")
DATE_ISO = re.compile(r"(?<!\d)(20\d{2})[-.](\d{2})[-.](\d{2})(?!\d)")  # auch ungarisch „2026.08.21.“
DATE_TEXT = re.compile(r"(?<!\d)(\d{1,2})\.?\s+([A-Za-zäÄöÖüÜ]{3,9})\.?\s+(\d{4})", re.I)


MAX_LINE = 500  # Zeichen
MAX_TEXT = 200_000
MAX_AMOUNT = Decimal(10) ** 9  # Beträge ab hier sind falsch gelesen (gleiche Grenze wie beim Eintippen)


def bounded(text: str) -> str:
    """Text für die Erkennung begrenzen, normale Dokumente bleiben unverändert. Während eines Regex-Treffers steht
    der ganze Server, und pdftotext liefert beliebig lange Zeilen. In überlangen Zeilen fallen zuerst die
    Auffüll-Leerzeichen weg (der Betrag steht oft ganz rechts), von sehr langem Text bleiben Anfang und Ende."""
    text = "\n".join(l if len(l) <= MAX_LINE else re.sub(r"\s{4,}", "   ", l)[:MAX_LINE] for l in text.splitlines())
    if len(text) > MAX_TEXT:  # breite Tabellen bestehen großteils aus Auffüll-Leerzeichen
        text = re.sub(r"[^\S\n]{4,}", "   ", text)
    if len(text) <= MAX_TEXT:
        return text
    half = MAX_TEXT // 2
    return text[:half].rpartition("\n")[0] + "\n" + text[-half:].partition("\n")[2]


def _to_decimal(whole: str, cents: str) -> Decimal | None:
    try:
        amount = Decimal((whole if whole.isdigit() else re.sub(r"[.,'’\s]", "", whole)) + "." + cents)
    except InvalidOperation:
        return None
    return amount if amount < MAX_AMOUNT else None


# Wird erhöht, wenn sich die Felderkennung verbessert: gespeicherte Dokumente werden dann aus ihrem
# schon erkannten Text neu ausgewertet (vom Benutzer geänderte Felder bleiben).
VERSION = 6

# Manche PDFs (z. B. Salzburg AG) setzen Ziffern einzeln: „120 , 00“ statt „120,00“
SPACED_AMOUNT = re.compile(r"(?<=\d) +([,.]) +(?=\d{2}(?!\d))")
# „EUR 12,-“, „45.-“
DASH_CENTS = re.compile(r"(?<=\d)[,.](?:-{1,2}|–|—)(?![\d-])")


def _at_number(names: str) -> re.Pattern:
    return re.compile(rf"(?<![A-Za-z])(?:{names})[\s:.]*[-−]?\d|\d\s*(?:{names})(?![A-Za-z])")


# Fremdwährungen von Reisebelegen: Kürzel direkt vor oder nach einer Zahl, nur groß geschrieben („30 Sek“ ist keine Währung)
CODES = {"CHF": "CHF|SFr", "CZK": "CZK|K[čc]", "HUF": "HUF|Ft", "USD": r"USD|\$", "GBP": "GBP|£", "PLN": "PLN|z[łl]",
         "DKK": "DKK", "SEK": "SEK", "NOK": "NOK", "TRY": "TRY|₺", "RON": "RON", "RSD": "RSD", "BAM": "BAM"}
CURRENCIES = {code: _at_number(names) for code, names in CODES.items()}
FOREIGN = _at_number("|".join(CODES.values()))  # irgendeine davon
EURO = re.compile(r"€|(?<![a-z])euro?(?![a-z])", re.I)
# „1 777 Ft“, „692 Kč“: Beträge ohne Nachkommastellen
WHOLE_FOREIGN = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ .]\d{3}){1,3}|\d+)(?=\s?(?:Ft|HUF|K[čc]|CZK)(?![A-Za-z]))")


def tidy_numbers(text: str) -> str:
    text = WHOLE_FOREIGN.sub(r"\1,00", text)
    return DASH_CENTS.sub(",00", SPACED_AMOUNT.sub(r"\1", text))


# Summenbegriffe, die die Texterkennung bei fetter Bonschrift um einen Buchstaben verfehlt („5 besant 84,00“)
FUZZY_TOTALS = ("gesamt", "summe")
FUZZY_WORD = re.compile(r"(?<![A-Za-zÄÖÜäöüß])[A-Za-zÄÖÜäöü]{4,7}(?![A-Za-zÄÖÜäöüß])")


# Typische Verwechslungen der Texterkennung bei Bonschrift
CONFUSED = {frozenset(p) for p in ("bg", "nm", "ft", "ce", "il", "ao", "sa")}


def _one_off(a: str, b: str) -> bool:
    """Ein Zeichen ersetzt, eingefügt oder entfernt – oder höchstens zwei typische Verwechslungen."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [frozenset((x, y)) for x, y in zip(a, b) if x != y]
        return len(diff) == 1 or (len(diff) == 2 and all(d in CONFUSED for d in diff))
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _fix_total_words(line: str) -> str:
    if not AMOUNT.search(line) or TOTAL_WORDS.search(line):
        return line
    fixed = {w: total for w in set(FUZZY_WORD.findall(line)) for total in FUZZY_TOTALS if _one_off(w.lower(), total)}
    return FUZZY_WORD.sub(lambda m: fixed.get(m[0], m[0]), line) if fixed else line


def _amounts(line: str) -> list[Decimal]:
    return [a for a in (_to_decimal(*m.groups()) for m in AMOUNT.finditer(line)) if a is not None]


# einmal übersetzt: find_amount fragt das für jede Zeile
_STRONG_TOTAL = re.compile(r"zu\s*zahlen|zahlungsbetrag|gesamtbetrag|rechnungsbetrag|endbetrag|gesamtsumme", re.I)
_INCLUDED = re.compile(r"\bin(k|c)l", re.I)
_PART_WORD = re.compile(r"\b(bar(?:zahlung)?|karte|\w*karten(?:preis)?|gegeben|rückgeld|retour|mwst|ust|netto)\b", re.I)
_SUBTOTAL = re.compile(r"zwischensumme|subtotal", re.I)
_PREPAID = re.compile(r"auftragssumme|bereits\s*bezahlt", re.I)
_TIP = re.compile(r"\b(trinkgeld|tip)\b", re.I)


def find_amount(text: str) -> Decimal | None:
    lines = [_fix_total_words(l) for l in tidy_numbers(text).splitlines() if l.strip()]
    candidates: list[tuple[int, Decimal]] = []  # (Gewicht des Begriffs, Betrag)
    gross: list[tuple[int, Decimal]] = []  # „Brutto 1.200,00“: gilt wie eine Summe, wenn danach keine mehr kommt
    rests: list[Decimal] = []  # „Restbetrag“
    for i, line in enumerate(lines):
        total, payment = TOTAL_WORDS.search(line), PAYMENT_WORDS.search(line)
        payable = PAYABLE.search(line)
        if not (total or payment or payable) or NO_TOTAL.search(line):
            continue
        amounts = _amounts(line)
        if not amounts and i + 1 < len(lines):
            # OCR trennt Begriff und Betrag manchmal in zwei Zeilen
            nxt = lines[i + 1]
            if (not re.search(r"[A-Za-zÄÖÜäöü]{4,}", AMOUNT.sub("", nxt)) or re.search(r"€|eur", nxt, re.I)) \
                    and not re.search(r"\b(mwst|ust)\b", nxt, re.I):
                amounts = _amounts(nxt)
        if not amounts:
            continue
        if not any(amounts) and re.search(r"offen|restbetrag", line, re.I):
            continue  # „Offener Betrag 0,00“: schon bezahlt
        skonto = SKONTO.search(line)
        if payable and any(amounts) and not skonto:
            weight = 4
        elif not total:
            weight = 1
        else:
            # stärkere Begriffe zuerst
            weight = 3 if _STRONG_TOTAL.search(line) and not skonto else 2
            if weight < 3 and not _INCLUDED.search(line) and _PART_WORD.search(line):
                weight = 1
            if _SUBTOTAL.search(line):
                weight = 1  # danach kommen noch Rabatte
            if all(w.lower() == "brutto" for w in TOTAL_WORDS.findall(line)):
                if GROSS.match(line):
                    gross.append((2, max(amounts)))
                    continue
                weight = 0
        if _PREPAID.search(line):
            weight = max(weight - 1, 1)  # nur, wenn sonst keine gleich starke Summe da ist
        if weight == 4 and "restbetrag" in line.lower():
            rests.append(max(amounts))
            continue
        if weight > 1 and any(amounts) and not skonto and not NO_GROSS.search(line):
            gross.clear()
        candidates.append((weight, max(amounts)))
    # ein Rest gilt nur nach schon bezahlter Anzahlung und ist nie höher als die Rechnung (sonst gehört er zu einem Ratenplan)
    bill = max((a for w, a in candidates if w > 2), default=MAX_AMOUNT)
    if rests and any(re.search(r"anzahlung(?!.*restbetrag).*(?:fällig|zahlbar)", l, re.I) and _amounts(l)
                     and not re.search(r"abzgl|abzüglich|bezahlt|erhalten|\bwar\b|[-−]\s?\d", l, re.I) for l in lines):
        bill = Decimal(0)  # Anzahlung noch offen
    candidates += gross + [(4 if a <= bill else 2, a) for a in rests]
    if any(w for w, _ in candidates):
        # Gasthaus: Bankomat 80,00 = Gesamt 74,80 + Trinkgeld 5,20 -> bezahlt wurden 80,00
        paid = {a for l in lines if PAYMENT_WORDS.search(l) for a in _amounts(l)}
        tips = [a for l in lines if _TIP.search(l) for a in _amounts(l)][:20]
        candidates += [(4, a + t) for _, a in candidates for t in tips if t and a + t in paid]
        best = max(w for w, _ in candidates)
        totals = [a for w, a in candidates if w == best]
        # „Total CHF 68.93 / Total EUR 73.40“: der mit Karte bezahlte Betrag gilt
        amount = max([a for a in totals if a in paid] or totals)
        return amount if amount in paid else _without_skonto(lines, amount, [a for w, a in candidates if w > 1])
    # Rückfall: größter Betrag mit EUR/€ bzw. einer Fremdwährung im Text
    return max((a for line in lines if re.search(r"€|eur", line, re.I) or FOREIGN.search(line) for a in _amounts(line)),
               default=max((a for _, a in candidates), default=None))


# --- Gutschriften -------------------------------------------------------------
REFUND_WORD = re.compile(r"gutschrift|storno-?(?:rechnung|beleg|bon)|rechnungskorrektur|(?:rück)?erstattung|rückzahlung|retoure|"
                         r"rücknahme|rückgabe")
REFERENCE = re.compile(r"-|nr|nummer|vom|für|zu|zur|rechnung|bestellung|bon|.*\d.*")
# Ohne gedrucktes Minus zählt die Überschrift nur mit Nummer oder Bezug („Rückgabe: 12.12.“ ist ein Termin) …
REFUND_DOC = re.compile(r"(?=.*\d)(?:.*(?:gutschrift|storno|rechnungskorrektur)|"
                        r"(?=.*\b(?:nr|nummer|bestellung|rechnung|bon)\b).*(?:erstattung|retoure))", re.I)
# … oder mit einem zweiten Merkmal im Text
REFUND_PROOF = re.compile(r"gutschrifts-?(?:nr|nummer|datum|betrag)|erstattungsbetrag|gesamterstattung", re.I)
CREDITED = re.compile(r"betrag wird (?!.*\b(?:nicht|kein))[^.\n]*(?:gutgeschrieben|erstattet)", re.I)
# Merkmale einer gewöhnlichen Rechnung oder eines Einkaufs; „zu Rechnung 12“ ist nur der Bezug
BILL_MARKS = re.compile(r"(?<!zu )(?<!zur )(?<!zu der )\brechnung(?!skorrektur)|zahlbar|fällig|zahlen|abgebucht|abbuchung|einzug|"
                        r"überweisen sie|rückgeld|gegeben|trinkgeld|nachzahlung|buchung", re.I)
# Bank, Zahlungsdienst und Haushaltsbuch zeigen auch Ausgaben mit Minus
BANK = re.compile(r"kontoauszug|kontostand|saldo|überweisung|lastschrift|umsätze|transaktion|paypal|kreditkartenabrechnung|"
                  r"ausgaben|haushalts(?:buch|kasse)|\biban\b", re.I)
PAID_OUT = re.compile(rf"auszahlung|\bbar\b|\bkarte\b|{PAYMENT_WORDS.pattern}", re.I)
SIGNED = re.compile(rf"(?:(?<!\S)[-−](?:€|EUR)?(?={AMOUNT.pattern})|(?<!\S)(?:€|EUR)?(?={AMOUNT.pattern}[-−](?!\S)))")
TOTAL_ONLY = re.compile(r"summe|gesamt(?:betrag|summe|erstattung)?|total|(?:rechnungs|end|erstattungs|gutschrifts|auszahlungs)betrag|"
                        r"inklusive|inkl|brutto|mwst|ust|eur|euro", re.I)


def _signed(line: str) -> set[Decimal]:
    """Beträge mit direkt angehängtem Minus („-49,99“, „120,00-“). „- 49,99“ oder „-----49,99“ ist nur ein Strich."""
    return {a for m in SIGNED.finditer(line) if not line[:m.start()].rstrip().endswith(("-", "−", "–", "—", "_", ".."))
            and (a := _to_decimal(*AMOUNT.match(line, m.end()).groups())) is not None}


def _refund_title(cell: str) -> bool:
    """Überschrift nur aus dem Begriff und höchstens Nummer, Datum oder Bezug („Gutschrift Nr. 7“, „RETOURE“)."""
    first, *rest = re.findall(r"[^\s:;,.()/]+", cell.lower()) or [""]
    return bool(REFUND_WORD.fullmatch(first)) and all(REFUND_WORD.fullmatch(w) or REFERENCE.fullmatch(w) for w in rest)


def is_refund(text: str, amount: Decimal) -> bool:
    """Gutschrift nur, wenn es sicher ist: Minus direkt an der Summe, oder der Beleg heißt selbst so."""
    text = tidy_numbers(text)
    if not REFUND_WORD.search(text.lower()) and not SIGNED.search(text):
        return False
    lines = [_fix_total_words(l) for l in text.splitlines() if l.strip()]
    first = next((i for i, l in enumerate(lines) if _amounts(l)), len(lines))
    titles = [cell for l in lines[:first] for cell in re.split(r"\s{3,}", l.strip()) if _refund_title(cell)]
    signed = [(l, _signed(l)) for l in lines]
    minus = [l for l, s in signed if amount in s and all(map(TOTAL_ONLY.fullmatch, re.findall(r"[^\W\d_]+", l)))]
    if minus:
        total = [l for l in minus if TOTAL_WORDS.search(l)]  # „-54,30 €“ allein ist keine Summe, so zeigen Bank-Apps Ausgaben
        positive = {a for l, s in signed for a in _amounts(l) if a not in s}
        if titles and (total or not any(TOTAL_WORDS.search(l) for l, s in signed if amount in set(_amounts(l)) - s)):
            return True
        if total and not titles and not BANK.search(text):
            above = lines[:lines.index(total[0])]  # die Summenzeile selbst ist kein Artikel („Gesamtbetrag -54,30“)
            paid = sum(Decimal(i["price"]) for i in find_items("\n".join(above)))
            if paid == -amount or sum(a for l, s in signed[:len(above)] for a in s) == amount and not positive:
                return True
            # ohne Überschrift darf nichts dagegensprechen (weder die Artikel noch ein gleicher oder höherer Betrag ohne Minus),
            # und das Minus muss mehr sein als ein Strich vor der Summe: direkt am €-Zeichen, auch an der Auszahlung oder „Storno“
            return paid != amount and max(positive, default=0) < amount and (
                any(re.search(r"[-−](?:€|EUR)\d", l) for l in total)
                or any(amount in s and PAID_OUT.search(l) or l.strip(" *:-").lower() == "storno" for l, s in signed))
    if not titles or BILL_MARKS.search(text):
        return False
    return any(map(REFUND_DOC.match, titles)) or bool(REFUND_PROOF.search(text)) \
        or any("gutschrift" in t.lower() for t in titles) and bool(CREDITED.search(text))


# --- Pfandbon ----------------------------------------------------------------
# Bon des Leergutautomaten: Das Geld kommt zurück. Das Minus hängt an der Art und entsteht erst beim Lesen
# (routes_docs._serialize). Hier bleiben die Beträge wie gedruckt, damit sie auch mit einer anderen Art stimmen.
DEPOSIT = "Pfandbon"  # Schlüssel der Art; „Leergutbon“ ist nur ein anderes Wort dafür
_RETURNED = r"(?:ihr)?(?:leergut|leergebinde|gebinde|(?:einweg|mehrweg|flaschen)?pfand)"
_GIVEN_BACK = r"(?:rück(?:gabe|nahme)|annahme|retoure?)"
SLIP_NAME = re.compile(rf"{_RETURNED}(?:{_GIVEN_BACK}(?:bon|beleg)|bon|gutschein)|leergutbeleg")
# Ohne Überschrift zählen nur Posten, die sicher Rückgabe sind: „Einwegpfand 0,25“ hat jemand bezahlt
# „×“ steckt schon in \W. Zusätzlich in der Gruppe wären „×××…“ auf unzählige Arten teilbar (endlose Laufzeit)
GIVEN_BACK = re.compile(rf"\W*(?:\d+\s*[x×]?\s*)?(?:leergut|leergebinde|{_RETURNED}\W?{_GIVEN_BACK})(?:\W+(?:\d+|stk|stück|x))*\W*", re.I)
CONTAINER = re.compile(r"pfand|leergut|gebinde|\bfl\b|flasche|kiste|kasten|kästen|\bdosen?\b|\bpet\b|einweg|mehrweg|träger|\brahmen\b|\bkeg\b", re.I)
UNIT_DEPOSIT = Decimal("0.50")  # so viel kostet höchstens das Pfand einer Flasche
# Bezahlt und versteuert wird nur an der Kassa: Auf einem Einkauf ist der eingelöste Pfandbon bloß eine Zeile
BOUGHT = re.compile(rf"{PAYMENT_WORDS.pattern}|rückgeld|wechselgeld|\bgegeben\b|\bgeg\.|trinkgeld|(?<!aus)zu\s?zahlen|"
                    r"barzahlung|kontaktlos|mwst|m\.w\.st|\bust\b(?!-?\s?id)|steuer(?!-?\s?(?:nr|nummer|id))|"
                    r"^[^\w\n]*(?:(?:bar|karte)\b[^\n]*\d[.,]\d\d|(?:retour|zurück)\W{1,20}(?:eur\W{0,20})?\d+[.,]\d\d|bar[^\w\n]*$)", re.I | re.M)
# Uhrzeit, Datum und Füllmenge sind keine Beträge („04.12.2026 17.45“, „PET 1,50 l“)
NO_MONEY = re.compile(rf"{DATE_NUM.pattern}(?:\s+\d{{1,2}}[.:]\d{{2}}(?!\d))?|(?<![\d.,])\d{{1,2}}[.:]\d{{2}}\s*uhr|"
                      r"(?<![\d.,])\d{1,2},\d{1,3}\s?(?:l|lt|ltr|liter)\b", re.I)
SUM_WORD = re.compile(rf"{TOTAL_ONLY.pattern}|betrag|pfand(?:betrag|summe|wert)|(?:bon)?wert|(?:ihr)?guthaben|auszuzahlen|auszahlung|(?:end|bon)(?:summe|betrag)|gutschein", re.I)
# Beiwerk neben der Summe: „Summe 13 Stück“, „Sie erhalten“, „Summe in €“
SUM_FILLER = re.compile(r"\b\d+\s*(?:stk|stück|st|gebinde|flaschen)\b\.?|\b(?:in|ihr|sie|erhalten|anzahl(?:\s*\d+)?)\b", re.I)
_CHAIN = re.compile("|".join(sorted((re.sub(r"[\W_]", "", n.lower()) for n in KNOWN_MERCHANTS), key=len, reverse=True)))


def _names_slip(cell: str) -> bool:
    """Steht nur der Name des Bons da? Nummer, Datum, Betrag und die Handelskette davor zählen nicht, einen Lesefehler
    verträgt es: „LEERGUT-BON Nr. 0815“, „**Pfandbon** vom 04.12.2026“, „Leergutb0n“, „L E E R G U T B O N“."""
    if len(cell) > 80:
        return False
    core = re.sub(r"[\W_]+", "", AMOUNT.sub("", cell).lower())
    if len(core) < len("pfandbon") - 1:
        return False
    core = re.sub(r"(?:nr|vom|datum|uhr|eur|automat|filiale|terminal|stück|stk|wert|betrag|\d)+$", "", core).replace("0", "o")
    chain = _CHAIN.match(core)
    # „Pfandbons“ (Werbetext) und „Leergutbox“ (Ware) sind keine Lesefehler
    return any(SLIP_NAME.fullmatch(c) or c[-1:] not in "sx" and any(_one_off(c, n) for n in ("leergutbon", "pfandbon"))
               for c in (core, core[chain.end():] if chain else ""))


def _cells(line: str) -> list[str]:
    return re.split(r"\s{3,}|\|", line)


def is_deposit_name(name: str) -> bool:
    """Heißt eine selbst angelegte Art so?"""
    return name.strip().lower() in ("pfandbon", "pfandbons", "leergutbon", "leergutbons")


def _sold(text: str) -> bool:
    """Zahlung, Steuer oder eine zugesandte Rechnung: Das druckt nur, wer etwas verkauft."""
    low = re.sub(r"(?:ver|an)rechnung", "", text.lower())  # „Zur Verrechnung an der Kassa“
    return bool(BOUGHT.search(text) or INVOICE_WORD.search(low) or POSTED.search(re.sub(r"auszahlbar|(?<=\w)einzug", "", low)))


def _is_container(item: dict) -> bool:
    return bool(CONTAINER.search(item["name"])) or abs(Decimal(item["price"])) <= UNIT_DEPOSIT * Decimal(item["qty"])


def _listed(items: list[dict]) -> Decimal:
    return abs(sum((Decimal(i["price"]) for i in items), Decimal(0)))


def _counted(lines: list[str]) -> list[dict]:
    """Posten aus Menge mal Pfand je Stück. In schiefen Scans und manchen PDFs rutscht die Betragsspalte in die Nachbarzeile,
    manchmal auch der Name."""
    found = [m for l in lines if (m := ITEM_QTY_FIRST.match(l.strip()) or QTY_ALONE.match(l.strip()))]
    return [{"name": re.sub(rf"\s+{_P}\W*$", "", m[3] or NAMELESS)[:80], "qty": float(m[1]), "price": f"{int(m[1]) * _dec(m[2]):.2f}"}
            for m in found[:MAX_ITEMS]]


def _sum_line(line: str) -> bool:
    """Neben dem Betrag steht höchstens ein Summenbegriff: „€ 12,60“, „Summe EUR 3,25“, aber nicht „32 6,60“ (Zwischensumme)."""
    rest = SUM_FILLER.sub("", AMOUNT.sub("", line))
    words = re.findall(r"[^\W\d_]+", rest)
    if TOTAL_WORDS.search(rest):
        words = [w for w in words if w.lower() not in ("pfand", "leergut")]  # „Summe Leergut“
    return all(map(SUM_WORD.fullmatch, words)) and (not re.search(r"\d", rest) or any(map(TOTAL_WORDS.fullmatch, words)))


def _grand(line: str) -> bool:
    """Gesamtsumme, nicht „Summe Flaschen“."""
    return bool(TOTAL_WORDS.search(line)) and all(map(TOTAL_ONLY.fullmatch, re.findall(r"[^\W\d_]+", AMOUNT.sub("", line))))


def _explained(lines: list[str], amounts: list[set[Decimal]], items: list[dict], top: Decimal) -> bool:
    """Gehört jeder Betrag zu Leergut oder zu einer Summe? Der Name steht daneben oder in der Zeile darüber. Artikel, die
    find_items nicht als solche lesen kann („Käse“, darunter „13,00“), verraten so den Einkauf."""
    label = ""
    for line, found in zip(lines, amounts):
        words = [w for w in re.findall(r"[^\W\d_]{2,}", AMOUNT.sub("", line)) if not EURO.fullmatch(w)]
        label = line if words else label
        if found - {top} and not (TOTAL_WORDS.search(line) or CONTAINER.search(label) or words and all(map(SUM_WORD.fullmatch, words))
                                  or any(i["name"] in label for i in items)):
            return False
    return True


def read_slip(text: str) -> dict | None:
    """Betrag und Posten eines Pfandbons, sonst None. Lieber einen übersehen als einen Einkauf umdrehen: Der Bon nennt
    sich selbst so oder listet nur Rückgaben, und kein Posten und kein Betrag spricht dagegen."""
    text = tidy_numbers(text)
    lines = [_fix_total_words(l) for l in text.splitlines() if l.strip()]
    if not lines or MAIL_FROM.fullmatch(lines[0]):
        return None
    amounts: list[set[Decimal]] = []
    above: set[Decimal] = set()  # über der Überschrift steht höchstens der Gesamtbetrag, nie ein Artikel
    title = None
    for i, line in enumerate(lines):
        amounts.append(set(_amounts(NO_MONEY.sub(" ", line))))
        if any(map(_names_slip, _cells(line))):
            title = i
            break
        above |= amounts[i]
        if len(above) > 1:
            break
    if title is None and not re.search(r"leerg|pfand", text, re.I) or title is not None and _signed(lines[title]):
        return None  # „Leergutbon -4,20“ zieht eine Kassa ab, der Automat druckt neben den Namen kein Minus
    if _sold(text):
        return None
    amounts += [set(_amounts(NO_MONEY.sub(" ", l))) for l in lines[len(amounts):]]  # erst jetzt: Die meisten Texte sind kein Pfandbon
    sums = [i for i, l in enumerate(lines) if amounts[i] and (i == title or _sum_line(l))]
    # Nach der Summe kommt höchstens Werbung
    end = max((i for i in sums if TOTAL_WORDS.search(lines[i])), default=len(lines) - 1) + 1
    skip = {title, *sums}
    items = find_items("\n".join(l for i, l in enumerate(lines[:end]) if i not in skip))
    totals = set().union(*(amounts[i] for i in sums if i < end))
    marked = set().union(*(amounts[i] for i in sums if i < end and (TOTAL_WORDS.search(lines[i]) or EURO.search(lines[i]))))
    named = set().union(*(amounts[i] for i in sums if i < end and TOTAL_WORDS.search(lines[i])))
    printed = set().union(*amounts[:end])
    counted = _counted(lines[:end]) if title is not None else []
    nameless = any(i["name"] == NAMELESS for i in counted)
    # Der Gesamtbetrag kann neben irgendetwas gerutscht sein. Fehlt bei einem Posten der Name, darf das nur die Handelskette sein
    if counted and named <= {total := _listed(counted)} == {max(printed, default=None)} and all(
            _is_container(i) or Decimal(i["price"]) == total and (
                not nameless or _CHAIN.fullmatch(re.sub(r"[\W_]+", "", i["name"].lower()))) for i in items) and (
            not nameless or _explained(lines[:end], amounts, counted, total)):
        items, totals = counted, {total}  # die Rechnung geht auf, auch wenn die Beträge rechts verrutscht sind
    elif title is not None:
        grand = set().union(*(amounts[i] for i in sums if _grand(lines[i])))
        below = amounts[title + 1] if title + 1 < end and not re.search(r"[^\W\d_]{2}|€", lines[title + 1]) else set()
        # Neben oder unter dem Namen steht ein anderer Betrag als die Summe: Der Bon ist nur eine Zeile des Einkaufs
        if grand and any(own and not own & grand for own in (amounts[title], below)):
            return None
        if not _explained(lines[:end], amounts, items, max(printed, default=None)):
            return None
        if not named and len(items) > 1:  # „Gesamtpfand 3,25“ unter den Posten ist die Summe, kein weiterer Posten
            last = Decimal(items[-1]["price"])
            if last == sum(Decimal(i["price"]) for i in items[:-1]) and (
                    len(items) > 2 or re.search(r"pfand|leergut", items[-1]["name"], re.I)):
                items.pop()
                totals.add(last)
    if title is None:
        if not items or not all(GIVEN_BACK.fullmatch(i["name"]) for i in items):
            return None
    elif not all(map(_is_container, items)):
        return None
    if not items and marked:  # Summe ganz oben, Posten darunter
        items = [i for i in find_items("\n".join(lines[end:])) if _is_container(i)]
        if _listed(items) > max(marked):
            items = []
    listed = _listed(items)
    if printed and not totals and not items:
        return None  # nur ein Text über Pfandbons
    # Zwischensummen je Gebindeart sehen genauso aus wie die Summe: Die Summe der Posten gilt, wenn sie gedruckt ist
    amount = listed if listed in totals else max(marked or totals or {listed})
    signed = set().union(*map(_signed, lines[:end]))
    if (max({listed, *printed}) > amount or listed != amount < _listed(counted) or signed and amount > sum(signed)
            or title is None and listed not in totals or title is not None and amounts[title] and amount not in amounts[title]):
        return None  # Der Einkauf war teurer als die Summe: Der Pfandbon ist darauf nur eingelöst
    return {"amount": (-amount if amount in signed else amount) or None, "items": items}


def is_deposit_slip(text: str, ai_text: str = "", ai_items: list[dict] = ()) -> bool:
    """Texterkennung und KI zusammen: Eine muss den Bon Pfandbon nennen, die andere darf keinen Einkauf zeigen. Die KI
    liest den ganzen Bon, die Texterkennung manchmal nur ein Stück davon."""
    if not all(map(_is_container, ai_items)):
        return False
    if read_slip(ai_text):
        return not _sold(text) and (read_slip(text) is not None or all(map(_is_container, find_items(tidy_numbers(text)))))
    if read_slip(text) is None or _sold(ai_text) or not all(map(_is_container, find_items(tidy_numbers(ai_text)))):
        return False
    # Die KI hat den Bon samt Namen und Beträgen gelesen, und es war keiner: Die Texterkennung hat nur ein Stück davon
    return not (_amounts(ai_text) and any(any(map(_names_slip, _cells(l))) for l in ai_text.splitlines()))


def money_back(found: dict) -> dict:
    """Betrag und Einzelposten eines Pfandbons als Minus."""
    def minus(amount: str | None) -> str | None:
        return f"-{amount}" if amount and not amount.startswith("-") and amount.strip("0.") else amount

    if found.get("amount"):
        found["amount"] = minus(found["amount"])
    if found.get("items"):
        found["items"] = [{**i, "price": minus(i.get("price"))} for i in found["items"]]
    return found


def _foreign(text: str) -> str | None:
    """Die am häufigsten genannte Fremdwährung."""
    if not FOREIGN.search(text):
        return None
    counts = {code: len(pat.findall(text)) for code, pat in CURRENCIES.items()}
    return max(counts, key=counts.get)


def find_currency(text: str, amount: Decimal) -> str:
    """Währung aus der Zeile mit dem Betrag, Summenzeilen zuerst. Steht dort keine, gilt EUR, außer der Beleg
    nennt nirgends Euro, aber eine andere Währung."""
    text = tidy_numbers(text)
    if not FOREIGN.search(text):
        return "EUR"
    lines = [l for l in text.splitlines() if amount in _amounts(l)]
    for line in sorted(lines, key=lambda l: not TOTAL_WORDS.search(l)):
        if EURO.search(line):
            return "EUR"
        # nur die Währung am Betrag selbst, nicht die an anderen Zahlen der Zeile („Buch "A $1,00 Story" 12,00“)
        if code := _foreign(AMOUNT.sub(lambda m: m[0] if _to_decimal(*m.groups()) == amount else "", line)):
            return code
    # ein einzelnes „Ft“ oder „$“ abseits des Betrags ist meist verlesen oder ein Produktname
    code = None if EURO.search(text) else _foreign(text)
    return "EUR" if not code or code in ("HUF", "USD") and len(CURRENCIES[code].findall(text)) < 2 else code


def _without_skonto(lines: list[str], amount: Decimal, totals: list[Decimal]) -> Decimal:
    """Ist der Betrag schon um das Skonto gekürzt („Zahlbetrag 1.164,00“ bei 3 % von 1.200,00), gilt der volle."""
    totals = list(dict.fromkeys(t for t in totals if t > amount))[:20]
    for line in lines if totals else ():
        if not re.search("skonto", line, re.I):
            continue
        cut = _amounts(line)
        rates = [Decimal(p.replace(",", ".")) for p in re.findall(r"(\d{1,2}(?:[.,]\d{1,2})?)\s*%", line)][:5]
        for full in totals:
            if full - amount in cut or any(abs(full * (100 - p) / 100 - amount) < Decimal("0.05") for p in rates):
                return full
    return amount


def _valid(y: int, m: int, d: int) -> date | None:
    if y < 100:
        y += 2000
    try:
        dt = date(y, m, d)
    except ValueError:
        return None
    if not (2000 <= dt.year <= date.today().year + 1):
        return None
    return dt


def find_date(text: str) -> date | None:
    found: list[tuple[int, date]] = []
    for m in DATE_ISO.finditer(text):
        if dt := _valid(int(m[1]), int(m[2]), int(m[3])):
            found.append((m.start(), dt))
    us = CURRENCIES["USD"].search(text) and not EURO.search(text)  # „09/14/2026“ ist Monat/Tag/Jahr
    for m in DATE_NUM.finditer(text):
        day, month = (m[2], m[1]) if us and "/" in m[0] else (m[1], m[2])
        if dt := _valid(int(m[3]), int(month), int(day)):
            found.append((m.start(), dt))
    for m in DATE_TEXT.finditer(text):
        month = MONTHS.get(m[2].lower().rstrip("."))
        if month and (dt := _valid(int(m[3]), month, int(m[1]))):
            found.append((m.start(), dt))
    if not found:
        return None

    found.sort(key=lambda f: f[0])
    # 1. ausdrücklich als Rechnungsdatum bezeichnet: das erste Datum nach dem Begriff (gleiche Zeile oder die zwei darunter)
    for label in DATE_LABEL.finditer(text):
        end = label.end() + len("\n".join(text[label.end():label.end() + 400].split("\n")[:3]))
        i = bisect_left(found, label.end(), key=lambda f: f[0])
        if i < len(found) and found[i][0] < end:
            return found[i][1]
    # 2. Zeile „Datum …“ ohne Fälligkeit, Lieferung, Zeitraum usw., 3. Überschrift „Rechnung 7 vom …“,
    # 4. „Bestelldatum“, „Datum/Leistungsdatum“, „gekauft am“, 5. irgendein Datum
    first: dict[int, date] = {}  # Zeilenanfang → erstes Datum der Zeile
    for pos, dt in found:
        first.setdefault(text.rfind("\n", 0, pos) + 1, dt)
    text += "\n"
    lines = [(text[a:text.index("\n", a)].lower(), dt) for a, dt in first.items()]
    plain = [(l, dt) for l, dt in lines if not OTHER_DATE.search(l)]
    labelled = [dt for l, dt in plain if ("datum" in l or PLACE_DATE.search(l)) and not re.search(r"bestell|auftrag", l)]
    at = {} if OTHER_DOC.search(text) else dict(found)
    titled = [at[m.end()] for m in INVOICE_OF.finditer(text) if m.end() in at]
    weak = [dt for l, dt in lines if re.search(r"datum|\bgekauft", l)
            and not re.search(r"fällig|zahlbar|liefer|geburt|abbuch|gültig|zulassung|reise|beginn|einzug", l)]
    return (labelled or titled or weak or [dt for _, dt in plain] or [found[0][1]])[0]


DATE_LABEL = re.compile(r"(?:rechnungs|ausstellungs|gutschrifts)-?datum|invoice\s*date|date\s*paid|datum\s*der\s*rechnung", re.I)
# nur am Zeilen- oder Spaltenanfang und ohne Betrag dahinter: „Teilrechnung 2 vom …“, „unsere Rechnung 7 vom …“ und
# „Rechnung 5 vom … -4.800,00“ nennen eine andere Rechnung
INVOICE_OF = re.compile(r"(?:^[^\S\n]*|[^\S\n]{3})rechnung:?[^\S\n](?:nr\.?:?[^\S\n]{0,20})?[\w/-]{0,30}[^\S\n]{0,20}"
                        rf"vom[^\S\n]{{1,20}}(?=\d)(?!.*{AMOUNT.pattern})", re.I | re.M)
# Überschrift eines anderen Belegs: „Rechnung 12 vom …“ meint darin die ursprüngliche Rechnung
OTHER_DOC = re.compile(r"^[^\S\n]*(?:\d\.[^\S\n]?)?(?:mahnung|zahlungserinnerung|zahlungsbestätigung|gutschrift\b(?!.*,\d\d\b))",
                       re.I | re.M)
OTHER_DATE = re.compile(r"fällig|zahlbar|liefer|geb(urt|oren|\.)|gültig|beginn|leistung|zulassung|(\b|an|ab)reise|"
                        r"einzug|abbuch|abgebucht|zahlungs(termin|ziel|frist)|zeitraum|^\s*zu[rm]?\s+(bon|rechnung)")
PLACE_DATE = re.compile(r"(^|\s{2})[a-zäöüß][a-zäöüß./ -]{2,30},\s*(am\s*)?\d{1,2}\.\s?(\d|[a-zä])")  # „Wien, am 14. April 2026“


# Ketten, deren Name auch ein gewöhnliches Wort ist („Preis netto“, „Drei Kronen“): (ganze Zeile, sicheres Merkmal im Text)
SHOP_WORDS = {
    "NETTO": (re.compile(r"\W*N ?E ?T ?T ?O(?:\W+(?:MARKEN|CITY|FILIALE|ONLINE).*)?\W*"), r"netto\s*marken|netto-online"),
    "DREI": (re.compile(r"\W*(?:HUTCHISON )?DREI(?:\W+(?:AUSTRIA|ÖSTERREICH|SHOP|STORE|HUTCHISON).*)?\W*"), r"drei\.at|hutchison"),
}


def just_a_word(name: str, text: str) -> bool:
    """„Netto“ allein in einer Zeile ist nicht die Kette, wenn das Wort im Text noch einmal steht (Preisspalte)."""
    return name in SHOP_WORDS and not re.search(SHOP_WORDS[name][1], text, re.I) \
        and len(re.findall(rf"\b{name}", text, re.I)) > 1


def known_merchant(lines: list[str]) -> str | None:
    """Bekannte Kette in den Zeilen finden – auch wenn die Texterkennung beim Logo
    Zeichen anhängt ("EUROSPARIQ"), Ziffern statt Buchstaben liest ("EUR0SPAR")
    oder gesperrte Schrift trennt ("E U R O S P A R")."""
    best = None
    for i, line in enumerate(lines):
        up = line.upper()
        fixed = re.sub(r"(?<=[A-ZÄÖÜ])0|0(?=[A-ZÄÖÜ])", "O", up)
        compact = re.sub(r"[\s.]", "", fixed)
        for name in KNOWN_MERCHANTS:
            if name in SHOP_WORDS and not SHOP_WORDS[name][0].fullmatch(fixed):
                continue
            n = re.escape(name.upper())
            # kürzere Namen (BILLA, OBI, dm …) nur als ganzes Wort, lange dürfen bis zu 2 Zeichen Rest haben
            tail = r"(?![A-ZÄÖÜ])" if len(name) < 7 else r"(?![A-ZÄÖÜ]{3})"
            pat = r"(?<![A-ZÄÖÜ])" + n + tail
            pos = re.search(pat, fixed)
            if not pos and len(name) >= 5:
                pos = re.search(pat, compact)
            if pos:
                key = (i, pos.start(), -len(name))
                if best is None or key < best[0]:
                    best = (key, name)
    return best[1] if best else None


# Satzteile wie „Wir sind für Sie rund um die Uhr kostenlos erreichbar“ sind nie ein Händlername
SENTENCE = re.compile(r"\b(wir|sie|ihr|ihre|ihnen|für|und|bei|um|die|der|das|uhr|erreichbar|kundenservice|"
                      r"rückfragen|herrn?|frau|sehr|geehrte[rn]?|vielen|dank)\b", re.I)
# … und auch „Deine Bestellung von Zalando“ und „Hallo Zalando“ nicht: ein kleingeschriebenes Wort mitten in der Zeile
# oder ein typischer Anfang von Bestellmails
GREETING = re.compile(r"(?<!\S)(?!(?:zum|zur|am|im|da|de|di|la|le|van)\s)[a-zäöüß]+\s|(?i:bestell|bestätigung|newsletter|konto\b|"
                      r"lieferschein|rücksend|information|neuigkeit|auftrag|angebot|\b(?:dein|mein|euer|unser)\w*|\b(?:von|hallo|danke|"
                      r"willkommen|shop|team)\b)")
GENERIC_DOMAINS = {"gmail", "gmx", "yahoo", "outlook", "hotmail", "icloud", "live", "aon", "chello", "google",
                   "apple", "microsoft", "facebook", "instagram", "youtube", "wko", "help", "post", "gv", "or"}
LEGAL = {"ag": "AG", "gmbh": "GmbH", "kg": "KG", "og": "OG", "se": "SE", "eu": "EU"}


def domain_merchant(text: str) -> str | None:
    """Unbekannter Absender, Logo nur als Bild: die mehrfach genannte Web-/Mail-Domain wird zum Namen
    (www.salzburg-ag.at, kundenservice@salzburg-ag.at → „Salzburg AG“)."""
    counts: dict[str, int] = {}
    for d in WEB_DOMAIN.findall(text):
        d = d.lower()
        if d not in GENERIC_DOMAINS and len(d) >= 3:
            counts[d] = counts.get(d, 0) + 1
    if not counts:
        return None
    best, n = max(counts.items(), key=lambda kv: kv[1])
    if n < 2:
        return None
    return _domain_name(best)


def _domain_name(domain: str) -> str:
    return " ".join(LEGAL.get(w, w.upper() if len(w) <= 3 else w.capitalize()) for w in domain.split("-") if w)


# Mindestens ein Wort aus drei Buchstaben – Reste wie „oo ar“ aus Schatten oder Knicken sind kein Name
WORD = re.compile(r"[A-Za-zÄÖÜäöüß]{3}")
LEGAL_FORM = re.compile(r"\b(KG|GmbH|GesmbH|Ges\.m\.b\.H\.|AG|OG|e\.U\.|SE|OHG|UG)\b\.?$")
# Texterkennung liest die Rechtsform am Zeilenende oft falsch („TandlB K6“, „TandlB Kb“)
LEGAL_MISREAD = re.compile(r"(?<=[A-Za-zäöüß] )K[6b]$")


def _strip_noise(line: str) -> str:
    """Rahmen- und Störzeichen am Zeilenrand entfernen („| TandlB KG ©“ → „TandlB KG“)."""
    line = re.sub(r"^[^\wÄÖÜäöü]+|[^\wÄÖÜäöü)]+$", "", line.strip())
    return re.sub(r"(?:\s+\S)+$", "", line)  # einzelne Zeichen am Ende („TandlB KG 5“)


# Überschrift des Empfängerblocks: die folgenden Zeilen sind Kunde/Adresse, nie der Händler
RECIPIENT_HEAD = re.compile(r"rechnungsadresse|lieferadresse|rechnungsempf[aä]nger|leistungsempf[aä]nger|"
                            r"kundenadresse|^\s*(an|kunde|empf[aä]nger)\s*:", re.I)
COUNTRY = re.compile(r"(austria|österreich|oesterreich|deutschland|germany|schweiz|switzerland|italien|italy)", re.I)
# Rechtsform irgendwo in der Zeile (Firmenzeile in Kopf oder Fußzeile)
LEGAL_ANY = re.compile(r"(?<![A-Za-zÄÖÜäöü])(GmbH|GesmbH|Ges\.m\.b\.H\.?|AG|KG|OG|SE|OHG|UG|e\.U\.|Ltd\.?|Inc\.?|B\.V\.|S\.A\.|"
                       r"S\.r\.l\.|& Co\.?(?: ?K\w{0,2}G)?)(?![A-Za-zÄÖÜäöü])")


# Zeilen, die kein Name sind – „tel“ und „bon“ nur am Wortanfang, sonst fiele jedes „Hotel“ und „Carbon“ weg
NO_NAME = r"rechnung|beleg|kassa|\bbon\b|datum|\btel(?:efon|\.|:|\b)|www|http|\buid|filiale|^bezahlt$|^verkauft von"


def _plain(s: str) -> str:
    """Kleinschreibung ohne Akzente („René“ → „rene“)."""
    return "".join(ch for ch in unicodedata.normalize("NFD", s.lower()) if not unicodedata.combining(ch))


def _is_person(line: str, people: tuple[str, ...]) -> bool:
    """Name eines SlipSnap-Benutzers (Empfänger der Rechnung, nie der Händler)."""
    words = set(re.findall(r"[a-zß]+", _plain(line)))
    if not words or len(words) > 3:
        return False
    for name in people:
        parts = set(re.findall(r"[a-zß]+", _plain(name)))
        if parts and parts <= words:
            return True
    return False


def _firm_line(lines: list[str], people: tuple[str, ...]) -> str | None:
    """Firmenzeile mit Rechtsform, z. B. aus der Fußzeile „Vorwerk Home & Co. KmG | Verenastr. 39 | …“."""
    for line in filter(LEGAL_ANY.search, lines):
        for part in re.split(r"\s*[|·•]\s*|\s{3,}", line):
            clean = _strip_noise(part)
            letters = sum(ch.isalpha() for ch in clean)
            if (LEGAL_ANY.search(clean) and letters >= 4 and len(clean) <= 60 and not ADDRESS.search(clean)
                    and not _is_person(clean, people) and not SENTENCE.search(clean)
                    and not re.search(NO_NAME + r"|@", clean, re.I)):
                return clean
    return None


def _slug(name: str) -> str:
    """Schreibweise in Web-Adressen: „Grünwald & Co“ → „gruenwaldco“."""
    name = name.lower().replace("ö", "oe").replace("ü", "ue").replace("ä", "ae").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]", "", name)


# Rechnung als Mailtext: mail_pdf setzt „Von/Datum/Betreff“ darüber; aus Outlook weitergeleitet folgt ein zweiter Kopf
# Leerraum hier und beim Händler mit „*+“/„++“ (ohne Zurückgehen), sonst dauert eine Zeile voller Leerzeichen Sekunden
MAIL_FROM = re.compile(r"\s*+Von:?\s++(.*?)\s*+<?([^<>\s@]+)@([\w-]+(?:\.[\w-]+)+)>?\s*")
MAIL_HEAD = re.compile(r"\s*(?:Von|Datum|Gesendet|An|Betreff)\b")
MAIL_ROLE = re.compile(r"(?:^|[\s_-]+)(?:support|kunden(?:service|dienst)|rechnung(?:en)?|tickets|team|billing|no-?reply|newsletter)$|"
                       r"\.(?:at|de|com|eu|ch)$", re.I)
FREEMAIL = {"gmail", "googlemail", "gmx", "yahoo", "outlook", "hotmail", "icloud", "live", "aon", "chello", "web", "me"}


def _mail_merchant(lines: list[str], people: tuple[str, ...], depth: int) -> str | None:
    """Absender der Mail – hat sie jemand aus der Familie weitergeleitet, zählt nur der Inhalt darunter."""
    head = [l for l in lines[:14] if MAIL_HEAD.match(l)]
    body = "\n".join([l for l in lines[:14] if not MAIL_HEAD.match(l)] + lines[14:])
    label = re.search(r"^[ \t]*+Händler[ \t]*+:?[ \t]*+(?<=[ \t])(\S.{1,58}\S)[ \t]*+$", body, re.I | re.M)  # Zahlungsdienst nennt den Händler
    if label and WORD.search(label[1]) and not _is_person(label[1], people) and not re.search(r"^(?:nr|id|nummer)\b|\s{3}", label[1], re.I):
        return label[1]
    private = None
    for sender in filter(None, map(MAIL_FROM.fullmatch, head)):
        name, user, domain = sender[1].strip(" \"'"), sender[2], sender[3].lower().split(".")[:-1]
        name = "" if "@" in name else name
        if _is_person(name or user, people):
            continue
        shop = known_merchant([name])
        for _ in range(2):
            name = MAIL_ROLE.sub("", name)
        if domain[-1] in FREEMAIL:
            private = private or (name if WORD.search(name) else None)
            continue
        if len(domain) > 1 and domain[-1] in ("co", "or", "gv", "ac"):
            domain.pop()
        return shop or (name if WORD.search(name) else _domain_name(domain[-1]))[:60]
    return find_merchant(body, people, depth + 1) or private


def find_merchant(text: str, people: tuple[str, ...] = (), depth: int = 0) -> str | None:
    """depth: wie oft die Mail schon als weitergeleitet erkannt wurde"""
    all_lines = [l for l in text.splitlines() if l.strip()]
    words = {name for name in SHOP_WORDS if just_a_word(name, text)}
    if any(map(ADDRESS.search, all_lines[1:2])):
        words.discard(all_lines[0].strip().upper())  # ganz oben, gleich darunter die Anschrift: der Laden selbst
    all_lines = [l for l in all_lines if l.strip().upper() not in words]
    if all_lines and depth < 5 and MAIL_FROM.fullmatch(all_lines[0]):
        return _mail_merchant(all_lines, people, depth)
    head = all_lines[:8]  # Händler steht oben
    found = known_merchant(head[:4])
    if found:
        return found
    # Logo oft nur als Bild: dann verrät die Web- oder Mail-Adresse den Händler (z. B. www.spar.at)
    domains = {d.lower() for d in WEB_DOMAIN.findall(text)}
    for name in KNOWN_MERCHANTS:
        slug = _slug(name)
        if len(slug) >= 3 and slug in domains:
            return name
    for pattern, name in HOUSE_BRANDS:
        if pattern.search(text):
            return name
    skip = set()
    for i, line in enumerate(head):
        if RECIPIENT_HEAD.search(line):
            skip.update(range(i + 1, i + 7))  # Name, Straße, Ort, Land (plus Zeilen der Nachbarspalte)
    from_domain = domain_merchant(text)
    if from_domain:
        # steht der Name im Kopf („Tischlerei Grünwald“ zu gruenwald.at), dann wie aufgedruckt
        slug = _slug(from_domain)
        for part in (p for i, l in enumerate(head) if i not in skip for p in re.split(r"\s*[|·•,]\s*|\s{3,}", l)):
            clean = _strip_noise(part)
            if len(slug) >= 4 and _slug(clean).endswith(slug) and len(clean) <= 60 and not ADDRESS.search(clean) and (
                    _slug(clean) == slug or not SENTENCE.search(clean) and not GREETING.search(clean)
                    and not re.search(NO_NAME + "|@", clean, re.I)):
                return clean
        return from_domain
    for i, line in enumerate(head):
        clean = _strip_noise(line)
        letters = sum(ch.isalpha() for ch in clean)
        if i in skip or _is_person(clean, people) or RECIPIENT_HEAD.search(clean) or COUNTRY.fullmatch(clean):
            continue
        if re.fullmatch(r"(eur|euro|chf|usd|€)\s*", clean, re.I):
            continue  # Spaltenkopf der Beträge
        if letters >= 3 and letters / max(len(clean), 1) > 0.6 and not ADDRESS.search(clean) and not re.search(
            NO_NAME, clean, re.I
        ) and not SENTENCE.search(clean) and WORD.search(clean):
            if letters <= 4:
                # kurz wie ein gelesenes Logo („JKB“): steht darunter der Firmenname mit Rechtsform, den nehmen
                firm = next((c for c in map(_strip_noise, head[i + 1:i + 3])
                             if LEGAL_FORM.search(LEGAL_MISREAD.sub("KG", c))), None)
                if firm:
                    clean = firm
            clean = LEGAL_MISREAD.sub("KG", clean)
            return clean[:60].title() if clean.isupper() else clean[:60]
    return _firm_line(all_lines, people)


INVOICE_WORD = re.compile(r"(?<!be)(?<!um)(?<!ab)rechnung(?:s-?\s?(?:nr|nummer|datum|betrag)\w*)?\b|\binvoice\b|"
                          r"\bgutschrifts(?:nummer|datum|betrag)\b|\b(?:honorar|kosten)note\b|vorschreibung\b")
# Merkmale einer Kassa (Bon) bzw. einer zugesandten Rechnung – viele Bons tragen auch die Überschrift „Rechnung“
TILL = re.compile(r"\b(kassa|kasse|kassier\w*|kassen\w*|bon|barbeleg|beleg|quittung|rückgeld|retour|zurück|gegeben|bankomat|girocard|maestro|"
                  r"kontaktlos|contactless|kundenbeleg|tisch|stol|kellner|bediente?|trinkgeld|tip|receipt|parkdauer|parkgebühr|bar|"
                  r"visa|mastercard|kreditkarte|kartenzahlung|säule|umtausch|nyugta|účet|scontrino)\b")
POSTED = re.compile(r"kundennummer|kunden-?nr|rechnungsadresse|rechnungsdatum|zahlbar|zahlungs(ziel|termin|frist|beding)|überweis|\biban\b|fällig|"
                    r"kunde:|liefer(datum|adresse)|leistungs(zeitraum|datum)|skonto|abgebucht|abbuch|einzug|sehr geehrte|bestellnummer|vertragskonto|"
                    r"invoice date|bill to")


def is_receipt(text: str) -> bool:
    """Kassenbon (auch wenn „Rechnung“ darauf steht): mehrere Kassen-Merkmale, keines einer zugesandten Rechnung."""
    t = text.lower()
    marks = {"zahlart" if PAYMENT_WORDS.search(m[0]) or m[0] in ("kontaktlos", "contactless") else m[0] for m in TILL.finditer(t)}
    return len(marks) >= 2 and not POSTED.search(t)


def guess_type(text: str) -> str | None:
    t = text.lower()
    head = [l.strip() for l in t.splitlines() if l.strip()][:20]
    if (any(re.search(r"\w{3}bescheid\b|^bescheid\b", l) for l in head)
            or any(l.startswith("finanzamt") for l in head[:4])) and not is_receipt(text):
        return "Behörde"
    # eine Rechnung kann die Polizze auch nur erwähnen (Arzt, Werkstatt)
    if "prämienvorschreibung" in t or "polizze" in t and not re.search(
            r"\bhonorarnote|\brechnung(?:s?-?|:?\s)\s?(?:nr|nummer|datum|vom|\d)", t):
        return "Versicherung"
    if INVOICE_WORD.search(t):
        return "Kassenbon" if is_receipt(text) else "Rechnung"
    if re.search(r"\b(versicherung|police)\b", t):
        return "Versicherung"
    if re.search(r"(vertrag|\bvereinbarung)\b", t):
        return "Vertrag"
    if re.search(r"\bgarantie(schein|karte|zertifikat|urkunde)?\b|gewährleistung\b", t):
        return "Garantie"
    if re.search(r"\b(summe|zu zahlen|totale?|kassa|bon|bar|rückgeld|mwst|celkem|összesen|ukupno|skupaj|suma)\b", t) or is_receipt(text):
        return "Kassenbon"
    return None


# --- Einzelposten (Kassenbon) -------------------------------------------------
ITEM_END = re.compile(r"\b(summe|zu\s*zahlen|gesamt|(?:sub-?)?totale?|zwischensumme|celkem|összesen|ukupno|skupaj)\b", re.I)
ITEM_SKIP = re.compile(
    r"\b(uid|atu\d|filiale|tel\.?|telefon|fax|www|mwst|ust|steuer|netto|brutto|bar|rückgeld|retour|gegeben|"
    r"karte|bankomat|kassa|kasse|bon\s*nr|beleg|datum|uhrzeit|danke|öffnungszeit|eur\s*$)",
    re.I,
)
# Preis mit Komma oder Punkt (BILLA druckt „2.79“), dahinter das Steuerkennzeichen: Buchstabe (SPAR „K“ für 4,9 %)
# oder Ziffer (dm „1“), auch ohne Leerzeichen gelesen („5,12K“)
_P = r"-?\d{1,4}(?:\.\d{3})*[.,]\d{2}"
ITEM_PRICE = re.compile(rf"^([^A-Za-zÄÖÜäöüß]*[A-Za-zÄÖÜäöüß].*?)\s+[€£$]?({_P})\s*([A-Z]|\b\d|\*|€|EUR)?\s*$")
ITEM_QTY = re.compile(rf"^\s*(\d{{1,5}}(?:[.,]\d{{1,5}})?)\s*(?:stk\.?|st\.?|kg|l)?\s*[x×*]\s*({_P}\d?)(?:\s*(?:EUR|€)?\s*/\s*(?:kg|l|stk?)\b)?"
                      rf"(?:\s+({_P}))?\s*[A-Z\d*]?\s*$", re.I)
# Mengenzeile, bei der die Texterkennung das „x“ verschluckt hat („2 2,19 4,38 B“): gilt nur, wenn die Rechnung aufgeht
ITEM_QTY_NO_X = re.compile(rf"^\s*(\d{{1,5}}(?:,\d{{1,5}})?)\s+({_P})\s+({_P})\s*[A-Z\d*]?\s*$")
# „2x 1,65 Babylove 3,30“ (dm): Menge und Einzelpreis vor dem Namen
ITEM_QTY_FIRST = re.compile(rf"^(\d{{1,5}})\s*(?:stk?\.?\s*)?[x×*]\s*({_P})\s+(.*[A-Za-zÄÖÜäöüß].*)$", re.I)
# Menge/Einzelpreis am Ende des Namens: „4x 0,39“, „0,85 x 3“, „x 0,59“, oder nur der Einzelpreis
NAME_QTY_END = re.compile(rf"\s+(?:(\d+(?:,\d+)?)\s*(?:kg|l|stk?)?\s*[x×*]\s*|[x×*]\s*)?({_P}\d?)(?:\s*[x×*]\s*(\d+))?$", re.I)
QTY_ALONE = re.compile(rf"^(\d{{1,4}})\s*[x×*]\s*({_P})(?:\s+{_P})?()$", re.I)  # „1x 3.00“, der Name steht in der Nachbarzeile
NAMELESS = "Leergut"
PRICE_ONLY = re.compile(rf"^({_P})\s*[A-Z*]?$")
MAX_ITEMS = 150
MAX_QTY = 100_000
# Hinweis auf den Preis vor der Aktion – niemals ein eigener Artikel
OLD_PRICE = re.compile(r"\balt(?:er|\.)?\s*preis\b|^statt\b", re.I)


# Rabatte bleiben als Einzelposten (damit die Summe stimmt), immer negativ, und zählen nie als Produkt.
DISCOUNT = re.compile(r"rabatt|nachlass|ersparnis|erspart|gespart|ermäßigung|ermässigung|aktionsvorteil", re.I)
# Zeilen eines Kassenbons, die nie ein Einzelposten sind: Summen, Steuer, Zahlung, Rückgeld, Bonusprogramme.
# Gilt auch nachträglich für schon gespeicherte Belege (beim Anzeigen gefiltert).
NOT_ITEM_ANYWHERE = re.compile(
    r"summe|rückgeld|rueckgeld|wechselgeld|"
    r"mehrwertsteuer|umsatzsteuer|kartenzahlung|barzahlung",
    re.I,
)
NOT_ITEM_WHOLE = re.compile(  # nur als ganze Zeile, damit „Barilla“ oder „Total Gel“ Produkte bleiben
    r"^(gesamt|total|zahlung|zahlbetrag|bezahlt|betrag|saldo|bar|netto|brutto|steuer|karte|gegeben|retour|"
    r"punkte|bonus|eur|€)\b[\s:.,]*(?:€|eur|%|\d.*)?$",
    re.I,
)
NOT_ITEM_START = re.compile(
    r"^(zu\s*zahlen|mwst|m\.w\.st|ust\b|bankomat|kredit\s*karte|debit|visa\b|master\s*card|maestro|v\s*pay|"
    r"apple\s*pay|google\s*pay|gutschein(?!rabatt)|trinkgeld|jö\b|joe\b)",
    re.I,
)


def is_item_name(name: str) -> bool:
    n = (name or "").strip(" .:-*")
    return len(re.sub(r"[^A-Za-zÄÖÜäöüß]", "", n)) >= 2 and not (OLD_PRICE.search(n) or NOT_ITEM_ANYWHERE.search(n) or NOT_ITEM_WHOLE.search(n)
                                    or NOT_ITEM_START.search(n))


def clean_items(items: list) -> list:
    """Nachträglich für gespeicherte Belege: Nicht-Produkte weg, Rabatte negativ, unmögliche Mengen auf 1."""
    out = []
    for it in items or []:
        name = str(it.get("name", ""))
        if not is_item_name(name):
            continue
        if DISCOUNT.search(name) and not str(it.get("price", "")).startswith("-"):
            it = {**it, "price": f"-{it.get('price')}"}
        if not 0 < (it.get("qty") or 1) < MAX_QTY:  # Infinity und NaN lassen sich nicht als JSON ausliefern
            it = {**it, "qty": 1.0}
        out.append(it)
    return out


def _dec(s: str) -> Decimal:
    s = s.replace(",", ".")
    whole, _, cents = s.rpartition(".")  # letzter Punkt trennt die Nachkommastellen
    return Decimal(whole.replace(".", "") + "." + cents) if whole else Decimal(s)


def _fits(qty: Decimal, unit: Decimal, total: Decimal) -> bool:
    return abs(qty * unit - total) <= Decimal("0.02")


def _prefixes(items: list[dict]) -> list[dict]:
    """Führende Menge („1 Puzzle“, „2x Schnitzel“) und Steuerkennzeichen vor dem Preis („Saft B“) vom Namen
    trennen – ohne „x“ nur, wenn die meisten Zeilen so aussehen („7 Days Croissant“ bleibt)."""
    lead = [re.match(r"([1-9]\d?)\s*([x×*]?)\s*(?=[A-Za-zÄÖÜäöü])(?!(?:k?g|[mc]?l|[mc]?m|er)\b)(.{2,})$", i["name"], re.I)
            for i in items]
    tax = [re.match(r"(.*\S)\s+[A-E]$", i["name"]) for i in items]
    many = max(2, len(items) * 0.6)
    lead_all = sum(m is not None for m in lead) >= many
    tax_all = sum(m is not None for m in tax) >= many
    for it, l, t in zip(items, lead, tax):
        if l and (l[2] or lead_all or it["qty"] == int(l[1]) or len(items) == 1 and l[1] == "1"):
            it["name"] = l[3]
            if it["qty"] == 1:
                it["qty"] = float(l[1])
        if t and tax_all:
            it["name"] = it["name"][:-1].strip()
    return items


def find_items(text: str) -> list[dict]:
    """Artikelzeilen eines Kassenbons: Name, Menge, Preis (Gesamtpreis der Zeile)."""
    items: list[dict] = []
    qty_pending = None
    last_text = None  # letzte Zeile ohne Preis: Artikelname, dessen Preis in einer der nächsten Zeilen steht
    subtotal = False  # nach der Zwischensumme zählen nur noch Rabatte
    comma = re.search(r"\d,\d{2}\b", text)
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        if ITEM_END.search(line) and items:
            if not re.search(r"zwischensumme|sub-?total", line, re.I):
                break
            subtotal = True
            continue
        q = ITEM_QTY.match(line)
        if not q and (q := ITEM_QTY_NO_X.match(line)) and not _fits(_dec(q[1]), _dec(q[2]), _dec(q[3])):
            q = None
        if q:
            qty, unit = Decimal(q.group(1).replace(",", ".")) or Decimal(1), _dec(q.group(2))
            total = _dec(q.group(3)) if q.group(3) else (qty * unit).quantize(Decimal("0.01"))
            prev = items[-1] if items else None
            if last_text and q.group(3):
                items.append({"name": last_text[:80], "qty": float(qty), "price": f"{total:.2f}"})
                last_text = None
            elif prev and prev["qty"] == 1 and Decimal(prev["price"]) == total:
                prev["qty"] = float(qty)  # Mengenzeile unter dem Artikel
            else:
                qty_pending = (qty, total)  # Mengenzeile über dem Artikel (oder vor „alter Preis“)
            continue
        m = ITEM_PRICE.match(line)
        if m and comma and "," not in m[2] and not m[3]:
            m = None  # „Tisch 4 18.30“, „Lieferung am 12.05“: Uhrzeit oder Datum
        if OLD_PRICE.search(line):
            # „alter Preis: 20,25   15,19“: der letzte Betrag ist der neue Preis des Artikels darüber
            if m and last_text and re.search(r"\d,\d{2}.*\d,\d{2}", line):
                items.append({"name": last_text[:80], "qty": float(qty_pending[0]) if qty_pending else 1.0,
                              "price": f"{_dec(m.group(2)):.2f}"})
            last_text = qty_pending = None
            continue
        # Preis allein in der Zeile unter dem Namen; vor dem ersten Artikel nur mit Menge („1 Bausteine“), sonst Kopfzeile
        if last_text and (items or last_text[0].isdigit()) and (p := PRICE_ONLY.match(line)):
            m = re.match(r"(.*)()", last_text)
            price = _dec(p[1])
        elif not m or ITEM_SKIP.search(m.group(1)):
            last_text = line.strip(" .:-*") if re.fullmatch(r"\*?\d{0,2} ?[A-Za-zÄÖÜäöüß][\w ÄÖÜäöüß.,%/&'-]{1,60}", line) \
                and not ITEM_SKIP.search(line) else None
            continue
        else:
            price = _dec(m.group(2))
        last_text = None
        name, qty = m.group(1).strip(), Decimal(1)
        if (f := ITEM_QTY_FIRST.match(name)) and _fits(Decimal(f[1]), _dec(f[2]), price):
            name, qty = f[3], Decimal(f[1])
        elif e := NAME_QTY_END.search(name):
            n = e[1] or e[3] or ((h := re.match(r"\d{1,3}(?=\s*[x×*]?\s+\D)", name)) and h[0])  # „2 Kaffee 3,50 7,00“
            if n and _fits(n := Decimal(n.replace(",", ".")), _dec(e[2]), price):
                name, qty = name[:e.start()], n
        name = name.strip(" .:-*")
        if len(re.sub(r"[^A-Za-zÄÖÜäöüß]", "", name)) < 2 or not is_item_name(name):
            continue
        if DISCOUNT.search(name) and price > 0:
            price = -price
        if subtotal and price > 0:
            continue
        if qty == 1 and qty_pending and qty_pending[1] == price:
            qty = qty_pending[0]
        items.append({"name": name[:80], "qty": float(qty), "price": f"{price:.2f}"})
        qty_pending = None
        if len(items) >= MAX_ITEMS:
            break
    return _prefixes(items)


def extract(text: str, people: tuple[str, ...] = ()) -> dict:
    """people: Namen der SlipSnap-Benutzer – sie stehen als Empfänger auf Rechnungen, sind aber nie der Händler."""
    text = "\n".join(_fix_total_words(l) for l in bounded(text).splitlines())
    numbers = tidy_numbers(text)
    if slip := read_slip(text):
        amount, dt = slip["amount"], find_date(text)
        if amount and is_refund(numbers, abs(amount)):
            amount = -abs(amount)  # „Gutschrift Nr. 7“
        # „Leergutbon“ und die Zeilen darunter („Automat 2“, „Einwegflaschen“) sind kein Händler
        lines = ["   ".join(c for c in _cells(l) if not _names_slip(c) or _CHAIN.match(c.strip().lower())) for l in text.splitlines()]
        at = next((i for i, l in enumerate(text.splitlines()) if any(map(_names_slip, _cells(l)))), 0)
        no_shop = rf"{CONTAINER.pattern}|automat|^\W*(?:anzahl|menge|stück|preis|(?:gesamt)?betrag|summe|\W)+$"
        head = [l for i, l in enumerate(lines) if i < at or not re.search(no_shop, l, re.I) or known_merchant([l])]
        return {
            "merchant": find_merchant("\n".join(head), people),
            "date": dt.isoformat() if dt else None,
            "amount": f"{amount:.2f}" if amount else None,
            "currency": find_currency(text, abs(amount)) if amount else None,
            "doc_type": DEPOSIT,
            "items": slip["items"],
        }
    amount = find_amount(text)
    dt = find_date(text)
    doc_type = guess_type(text)
    items = find_items(numbers) if doc_type == "Kassenbon" or not POSTED.search(text.lower()) else []
    if doc_type != "Kassenbon" and (amount is None or abs(sum(Decimal(i["price"]) for i in items)) != amount):
        items = []  # „Rechnung“ einer Kassa: Posten nur, wenn sie genau die Summe ergeben
    return {
        "merchant": find_merchant(text, people),
        "date": dt.isoformat() if dt else None,
        "amount": f"{-amount if amount and is_refund(text, amount) else amount:.2f}" if amount is not None else None,
        "currency": find_currency(text, amount) if amount is not None else None,
        "doc_type": doc_type,
        "items": items,
    }


MERCHANT_CATEGORY = {
    "Lebensmittel": ["BILLA PLUS", "BILLA", "SPAR", "EUROSPAR", "INTERSPAR", "HOFER", "LIDL", "PENNY", "MPREIS",
                     "UNIMARKT", "ALDI", "REWE", "EDEKA", "NETTO", "KAUFLAND"],
    "Drogerie": ["dm", "BIPA", "MÜLLER"],
    "Wohnen": ["IKEA", "XXXLUTZ", "MÖBELIX", "KIKA", "LEINER"],
    "Haushalt": ["OBI", "BAUHAUS", "HORNBACH", "LAGERHAUS"],
    "Elektronik": ["MEDIAMARKT", "MEDIA MARKT", "SATURN"],
    "Kleidung": ["H&M", "ZARA", "C&A", "DEICHMANN"],
    "Freizeit & Essen": ["LIBRO", "THALIA", "HERVIS", "INTERSPORT", "DECATHLON", "MCDONALD'S", "BURGER KING", "STARBUCKS"],
    "Auto & Mobilität": ["SHELL", "OMV", "BP", "ENI", "JET", "TURMÖL", "AVIA", "ÖBB", "ASFINAG"],
    "Gesundheit": ["APOTHEKE"],
    "Energie & Telefon": ["A1", "MAGENTA", "DREI", "HUTCHISON DREI", "WIEN ENERGIE", "EVN", "VERBUND"],
}
# Was hinter dem Kettennamen stehen darf („HOFER KG“, „dm drogerie markt GmbH“) – „SPAR Bank“ oder „A1 Taxi“ sind andere Firmen
_LEGAL = frozenset("gmbh gesmbh mbh ag kg kmg og ohg ug eu se sa sà rl sarl bv nv ab inc ltd llc co".split())
_COUNTRY = frozenset("austria österreich österreichische oesterreich deutschland germany".split())
_BRANCH = frozenset("filiale markt supermarkt discount drogerie drogeriemarkt parfümerie parfümerien baumarkt bau und heimwerkermarkt "
                    "heimwerkermärkte möbelvertrieb möbelhaus einrichtungshaus elektronik mode hennes mauritz tankstelle station service shop store "
                    "handels handelsgesellschaft warenhandels warenvertriebs vertrieb telekom personenverkehr".split())
# Nachname oder Zahlwort: nur mit Branche oder Land eine Kette („Müller GmbH“ kann jeder heißen)
_COMMON = {("müller",), ("drei",), ("jet",)}


def _name_words(name: str | None) -> list[str]:
    return re.findall(r"[^\W_]+", re.sub(r"\.(?:at|de|com|net|eu|ch)\b", "", (name or "").lower()).replace(".", ""))


_CHAINS = sorted(((tuple(_name_words(m)), cat) for cat, ms in MERCHANT_CATEGORY.items() for m in ms), key=lambda c: -len(c[0]))
TYPE_CATEGORY = {"Versicherung": "Versicherung", "Behörde": "Steuer & Behörden", "Gesundheit": "Gesundheit"}


def merchant_core(name: str | None) -> str:
    """Händlername zum Vergleichen, ohne Rechtsform und Land am Ende: „T-Mobile Austria GmbH“ → „t mobile“."""
    words = _name_words(name)
    while len(words) > 1 and words[-1] in _LEGAL | _COUNTRY:
        words.pop()
    return " ".join(words)


def guess_category(merchant: str | None, doc_type: str | None) -> str | None:
    words = _name_words(merchant)
    for chain, category in _CHAINS:
        rest = set(words[len(chain):])
        if tuple(words[:len(chain)]) == chain and all(w.isdigit() or w in _LEGAL | _COUNTRY | _BRANCH for w in rest) \
                and (chain not in _COMMON or not rest or rest & (_COUNTRY | _BRANCH)):
            return category
    return TYPE_CATEGORY.get(doc_type or "")
