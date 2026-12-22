"""Smarte Suche: Händler/Text, Zeitraum und Betrag in einem Suchfeld (lokal, ohne KI).

Beispiele: „Spar Dezember über 50 €“, „BILLA letzten Monat“, „Arzt 2025 unter 100“, „zwischen 10 und 20 €“.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

MONTHS = {
    1: ("jänner", "januar", "jän", "jan"), 2: ("feber", "februar", "feb"), 3: ("märz", "maerz", "mär", "mrz"),
    4: ("april", "apr"), 5: ("mai",), 6: ("juni", "jun"), 7: ("juli", "jul"), 8: ("august", "aug"),
    9: ("september", "sept", "sep"), 10: ("oktober", "okt"), 11: ("november", "nov"), 12: ("dezember", "dez"),
}
MONTH_NAMES = ["Jänner", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
               "November", "Dezember"]
_MONTH_WORD = {w: m for m, words in MONTHS.items() for w in words}
STOP = {"im", "am", "vom", "beim", "bei", "in", "von", "seit", "ab", "bis", "und", "mit", "€", "eur", "euro"}

N = r"(\d{1,6}(?:[.,]\d{1,2})?)"
CUR = r"(?:\s*(?:€|eur\b|euro\b))"
YEAR = r"((?:19|20)\d{2})"
MAX_QUERY = 500  # Zeichen; jeder Treffer wird einzeln herausgeschnitten, das dauert bei sehr langer Eingabe Minuten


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
            a = Decimal(amount)
            if self.amount_min is not None and a < self.amount_min:
                return False
            if self.amount_max is not None and a > self.amount_max:
                return False
        return True


def _num(s: str) -> Decimal:
    return Decimal(s.replace(",", "."))


def _eur(d: Decimal) -> str:
    return f"{d:.2f}".replace(".", ",") + " €"


def _month_range(y: int, m: int) -> tuple[str, str]:
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last:02d}"


def parse(q: str, today: date | None = None) -> Query:
    today = today or date.today()
    s = " " + re.sub(r"\s+", " ", q[:MAX_QUERY].lower()).strip() + " "
    out = Query()

    def take(pattern, fn):
        nonlocal s
        while True:
            m = re.search(pattern, s)
            if not m:
                return
            fn(m)
            s = s[:m.start()] + " " + s[m.end():]

    def set_range(a: str, b: str, label: str):
        out.date_from, out.date_to = a, b
        out.labels.append(label)

    # --- Beträge ---------------------------------------------------------------
    def between(m):
        lo, hi = sorted((_num(m.group(1)), _num(m.group(2))))
        out.amount_min, out.amount_max = lo, hi
        out.labels.append(f"{_eur(lo)} bis {_eur(hi)}")
    take(rf"\bzwischen {N}{CUR}? und {N}{CUR}?", between)
    take(rf"(?<![\d.]){N}{CUR}? ?(?:-|–|bis) ?{N}{CUR}", between)

    def minimum(m):
        out.amount_min = _num(m.group(1))
        out.labels.append(f"ab {_eur(out.amount_min)}")
    take(rf"(?:\büber|\bueber|\bmehr als|>=?|\bmin\.?|\bmindestens) ?{N}{CUR}?", minimum)
    take(rf"\bab {N}{CUR}", minimum)

    def maximum(m):
        out.amount_max = _num(m.group(1))
        out.labels.append(f"bis {_eur(out.amount_max)}")
    take(rf"(?:\bunter|\bweniger als|<=?|\bmax\.?|\bhöchstens|\bhoechstens) ?{N}{CUR}?", maximum)
    take(rf"\bbis {N}{CUR}", maximum)

    def exact(m):
        out.amount_min = out.amount_max = _num(m.group(1))
        out.labels.append(_eur(out.amount_min))
    take(rf"(?<![\d.]){N}{CUR}", exact)

    # --- Zeiträume -------------------------------------------------------------
    take(r"\bheute\b", lambda m: set_range(today.isoformat(), today.isoformat(), "Heute"))
    take(r"\bgestern\b", lambda m: set_range(*(2 * [(today - timedelta(days=1)).isoformat()]), "Gestern"))
    monday = today - timedelta(days=today.weekday())
    take(r"\b(?:diese|dieser) woche\b",
         lambda m: set_range(monday.isoformat(), (monday + timedelta(days=6)).isoformat(), "Diese Woche"))
    take(r"\b(?:letzte|letzter|vorige|voriger) woche\b",
         lambda m: set_range((monday - timedelta(days=7)).isoformat(), (monday - timedelta(days=1)).isoformat(),
                             "Letzte Woche"))
    take(r"\b(?:diesen|dieser|diesem) monat\b",
         lambda m: set_range(*_month_range(today.year, today.month), "Dieser Monat"))
    prev = date(today.year, today.month, 1) - timedelta(days=1)
    take(r"\b(?:letzten|letzter|letztem|vorigen|voriger|vorigem) monat\b|\bvormonat\b",
         lambda m: set_range(*_month_range(prev.year, prev.month), f"{MONTH_NAMES[prev.month - 1]} {prev.year}"))

    def year(y: int):
        out.years.add(y)
        out.labels.append(str(y))
    take(r"\b(?:dieses|diesem) jahr\b|\bheuer\b", lambda m: year(today.year))
    take(r"\b(?:letztes|letzten|letztem|voriges|vorigen|vorigem) jahr\b|\bvorjahr\b", lambda m: year(today.year - 1))

    def from_year(m):
        out.date_from = f"{m.group(1)}-01-01"
        out.labels.append(f"seit {m.group(1)}")
    take(rf"\b(?:seit|ab) {YEAR}\b", from_year)

    def to_year(m):
        out.date_to = f"{m.group(1)}-12-31"
        out.labels.append(f"bis {m.group(1)}")
    take(rf"\bbis {YEAR}\b", to_year)

    def full_date(m):
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        y = int(y) + (2000 if len(y) == 2 else 0) if y else today.year
        try:
            day = date(y, mo, d).isoformat()
        except ValueError:
            out.terms.append(m.group(0).strip())
            return
        set_range(day, day, f"{d:02d}.{mo:02d}.{y}")
    take(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})?(?![\d.])", full_date)

    take(rf"(?<![\d.]){YEAR}(?![\d.,])", lambda m: year(int(m.group(1))))

    def month(m):
        n = _MONTH_WORD[m.group(1).rstrip(".")]
        out.months.add(n)
        out.labels.append(MONTH_NAMES[n - 1])
    words = "|".join(sorted(map(re.escape, _MONTH_WORD), key=len, reverse=True))
    take(rf"(?<!\w)({words})\.?(?!\w)", month)

    out.terms += [t for t in s.split() if t not in STOP][:10]
    if out.smart and out.terms:
        out.labels.insert(0, "„" + " ".join(out.terms) + "“")
    return out
