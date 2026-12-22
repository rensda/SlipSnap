"""Erkennung von Händler, Datum, Betrag und Dokumentart aus OCR-Text."""
from __future__ import annotations

import re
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
    # Firmenname der ASFINAG, wenn das Logo nur als Bild vorliegt
    (re.compile(r"Autobahnen[-\s]*und\s*Schnellstra(ß|ss)en", re.I), "ASFINAG"),
]
WEB_DOMAIN = re.compile(r"(?:www\.|@|https?://)(?:[a-z0-9äöü-]+\.){0,5}?([a-z0-9äöü-]+)\.(?:at|de|com|eu|ch)\b", re.I)

TOTAL_WORDS = re.compile(
    r"(zu\s*zahlen|gesamtbetrag|rechnungsbetrag|endbetrag|gesamtsumme|summe|gesamt|total|betrag|zahlbetrag|bar|karte)",
    re.I,
)
PAYMENT_WORDS = re.compile(r"(bankomat|kreditkarte|maestro|visa|mastercard|debitkarte|kartenzahlung|ec-karte|girocard)", re.I)
# nicht in Datumsangaben wie 14.11.2026; höchstens drei Tausendergruppen, sonst quadratische Laufzeit bei „111 111 111 …“
AMOUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.\s]\d{3}){0,3}|\d+)[,.](\d{2})(?![.,]?\d)")
DATE_NUM = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)")
DATE_ISO = re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)")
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
        amount = Decimal(re.sub(r"[.\s]", "", whole) + "." + cents)
    except InvalidOperation:
        return None
    return amount if amount < MAX_AMOUNT else None


# Wird erhöht, wenn sich die Felderkennung verbessert: gespeicherte Dokumente werden dann aus ihrem
# schon erkannten Text neu ausgewertet (vom Benutzer geänderte Felder bleiben).
VERSION = 4

# Manche PDFs (z. B. Salzburg AG) setzen Ziffern einzeln: „119 , 49“ statt „119,49“
SPACED_AMOUNT = re.compile(r"(?<=\d) +([,.]) +(?=\d{2}(?!\d))")


def tidy_numbers(text: str) -> str:
    return SPACED_AMOUNT.sub(r"\1", text)


# Summenbegriffe, die die Texterkennung bei fetter Bonschrift um einen Buchstaben verfehlt („5 besant 90,36“)
FUZZY_TOTALS = ("gesamt", "summe")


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
    if TOTAL_WORDS.search(line) or not AMOUNT.search(line):
        return line
    return re.sub(r"(?<![A-Za-zÄÖÜäöüß])[A-Za-zÄÖÜäöü]{4,7}(?![A-Za-zÄÖÜäöüß])", lambda m: next(
        (w for w in FUZZY_TOTALS if _one_off(m.group().lower(), w)), m.group()), line)


def find_amount(text: str) -> Decimal | None:
    lines = [_fix_total_words(l) for l in tidy_numbers(text).splitlines() if l.strip()]
    candidates: list[tuple[int, Decimal]] = []
    for i, line in enumerate(lines):
        amounts = [a for a in (_to_decimal(*m.groups()) for m in AMOUNT.finditer(line)) if a is not None]
        if not amounts and (TOTAL_WORDS.search(line) or PAYMENT_WORDS.search(line)) and i + 1 < len(lines):
            # OCR trennt Begriff und Betrag manchmal in zwei Zeilen
            nxt = lines[i + 1]
            if not re.search(r"[A-Za-zÄÖÜäöü]{4,}", AMOUNT.sub("", nxt)) or re.search(r"€|eur", nxt, re.I):
                amounts = [a for a in (_to_decimal(*m.groups()) for m in AMOUNT.finditer(nxt)) if a is not None]
        if not amounts:
            continue
        if PAYMENT_WORDS.search(line) and not TOTAL_WORDS.search(line):
            candidates.append((1000 + i, max(amounts)))
            continue
        if TOTAL_WORDS.search(line):
            # stärkere Begriffe zuerst
            weight = 3 if re.search(r"zu\s*zahlen|zahlungsbetrag|gesamtbetrag|rechnungsbetrag|endbetrag|gesamtsumme", line, re.I) else 2
            if re.search(r"\b(bar|karte|gegeben|rückgeld|retour|mwst|ust|netto)\b", line, re.I) and weight < 3:
                weight = 1
            candidates.append((weight * 1000 + i, max(amounts)))
    if candidates:
        candidates.sort(key=lambda c: c[0], reverse=True)
        best_weight = candidates[0][0] // 1000
        return max(a for w, a in candidates if w // 1000 == best_weight)
    # Rückfall: größter Betrag mit EUR/€ im Text
    euro = [
        _to_decimal(*m.groups())
        for line in lines if re.search(r"€|eur", line, re.I)
        for m in AMOUNT.finditer(line)
    ]
    euro = [a for a in euro if a is not None]
    return max(euro) if euro else None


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
    for m in DATE_NUM.finditer(text):
        if dt := _valid(int(m[3]), int(m[2]), int(m[1])):
            found.append((m.start(), dt))
    for m in DATE_TEXT.finditer(text):
        month = MONTHS.get(m[2].lower().rstrip("."))
        if month and (dt := _valid(int(m[3]), month, int(m[1]))):
            found.append((m.start(), dt))
    if not found:
        return None

    def line_of(pos: int) -> str:
        a = text.rfind("\n", 0, pos) + 1
        b = text.find("\n", pos)
        return text[a : b if b != -1 else len(text)].lower()

    found.sort(key=lambda f: f[0])
    labelled = [dt for pos, dt in found if re.search(r"(rechnungs|beleg|kauf)?datum", line_of(pos))
                and not re.search(r"fällig|zahlbar|liefer|geburt", line_of(pos))]
    if labelled:
        return labelled[0]
    plain = [dt for pos, dt in found if not re.search(r"fällig|zahlbar|liefer|geburt|gültig", line_of(pos))]
    return (plain or [found[0][1]])[0]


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
    return " ".join(LEGAL.get(w, w.upper() if len(w) <= 3 else w.capitalize()) for w in best.split("-") if w)


# Mindestens ein Wort aus drei Buchstaben – Reste wie „oo ar“ aus Schatten oder Knicken sind kein Name
WORD = re.compile(r"[A-Za-zÄÖÜäöüß]{3}")
LEGAL_FORM = re.compile(r"\b(KG|GmbH|GesmbH|Ges\.m\.b\.H\.|AG|OG|e\.U\.|SE|OHG|UG)\b\.?$")
# Texterkennung liest die Rechtsform am Zeilenende oft falsch („JakoB K6“, „JakoB Kb“)
LEGAL_MISREAD = re.compile(r"(?<=[A-Za-zäöüß] )K[6b]$")


def _strip_noise(line: str) -> str:
    """Rahmen- und Störzeichen am Zeilenrand entfernen („| JakoB KG ©“ → „JakoB KG“)."""
    line = re.sub(r"^[^\wÄÖÜäöü]+|[^\wÄÖÜäöü)]+$", "", line.strip())
    return re.sub(r"(?:\s+\S)+$", "", line)  # einzelne Zeichen am Ende („JakoB KG 5“)


# Überschrift des Empfängerblocks: die folgenden Zeilen sind Kunde/Adresse, nie der Händler
RECIPIENT_HEAD = re.compile(r"rechnungsadresse|lieferadresse|rechnungsempf[aä]nger|leistungsempf[aä]nger|"
                            r"kundenadresse|^\s*(an|kunde|empf[aä]nger)\s*:", re.I)
COUNTRY = re.compile(r"(austria|österreich|oesterreich|deutschland|germany|schweiz|switzerland|italien|italy)", re.I)
# Rechtsform irgendwo in der Zeile (Firmenzeile in Kopf oder Fußzeile)
LEGAL_ANY = re.compile(r"(?<![A-Za-zÄÖÜäöü])(GmbH|GesmbH|Ges\.m\.b\.H\.?|AG|KG|OG|SE|OHG|UG|e\.U\.|Ltd\.?|Inc\.?|B\.V\.|S\.A\.|"
                       r"S\.r\.l\.|& Co\.?(?: ?K\w{0,2}G)?)(?![A-Za-zÄÖÜäöü])")


def _is_person(line: str, people: tuple[str, ...]) -> bool:
    """Name eines SlipSnap-Benutzers (Empfänger der Rechnung, nie der Händler)."""
    words = {w.lower() for w in re.findall(r"[A-Za-zÄÖÜäöüß]+", line)}
    if not words or len(words) > 3:
        return False
    for name in people:
        parts = {w.lower() for w in re.findall(r"[A-Za-zÄÖÜäöüß]+", name)}
        if parts and parts <= words:
            return True
    return False


def _firm_line(lines: list[str], people: tuple[str, ...]) -> str | None:
    """Firmenzeile mit Rechtsform, z. B. aus der Fußzeile „Vorwerk Home & Co. KmG | Verenastr. 39 | …“."""
    for line in lines:
        for part in re.split(r"\s*[|·•]\s*|\s{3,}", line):
            clean = _strip_noise(part)
            letters = sum(ch.isalpha() for ch in clean)
            if (LEGAL_ANY.search(clean) and letters >= 4 and len(clean) <= 60 and not ADDRESS.search(clean)
                    and not _is_person(clean, people) and not SENTENCE.search(clean)
                    and not re.search(r"rechnung|beleg|datum|tel|www|http|uid|@", clean, re.I)):
                return clean
    return None


def find_merchant(text: str, people: tuple[str, ...] = ()) -> str | None:
    all_lines = [l for l in text.splitlines() if l.strip()]
    head = all_lines[:8]  # Händler steht oben
    found = known_merchant(head[:4])
    if found:
        return found
    # Logo oft nur als Bild: dann verrät die Web- oder Mail-Adresse den Händler (z. B. www.spar.at)
    domains = {d.lower() for d in WEB_DOMAIN.findall(text)}
    for name in KNOWN_MERCHANTS:
        slug = re.sub(r"[^a-z0-9]", "", name.lower().replace("ö", "oe").replace("ü", "ue").replace("ä", "ae"))
        if len(slug) >= 3 and slug in domains:
            return name
    for pattern, name in HOUSE_BRANDS:
        if pattern.search(text):
            return name
    from_domain = domain_merchant(text)
    if from_domain:
        return from_domain
    skip = set()
    for i, line in enumerate(head):
        if RECIPIENT_HEAD.search(line):
            skip.update(range(i + 1, i + 7))  # Name, Straße, Ort, Land (plus Zeilen der Nachbarspalte)
    for i, line in enumerate(head):
        clean = _strip_noise(line)
        letters = sum(ch.isalpha() for ch in clean)
        if i in skip or _is_person(clean, people) or RECIPIENT_HEAD.search(clean) or COUNTRY.fullmatch(clean):
            continue
        if re.fullmatch(r"(eur|euro|chf|usd|€)\s*", clean, re.I):
            continue  # Spaltenkopf der Beträge
        if letters >= 3 and letters / max(len(clean), 1) > 0.6 and not ADDRESS.search(clean) and not re.search(
            r"rechnung|beleg|kassa|bon|datum|tel|www|http|uid|filiale", clean, re.I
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


def guess_type(text: str) -> str | None:
    t = text.lower()
    if re.search(r"\b(rechnung|invoice|rechnungsnummer|rechnungs-nr)\b", t):
        return "Rechnung"
    if re.search(r"\b(versicherung|polizze|police)\b", t):
        return "Versicherung"
    if re.search(r"\b(vertrag|vereinbarung)\b", t):
        return "Vertrag"
    if re.search(r"\b(garantie|gewährleistung)\b", t):
        return "Garantie"
    if re.search(r"\b(summe|zu zahlen|kassa|bon|bar|rückgeld|mwst)\b", t):
        return "Kassenbon"
    return None


# --- Einzelposten (Kassenbon) -------------------------------------------------
ITEM_END = re.compile(r"\b(summe|zu\s*zahlen|gesamt|total|zwischensumme)\b", re.I)
ITEM_SKIP = re.compile(
    r"\b(uid|atu\d|filiale|tel\.?|telefon|fax|www|mwst|ust|steuer|netto|brutto|bar|rückgeld|retour|gegeben|"
    r"karte|bankomat|kassa|kasse|bon\s*nr|beleg|datum|uhrzeit|danke|öffnungszeit|eur\s*$)",
    re.I,
)
ITEM_PRICE = re.compile(r"^([^A-Za-zÄÖÜäöüß]*[A-Za-zÄÖÜäöüß].*?)\s+(-?\d{1,4}(?:\.\d{3})*,\d{2})\s*(?:[A-H]|\*|€|EUR)?\s*$")
ITEM_QTY = re.compile(r"^\s*(\d{1,5}(?:,\d{1,5})?)\s*(?:stk\.?|st\.?|kg)?\s*[x×*]\s*(-?\d{1,6},\d{2})(?:\s+(-?\d{1,6},\d{2}))?", re.I)
MAX_ITEMS = 150
MAX_QTY = 100_000
# Hinweis auf den Preis vor der Aktion – niemals ein eigener Artikel
OLD_PRICE = re.compile(r"\balt(?:er|\.)?\s*preis\b", re.I)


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
    r"apple\s*pay|google\s*pay|gutschein|trinkgeld|jö\b|joe\b)",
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
    return Decimal(s.replace(".", "").replace(",", "."))


def find_items(text: str) -> list[dict]:
    """Artikelzeilen eines Kassenbons: Name, Menge, Preis (Gesamtpreis der Zeile)."""
    items: list[dict] = []
    qty_pending = None
    name_only = None  # Artikelname ohne Preis (z. B. Obst, Preis folgt in der Gewichtszeile)
    last_text = None  # letzte Zeile ohne Preis, für „alter Preis“-Zeilen
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        if ITEM_END.search(line) and items:
            break
        q = ITEM_QTY.match(line)
        if q:
            qty, unit = _dec(q.group(1)) or Decimal(1), _dec(q.group(2))
            total = _dec(q.group(3)) if q.group(3) else qty * unit
            prev = items[-1] if items else None
            if name_only and q.group(3):
                items.append({"name": name_only[:80], "qty": float(qty), "price": f"{total:.2f}"})
            elif prev and prev["qty"] == 1 and Decimal(prev["price"]) == total:
                prev["qty"] = float(qty)  # Mengenzeile unter dem Artikel
            else:
                qty_pending = (qty, total)  # Mengenzeile über dem Artikel
            name_only = last_text = None
            continue
        m = ITEM_PRICE.match(line)
        if OLD_PRICE.search(line):
            # „alter Preis: 20,25   15,19“: der letzte Betrag ist der neue Preis des Artikels darüber
            if m and last_text and re.search(r"\d,\d{2}.*\d,\d{2}", line):
                items.append({"name": last_text[:80], "qty": 1.0, "price": f"{_dec(m.group(2)):.2f}"})
            name_only = last_text = None
            continue
        if not m or ITEM_SKIP.search(m.group(1)):
            last_text = line.strip(" .:-*") if re.fullmatch(r"[A-Za-zÄÖÜäöüß][\w ÄÖÜäöüß.,%/&'-]{1,60}", line) \
                and not ITEM_SKIP.search(line) else None
            name_only = line.strip(" .:-*") if (items or qty_pending) and re.fullmatch(r"[A-Za-zÄÖÜäöüß][\w ÄÖÜäöüß.,%/&'-]{1,60}", line) \
                and not ITEM_SKIP.search(line) else None
            continue
        name_only = last_text = None
        name = re.sub(r"\s+\d+(?:,\d+)?\s*[x×*]\s*\d+,\d{2}$", "", m.group(1)).strip(" .:-*")
        if len(re.sub(r"[^A-Za-zÄÖÜäöüß]", "", name)) < 2:
            continue
        if not is_item_name(name):
            continue
        price = _dec(m.group(2))
        if DISCOUNT.search(name) and price > 0:
            price = -price
        qty = qty_pending[0] if qty_pending and qty_pending[1] == price else 1
        items.append({"name": name[:80], "qty": float(qty), "price": f"{price:.2f}"})
        qty_pending = None
        if len(items) >= MAX_ITEMS:
            break
    return items


def extract(text: str, people: tuple[str, ...] = ()) -> dict:
    """people: Namen der SlipSnap-Benutzer – sie stehen als Empfänger auf Rechnungen, sind aber nie der Händler."""
    text = "\n".join(_fix_total_words(l) for l in bounded(text).splitlines())
    amount = find_amount(text)
    dt = find_date(text)
    doc_type = guess_type(text)
    return {
        "merchant": find_merchant(text, people),
        "date": dt.isoformat() if dt else None,
        "amount": f"{amount:.2f}" if amount is not None else None,
        "currency": "EUR" if amount is not None else None,
        "doc_type": doc_type,
        "items": find_items(tidy_numbers(text)) if doc_type == "Kassenbon" else [],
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
    "Energie & Telefon": ["A1", "MAGENTA", "DREI", "WIEN ENERGIE", "EVN", "VERBUND"],
}
_MERCHANT_TO_CATEGORY = {m.upper(): cat for cat, ms in MERCHANT_CATEGORY.items() for m in ms}
TYPE_CATEGORY = {"Versicherung": "Versicherung", "Behörde": "Steuer & Behörden", "Gesundheit": "Gesundheit"}


def guess_category(merchant: str | None, doc_type: str | None) -> str | None:
    if merchant and merchant.upper() in _MERCHANT_TO_CATEGORY:
        return _MERCHANT_TO_CATEGORY[merchant.upper()]
    return TYPE_CATEGORY.get(doc_type or "")
