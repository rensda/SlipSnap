"""Smarte Suche: Händler/Text, Zeitraum und Betrag in einem Suchfeld (lokal, ohne KI).

Beispiele: „Spar Dezember über 50 €“, „BILLA letztes Monat“, „Rechnungen heuer ab 1.000“, „1.12. bis 24.12.“.
Auch auf Englisch: „Spar december over €50“, „last 3 months“, „from 1 to 5 december“.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable

from .extract import KNOWN_MERCHANTS

MONTHS = {
    1: ("jänner", "jaenner", "januar", "jän", "jan"), 2: ("feber", "februar", "feb"), 3: ("märz", "maerz", "mär", "mrz"),
    4: ("april", "apr"), 5: ("mai",), 6: ("juni", "jun"), 7: ("juli", "jul"), 8: ("august", "aug"),
    9: ("september", "sept", "sep"), 10: ("oktober", "okt"), 11: ("november", "nov"), 12: ("dezember", "dez"),
}
MONTH_NAMES = ["Jänner", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
               "November", "Dezember"]
_MONTH_WORD = {w: m for m, words in MONTHS.items() for w in words}
STOP = {"im", "am", "vom", "beim", "bei", "in", "von", "seit", "ab", "bis", "und", "mit", "eur", "euro", "aus", "für",
        "der", "die", "das", "den", "dem", "des", "alle", "alles", "meine", "beleg", "belege", "dokument", "dokumente", "ausgaben"}
SINGULAR = {"rechnungen": "rechnung", "kassenbons": "kassenbon", "bons": "bon", "verträge": "vertrag", "versicherungen": "versicherung",
            "garantien": "garantie", "urkunden": "urkunde", "gutschriften": "gutschrift", "pfandbons": "pfandbon", "leergutbons": "leergutbon"}
NUMBERS = {w: n for n, w in enumerate("zwei drei vier fünf sechs sieben acht neun zehn elf zwölf".split(), 2)}

# --- Bausteine der Muster ---
N = r"(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d{1,9}(?:[.,]\d{1,2})?)(?![.,]?\d)(?!\.)"  # 50 | 12,34 | 1.234,50
CUR = r"(?: ?(?:€|eur(?:os?)?\b))"
NO_UNIT = r"(?! ?(?:%|(?:prozent|[kd]?a?g|[mc]?l|liter|[kcm]?m|kwh|stk|stück|uhr|jahre?n?|monate?n?|wochen?|tage?n?)\b))"
YEAR = r"(?:19|20)\d\d"
DAY, MONTH, WORD = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:0?[1-9]|1[0-2])", "|".join(sorted(_MONTH_WORD, key=len, reverse=True))
THIS, LAST = r"(?:diese|laufende|aktuelle)[nmrs]?", r"(?:(?:vor)?letzte|vorige|vergangene)[nmrs]?"
RELATIVE = rf"(?:vor)?gestern|heute|vormonats?|(?:{THIS}|{LAST}) (?:woche|monats?)"
START, END = r"(?<![\w.,/-])", r"(?![\w/-]|[.,]\d)"
# Zeitpunkt: gestern, letztes Monat | 5. Dezember 2026, Dez. 25 | 5.12., 5.12.2026 | 12/2026 | 2026
POINT = (rf"(?:{RELATIVE}|(?:{DAY}(?:\. ?| ))?(?:{WORD})(?!\w)(?:\.? (?:{YEAR}|[2-4]\d))?\.?"
         rf"|{DAY}\.{MONTH}(?:\.? ?{YEAR}|\.\d\d)?\.?|{MONTH} ?[./] ?{YEAR}|{MONTH}/[2-4]\d|{YEAR})")
# --- Englisch: _english() schreibt es in die deutschen Angaben um ---
MONTH_NAMES_EN = "January February March April May June July August September October November December".split()
MONTHS_EN = {"january": "jan", "february": "feb", "march": "mär", "mar": "mär", "may": "mai", "june": "jun", "july": "jul",
             "october": "okt", "oct": "okt", "december": "dez", "dec": "dez",  # Kurzformen: der Text wird nicht länger
             **{w: w for w in "jan feb april apr jun jul august aug september sept sep november nov".split()}}
STOP_EN = {"the", "a", "an", "my", "our", "all", "everything", "of", "by", "from", "for", "at", "with", "and", "but", "during",
           "document", "documents", "receipts", "expenses", "purchases"}  # „receipts“ meint wie „Belege“ alle Dokumente
SINGULAR_EN = {"invoices": "invoice", "contracts": "contract", "certificates": "certificate", "warranties": "warranty"}
NUMBERS_EN = {w: n for n, w in enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2)}
UNITS_EN = {"tage": "days", "wochen": "weeks", "monate": "months", "jahre": "years"}
DAYS_EN = {"heute": "today", "gestern": "yesterday", "vorgestern": "day before yesterday"}
AMBIGUOUS = {"mar", "march", "may", "oct", "dec"}  # auch Namen: die March, Lloret de Mar, Dr. May, OCT beim Augenarzt
COMPARE_EN = {w: de for de, words in {
    "über": "over|above|more than|greater than|bigger than|larger than|higher than|at least|minimum|no less than|not less than",
    "unter": "under|below|less than|cheaper than|lower than|smaller than|at most|maximum|up to|no more than|not more than",
    "etwa": "about|around|approximately|approx|roughly", "ab": "from"}.items() for w in words.split("|")}
COMPARE = "|".join(sorted(COMPARE_EN, key=len, reverse=True))
WEEKDAYS_EN = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
NEW, OFF = r"(?<![\w-])", r"(?![\w'’-])"  # „Pull-Over 50“ und „Today’s“ sind Namen
ALONE, OPEN = NEW + r"(?<!/)(?<![^\W\d_]\.)", r"(?!/|[.,]\d)"  # „Angern/March 2025“, „INV/2025/December/42“ bleiben, wie sie sind
ANY_EN, ONLY_EN = ("(?:" + "|".join(words).replace("may", "(?<!karl )may") + ")" for words in (
    sorted(MONTHS_EN, key=len, reverse=True), [w for w, de in MONTHS_EN.items() if w != de]))
THOUSANDS = r"\d{1,3}(?:,\d{3})+(?:\.\d\d?)?(?![.,]?\d)(?!\.)"  # 1,000 | 1,234.50
NUM = rf"(?:{THOUSANDS}|(?:{N[1:]})"
SUM, PRICE = rf"(?:(?:€|eur) ?)?{NUM}{CUR}?", rf"(?:(?:€|eur) ?{NUM}|{NUM}{CUR})"
NO_UNIT_EN = r"(?!\w| ?(?:percent|years?|months?|weeks?|days?|hours?|minutes?|items?|pieces?|pcs|[ap]m)\b)" + NO_UNIT
MAX_QUERY = 300  # Zeichen; jeder Treffer wird einzeln herausgeschnitten, das dauert bei sehr langer Eingabe Minuten


@dataclass
class Query:
    terms: list[str] = field(default_factory=list)
    months: set[int] = field(default_factory=set)
    years: set[int] = field(default_factory=set)
    date_from: str | None = None
    date_to: str | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    labels: list[str] = field(default_factory=list)

    @property
    def smart(self) -> bool:
        return bool(self.months or self.years or self.date_from or self.date_to
                    or self.amount_min is not None or self.amount_max is not None)

    def match(self, day: str, amount: str | None) -> bool:
        if self.years and int(day[:4]) not in self.years:
            return False
        if self.months and int(day[5:7]) not in self.months:
            return False
        if self.date_from and day < self.date_from:
            return False
        if self.date_to and day > self.date_to:
            return False
        if self.amount_min is not None or self.amount_max is not None:
            if not amount:
                return False
            a = abs(Decimal(amount))  # Gutschriften findet man unter dem Betrag, der draufsteht
            if self.amount_min is not None and a < self.amount_min:
                return False
            if self.amount_max is not None and a > self.amount_max:
                return False
        return True


_SPELLING = (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("é", "e"), ("è", "e"), ("ê", "e"), ("á", "a"), ("à", "a"),
             ("_", " "), ("'", ""), ("’", ""), ("‘", ""), ("`", ""), ("´", ""), (" & ", "&"))


def fold(s: str) -> str:
    """Schreibweisen angleichen: Müller = Mueller, Straße = Strasse, Café = Cafe, McDonald’s = McDonalds, H & M = H&M."""
    s = unicodedata.normalize("NFC", s).lower()
    for old, new in _SPELLING:  # viel schneller als str.translate, zählt bei Tausenden Belegen
        s = s.replace(old, new)
    return s


_KNOWN = [fold(n) for n in KNOWN_MERCHANTS]
# Kurze Ladennamen stecken in vielen Wörtern (gespart, T-Mobile, jetzt): nur als ganzes Wort, samt EUROSPAR und INTERSPAR
SHORT_NAMES = {n: [k for k in _KNOWN if k.endswith(n) and k != n] for n in _KNOWN if len(n) <= 4}


def term_finder(term: str) -> Callable[[str], bool]:
    """Suchwort → Prüfung, ob es in einem mit fold() angeglichenen Text vorkommt.

    Ab 4 Zeichen zählt ein Wort auch mitten in anderen („versicherung“ in Haushaltsversicherung), kürzere nur am Anfang
    oder Ende („öl“ in Olivenöl, nicht in Wölfe), kurze Ladennamen nur als ganzes Wort („spar“ nicht in gespart)."""
    w = fold(term)
    # Die Muster beginnen mit dem Wort selbst und prüfen erst danach, was davor steht: so findet re viel schneller
    e = re.escape(w)
    before, after = (r"[^\W\d_]" if c.isalpha() else r"\d" for c in (w[0], w[-1]))  # „SPAR24“: nach dem R endet das Wort
    if re.fullmatch(r"\d+(?:[.,]\d+)+", w):  # 1.234,50 = 1234,50 = 1234.50, aber nicht ein Teil von 11.234,50
        first, *groups = re.split(r"[.,]", w)
        pattern = rf"{first}(?<![\d.,]{first})" + "".join(f"[.,]{'?' if len(g) == 3 else ''}{g}" for g in groups)
        pattern += r"(?!\d)" if len(groups[-1]) == 2 else ""
    elif w in SHORT_NAMES:
        pattern = rf"{e}(?!{after})(?:(?<!{before}{e})" + "".join(rf"|(?<={re.escape(k)})" for k in SHORT_NAMES[w]) + ")"
    elif len(term) <= 3:
        pattern = rf"{e}(?:(?<!{before}{e})|(?!{after}))"
    else:
        return lambda text: w in text
    found = re.compile(pattern)
    return lambda text: bool(found.search(text))


def _num(s: str) -> Decimal:
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", s):
        s = s.replace(".", "")  # Tausenderpunkt
    return Decimal(s.replace(",", "."))


def _eur(d: Decimal, en: bool = False) -> str:
    if en:
        return f"€{d:,.2f}"
    return f"{d:,.2f} €".translate(str.maketrans(",.", ".,"))


def _month(index: int) -> tuple[date, date]:
    """Erster und letzter Tag; index = Jahr * 12 + Monat - 1"""
    first = date(index // 12, index % 12 + 1, 1)
    return first, date((index + 1) // 12, (index + 1) % 12 + 1, 1) - timedelta(days=1)


def _label(span: tuple[date, date], edge: int | None = None, en: bool = False) -> str:
    """„05.12.2026“, „Dezember 2026“, „2026“; eine Woche mit beiden Tagen oder nur dem ersten (edge=0) bzw. letzten (1)."""
    first, last = span
    days = (last - first).days
    if days == 6 and edge is None:
        return f"{_label((first, first), en=en)} {'to' if en else 'bis'} {_label((last, last), en=en)}"
    if days <= 6:
        day = span[edge or 0]
        return f"{day.day} {MONTH_NAMES_EN[day.month - 1][:3]} {day.year}" if en else f"{day:%d.%m.%Y}"
    return f"{(MONTH_NAMES_EN if en else MONTH_NAMES)[first.month - 1]} {first.year}" if days < 31 else str(first.year)


@dataclass
class Point:
    """Ein Tag, eine Woche, ein Monat oder ein Jahr. Ohne Jahreszahl (fixed=False) stehen mehrere Jahre zur Wahl."""
    kind: str  # range | month | year
    options: list[tuple[date, date]]  # (erster, letzter Tag), das späteste zuerst
    fixed: bool = True

    def begun(self, limit: date) -> tuple[date, date]:
        return next((o for o in self.options if o[0] <= limit), self.options[-1])


def _point(t: str, today: date, year: int | None = None) -> Point | None:
    """Text zu POINT deuten; year: Jahr, das an anderer Stelle der Suche steht. None bei Unsinn wie 30.2."""
    if re.fullmatch(RELATIVE, t):
        back = 2 if t.startswith("vorletzt") else 0 if re.match(THIS, t) else 1
        if "monat" in t:
            return Point("range", [_month(today.year * 12 + today.month - 1 - back)])
        if "woche" in t:
            monday = today - timedelta(days=today.weekday() + 7 * back)
            return Point("range", [(monday, monday + timedelta(days=6))])
        return Point("range", [(today - timedelta(days=("heute", "gestern", "vorgestern").index(t)),) * 2])
    day = 0
    if m := re.fullmatch(rf"({DAY})\.({MONTH})(?:\.? ?({YEAR})|\.(\d\d))?\.?", t):
        day, month, y = int(m[1]), int(m[2]), m[3] or m[4]
    elif m := re.fullmatch(rf"(?:({DAY})(?:\. ?| ))?({WORD})(?:\.? (\d+))?\.?", t):
        day, month, y = int(m[1] or 0), _MONTH_WORD[m[2]], m[3]
    elif m := re.fullmatch(rf"({MONTH}) ?[./] ?(\d+)", t):
        month, y = int(m[1]), m[2]
    else:
        return Point("year", [(date(int(t), 1, 1), date(int(t), 12, 31))])
    if y:
        year = int(y)
        if len(y) == 2:
            year += 2000 if year <= today.year % 100 + 1 else 1900
    options = []
    for n in [year] if year else range(today.year + 1, today.year - 9, -1):  # neun Jahre zurück gab es sicher einen 29.2.
        try:
            options.append((date(n, month, day),) * 2 if day else _month(n * 12 + month - 1))
        except ValueError:
            pass
    return Point("range" if day else "month", options, bool(year)) if options else None


def _english(s: str, today: date, en: bool) -> str:
    """Englische Angaben in die deutschen umschreiben, die parse() versteht: „last 3 months“ → „letzte 3 monate“.

    Das geschieht auch in der deutschen App, denn Favoriten merken sich die Sprache nicht. Was dort ein Name oder etwas
    anderes sein kann (Karl May, Under Armour, Till, April 25), zählt nur mit einem Datum oder Betrag daneben oder gar nicht."""
    until, owner = ("until|till|through|thru", r"(?:['’]s)?") if en else ("until|through|thru", "")

    def sub(pattern, new):
        nonlocal s
        s = re.sub(pattern, new, s)

    if en:  # ganze Sätze: „show me all invoices“, „what did I spend at Spar in December?“
        sub(r"^ (?:(?:please|can you|could you|i need|i want|i['’]m looking for|let me see) )*"
            r"(?:(?:show|give|find|get|list|search)(?: me)?(?: for)?|where (?:is|are)) ", " ")
        sub(r"^ (?:what|how much)(?: money)? (?:did|do|have|has) (?:i|we|you|they) (?:spend|spent|pay|paid|buy|bought)(?: (?:at|on|for|in|to|with))? ", " ")
        sub(r"[ ,]+please[ .?!]*$", " ")
    # „December 2025 €50“, „iPhone 15 €999“: das Zeichen gehört zur Zahl danach
    sub(r"(?:(?<=\d )|(?<=(?:st|nd|rd|th) ))€(\d+(?:[.,]\d+)*)(?! ?(?:€|eur))", r"\1 €")
    # „€50 or more“, „€50+“, „€20 or less“
    for de, words, short in (("over", "more|up|above|over|higher", r"\+|"), ("under", "less|under|below|lower|cheaper", "")):
        sub(rf"{START}({PRICE})(?:{short} (?:or|and) (?:{words})){OFF}(?! ?(?:€|eur)? ?\d)", rf"{de} \1")

    # --- Zeiträume rund um heute ---
    sub(rf"{NEW}(?:(?:in|over|during|within|for) )?the past (week|month|year){OFF}",
        lambda m: {"week": "letzte 7 tage", "month": "letzte 30 tage", "year": "letzte 12 monate"}[m[1]])

    def named(m):  # „last December“: der letzte abgeschlossene
        month = _MONTH_WORD[MONTHS_EN[m[2]]]
        return f"{MONTHS_EN[m[2]]} {today.year - (m[1] != 'this' and month >= today.month)}"
    sub(rf"{NEW}(?:the )?(this|last|past|previous) ({ANY_EN if en else ONLY_EN}){OFF}(?! \d)", named)

    def period(m):
        back, unit = 2 if m[3] else int(m[1] not in ("this", "current")), m[2] or m[3]
        return str(today.year - back) if unit == "year" else \
            ("diese", "letzte", "vorletzte")[back] + (" woche" if unit == "week" else " monat")
    sub(rf"{NEW}(?:the )?(?:(this|current|last|past|previous) (week|month|year)|(week|month|year) before last){owner}{OFF}", period)
    for unit, word in UNITS_EN.items():
        sub(rf"{NEW}(?:(?:in|over|during|within|for) )?(?:the )?(?:last|past|previous) (\d{{1,3}}|{'|'.join(NUMBERS_EN)}) {word}{OFF}",
            lambda m: f"letzte {NUMBERS_EN.get(m[1], m[1])} {unit}")
    for de in ("vorgestern", "gestern", "heute"):
        sub(rf"{ALONE}(?<!usa )(?:the )?{DAYS_EN[de]}{owner}{OFF}{OPEN}", de)

    # --- Datum: December 5, 2026 | Dec 1-5 | (on) the 5th of December ---
    ordinal, dash, link = "(?:st|nd|rd|th)", "(?:to|until|till|through|thru|-|–)", "since|until|before|after|between"
    sub(rf"{NEW}on (?:the )?(?={DAY}(?:{ordinal}(?: of)? {ANY_EN}| (?:of )?{ONLY_EN})(?!\w)|{ONLY_EN}\.? {DAY}(?!\w))", "")

    def name(word, start):  # „An der March 12“, „Lloret de Mar 2025“, „Augenarzt OCT 2025“, „Dr. May 2025“
        return not en and word in AMBIGUOUS and re.search(
            rf" (?!(?:{link}|through|thru|from|to|and|in|on|of|for|the|this|last|during|{'|'.join(MONTHS_EN)}) $)\S*[^\W\d_][.,]? $", s[:start])

    def day_first(m):
        month, first, a, last, b, comma, year = m.groups()
        sure = en or a or b or comma  # „April 25“ ist auf Deutsch der April 2025
        if not sure and (name(month, m.start())
                         or month == MONTHS_EN[month] and not re.search(rf" (?:{link}|from|to|and) $", s[:m.start()])):
            return m[0]
        return f"{first}." + (f" bis {last}." if last else "") + f" {MONTHS_EN[month]}" + (f" {year}" if year else "")
    sub(rf"{START}({ANY_EN})\.? ({DAY})({ordinal})?(?: ?{dash} ?({DAY})({ordinal})?)?{END}"
        rf"(?!\. \w| (?:{WORD})(?!\w)|{CUR}|[.,][-–—]|\.? ?[-–] ?{DAY}\.{MONTH}| bis \d| ?{dash} ?{PRICE})"  # „May 25,- €“, „May 1.-24.12.“
        rf"{NO_UNIT_EN}(?:(,)? ({YEAR}){END}(?!{CUR}))?", day_first)
    sub(rf"(?<![\w.,/])(?:the )?({DAY})(?:{ordinal}(?: of)?| of) (?={ANY_EN}{OFF})", r"\1. ")
    sub(rf"{START}({DAY}){ordinal}(?= ?(?:{dash}|and) ?{DAY}\.? {ANY_EN}{OFF})", r"\1")
    if en:  # wie in der App der Tag zuerst; auf Deutsch eher eine Rechnungsnummer
        sub(rf"{START}({DAY})/({MONTH})/({YEAR}|\d\d){END}", r"\1.\2.\3")
        sub(rf"{START}({DAY})/({MONTH}){END}", r"\1.\2.")
    sub(rf"{START}({ANY_EN})(-|–)(?={ANY_EN}{END})", r"\1 \2 ")

    def month(m):  # „Mar“, „Dec“ und „May“ sind auch Namen oder Wortanfänge
        if en or m[1] not in AMBIGUOUS \
                or re.search(rf"{START}(?:(?:{DAY}-)?{DAY}\.?|{link}|{ANY_EN}(?: {YEAR})? (?:to|and|-|–)) $", s[:m.start()]) \
                or not name(m[1], m.start()) and re.match(rf",? {YEAR}{END}(?!{CUR})| (?:to|and|-|–) {ANY_EN}{OFF}", s[m.end():]):
            return MONTHS_EN[m[1]]
        return m[0]
    sub(rf"{START}({ANY_EN})/(?={ANY_EN}{END})", r"\1 ")
    sub(rf"{ALONE}({ANY_EN if en else ONLY_EN})(?:,(?= {YEAR}{END}))?{OFF}{OPEN}", month)

    # --- Zeiträume und Beträge: from … to …, since …, over … ---
    def number(t: str) -> str:
        return re.sub(rf"{THOUSANDS}|\d\.\d\d?(?!\d)", lambda m: m[0].translate(str.maketrans(",.", ".,")), t)

    def amounts(m):
        return f"{number(m[1])} bis {number(m[2])}"

    def compare(m):  # „Under 18 Karte“, „Fit over 50 Kurs“: ohne Euro und mit einem Wort dahinter ist es auf Deutsch ein Name
        if not en and m[2][0].isdigit() and m[2][-1].isdigit() and re.match(
                rf" (?!(?:{WORD}|{RELATIVE}|{LAST}|{THIS}|seit|ab|bis|vor|nach|in|on)\b)[^\W\d_]", s[m.end():]):
            return m[0]
        return f"{COMPARE_EN[m[1]]} {number(m[2])}"

    day = rf"(?:{POINT}|{YEAR}-{MONTH}-{DAY}){END}"
    sure = rf"(?!{DAY}\.{MONTH}(?![\d.]| {YEAR})){day}"  # „from 5.10 to 7.12“ sind auf Englisch Beträge
    first, to = rf"(?:the )?({sure}|{DAY}\.?)", "(?:to|-|–)" if en else "to"
    sub(rf"{NEW}(?:on )?(?:{WEEKDAYS_EN}),? (?:the )?(?={DAY}(?:\. ?| )(?:{WORD})(?!\w)|{DAY}\.{MONTH}\.)", "")  # „Friday, 18 December“
    sub(rf"{NEW}(?:(?:during|throughout|(?:the )?year|early|late|(?:the )?(?:beginning|start|middle|end|month) of) |mid[ -])(?=(?:the )?{day})", "")
    sub(rf"{NEW}between {first} and (?:the )?(?={sure})", r"\1 bis ")
    sub(rf"{NEW}from {first} ?{dash} ?(?:the )?(?={sure})", r"\1 bis ")
    sub(rf"{START}{first} (?:to|{until}) (?:the )?(?={sure})", r"\1 bis ")
    sub(rf"{START}({day}) and (?={day})", r"\1 und ")
    sub(rf"{NEW}between ({SUM}) and ({SUM}){NO_UNIT_EN}", amounts)
    sub(rf"{NEW}from ({SUM}) to ({SUM}){NO_UNIT_EN}", amounts)
    sub(rf"{NEW}between ({SUM}) ?(?:-|–|to|&) ?({SUM}){NO_UNIT_EN}", amounts)
    sub(rf"{START}({SUM}) ?{to} ?({PRICE})", amounts)
    sub(rf"{START}({PRICE}) ?{to} ?(?!{DAY}\.? (?:{WORD})(?!\w))({NUM}){NO_UNIT_EN}", lambda m: amounts(m) + " €")  # „€20-50“
    # „from November“ ist der November, „from November on“ alles seither
    sub(rf"{NEW}from (?:the )?({sure}) (?:on|onwards?|forward){OFF}", r"ab \1")
    sub(rf"{NEW}from (?:the )?(?!2000\b)(?={sure}(?!{CUR}))", "vom ")
    for de, words, when in (("seit", "since", day), ("ab", "from", sure), ("bis", until, day), ("bis", "up to", sure), ("vor", "before", day),
                            ("nach", "after", day)):
        sub(rf"{NEW}(?:{words}) (?:the )?(?={when})", f"{de} ")
    sub(rf"{NEW}exactly (?={SUM})", "")
    no_year = "" if en else rf"(?!20[12]\d(?!\d|[.,]\d|{CUR}))"  # „Game Over 2025“
    sub(rf"{NEW}(?:and )?(?<!pull )(?<!game )(?<!down )({COMPARE})\.? {no_year}({SUM}){NO_UNIT_EN}(?!/| ?(?:{dash}|bis) ?\d)", compare)
    if en:
        sub(rf"{NEW}on (?:the )?(?={day})", "am ")
        sub(rf"{START}({SUM}) to ({SUM}){NO_UNIT_EN}", amounts)
    # „1,599 €“ ist auf Deutsch ein Literpreis, „1,234.50 €“ kann nur Englisch sein
    sub(rf"(?<![\w.,]){PRICE}", lambda m: number(m[0]) if en or re.search(r",\d{3}\.\d", m[0]) else m[0])
    return s


def parse(q: str, today: date | None = None, lang: str = "de") -> Query:
    today = today or date.today()
    en = lang == "en"  # nur für die Anzeige und für Wörter, die sonst mehrdeutig wären
    s = unicodedata.normalize("NFC", q[:MAX_QUERY]).lower()
    s = _english(" " + re.sub(r"\s+", " ", s).strip() + " ", today, en)
    out = Query()

    def take(pattern, fn):
        nonlocal s
        while m := re.search(pattern, s):
            rest = s[:m.start()], s[m.end():]
            fn(m)
            s = " ".join(rest)

    # --- Schreibweisen angleichen ---
    for pattern, new in (
        (r"(?<=\d)[.,][-–—]+(?=[ €])", " €"),  # 50,-
        (rf"(?<!\d)(?<!\d )(?:€|\beur(?:os?)?\b) ?{N}", r"\1 €"),  # € 12,34
        (r",(?!\d)", " "),
        (r"\bvorletzte[nms] jahr(?:es)?\b", str(today.year - 2)),
        (rf"\b(?:{LAST} jahr(?:es)?|vorjahr(?:es)?)\b", str(today.year - 1)),
        (rf"\b(?:{THIS} jahr(?:es)?|heuer)\b", str(today.year)),
        (rf"\b(?:anfang|mitte|ende|jahr|monat) (?=(?:{WORD}|{YEAR}|{LAST}|{THIS})\b)", ""),
        (r"\bbis (?:zum?|zur|inklusive|einschließlich) ", "bis "),
        (r"\bzwischen (.+?) und ", r"\1 bis "),
        (rf"\b({WORD})/(?={WORD})", r"\1 "),  # November/Dezember
        (rf"{START}({YEAR})-({MONTH})-({DAY}){END}", r"\3.\2.\1"),  # 2026-12-05
        (rf"{START}({DAY}\.) (?={MONTH}\.(?:\D|{YEAR}))", r"\1"),  # 1. 12.
        # 1. bis 18. Dezember, 1.-18.12.: der erste Tag bekommt den Monat des zweiten
        (rf"{START}({DAY})\.? ?(?:bis|-|–) ?({DAY}(?:\. ?| )({MONTH}\.|(?:{WORD})\b))", r"\1.\3 bis \2"),
    ):
        s = re.sub(pattern, new, s)

    # --- Beträge mit Währung oder Vergleichswort ---
    def amount(lo: Decimal | None, hi: Decimal | None, label: str):
        out.amount_min, out.amount_max = lo, hi
        out.labels.append(label)

    def between(m):
        lo, hi = sorted((_num(m[1]), _num(m[2])))
        amount(lo, hi, f"{_eur(lo, en)} {'to' if en else 'bis'} {_eur(hi, en)}")

    def around(m):
        n = _num(m[1])
        amount(n * Decimal("0.9"), n * Decimal("1.1"), f"{'about' if en else 'etwa'} {_eur(n, en)}")
    minimum = lambda m: amount(_num(m[1]), out.amount_max, f"{'from' if en else 'ab'} {_eur(_num(m[1]), en)}")  # noqa: E731
    maximum = lambda m: amount(out.amount_min, _num(m[1]), f"{'up to' if en else 'bis'} {_eur(_num(m[1]), en)}")  # noqa: E731
    take(rf"{START}(?!20[12]\d ?(?:bis|-|–) ?\d{{1,3}}(?!\d)){N}{CUR}? ?(?:-|–|bis) ?{N}{CUR}", between)
    take(rf"(?:(?<!\w)(?:über|ueber|mehr als|größer als|teurer als|min\.?|mindestens)|[>≥]=?) ?{N}(?:{CUR}|{NO_UNIT})", minimum)
    take(rf"(?:(?<!\w)(?:unter|weniger als|kleiner als|billiger als|max\.?|maximal|höchstens|hoechstens)|[<≤]=?) ?{N}(?:{CUR}|{NO_UNIT})", maximum)
    take(rf"(?<!\w)(?:ca\.?|circa|etwa|ungefähr|rund|um die) {N}(?:{CUR}|{NO_UNIT})", around)
    take(rf"\bab {N}{CUR}", minimum)
    take(rf"\bbis {N}{CUR}", maximum)
    take(rf"(?<![\w.,]){N}{CUR}", lambda m: amount(_num(m[1]), _num(m[1]), _eur(_num(m[1]), en)))

    # --- Zeiträume ---
    def point(t: str, m) -> Point | None:
        other = re.search(rf"{START}({YEAR}){END}", f"{s[:m.start()]} {s[m.end():]}")  # „letztes Jahr Jänner bis März“
        return _point(t.strip(), today, int(other[1]) if other else None)

    def set_range(a: date | None, b: date | None, label: str):
        # mehrere Angaben („5.12. und 7.12.“): alles dazwischen
        if a:
            out.date_from = min(filter(None, (a.isoformat(), out.date_from)))
        if b:
            out.date_to = max(filter(None, (b.isoformat(), out.date_to)))
        out.labels.append(label)

    def last_n(m):
        n, unit = int(NUMBERS.get(m[1], m[1])), m[2]
        if unit in ("tage", "wochen"):
            first = today - timedelta(days=n * (7 if unit == "wochen" else 1) - 1)
        else:
            first, last = _month(today.year * 12 + today.month - 1 - n * (12 if unit == "jahre" else 1))
            first = min(first + timedelta(days=today.day - 1), last)
        set_range(first, today, f"Last {n} {UNITS_EN[unit]}" if en else f"Letzte {n} {unit.capitalize()}")
    take(rf"\b(?:{LAST}|seit) (\d{{1,3}}|{'|'.join(NUMBERS)}) (tage|wochen|monate|jahre)n?\b", last_n)

    def span(m):
        """Von … bis …; ohne Jahr der zuletzt begonnene Zeitraum, sein Ende darf in der Zukunft liegen."""
        a, b = point(m[1], m), point(m[2], m)
        if not a or not b:
            out.terms += [m[1].strip(), m[2].strip()]
            return
        first = a.begun(b.options[0][1] if b.fixed else today)
        last = next((o for o in reversed(b.options) if o[1] >= first[0]), b.options[0])
        first, last = sorted((first, last))
        set_range(first[0], last[1], f"{_label(first, 0, en)} {'to' if en else 'bis'} {_label(last, 1, en)}")
    take(rf"{START}({POINT}) ?(?:bis|-|–) ?({POINT}){END}", span)

    def half_open(m):
        word, p = m[1], point(m[2], m)
        if not p:
            out.terms.append(m[2].strip())
            return
        until, edge = word in ("bis", "vor"), int(word in ("bis", "nach"))
        # ohne Jahr der letzte solche Tag; ein Ende darf auch kurz bevorstehen: „bis 24.12.“ am 22.12.
        o = p.begun(today + timedelta(days=31 if until else 0))
        day = o[edge] + timedelta(days={"vor": -1, "nach": 1}.get(word, 0))
        said = "seit" if word == "ab" else word
        said = {"seit": "since", "bis": "until", "vor": "before", "nach": "after"}[said] if en else said
        set_range(None if until else day, day if until else None, f"{said} {_label(o, edge, en)}")
    take(rf"\b(?!(?:ab|bis) 2000\b)(seit|ab|bis|vor|nach) (?:dem |den |der )?({POINT}){END}", half_open)

    # „von 40 bis 70“, „ab 100“, „bis 20“: was kein Datum war, ist ein Betrag
    take(rf"{START}{N} bis {N}{NO_UNIT}", between)
    take(rf"\bab {N}{NO_UNIT}", minimum)
    take(rf"\bbis {N}{NO_UNIT}", maximum)

    def single(m):
        t = (m[1] or m[2]).strip()
        p = point(t, m)
        if not p:
            out.terms.append(t)
            return
        o = p.begun(today)
        if p.kind == "range":
            set_range(*o, (DAYS_EN[t] if en else t).capitalize() if t in DAYS_EN else _label(o, en=en))
            return
        if p.kind == "month":  # ohne Jahr: dieser Monat in allen Jahren
            out.months.add(o[0].month)
            out.labels.append(_label(o, en=en) if p.fixed else (MONTH_NAMES_EN if en else MONTH_NAMES)[o[0].month - 1])
        elif o[0].year not in out.years:
            out.labels.append(_label(o))
        if p.fixed:
            out.years.add(o[0].year)
    # „5.12“ ohne Punkt am Ende kann auch ein Betrag sein: nur mit „am“ oder „vom“ ein Datum
    take(rf"\b(?:am|vom) ({POINT}){END}|{START}(?!{DAY}\.{MONTH}(?![\d.]| {YEAR}))({POINT}){END}", single)

    words = (w.strip(".,;:!?()'\"„“”»«#*+/-–€") for w in s.replace(" & ", "&").split())
    if en:
        words = (re.sub(r"['’]s$", "", w) for w in words)  # „Anna’s invoices“
    stop, singular = (STOP | STOP_EN, SINGULAR | SINGULAR_EN) if en else (STOP, SINGULAR)
    out.terms = (out.terms + [singular.get(w, w) for w in words if w not in stop and re.search(r"[^\W_]", w)])[:10]
    if out.smart and out.terms:
        out.labels.insert(0, ("“{}”" if en else "„{}“").format(" ".join(out.terms)))
    return out
