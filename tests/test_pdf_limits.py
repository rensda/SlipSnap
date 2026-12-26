"""Präparierte PDFs dürfen weder den Speicher des Servers füllen noch das Hochladen aufhalten."""
import re
import struct
import subprocess
import sys
import time
import zipfile
import zlib
from pathlib import Path

import pytest

from app import export, limits, ocr, pdfjoin, pdfsafe, routes_docs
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


def noisy_pdf(tokens: int) -> bytes:
    """Unbekannte Befehle im Seiteninhalt: Poppler schreibt zu jedem eine Fehlermeldung mit rund 40 Byte."""
    packed = zlib.compress(b"x\n" * tokens, 9)
    return (b"%PDF-1.4\n1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n2 0 obj\n" + PAGES[2]
            + b"\nendobj\n3 0 obj\n<</Type/Page/Parent 2 0 R/MediaBox[0 0 99 99]/Contents 4 0 R>>\nendobj\n4 0 obj\n"
            + b"<</Filter/FlateDecode/Length %d>>\nstream\n" % len(packed) + packed
            + b"\nendstream\nendobj\ntrailer\n<</Root 1 0 R>>\n%%EOF\n")


def test_messages_of_poppler_do_not_fill_the_memory_of_the_server():
    pdf = noisy_pdf(4_000_000)
    assert len(pdf) < 20_000
    Path("/proc/self/clear_refs").write_text("5")
    before = _peak_mb()
    assert ocr.render_pdf_page(pdf, 1)[:2] == b"\xff\xd8"
    ocr.pdf_page_count(pdf)
    assert _peak_mb() - before < 50


def test_output_of_a_program_is_limited():
    res = limits.run(["head", "-c", "5000000", "/dev/zero"], timeout=20, file=1024 ** 2)
    assert res.returncode != 0 and len(res.stdout) <= 1024 ** 2
    assert limits.run(["echo", "hallo"], timeout=20).stdout == b"hallo\n"


def xref_pdf(objects: dict, packed: dict) -> bytes:
    """packed: Objektnummer → Nummer des Objektstroms, in dem es als einziges steht"""
    out, offsets, last = b"%PDF-1.5\n", {}, max([*objects, *packed]) + 1
    for n, obj in sorted(objects.items()):
        offsets[n] = len(out)
        out += b"%d 0 obj\n" % n + obj + b"\nendobj\n"
    offsets[last] = len(out)
    rows = b"".join(struct.pack(">BIH", 2, packed[n], 0) if n in packed else struct.pack(">BIH", 1, offsets[n], 0) if n in offsets
                    else struct.pack(">BIH", 0, 0, 65535) for n in range(last + 1))
    return out + (b"%d 0 obj\n<</Type/XRef/Size %d/W[1 4 2]/Root 1 0 R/Length %d>>\nstream\n" % (last, last + 1, len(rows))
                  + rows + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % offsets[last])


def test_own_process_reports_cut_off_output():
    code = "from app import limits; limits.write_stdout(b'x' * 5_000_000)"
    res = limits.run([sys.executable, "-u", "-c", code], timeout=20, file=1024 ** 2, stderr=subprocess.PIPE)
    assert res.returncode == 1 and b"File too large" in res.stderr


def test_javascript_behind_a_filter_abbreviation_is_removed():
    """Poppler nimmt /F statt /Filter an, pypdf las den Objektstrom deshalb falsch und fand nichts."""
    js = b"<</JavaScript<</Names[(a)<</S/JavaScript/JS(app.alert\\(1\\))>>]>>>>"
    raw = b"5 0 " + b" ".join(b"%02x" % c for c in (b"%\0\n5 0 ".ljust(40) + js)[4:]) + b">"
    objects = {1: b"<</Type/Catalog/Pages 2 0 R/Names 5 0 R>>", **PAGES,
               6: b"<</Type/ObjStm/N 1/First 40/F/ASCIIHexDecode/Length %d>>\nstream\n" % len(raw) + raw + b"\nendstream"}
    out = xref_pdf(objects, {5: 6})
    clean, found = pdfsafe.sanitize(out)
    assert found and b"JavaScript" not in clean and b"ASCIIHexDecode" not in clean


def heavy_pdf(size: int) -> bytes:
    """Seite mit einer riesigen, gut gepackten Zeichenkette: pypdf schreibt sie beim Zusammenfügen ungepackt."""
    data = zlib.compress(b"5 0 (" + b"x" * size + b")", 9)
    return xref_pdf({1: b"<</Type/Catalog/Pages 2 0 R>>", 2: PAGES[2],
                     3: b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 9 9]/X 5 0 R>>",
                     6: b"<</Type/ObjStm/N 1/First 4/Filter/FlateDecode/Length %d>>\nstream\n" % len(data) + data + b"\nendstream"}, {5: 6})


def test_export_of_pdfs_runs_apart_with_limits(monkeypatch):
    two = export.build_pdf([("application/pdf", pdf_bytes())] * 2, title="Garantie")
    assert ocr.pdf_page_count(two) == 2 and pdfsafe.PdfReader(pdfsafe.io.BytesIO(two)).metadata.title == "Garantie"
    monkeypatch.setattr(pdfjoin, "PdfReader", lambda *_: pytest.fail("im Server gelesen"))
    assert ocr.pdf_page_count(export.build_pdf([("application/pdf", pdf_bytes())] * 2)) == 2
    monkeypatch.setattr(export, "JOIN_TIMEOUT", 0.01)
    with pytest.raises(export.Failed):
        export.build_pdf([("application/pdf", pdf_bytes())] * 2)


def test_export_of_packed_pdfs_does_not_fill_the_memory_of_the_server():
    pages = [("application/pdf", heavy_pdf(12_000_000))] * 6
    assert sum(len(d) for _, d in pages) < 1_000_000
    Path("/proc/self/clear_refs").write_text("5")
    before = _peak_mb()
    with pytest.raises(export.Failed):
        export.build_pdf(pages)
    assert _peak_mb() - before < 100


def test_failed_export_gives_the_single_files(admin, monkeypatch):
    files = [("files", (f"{i}.pdf", pdf_bytes(), "application/pdf")) for i in range(2)]
    r = admin.client.post("/api/docs", data={"visibility": "private", "title": "Paket"}, files=files)
    assert r.status_code == 200, r.text
    monkeypatch.setattr(export, "JOIN_TIMEOUT", 0.01)
    assert admin.client.get(f"/api/docs/{r.json()['id']}/export.pdf").status_code == 422
    z = zipfile.ZipFile(pdfsafe.io.BytesIO(admin.client.get("/api/docs/export.zip").content))
    names = [n for n in z.namelist() if n.endswith(".pdf")]
    assert len(names) == 2 and all(z.read(n)[:5] == b"%PDF-" for n in names)
    assert names[0] in z.read("Übersicht.csv").decode()
