"""Smarte Suche: Händler/Text, Zeitraum und Betrag in einem Suchfeld (lokal, ohne KI).

Beispiele: „Spar Dezember über 50 €“, „BILLA letztes Monat“, „Rechnungen heuer ab 1.000“, „1.12. bis 24.12.“.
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
            "garantien": "garantie", "urkunden": "urkunde", "gutschriften": "gutschrift"}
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


def _eur(d: Decimal) -> str:
    return f"{d:,.2f} €".translate(str.maketrans(",.", ".,"))


def _month(index: int) -> tuple[date, date]:
    """Erster und letzter Tag; index = Jahr * 12 + Monat - 1"""
    first = date(index // 12, index % 12 + 1, 1)
    return first, date((index + 1) // 12, (index + 1) % 12 + 1, 1) - timedelta(days=1)


def _label(span: tuple[date, date], edge: int | None = None) -> str:
    """„05.12.2026“, „Dezember 2026“, „2026“; eine Woche mit beiden Tagen oder nur dem ersten (edge=0) bzw. letzten (1)."""
    first, last = span
    days = (last - first).days
    if days == 6 and edge is None:
        return f"{_label((first, first))} bis {_label((last, last))}"
    if days <= 6:
        return f"{span[edge or 0]:%d.%m.%Y}"
    return f"{MONTH_NAMES[first.month - 1]} {first.year}" if days < 31 else str(first.year)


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


def parse(q: str, today: date | None = None) -> Query:
    today = today or date.today()
    s = unicodedata.normalize("NFC", q[:MAX_QUERY]).lower()
    s = " " + re.sub(r"\s+", " ", s).strip() + " "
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
        amount(lo, hi, f"{_eur(lo)} bis {_eur(hi)}")

    def around(m):
        n = _num(m[1])
        amount(n * Decimal("0.9"), n * Decimal("1.1"), f"etwa {_eur(n)}")
    minimum = lambda m: amount(_num(m[1]), out.amount_max, f"ab {_eur(_num(m[1]))}")  # noqa: E731
    maximum = lambda m: amount(out.amount_min, _num(m[1]), f"bis {_eur(_num(m[1]))}")  # noqa: E731
    take(rf"{START}(?!20[12]\d ?(?:bis|-|–) ?\d{{1,3}}(?!\d)){N}{CUR}? ?(?:-|–|bis) ?{N}{CUR}", between)
    take(rf"(?:(?<!\w)(?:über|ueber|mehr als|größer als|teurer als|min\.?|mindestens)|[>≥]=?) ?{N}(?:{CUR}|{NO_UNIT})", minimum)
    take(rf"(?:(?<!\w)(?:unter|weniger als|kleiner als|billiger als|max\.?|maximal|höchstens|hoechstens)|[<≤]=?) ?{N}(?:{CUR}|{NO_UNIT})", maximum)
    take(rf"(?<!\w)(?:ca\.?|circa|etwa|ungefähr|rund|um die) {N}(?:{CUR}|{NO_UNIT})", around)
    take(rf"\bab {N}{CUR}", minimum)
    take(rf"\bbis {N}{CUR}", maximum)
    take(rf"(?<![\w.,]){N}{CUR}", lambda m: amount(_num(m[1]), _num(m[1]), _eur(_num(m[1]))))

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
        set_range(first, today, f"Letzte {n} {unit.capitalize()}")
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
        set_range(first[0], last[1], f"{_label(first, 0)} bis {_label(last, 1)}")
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
        set_range(None if until else day, day if until else None, f"{'seit' if word == 'ab' else word} {_label(o, edge)}")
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
            set_range(*o, t.capitalize() if t.endswith(("heute", "gestern")) else _label(o))
            return
        if p.kind == "month":  # ohne Jahr: dieser Monat in allen Jahren
            out.months.add(o[0].month)
            out.labels.append(_label(o) if p.fixed else MONTH_NAMES[o[0].month - 1])
        elif o[0].year not in out.years:
            out.labels.append(_label(o))
        if p.fixed:
            out.years.add(o[0].year)
    # „5.12“ ohne Punkt am Ende kann auch ein Betrag sein: nur mit „am“ oder „vom“ ein Datum
    take(rf"\b(?:am|vom) ({POINT}){END}|{START}(?!{DAY}\.{MONTH}(?![\d.]| {YEAR}))({POINT}){END}", single)

    words = (w.strip(".,;:!?()'\"„“”»«#*+/-–€") for w in s.replace(" & ", "&").split())
    out.terms = (out.terms + [SINGULAR.get(w, w) for w in words if w not in STOP and re.search(r"[^\W_]", w)])[:10]
    if out.smart and out.terms:
        out.labels.insert(0, "„" + " ".join(out.terms) + "“")
    return out
