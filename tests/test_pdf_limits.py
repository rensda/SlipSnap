"""Präparierte PDFs dürfen weder den Speicher des Servers füllen noch das Hochladen aufhalten."""
import re
import struct
import time
import zlib
from pathlib import Path

import pytest

from app import ocr, pdfsafe, routes_docs
from test_virus import evil_pdf, pdf_bytes

PAGES = {2: b"<</Type/Pages/Count 1/Kids[3 0 R]>>", 3: b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 9 9]>>"}


def slow_pdf(entries=20_000) -> bytes:
    """Falsches Inhaltsverzeichnis: pypdf sucht die Objekte und liest dabei für jeden Eintrag bis ans Dateiende."""
    body = b"".join(b"%d 0 obj\n" % i + obj + b"\nendobj\n"
                    for i, obj in sorted({1: b"<</Type/Catalog/Pages 2 0 R>>", **PAGES}.items()))
    junk = b"".join(b"%d 0 obj<<" % i for i in range(10, 10 + entries))
    return (b"%PDF-1.4\n" + junk + b"\n" + body + b"xref\n0 4\n" + b"0000000009 00000 n \n" * 4
            + b"trailer\n<</Size 4/Root 1 0 R>>\nstartxref\n200\n%%EOF\n")


def huge_pdf(streams=30, size=70_000_000) -> bytes:
    """Objektströme, die gepackt je rund 70 KB und entpackt 70 MB groß sind"""
    objects, packed = dict(PAGES), {}
    filler = zlib.compress(b"%d 0 " % 0 + b"<<>> " + b"x" * size, 9)
    for n in range(10, 10 + 2 * streams, 2):
        objects[n] = b"<</Type/ObjStm/N 1/First 4/Filter/FlateDecode/Length %d>>\nstream\n" % len(filler) + filler + b"\nendstream"
        packed[n + 1] = n
    objects[1] = b"<</Type/Catalog/Pages 2 0 R/X[" + b" ".join(b"%d 0 R" % n for n in packed) + b"]>>"
    out, offsets = b"%PDF-1.5\n", {}
    for n, obj in sorted(objects.items()):
        offsets[n] = len(out)
        out += b"%d 0 obj\n" % n + obj + b"\nendobj\n"
    last = max(packed) + 1
    offsets[last] = len(out)
    rows = b"".join(struct.pack(">BIH", 1, offsets[n], 0) if n in offsets else
                    struct.pack(">BIH", 2, packed[n], 0) if n in packed else struct.pack(">BIH", 0, 0, 65535)
                    for n in range(last + 1))
    return out + (b"%d 0 obj\n<</Type/XRef/Size %d/W[1 4 2]/Root 1 0 R/Length %d>>\nstream\n" % (last, last + 1, len(rows))
                  + rows + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % offsets[last])


def _peak_mb() -> int:
    return int(re.search(r"VmHWM:\s+(\d+)", Path("/proc/self/status").read_text())[1]) // 1024


def test_check_in_own_process_gives_the_same_result():
    pdf = pdf_bytes()
    assert pdfsafe.sanitize_apart(pdf) == (pdf, [])
    clean, found = pdfsafe.sanitize_apart(evil_pdf())
    assert found == ["Automatische Aktion", "Eingebettete Datei", "JavaScript", "Programmstart"]
    assert pdfsafe.inspect(clean) == set()
    with pytest.raises(pdfsafe.Unreadable, match="PDF ist beschädigt"):
        pdfsafe.sanitize_apart(b"%PDF-1.4\nkaputt")


def test_unpacked_streams_do_not_fill_the_memory_of_the_server():
    pdf = huge_pdf()
    assert len(pdf) < 3_000_000
    Path("/proc/self/clear_refs").write_text("5")  # Höchststand zurücksetzen
    before = _peak_mb()
    with pytest.raises(pdfsafe.Unreadable):
        pdfsafe.sanitize_apart(pdf)
    assert _peak_mb() - before < 100


def test_slow_pdf_is_refused_and_does_not_block_uploads(admin, monkeypatch):
    monkeypatch.setattr(pdfsafe, "TIMEOUT", 2)
    start = time.monotonic()
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("a.pdf", slow_pdf(), "application/pdf"))])
    assert r.status_code == 415 and "zu komplex" in r.json()["detail"]
    assert time.monotonic() - start < 15


def test_many_slow_pdfs_share_one_time_limit(monkeypatch):
    used = []
    monkeypatch.setattr(routes_docs, "PDF_CHECK_TIME", 1)

    def check(data, timeout):
        used.append(timeout)
        time.sleep(0.3)
        return data, []
    monkeypatch.setattr(pdfsafe, "sanitize_apart", check)
    routes_docs.prepare_pages([(pdf_bytes(), "application/pdf", "a.pdf")] * 3, quick=True)
    assert used[0] <= 1 and used[2] <= 0.4


def test_page_count_is_quick_for_a_slow_pdf(admin):
    """Auch „QR-Code ergänzen“ zählt Seiten, ohne vorher die PDF-Prüfung zu durchlaufen."""
    start = time.monotonic()
    ocr.pdf_page_count(slow_pdf())
    doc = admin.upload().json()["id"]
    r = admin.client.post(f"/api/docs/{doc}/rksv", files=[("files", ("q.pdf", slow_pdf(), "application/pdf"))])
    assert r.status_code == 422
    assert time.monotonic() - start < 20


def test_page_count():
    three = pdfsafe.PdfWriter()
    for _ in range(3):
        three.add_blank_page(100, 100)
    out = pdfsafe.io.BytesIO()
    three.write(out)
    assert ocr.pdf_page_count(pdf_bytes()) == 1
    assert ocr.pdf_page_count(out.getvalue()) == 3
    assert ocr.pdf_page_count(b"%PDF-1.4\nkaputt") == 1
