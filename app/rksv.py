"""QR-Code österreichischer Registrierkassen (RKSV) auslesen.

Aufbau (durch "_" getrennt, Beträge brutto mit Dezimalkomma):
_R1-AT<n>_<Kassen-ID>_<Belegnummer>_<Datum-Uhrzeit>_<Normal>_<Ermäßigt-1>_<Ermäßigt-2>_<Null>_<Besonders>_...
Der Händlername steht nicht im Code. Ausgelesen wird lokal mit zxing-cpp (Apache-2.0).
"""
from __future__ import annotations

import io
import logging
import re
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation

from PIL import Image, ImageOps

from .extract import DEPOSIT, MAX_AMOUNT

log = logging.getLogger("slipsnap.rksv")
SCAN_TIME = 120  # Sekunden je Beleg: Alle anderen warten so lange, präparierte PDF-Seiten brauchen je bis zu einer Minute

# Reihenfolge der Betragsfelder laut RKSV
VAT_FIELDS = ["Normal (20 %)", "Ermäßigt 1 (10 %)", "Ermäßigt 2 (13 %)", "Null (0 %)", "Besonders"]
_ALG = re.compile(r"^R1-[A-Z]{2}\d+$")
_AMOUNT = re.compile(r"^-?\d+,\d{2}$")
MAX_SIDE = 2400


def parse(text: str) -> dict | None:
    """Text eines QR-Codes → Belegdaten, oder None wenn es kein RKSV-Code ist."""
    parts = (text or "").strip().split("_")
    if len(parts) < 10 or parts[0] != "" or not _ALG.match(parts[1]):
        return None
    try:
        when = datetime.fromisoformat(parts[4])
    except ValueError:
        return None
    amounts = parts[5:10]
    if not all(_AMOUNT.match(a) for a in amounts):
        return None
    try:
        values = [Decimal(a.replace(",", ".")) for a in amounts]
    except InvalidOperation:
        return None
    if sum(map(abs, values)) >= MAX_AMOUNT:
        return None
    return {
        "cash_register": parts[2][:100],
        "receipt_no": parts[3][:100],
        "datetime": when.isoformat(timespec="seconds"),
        "date": when.date().isoformat(),
        "amount": f"{sum(values):.2f}",
        "vat": {name: f"{v:.2f}" for name, v in zip(VAT_FIELDS, values) if v != 0},
    }


def prefer(found: dict, receipt: dict | None) -> dict:
    """Erkannte Felder mit den exakten Werten aus dem QR-Code überschreiben."""
    if receipt:
        # Den Code druckt nur eine Kassa, nie der Leergutautomat: Es ist ein Einkauf, der Pfandbon steht nur darauf
        bought = found.get("doc_type") == DEPOSIT and not receipt["amount"].startswith("-")
        found.update(date=receipt["date"], amount=receipt["amount"], currency="EUR",
                     doc_type="Kassenbon" if bought else found.get("doc_type") or "Kassenbon")
    return found


def _variants(img: Image.Image):
    img = ImageOps.exif_transpose(img).convert("L")
    yield img
    if max(img.size) > MAX_SIDE:
        small = img.copy()
        small.thumbnail((MAX_SIDE, MAX_SIDE))
        yield small


def read_codes(img: Image.Image) -> list[str]:
    """Inhalte aller Codes auf dem Bild: QR-Codes und Strichcodes (manche Kassen drucken statt des
    QR-Codes einen Strichcode)."""
    import zxingcpp

    texts: list[str] = []
    for v in _variants(img):
        try:
            codes = zxingcpp.read_barcodes(v)
        except Exception:  # noqa: BLE001 – ein defektes Bild darf die Erkennung nicht stoppen
            log.exception("Code konnte nicht gelesen werden")
            break
        texts += [c.text for c in codes if c.text and c.text not in texts]
        if any(parse(t) for t in texts):
            break
    return texts


def scan_image(img: Image.Image) -> dict | None:
    for text in read_codes(img):
        found = parse(text)
        if found:
            return found
    return None


def scan(pages: list[tuple[str, bytes]]) -> dict | None:
    """Sucht auf allen Seiten (Fotos, PDF-Seiten) nach einem RKSV-Code (QR- oder Strichcode)."""
    from . import ocr

    end = time.monotonic() + SCAN_TIME
    for mime, data in pages:
        images = []
        if mime == "application/pdf":
            for p in range(1, min(ocr.pdf_page_count(data), 3) + 1):
                if time.monotonic() > end:
                    return None
                rendered = ocr.render_pdf_page(data, p, long_side=2400)
                if rendered:
                    images.append(rendered)
        else:
            images.append(data)
        for raw in images:
            try:
                img = Image.open(io.BytesIO(raw))
                img.load()
            except Exception:  # noqa: BLE001
                continue
            found = scan_image(img)
            if found:
                return found
    return None
