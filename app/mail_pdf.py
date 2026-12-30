"""Rechnungen im Mailtext: die E-Mail selbst als PDF übernehmen.

Viele Shops schicken die Rechnung nicht als Anhang, sondern direkt im Mailtext. Sieht der Text nach einer
Rechnung aus (looks_like_invoice), wird die Mail mit Kopfzeilen (Von, Datum, Betreff) als PDF gesetzt. Bei
Weiterleitungen kommt nur die Rechnung ins PDF, nie der Weiterleitungs-Kopf; die Kopfzeilen sind dann die der
Originalnachricht.

Sicherheit: Beim Umwandeln wird nichts aus dem Internet geladen (keine Tracking-Pixel, keine externen
Bilder oder Schriften). Erlaubt sind nur Bilder, die in der Mail selbst stecken (cid:) und data:-Adressen.
"""
from __future__ import annotations

import base64
import codecs
import html
import json
import logging
import re
import subprocess
import sys
import tempfile
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Iterator

from . import limits

log = logging.getLogger("slipsnap.mail")

MAX_HTML = 2 * 1024 * 1024  # größere Mailtexte werden nicht ausgewertet
MAX_TEXT = 500_000  # so viele Zeichen werden auf Rechnungsmerkmale geprüft
# Beträge: „1.234,50 €“, „€ 1.234,50“, „EUR 99“, „€ 480,--“, „45,- €“, „$24.00“
_NUM = r"\d{1,6}(?:[.,]\d{3})*(?:[.,](?:\d{2}(?!\d)|--?|[–—]))?"
_MONEY = rf"(?:(?:€|\beuro?|\$|\busd|\bchf) ?-?{_NUM}|(?<![\d.,]){_NUM} ?(?:€|euro?\b|\$|usd\b|chf\b))"
_CENTS = r"(?<![\d.,])\d{1,6}(?:[.,]\d{3})*[.,]\d{2}(?![.,]*\d)"  # Betrag ohne Währung, nur mit Kommastellen
MONEY = re.compile(_MONEY, re.I)
DECIMAL = re.compile(_CENTS)
_NUMBER = (r"rechnungs(?:nummer|nr|datum|betrag)|rechnung nr|"
           r"rechnung\s*(?:(?:nr\.?|nummer|no\.?|#)\s*)?(?::\s*)?[a-z]{0,4}[-/]?\d{3,}|(?:invoice|receipt)\s*(?:no|number|date|#)")
INVOICE_NUMBER = re.compile(_NUMBER, re.I)
# Eindeutig Rechnung, auch wenn die Beträge ohne Währung in einer Tabelle stehen
STRONG_INVOICE = re.compile(_NUMBER + "|zahlbetrag|gesamtbetrag|endbetrag|summe brutto", re.I)
# Weitergeleitete Mails: ein Betrag und eines dieser Wörter genügen
RECEIPT_WORDS = re.compile(
    r"rechnung|invoice|quittung|beleg|receipt|bestell|order|auftrag|buchung|einkauf|gekauft|summe|gesamt|total|kosten|"
    r"betrag|beitrag|honorar|zahl|paid|payment|charged|überweis|abgebucht|konto|mwst|ust|steuer", re.I)
# Direkt eingegangene Mails: Werbung nennt auch Preise und „Kauf auf Rechnung“, daher zählen nur diese Merkmale
SUBJECT_INVOICE = re.compile(
    r"(?<!auf )rechnung(?! folgt)|honorarnote|vorschreibung|quittung|beleg\b|\binvoice\b|\breceipt\b", re.I)
SUBJECT_CONFIRMED = re.compile(
    r"(?:bestell|auftrags|zahlungs|kauf|buchungs)best(?:ä|ae)tigung|order confirmation|zahlung an\b|abbuchung|lastschrift|"
    r"\b(?:zahlung|kauf|bestellung|buchung|reservierung|payment|order)\b.{0,80}"
    r"\b(?:bestätigt|verarbeitet|gesendet|erhalten|eingegangen|abgeschlossen|received|confirmed)\b", re.I)
SUBJECT_OTHER = re.compile(  # Versandmeldung, Angebot, Erinnerung
    r"versandt|versendet|verschickt|unterwegs|zugestellt|zustellung|wird geliefert|abhol|\bshipped\b|on its way|angebot|"
    r"kostenvoranschlag|gutschein|warenkorb|bewert|wie war|zufrieden|nicht|fehlgeschlagen", re.I)
TOTAL = re.compile(  # Summe mit Betrag direkt dahinter, nicht „Gesamtpreis ab …“
    r"\b(?:(?:gesamt(?:betrag|summe|preis|kosten)?|(?:zwischen|end|rechnungs)?summe|(?:end|rechnungs|zahl|teil)?betrag|"
    r"endpreis|(?<!sparst )insgesamt|kosten|amount (?:paid|due|charged)|zu (?:be)?zahlen)\b"
    r"(?:(?!\bab\b)[^\d€$]){0,40}(?:\d\d? ?%[^\d€$]{0,30})?|total(?: (?:amount|paid|due|price))?\W{0,5})"
    rf"(?:{_MONEY}|{_CENTS})", re.I)
PURCHASE = re.compile(
    r"\b(?:(?<!auf )(?<!oder )rechnung(?! folgt)|honorarnote|vorschreibung|gekauft|kaufpreis|einkauf|(?:kassen|zahlungs)?beleg|"
    r"(?<!zu ihrer )(?<!zu deiner )bestellung|bestell(?:nummer|nr|übersicht)|buchungs(?:nummer|code)|"
    r"order (?:number|no|#|confirmation)|mwst|ust(?!-?id|-id)|umsatzsteuer|mehrwertsteuer|vat|bezahlt|zahlungen|kreditkarte)\b", re.I)
PAID = re.compile(
    r"transaktionscode|transaction id|\b(?:abgebucht|eingezogen|belastet|charged)\b|\bwir buchen\b.{0,100}\bab\b|"
    r"\b(?:ihre|deine) zahlung\b.{0,60}\berhalten\b|\b(?:bezahlt (?:mit|per|am)|paid (?:with|on))\b|"
    r"\bzahlungs(?:art|methode|mittel|weise) ?:|"
    r"\bdank(?:e|en)? für (?:ihre|deine)n? (?:kauf|einkauf|bestellung|buchung|auftrag|zahlung)\b", re.I)
PAYABLE = re.compile(
    r"\bzahlbar (?:binnen|innerhalb|bis|sofort)|\bzahlungsziel\b|payment terms|\bf(?:ä|ae)llig (?:am|bis)\b|"
    r"\biban\b|\b(?:AT\d{2}(?: ?\d{4}){4}|DE\d{2}(?: ?\d{4}){4} ?\d{2})\b", re.I)
FORWARD_SUBJECT = re.compile(r"\s*(?:fwd?|wg|wtr|weiterleitung)\s*:", re.I)
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))


# Kein Mailprogramm schreibt Text so: punycode braucht quadratisch Zeit, die übrigen liefern z. B. einzelne Surrogate
NO_MAIL_CHARSET = {"punycode", "idna", "undefined", "unicode-escape", "raw-unicode-escape", "utf-7"}


def _decode(part: Message) -> str:
    data = part.get_payload(decode=True) or b""
    if len(data) > MAX_HTML:
        return ""
    declared = part.get_content_charset() or "utf-8"
    if declared in ("iso-8859-1", "latin-1", "latin1"):
        declared = "cp1252"  # wie im Browser: gemeint ist fast immer Windows-1252, sonst fehlt das €-Zeichen
    for cs in (declared, "utf-8", "latin-1"):
        try:
            if codecs.lookup(cs).name not in NO_MAIL_CHARSET:
                return data.decode(cs)
        except (LookupError, ValueError):  # ValueError: auch UnicodeError und Nullzeichen im Namen
            continue
    return data.decode("utf-8", "replace")


def _text_parts(msg: Message) -> Iterator[tuple[str, Message]]:
    """(„html“ oder „text“, Teil) aller Textteile des Mailtexts in ihrer Reihenfolge. Anhänge zählen nicht."""
    for part in msg.walk():
        if part.is_multipart():
            continue
        kind = {"text/html": "html", "text/plain": "text"}.get((part.get_content_type() or "").lower())
        if (part.get_content_disposition() or "").lower() == "attachment":
            # HTML-Anhang ohne Namen oder als .html (z. B. Rechnung als HTML-Datei) gehört zum Mailtext
            name = (part.get_filename() or "").lower()
            if kind != "html" or (name and not name.endswith((".htm", ".html"))):
                continue
        if kind:
            yield kind, part


def _texts(msg: Message) -> dict[str, list[str]]:
    """Alle Textteile des Mailtexts (zusammen höchstens MAX_HTML), getrennt nach HTML und Text."""
    found: dict[str, list[str]] = {"html": [], "text": []}
    total = 0
    for kind, part in _text_parts(msg):
        content = _decode(part)
        total += len(content)
        if total > MAX_HTML:
            break
        if content.strip():
            found[kind].append(content)
    return found


def too_large(msg: Message) -> bool:
    """Ist der Mailtext größer als MAX_HTML und wird deshalb nicht ganz ausgewertet?"""
    return sum(len(part.get_payload(decode=True) or b"") for _, part in _text_parts(msg)) > MAX_HTML


_GAP = r"(?:\s|&nbsp;|&#160;|&#xa0;|<[^<>]*>)+"  # Leerraum oder Tags zwischen Wörtern (Zeilenumbruch im HTML)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _lower(content: str) -> str:
    """Nur ASCII klein schreiben: Positionen bleiben gleich (anders als str.lower bei manchen Zeichen)."""
    return content.translate(_ASCII_LOWER)


def _blocks(content: str, tag: str) -> list[tuple[int, int]]:
    """Positionen aller <tag …>…</tag>-Blöcke, in linearer Zeit.

    Ersetzt Regex wie <style\\b.*?</style>, die bei vielen nicht geschlossenen Tags quadratisch laufen
    (eine präparierte Mail legte so den Server lahm)."""
    low, start, close, out, i = _lower(content), "<" + tag, "</" + tag + ">", [], 0
    while (a := low.find(start, i)) >= 0:
        nxt = low[a + len(start):a + len(start) + 1]
        if nxt.isalnum() or nxt == "_":  # kein Wortende (z. B. <header>)
            i = a + 1
            continue
        b = low.find(close, a)
        if b < 0:
            break
        out.append((a, b + len(close)))
        i = b + len(close)
    return out


def _drop_blocks(content: str, tags: tuple[str, ...]) -> str:
    for tag in tags:
        parts, last = [], 0
        for a, b in _blocks(content, tag):
            parts += [content[last:a], " "]
            last = b
        content = "".join(parts) + content[last:]
    return content


def _words(*words: str) -> str:
    return _GAP.join(words)


FORWARD_MARK = re.compile(
    _words("anfang", "der", "weitergeleiteten", "nachricht") + "|" + _words("begin", "forwarded", "message") + "|"
    r"(?<!-)-{2,}(?:\s|&nbsp;)*(?:" + _words("forwarded", "message") + "|" + _words("weitergeleitete", "nachricht") + "|"
    + _words("original", "message") + "|" + _words(r"urspr(?:ü|ue|&uuml;)ngliche", "nachricht") + r")(?:\s|&nbsp;)*-{2,}",
    re.I)
FORWARD_LABELS = (r"von|from|betreff|subject|datum|date|gesendet|sent|an|to|cc|kopie|antwort an|reply-to|"
                  r"weitergeleitet|resent-from")
# eine Kopfzeile der Weiterleitung („Von: …“) samt umgebender Tags, bis zum Zeilenende (<br>, </div>, </p>, \n)
_FWD_LINE = re.compile(
    r"(?:\s|&nbsp;|<[^<>]*>)*(?:" + FORWARD_LABELS + r")(?:&nbsp;|\s)*:"
    r"(?:(?!<br\b|</div>|</p>|<div\b|<p\b|\n).)*(?:<br[^>]*>|</div>|</p>|\n)?", re.I | re.S)
SUBJECT_PREFIX = re.compile(r"^\s*((fwd?|wg|wtr|aw|re|weiterleitung|tr)\s*:\s*)+", re.I)


def strip_forward(content: str) -> tuple[str, str]:
    """Weiterleitungs-Kopf entfernen („Anfang der weitergeleiteten Nachricht“ samt Von/Betreff/Datum/An und
    allem davor). Gibt (Rest, entfernter Kopf) zurück; ohne Weiterleitung unverändert."""
    mark = FORWARD_MARK.search(content)
    if not mark:
        return content, ""
    pos = mark.end()
    if content[pos:pos + 1] == ":":
        pos += 1
    lines = 0
    while lines < 12:
        m = _FWD_LINE.match(content, pos)
        if not m or m.end() == pos:
            break
        pos, lines = m.end(), lines + 1
    body_tag = re.search(r"(?i)<body[^<>]*>", content[:mark.start()])
    keep = content[:body_tag.end()] if body_tag else ""
    if not body_tag:  # Styles im <head> behalten
        head = content[:mark.start()]
        keep = "".join(head[a:b] for a, b in _blocks(head, "style"))
    return keep + content[pos:], content[mark.start():pos]


def forwarded_headers(msg: Message) -> dict[str, str]:
    """Von/Datum/Betreff der weitergeleiteten Originalnachricht, soweit im Weiterleitungs-Kopf lesbar."""
    found = _texts(msg)
    for kind in ("text", "html"):
        for content in found[kind]:
            _, head = strip_forward(content)
            if not head:
                continue
            if kind == "html":
                head = re.sub(r"(?i)<br[^<>]*>|</div>|</p>", "\n", head)
                head = html.unescape(re.sub(r"<[^<>]+>", "", head))
            out: dict[str, str] = {}
            for line in head.splitlines():
                m = re.match(r"\s*(von|from|datum|date|betreff|subject)\s*:\s*(.+)", line, re.I)
                if m:
                    key = {"von": "Von", "from": "Von", "datum": "Datum", "date": "Datum"}.get(m.group(1).lower(), "Betreff")
                    out.setdefault(key, " ".join(m.group(2).split()))
            if out:
                return out
    return {}


def _merge_html(parts: list[str]) -> str:
    """Mehrere HTML-Teile zu einem Dokument zusammensetzen (Styles bleiben erhalten)."""
    if len(parts) == 1:
        return parts[0]
    styles, bodies = [], []
    for part in parts:
        styles += [part[a:b] for a, b in _blocks(part, "style")]
        m = re.search(r"(?i)<body[^<>]*>", part)
        if m:
            end = _lower(part).find("</body>", m.end())
            inner = part[m.end():end if end >= 0 else len(part)]
        else:
            inner = re.sub(r"(?i)</?html[^<>]*>|<!doctype[^<>]*>", "", _drop_blocks(part, ("head",)))
        bodies.append(f"<div>{inner}</div>")
    return f"<html><head>{''.join(styles)}</head><body>{''.join(bodies)}</body></html>"


def _relevant(kind: str, parts: list[str]) -> list[str]:
    """Weiterleitungs-Kopf weg; bei mehreren Teilen nur die, die selbst nach Rechnung aussehen.

    Weitergeleitete Mails (z. B. aus der iPhone-Mail-App) bestehen oft aus mehreren Teilen: zuerst der
    Weiterleitungs-Kopf, danach die eigentliche Rechnung. Ins PDF kommt nur der Rechnungsteil."""
    parts = [strip_forward(p)[0] for p in parts]
    parts = [p for p in parts if plain_text(kind, p)]
    hits = [p for p in parts if _receipt_like(plain_text(kind, p))]
    return hits or parts


def body(msg: Message) -> tuple[str, str] | None:
    """(„html“ oder „text“, Inhalt) des Mailtexts für das PDF; HTML bevorzugt."""
    found = _texts(msg)
    if found["html"] and (parts := _relevant("html", found["html"])):
        return "html", _merge_html(parts)
    if found["text"] and (parts := _relevant("text", found["text"])):
        return "text", "\n\n".join(parts)
    return None


def plain_text(kind: str, content: str) -> str:
    if kind == "html":
        content = _drop_blocks(content, ("script", "style", "head"))
        content = re.sub(r"<[^<>]+>", " ", content)
        content = html.unescape(content)
    content = " ".join(content.translate(_INVISIBLE).split())
    return re.sub(r"(?<=\d) (?=[.,]\d{2}(?!\d))", "", content[:MAX_TEXT])  # „1.249 ,00 €“ aus getrennten <span>


def html_parts(msg: Message) -> list[str]:
    return _texts(msg)["html"]


def detect_text(msg: Message) -> str:
    """Text aller Textteile (HTML und reiner Text) für die Rechnungserkennung."""
    found = _texts(msg)
    return " ".join([plain_text("html", c) for c in found["html"]] + [plain_text("text", c) for c in found["text"]])[:MAX_TEXT]


def _receipt_like(text: str) -> bool:
    """Lockere Regel: Betrag plus ein Wort, das zu Belegen passt, oder Rechnungsmerkmal plus Betrag ohne Währung."""
    if MONEY.search(text) and RECEIPT_WORDS.search(text):
        return True
    return bool(STRONG_INVOICE.search(text) and DECIMAL.search(text))


def is_forwarded(text: str, subj: str) -> bool:
    return bool(FORWARD_SUBJECT.match(subj) or FORWARD_MARK.search(text))


def looks_like_invoice(text: str, subj: str = "") -> bool:
    """Ist der Mailtext selbst eine Rechnung, Quittung, Bestell- oder Zahlungsbestätigung?

    Von Hand Weitergeleitetes ist fast immer ein Beleg: lockere Regel. Direkt eingegangene Mails brauchen einen
    Betrag und ein eindeutiges Merkmal: Rechnungsnummer, Beleg oder Bestätigung im Betreff, Summe samt Kaufhinweis,
    Zahlung oder Zahlungsaufforderung (kein Spendenaufruf)."""
    subj = " ".join(subj.split())  # lange Betreffzeilen sind umbrochen
    if is_forwarded(text, subj):
        return _receipt_like(text)
    if INVOICE_NUMBER.search(text) and (MONEY.search(text) or DECIMAL.search(text)):
        return True
    if SUBJECT_INVOICE.search(subj) and MONEY.search(text):
        return True
    if SUBJECT_OTHER.search(subj):
        return False
    if TOTAL.search(text) and PURCHASE.search(text):
        return True
    return bool(MONEY.search(text) and (SUBJECT_CONFIRMED.search(subj) or PAID.search(text)
                                        or (PAYABLE.search(text) and not re.search("spende", text, re.I))))


def _inline_parts(msg: Message) -> dict[str, tuple[bytes, str]]:
    out = {}
    for part in msg.walk():
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if cid and (part.get_content_type() or "").startswith("image/"):
            out[cid] = (part.get_payload(decode=True) or b"", part.get_content_type())
    return out


def _header_html(msg: Message, text) -> str:
    """Kopfzeilen fürs PDF; bei Weiterleitungen die der Originalnachricht, nicht die der Weiterleitung."""
    fwd = forwarded_headers(msg)
    if fwd:
        rows = [("Von", fwd.get("Von", "")), ("Datum", fwd.get("Datum", "")),
                ("Betreff", fwd.get("Betreff") or subject(text(msg.get("Subject"))))]
    else:
        sender = parseaddr(text(msg.get("From")))
        who = f"{sender[0]} <{sender[1]}>" if sender[0] and sender[1] else sender[1] or sender[0]
        try:
            when = parsedate_to_datetime(msg.get("Date")).strftime("%d.%m.%Y %H:%M") if msg.get("Date") else ""
        except (TypeError, ValueError):
            when = ""
        rows = [("Von", who), ("Datum", when), ("Betreff", subject(text(msg.get("Subject"))))]
    cells = "".join(f"<tr><th>{k}</th><td>{html.escape(v)}</td></tr>" for k, v in rows if v)
    return f'<table class="slipsnap-mailhead">{cells}</table>'


HEAD_CSS = """
@page { size: A4; margin: 14mm 12mm; }
body { font-family: "DejaVu Sans", sans-serif; font-size: 10pt; }
img { max-width: 100%; }
table.slipsnap-mailhead { border-collapse: collapse; margin: 0 0 6mm; width: 100%; font-size: 9pt;
  border-bottom: 1px solid #999; }
table.slipsnap-mailhead th { text-align: left; color: #555; padding: 1mm 4mm 1mm 0; width: 18mm; font-weight: normal; }
table.slipsnap-mailhead td { padding: 1mm 0; }
pre.slipsnap-text { white-space: pre-wrap; font-family: "DejaVu Sans", sans-serif; }
"""


MAX_PAGES = 50  # längere Mailtexte sind keine Rechnung (und könnten den Server lahmlegen)
RENDER_TIMEOUT = 90  # Sekunden
RENDER_CPU = 60  # Sekunden CPU-Zeit für den Umwandlungsprozess
RENDER_MEMORY = 2 * 1024 ** 3  # Adressraum des Umwandlungsprozesses
MAX_PDF = 25 * 1024 * 1024  # Byte
MAX_IMAGE_PIXELS = 25_000_000  # Pillow bricht ab dem Doppelten ab (Bildbomben)


def to_pdf(msg: Message, kind: str, content: str, text, limit: int = MAX_PDF) -> bytes:
    """Mail als PDF, höchstens ``limit`` Byte. text: Funktion zum Dekodieren von Kopfzeilen (mail_import._text).

    Das Umwandeln läuft in einem eigenen Prozess mit Zeit-, CPU- und Speichergrenze: eine Mail mit
    Seitenflut oder Bildbomben kann so den Server nicht lahmlegen oder abstürzen lassen. WebP-Bilder werden im PDF
    verlustfrei neu gepackt: ohne Grenze ergaben 14 MB Mail 188 MB PDF.
    """
    with tempfile.TemporaryFile() as err:  # die Grenze gilt auch für Meldungen
        try:
            proc = limits.run(
                [sys.executable, "-m", "app.mail_pdf"], RENDER_TIMEOUT, memory=RENDER_MEMORY, file=limit, stderr=err,
                input=json.dumps(_job(msg, kind, content, text)).encode(), cwd=str(Path(__file__).resolve().parent.parent))
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Umwandeln dauerte zu lange") from exc
        if proc.returncode != 0 or not proc.stdout.startswith(b"%PDF-"):
            err.seek(max(err.seek(0, 2) - 2000, 0))
            reason = err.read().decode("utf-8", "replace").strip().splitlines()[-1:] or [f"Code {proc.returncode}"]
            raise RuntimeError(f"Umwandeln fehlgeschlagen: {reason[0][:200]}")
    return proc.stdout


def _job(msg: Message, kind: str, content: str, text) -> dict:
    """HTML samt eingebetteten Bildern für den Umwandlungsprozess."""
    head = _header_html(msg, text)
    if kind == "html":
        doc = content[:MAX_HTML]
        if re.search(r"(?i)<body[^<>]*>", doc):
            doc = re.sub(r"(?i)(<body[^<>]*>)", lambda m: m.group(1) + head, doc, count=1)
        else:
            doc = head + doc
    else:
        doc = f'{head}<pre class="slipsnap-text">{html.escape(content[:MAX_HTML])}</pre>'
    return {
        "html": doc,
        "inline": {cid: [base64.b64encode(data).decode(), mime] for cid, (data, mime) in _inline_parts(msg).items()},
    }


def _limit_self() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (RENDER_CPU, RENDER_CPU))
    resource.setrlimit(resource.RLIMIT_AS, (RENDER_MEMORY, RENDER_MEMORY))


MARGIN_PX = 12 / 25.4 * 96  # Seitenrand links/rechts (12 mm) in CSS-Pixeln
MAX_SCALE = 2.5  # breiter wird die Seite nicht


def _right_edge(box) -> float:
    """Rechter Rand des am weitesten rechts liegenden Elements (CSS-Pixel)."""
    edge = 0.0
    stack = [box]
    while stack:
        b = stack.pop()
        if hasattr(b, "margin_width") and getattr(b, "position_x", None) is not None:
            try:
                edge = max(edge, b.position_x + b.border_width() + b.margin_left)
            except (TypeError, AttributeError):
                pass
        stack.extend(getattr(b, "children", None) or [])
    return edge


LONG_RUN = re.compile(r"(\S{61,})")  # Zeichenfolge ohne Leerraum, länger als jedes Wort: Adresse, Trennlinie


def _wrap_long_runs(root) -> None:
    """Lange sichtbare Adressen dürfen überall umbrechen, sonst wird die Seite bis zu 2,5-mal so breit und die
    Schrift unleserlich klein. Normale Wörter bleiben auch in schmalen Tabellenspalten ganz."""
    from xml.etree.ElementTree import Element

    def split(text: str | None) -> tuple[str, list]:
        before, *rest = LONG_RUN.split(text or "")
        new = []
        for run, after in zip(rest[::2], rest[1::2]):
            new.append(Element("slipsnap-long", style="overflow-wrap: anywhere; white-space: normal"))
            new[-1].text, new[-1].tail = run, after
        return before, new

    for el in list(root.iter()):
        # nicht in Kommentaren, eingebettetem SVG und unsichtbarem Inhalt
        if not isinstance(el.tag, str) or "}" in el.tag or el.tag in ("style", "script", "title", "textarea"):
            continue
        children = list(el)
        for i in range(len(children) - 1, -1, -1):  # von hinten, damit die Positionen stimmen
            children[i].tail, new = split(children[i].tail)
            el[i + 1:i + 1] = new
        el.text, new = split(el.text)
        el[0:0] = new


def _render(job: dict) -> bytes:
    """Läuft im Umwandlungsprozess: lädt nichts aus dem Netz oder vom Dateisystem."""
    from PIL import Image
    from weasyprint import CSS, HTML
    from weasyprint.urls import URLFetcher, URLFetcherResponse

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    inline = {cid: (base64.b64decode(data), mime) for cid, (data, mime) in job["inline"].items()}

    class MailOnly(URLFetcher):
        """Nur Bilder aus der Mail (cid:) und data:."""

        def __init__(self):
            super().__init__(allowed_protocols={"data", "cid"}, allow_redirects=False)

        def fetch(self, url, headers=None):
            if url.lower().startswith("cid:"):
                data, mime = inline.get(url[4:], (None, None))
                if data is None:
                    raise ValueError("Bild nicht in der Mail")
                return URLFetcherResponse(url, body=data, headers={"Content-Type": mime})
            return super().fetch(url, headers)

    def render(extra: str = ""):
        sheets = [CSS(string=HEAD_CSS)] + ([CSS(string=extra)] if extra else [])
        doc = HTML(string=job["html"], url_fetcher=MailOnly(), base_url="about:blank")
        _wrap_long_runs(doc.etree_element)
        return doc.render(stylesheets=sheets, presentational_hints=True)

    rendered = render()
    # Mails mit fester Breite (z. B. Tabellen mit 700 px) ragen über A4 hinaus und würden rechts abgeschnitten:
    # dann mit breiterer Seite (gleiches Seitenverhältnis) neu setzen, damit alles drauf ist.
    width = max((_right_edge(pg._page_box) for pg in rendered.pages[:MAX_PAGES]), default=0)
    page_w = rendered.pages[0].width if rendered.pages else 0
    if page_w and width > page_w - MARGIN_PX + 1:
        scale = min((width + MARGIN_PX) / page_w * 1.02, MAX_SCALE)
        rendered = render(f"@page {{ size: {210 * scale:.1f}mm {297 * scale:.1f}mm; }}")
    if len(rendered.pages) > MAX_PAGES:
        raise ValueError(f"Mailtext hat mehr als {MAX_PAGES} Seiten")
    return rendered.write_pdf()


def subject(value: str) -> str:
    """Betreff ohne „Fwd:“, „WG:“ usw."""
    return SUBJECT_PREFIX.sub("", value or "").strip()


def file_name(subj: str) -> str:
    name = re.sub(r"[^\w äöüÄÖÜß.,-]+", "", subject(subj)).strip()[:80]
    return f"{name or 'E-Mail'}.pdf"


if __name__ == "__main__":  # Umwandlungsprozess (siehe to_pdf)
    _limit_self()
    limits.write_stdout(_render(json.loads(sys.stdin.buffer.read())))
