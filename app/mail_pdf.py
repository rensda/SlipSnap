"""Rechnungen im Mailtext: die E-Mail selbst als PDF übernehmen.

Viele Shops schicken die Rechnung nicht als Anhang, sondern direkt im Mailtext. Sieht der Text nach einer
Rechnung aus (Betrag plus ein Wort wie „Rechnung“, „Bestellung“, „Summe“), wird die Mail mit Kopfzeilen
(Von, Datum, Betreff) als PDF gesetzt.

Sicherheit: Beim Umwandeln wird nichts aus dem Internet geladen (keine Tracking-Pixel, keine externen
Bilder oder Schriften). Erlaubt sind nur Bilder, die in der Mail selbst stecken (cid:) und data:-Adressen.
"""
from __future__ import annotations

import base64
import html
import json
import logging
import re
import subprocess
import sys
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

log = logging.getLogger("slipsnap.mail")

MAX_HTML = 2 * 1024 * 1024  # größere Mailtexte werden nicht umgewandelt
AMOUNT = re.compile(r"(€|eur)\s*-?\d{1,6}(?:[.,]\d{3})*[.,]\d{2}(?!\d)|(?<![\d.,])\d{1,6}(?:[.,]\d{3})*[.,]\d{2}\s*(€|eur\b)", re.I)
INVOICE_WORDS = re.compile(
    r"rechnung|invoice|quittung|beleg|receipt|bestellung|bestellbest(ä|ae)tigung|auftragsbest(ä|ae)tigung|"
    r"zahlungsbest(ä|ae)tigung|kaufbest(ä|ae)tigung|order|ihr einkauf|gesamtbetrag|gesamtsumme|summe|zwischensumme|"
    r"total|mwst|ust\.?|umsatzsteuer|bezahlt", re.I)
# Eindeutig Rechnung, auch wenn die Beträge ohne Währung in einer Tabelle stehen
STRONG_INVOICE = re.compile(
    r"rechnungs(nummer|nr|datum|betrag)|rechnung\s*(nr\.?|nummer|no\.?|#)?\s*:?\s*[a-z]{0,4}[-/]?\d{3,}|"
    r"invoice\s*(no\.?|number|date|#)|zahlbetrag|gesamtbetrag|endbetrag|summe brutto", re.I)
DECIMAL = re.compile(r"(?<![\d.,])\d{1,6}(?:[.,]\d{3})*[.,]\d{2}(?![\d.,]*\d)")


def _decode(part: Message) -> str:
    data = part.get_payload(decode=True) or b""
    for cs in (part.get_content_charset(), "utf-8", "latin-1"):
        try:
            return data.decode(cs or "utf-8")
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", "replace")


def _texts(msg: Message) -> dict[str, list[str]]:
    """Alle Textteile des Mailtexts in ihrer Reihenfolge, getrennt nach HTML und Text. Anhänge zählen nicht."""
    found: dict[str, list[str]] = {"html": [], "text": []}
    for part in msg.walk():
        if part.is_multipart() or (part.get_content_disposition() or "").lower() == "attachment":
            continue
        kind = {"text/html": "html", "text/plain": "text"}.get((part.get_content_type() or "").lower())
        if kind:
            content = _decode(part)
            if content.strip():
                found[kind].append(content)
    return found


def _merge_html(parts: list[str]) -> str:
    """Mehrere HTML-Teile zu einem Dokument zusammensetzen.

    Weitergeleitete Mails (z. B. aus Apple Mail) bestehen oft aus mehreren HTML-Teilen: zuerst der
    Weiterleitungs-Kopf, danach der eigentliche Inhalt, etwa eine Rechnung. Alle Teile gehören ins PDF.
    """
    if len(parts) == 1:
        return parts[0]
    styles, bodies = [], []
    for part in parts:
        styles += re.findall(r"(?is)<style\b.*?</style>", part)
        m = re.search(r"(?is)<body[^>]*>(.*?)(?:</body>|$)", part)
        inner = m.group(1) if m else re.sub(r"(?is)<head\b.*?</head>|</?html[^>]*>|<!doctype[^>]*>", "", part)
        bodies.append(f"<div>{inner}</div>")
    return f"<html><head>{''.join(styles)}</head><body>{''.join(bodies)}</body></html>"


def body(msg: Message) -> tuple[str, str] | None:
    """(„html“ oder „text“, Inhalt) des Mailtexts; HTML bevorzugt, mehrere Teile zusammengesetzt."""
    found = _texts(msg)
    if found["html"]:
        return "html", _merge_html(found["html"])
    if found["text"]:
        return "text", "\n\n".join(found["text"])
    return None


def plain_text(kind: str, content: str) -> str:
    if kind == "html":
        content = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", content)
        content = re.sub(r"(?s)<[^>]+>", " ", content)
        content = html.unescape(content)
    return " ".join(content.split())


def detect_text(msg: Message) -> str:
    """Text aller Textteile (HTML und reiner Text) für die Rechnungserkennung."""
    found = _texts(msg)
    return " ".join([plain_text("html", c) for c in found["html"]] + [plain_text("text", c) for c in found["text"]])


def looks_like_invoice(text: str) -> bool:
    """Betrag mit Währung plus Rechnungswort, oder eindeutiges Rechnungsmerkmal plus Betrag ohne Währung."""
    if AMOUNT.search(text) and INVOICE_WORDS.search(text):
        return True
    return bool(STRONG_INVOICE.search(text) and DECIMAL.search(text))


def _inline_parts(msg: Message) -> dict[str, tuple[bytes, str]]:
    out = {}
    for part in msg.walk():
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if cid and (part.get_content_type() or "").startswith("image/"):
            out[cid] = (part.get_payload(decode=True) or b"", part.get_content_type())
    return out


def _header_html(msg: Message, text) -> str:
    sender = parseaddr(text(msg.get("From")))
    who = f"{sender[0]} <{sender[1]}>" if sender[0] and sender[1] else sender[1] or sender[0]
    try:
        when = parsedate_to_datetime(msg.get("Date")).strftime("%d.%m.%Y %H:%M") if msg.get("Date") else ""
    except (TypeError, ValueError):
        when = ""
    rows = [("Von", who), ("Datum", when), ("Betreff", text(msg.get("Subject")).strip())]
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
MAX_IMAGE_PIXELS = 25_000_000  # Pillow bricht ab dem Doppelten ab (Bildbomben)


def to_pdf(msg: Message, kind: str, content: str, text) -> bytes:
    """Mail als PDF. text: Funktion zum Dekodieren von Kopfzeilen (mail_import._text).

    Das Umwandeln läuft in einem eigenen Prozess mit Zeit-, CPU- und Speichergrenze: eine Mail mit
    Seitenflut oder Bildbomben kann so den Server nicht lahmlegen oder abstürzen lassen.
    """
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.mail_pdf"], input=json.dumps(_job(msg, kind, content, text)).encode(),
            capture_output=True, timeout=RENDER_TIMEOUT, cwd=str(Path(__file__).resolve().parent.parent), check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Umwandeln dauerte zu lange") from exc
    if proc.returncode != 0 or not proc.stdout.startswith(b"%PDF-"):
        reason = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [f"Code {proc.returncode}"]
        raise RuntimeError(f"Umwandeln fehlgeschlagen: {reason[0][:200]}")
    return proc.stdout


def _job(msg: Message, kind: str, content: str, text) -> dict:
    """HTML samt eingebetteten Bildern für den Umwandlungsprozess."""
    head = _header_html(msg, text)
    if kind == "html":
        doc = content[:MAX_HTML]
        if re.search(r"(?i)<body[^>]*>", doc):
            doc = re.sub(r"(?i)(<body[^>]*>)", lambda m: m.group(1) + head, doc, count=1)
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

    rendered = HTML(string=job["html"], url_fetcher=MailOnly(), base_url="about:blank").render(
        stylesheets=[CSS(string=HEAD_CSS)], presentational_hints=True)
    if len(rendered.pages) > MAX_PAGES:
        raise ValueError(f"Mailtext hat mehr als {MAX_PAGES} Seiten")
    return rendered.write_pdf()


def file_name(subject: str) -> str:
    name = re.sub(r"[^\w äöüÄÖÜß.,-]+", "", subject).strip()[:80]
    return f"{name or 'E-Mail'}.pdf"


if __name__ == "__main__":  # Umwandlungsprozess (siehe to_pdf)
    _limit_self()
    sys.stdout.buffer.write(_render(json.loads(sys.stdin.buffer.read())))
