"""Virenscan (ClamAV-Protokoll) und PDF-Entschärfung."""
import io
import socket
import struct
import threading

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DictionaryObject, IndirectObject, NameObject, NumberObject,
                           TextStringObject)

from app import pdfsafe, virusscan


def fake_clamd():
    """Minimaler clamd: PING, VERSION, INSTREAM (meldet EICAR als Fund)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                cmd = b""
                while not cmd.endswith(b"\0"):
                    cmd += conn.recv(1)
                if cmd == b"zPING\0":
                    conn.sendall(b"PONG\0")
                elif cmd == b"zVERSION\0":
                    conn.sendall(b"ClamAV 1.5.5/28210/test\0")
                elif cmd == b"zINSTREAM\0":
                    data = b""
                    while True:
                        n = struct.unpack("!L", conn.recv(4, socket.MSG_WAITALL))[0]
                        if not n:
                            break
                        data += conn.recv(n, socket.MSG_WAITALL)
                    hit = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in data
                    conn.sendall(b"stream: Eicar-Test-Signature FOUND\0" if hit else b"stream: OK\0")

    threading.Thread(target=serve, daemon=True).start()
    return srv


def pdf_bytes(color="white"):
    buf = io.BytesIO()
    Image.new("RGB", (300, 400), color).save(buf, "PDF")
    return buf.getvalue()


def evil_pdf():
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    js = DictionaryObject({NameObject("/S"): NameObject("/JavaScript"), NameObject("/JS"): TextStringObject("app.alert(1)")})
    w.root_object[NameObject("/OpenAction")] = w._add_object(js)
    launch = DictionaryObject({NameObject("/S"): NameObject("/Launch"), NameObject("/F"): TextStringObject("cmd.exe")})
    w.pages[0][NameObject("/AA")] = DictionaryObject({NameObject("/O"): w._add_object(launch)})
    w.add_attachment("evil.exe", b"MZ")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_clean_pdf_stays_byte_identical():
    pdf = pdf_bytes()
    out, found = pdfsafe.sanitize(pdf)
    assert out is pdf and found == []


def test_active_content_is_removed():
    out, found = pdfsafe.sanitize(evil_pdf())
    assert found == ["Automatische Aktion", "Eingebettete Datei", "JavaScript", "Programmstart"]
    assert pdfsafe.inspect(out) == set()
    assert b"app.alert" not in out and b"cmd.exe" not in out and b"evil.exe" not in out
    assert len(PdfReader(io.BytesIO(out)).pages) == 1


def test_upload_is_sanitized_and_noted(admin):
    r = admin.client.post("/api/docs", data={"visibility": "shared"},
                          files=[("files", ("x.pdf", evil_pdf(), "application/pdf"))])
    assert r.status_code == 200
    assert r.json()["meta"]["notes"] == ("Sicherheit: aus dem PDF entfernt: Automatische Aktion, "
                                         "Eingebettete Datei, JavaScript, Programmstart")


def test_clamav_protocol_and_settings(app, admin):
    srv = fake_clamd()
    port = srv.getsockname()[1]
    try:
        assert virusscan.ping("127.0.0.1", port).startswith("ClamAV")
        virusscan.scan_bytes("127.0.0.1", port, pdf_bytes())
        try:
            virusscan.scan_bytes("127.0.0.1", port, virusscan.eicar())
            raise AssertionError("kein Fund")
        except virusscan.Infected as exc:
            assert exc.signature == "Eicar-Test-Signature"

        # Einschalten nur, wenn erreichbar
        r = admin.client.post("/api/virus-scan", json={"enabled": True, "host": "127.0.0.1", "port": 1})
        assert r.status_code == 400 and "nicht erreichbar" in r.json()["detail"]
        assert admin.client.post("/api/virus-scan/test", json={"host": "127.0.0.1", "port": port}).json()["ok"]
        r = admin.client.post("/api/virus-scan", json={"enabled": True, "host": "127.0.0.1", "port": port})
        assert r.status_code == 200 and r.json()["enabled"]

        ok = admin.client.post("/api/docs", data={"visibility": "shared"},
                               files=[("files", ("r.pdf", pdf_bytes(), "application/pdf"))])
        assert ok.status_code == 200
        bad = admin.client.post("/api/docs", data={"visibility": "shared"},
                                files=[("files", ("r.txt.pdf", virusscan.eicar(), "application/pdf"))])
        assert bad.status_code == 422 and "Eicar-Test-Signature" in bad.json()["detail"]
    finally:
        srv.close()
    # Dienst weg: keine neuen Dokumente
    app.state.ctx.virus.save(port=1)
    r = admin.client.post("/api/docs", data={"visibility": "shared"},
                          files=[("files", ("r.pdf", pdf_bytes("blue"), "application/pdf"))])
    assert r.status_code == 503 and "nicht erreichbar" in r.json()["detail"]


def test_scan_switches_per_source(app, admin):
    srv = fake_clamd()
    port = srv.getsockname()[1]
    try:
        r = admin.client.post("/api/virus-scan", json={"enabled": True, "host": "127.0.0.1", "port": port,
                                                       "scan_app": False})
        assert r.json()["scan_app"] is False and r.json()["scan_mail"] is True and r.json()["scan_share"] is True
        v = app.state.ctx.virus
        assert not v.on("app") and v.on("mail") and v.on("share")
        try:
            v.check([(virusscan.eicar(), "application/pdf", "x")], "mail")
            raise AssertionError("kein Fund")
        except virusscan.Infected:
            pass
        v.check([(virusscan.eicar(), "application/pdf", "x")], "app")  # Schalter aus: keine Prüfung
    finally:
        srv.close()


def wait_job(client):
    import time
    for _ in range(200):
        job = client.get("/api/virus-scan/all").json()["job"]
        if not job["running"]:
            return job
        time.sleep(0.05)
    raise AssertionError("Prüfung endet nicht")


def test_scan_all_existing_documents(app, family):
    from app import routes_docs
    admin, anna = family
    ctx = app.state.ctx
    # Bestand aus der Zeit ohne Virenscan: ein verseuchtes „für alle“-Dokument, ein sauberes privates
    bad_id, _ = routes_docs.store_document(ctx, 1, "shared", ctx.family_key,
                                           [((virusscan.eicar(), "application/pdf", None), "alt.pdf", "h1")],
                                           {"title": "Alte Rechnung"})
    assert admin.client.post("/api/docs", data={"visibility": "private"},
                             files=[("files", ("p.pdf", pdf_bytes("green"), "application/pdf"))]).status_code == 200
    assert anna.client.post("/api/docs", data={"visibility": "private"},
                            files=[("files", ("a.pdf", pdf_bytes("blue"), "application/pdf"))]).status_code == 200

    assert admin.client.post("/api/virus-scan/all").status_code == 400  # Virenscan aus
    srv = fake_clamd()
    port = srv.getsockname()[1]
    try:
        assert admin.client.post("/api/virus-scan", json={"enabled": True, "host": "127.0.0.1", "port": port}).status_code == 200
        assert admin.client.post("/api/virus-scan/all").status_code == 200
        job = wait_job(admin.client)
        assert job["error"] == "" and job["total"] == 2 and job["done"] == 2 and job["pages"] == 2
        assert [(f["id"], f["title"], f["signature"]) for f in job["found"]] == [(bad_id, "Alte Rechnung", "Eicar-Test-Signature")]
        assert job["others_private"] == 1  # Annas privates Dokument kann nur Anna prüfen
        # Anna prüft selbst: ihr privates + das „für alle“-Dokument
        assert anna.client.post("/api/virus-scan/all").status_code == 200
        job = wait_job(anna.client)
        assert job["total"] == 2 and len(job["found"]) == 1 and job["others_private"] == 1
    finally:
        srv.close()
    assert admin.client.post("/api/virus-scan/all").status_code == 503


def test_javascript_in_field_reached_only_via_parent_is_removed():
    # Widget-Annotation zeigt per /Parent auf ein Formularfeld mit JavaScript, ohne /AcroForm
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    js = DictionaryObject({NameObject("/S"): NameObject("/JavaScript"), NameObject("/JS"): TextStringObject("app.alert(2)")})
    field = w._add_object(DictionaryObject({NameObject("/FT"): NameObject("/Tx"), NameObject("/T"): TextStringObject("f"),
                                            NameObject("/AA"): DictionaryObject({NameObject("/K"): w._add_object(js)})}))
    widget = w._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Widget"),
                                             NameObject("/Parent"): field}))
    w.pages[0][NameObject("/Annots")] = ArrayObject([widget])
    buf = io.BytesIO()
    w.write(buf)
    pdf = buf.getvalue()
    assert "JavaScript" in pdfsafe.inspect(pdf)
    out, found = pdfsafe.sanitize(pdf)
    assert "JavaScript" in found
    assert pdfsafe.inspect(out) == set() and b"app.alert" not in out


def test_tagged_pdf_with_shared_objects_is_not_too_complex():
    """Getaggte PDFs: viele Strukturelemente verweisen auf dieselbe Seite (z. B. Mautrechnungen)."""
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    page = w.pages[0]
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/W"): ArrayObject([NumberObject(i) for i in range(3000)])})
    page[NameObject("/Resources")][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): w._add_object(font)})
    root = DictionaryObject({NameObject("/Type"): NameObject("/StructTreeRoot")})
    root_ref = w._add_object(root)
    root[NameObject("/K")] = ArrayObject(
        w._add_object(DictionaryObject({NameObject("/S"): NameObject("/P"), NameObject("/P"): root_ref,
                                        NameObject("/Pg"): page.indirect_reference, NameObject("/K"): NumberObject(i)}))
        for i in range(400))
    w.root_object[NameObject("/StructTreeRoot")] = root_ref
    out = io.BytesIO()
    w.write(out)
    pdf = out.getvalue()
    clean, found = pdfsafe.sanitize(pdf)
    assert clean is pdf and found == []


def test_invoice_with_associated_file_is_sanitized():
    """E-Rechnung (ZUGFeRD/Factur-X): Anhang wird entfernt, der Dateiname in /AF bleibt harmlos stehen."""
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    w.add_attachment("factur-x.xml", b"<rsm:CrossIndustryInvoice/>")
    filespec = w.root_object["/Names"]["/EmbeddedFiles"]["/Names"][1]
    w.root_object[NameObject("/AF")] = ArrayObject([filespec])
    out = io.BytesIO()
    w.write(out)
    clean, found = pdfsafe.sanitize(out.getvalue())
    assert found == ["Eingebettete Datei"]
    assert pdfsafe.inspect(clean) == set() and b"CrossIndustryInvoice" not in clean


def test_sanitizing_visits_each_object_once(monkeypatch):
    """Jede Seite erreicht über /Parent und /Kids das ganze Dokument: der Aufwand darf trotzdem nur linear wachsen."""
    pages = 400
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(200, 200)
    w.root_object[NameObject("/OpenAction")] = ArrayObject([w.pages[0].indirect_reference, NameObject("/Fit")])
    buf = io.BytesIO()
    w.write(buf)

    lookups = 0
    get_object = IndirectObject.get_object

    def counting(self):
        nonlocal lookups
        lookups += 1
        return get_object(self)

    monkeypatch.setattr(IndirectObject, "get_object", counting)
    clean, found = pdfsafe.sanitize(buf.getvalue())
    assert found == ["Automatische Aktion"] and b"/OpenAction" not in clean
    assert lookups < 50 * pages


def test_shared_action_list_is_read_once(monkeypatch):
    """Tausende Einträge, die auf dieselbe große Aktionsliste zeigen, kosteten sonst quadratisch Zeit."""
    n = 2000
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    actions = w._add_object(pdf_dict({f"/K{i}": NumberObject(1) for i in range(n - 1)} | {"/O": action("/Launch")}))
    w.root_object[NameObject("/X")] = ArrayObject([pdf_dict({"/AA": actions}) for _ in range(n)])
    buf = io.BytesIO()
    w.write(buf)

    calls = 0
    bad_action = pdfsafe._bad_action

    def counting(obj):
        nonlocal calls
        calls += 1
        return bad_action(obj)

    monkeypatch.setattr(pdfsafe, "_bad_action", counting)
    clean, found = pdfsafe.sanitize(buf.getvalue())
    assert found == ["Automatische Aktion", "Programmstart"] and b"/Launch" not in clean
    assert calls < 50 * n


def pdf_with_annotation(build):
    """PDF mit einer Annotation; build(add) liefert ihre Einträge, add() legt ein eigenes Objekt an."""
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    entries = {"/Type": NameObject("/Annot"), "/Subtype": NameObject("/Link"), **build(w._add_object)}
    w.pages[0][NameObject("/Annots")] = ArrayObject([w._add_object(pdf_dict(entries))])
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def pdf_dict(entries):
    return DictionaryObject({NameObject(k): v for k, v in entries.items()})


def action(kind, **more):
    kind = NameObject(kind) if isinstance(kind, str) else kind
    return pdf_dict({"/S": kind, "/F": TextStringObject("ziel"), **{f"/{k}": v for k, v in more.items()}})


@pytest.mark.parametrize("build, label", [
    (lambda add: {"/A": action("/URI", Next=ArrayObject([action("/Launch")]))}, "Programmstart"),
    (lambda add: {"/A": action("/URI", Next=add(ArrayObject([add(action("/SubmitForm"))])))}, "Formular-Versand"),
    (lambda add: {"/A": action("/URI", Next=ArrayObject([action("/URI", Next=ArrayObject([action("/Launch")]))]))},
     "Programmstart"),
    (lambda add: {"/A": action(add(NameObject("/Launch")))}, "Programmstart"),
    (lambda add: {"/PA": action("/Launch")}, "Programmstart"),
    (lambda add: {"/Subtype": add(NameObject("/RichMedia"))}, "Multimedia"),
], ids=["next-array", "next-array-verweis", "next-verschachtelt", "s-verweis", "andere-stelle", "subtype-verweis"])
def test_hidden_actions_are_removed(build, label):
    pdf = pdf_with_annotation(build)
    clean, found = pdfsafe.sanitize(pdf)
    assert found == [label]
    assert pdfsafe.inspect(clean) == set()
    assert not any(name in clean for name in (b"/Launch", b"/SubmitForm", b"/RichMedia"))


def test_harmless_actions_stay():
    pdf = pdf_with_annotation(lambda add: {"/A": action(add(NameObject("/URI")), Next=ArrayObject([action("/GoTo")]))})
    clean, found = pdfsafe.sanitize(pdf)
    assert clean is pdf and found == []


def test_duplicate_keys_cannot_hide_actions():
    """pypdf wertet bei doppelten Schlüsseln den ersten aus, manche Betrachter den letzten."""
    js = pdf_dict({"/S": NameObject("/JavaScript"), "/JS": TextStringObject("app.alert(1)")})
    names = pdf_dict({"/Names": ArrayObject([TextStringObject("a"), js])})
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    w.root_object[NameObject("/Names")] = DictionaryObject()
    w.root_object[NameObject("/Namex")] = pdf_dict({"/JavaScript": names})
    buf = io.BytesIO()
    w.write(buf)
    pdf = buf.getvalue().replace(b"/Namex", b"/Names")  # gleich lang: die Objektadressen bleiben gültig
    clean, found = pdfsafe.sanitize(pdf)
    assert found == ["Doppelte Einträge"]
    assert b"/JavaScript" not in clean and pdfsafe.inspect(clean) == set()

    pdf = pdf_with_annotation(lambda add: {"/A": action("/URI"), "/X": action("/Launch")})
    pdf = pdf.replace(b"/X ", b"/A ")
    clean, found = pdfsafe.sanitize(pdf)
    assert found == ["Doppelte Einträge"]
    assert b"/Launch" not in clean and pdfsafe.inspect(clean) == set()


def test_harmless_duplicate_keys_stay():
    pdf = pdf_with_annotation(lambda add: {"/CA": NumberObject(1), "/CB": NumberObject(1)}).replace(b"/CB", b"/CA")
    clean, found = pdfsafe.sanitize(pdf)
    assert clean is pdf and found == []
