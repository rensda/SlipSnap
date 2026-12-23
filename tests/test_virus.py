"""Virenscan (ClamAV-Protokoll) und PDF-Entschärfung."""
import io
import socket
import struct
import threading
import zlib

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
    assert found == ["Doppelte Einträge", "JavaScript"]
    assert b"/JavaScript" not in clean and pdfsafe.inspect(clean) == set()

    pdf = pdf_with_annotation(lambda add: {"/A": action("/URI"), "/X": action("/Launch")})
    pdf = pdf.replace(b"/X ", b"/A ")
    clean, found = pdfsafe.sanitize(pdf)
    assert found == ["Doppelte Einträge", "Programmstart"]
    assert b"/Launch" not in clean and pdfsafe.inspect(clean) == set()


def test_harmless_duplicate_keys_stay():
    pdf = pdf_with_annotation(lambda add: {"/CA": NumberObject(1), "/CB": NumberObject(1)}).replace(b"/CB", b"/CA")
    clean, found = pdfsafe.sanitize(pdf)
    assert clean is pdf and found == []


JS = "<</S/JavaScript/JS(app.alert\\(1\\))>>"
PLAIN = {1: "<</Type/Catalog/Pages 2 0 R>>", 2: "<</Type/Pages/Kids[3 0 R]/Count 1>>",
         3: "<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>"}
PAGE_JS = f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/AA<</O {JS}>>>>"


def raw_pdf(*objects, table=None, trailer="/Root 1 0 R"):
    """PDF aus (Nummer, Text oder Bytes) in Dateireihenfolge; table ändert Adressen im Verzeichnis (None = frei)."""
    out, offsets = b"%PDF-1.7\n", {}
    for number, text in objects:
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + (text if isinstance(text, bytes) else text.encode()) + b"\nendobj\n"
    offsets = {n: o for n, o in {**offsets, **(table(offsets) if table else {})}.items() if o is not None}
    size = max(n for n, _ in objects) + 1
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size
    out += b"".join(b"%010d 00000 n \n" % offsets[n] if n in offsets else b"0000000000 00000 f \n" for n in range(1, size))
    return out + b"trailer\n<</Size %d%s>>\nstartxref\n%d\n%%%%EOF\n" % (size, trailer.encode(), start)


def packed(*objects, entries="/Filter/FlateDecode", first="/First", shift=0):
    """Objektstrom mit (Nummer, Text); shift verschiebt die Adresse des letzten Objekts."""
    head, body = "", ""
    for i, (number, text) in enumerate(objects):
        head += f"{number} {len(body) + (shift if i == len(objects) - 1 else 0)} "
        body += text + " "
    data = zlib.compress((head + body).encode())
    return b"<</Type/ObjStm/N %d%s %d%s/Length %d>>stream\n" % (
        len(objects), first.encode(), len(head), entries.encode(), len(data)) + data + b"\nendstream"


def stream(data):
    return b"<</Length %d>>stream\n" % len(data) + data + b"\nendstream"


def changed(**more):
    return [(n, more.get(f"o{n}", text)) for n, text in PLAIN.items()]


HIDDEN = {
    "doppelt /Kids": raw_pdf(*changed(o2="<</Type/Pages/Kids[3 0 R]/Kids[4 0 R]/Count 1>>"), (4, PAGE_JS)),
    "doppelt /Pages": raw_pdf(*changed(o1="<</Type/Catalog/Pages 2 0 R/Pages 5 0 R>>"), (4, PAGE_JS),
                              (5, "<</Type/Pages/Kids[4 0 R]/Count 1>>")),
    "doppelt /Annots": raw_pdf(*changed(o3="<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Annots[]/Annots[<</Subtype/Link/A "
                                           + JS + ">>]>>")),
    "doppelt /Root": raw_pdf(*changed(), (4, f"<</Type/Catalog/Pages 2 0 R/OpenAction {JS}>>"), trailer="/Root 1 0 R/Root 4 0 R"),
    "falsche Adresse": raw_pdf(*changed(), (3, PAGE_JS), table=lambda o: {3: o[2] + 3}),
    "im Verzeichnis frei": raw_pdf(*changed(o3="<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/AA 4 0 R>>".replace("/AA", "/Annots")),
                                   (4, f"[<</Subtype/Link/A {JS}>>]"), table=lambda o: {4: None}),
    "in gepacktem Objekt": raw_pdf(*changed(), (4, packed((5, "<<>>"), (3, PAGE_JS)))),
    "Name mit #": raw_pdf(*changed(), (3, PAGE_JS.replace("/S/JavaScript/JS", "/S/J#61vaScript/#4aS").replace("/AA", "/#41A")),
                          table=lambda o: {3: o[2] + 3}),
    "Aktion verteilt": raw_pdf(*changed(o3="<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Annots[]/Annots[<</Subtype/Link/A "
                                            "<</S 4 0 R/F(alert)>>>>]>>"), (4, "/Launch")),
    "nicht lesbar": raw_pdf(*changed(), (4, f"<</T ( obj 5 )/AA<</O {JS}>>>>")),
    "Liste statt Schlüssel": raw_pdf(*changed(o1=f"<</Type/Catalog/Pages 2 0 R[/OpenAction {JS}]>>")),
    "unbekanntes Wort": raw_pdf(*changed(o3=f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Annots[<</Subtype/Link/A {JS}>> foo]>>")),
    "Kommentar über zwei Objekte": raw_pdf(*changed(), (4, f"<</T 1 % obj <<>> endobj 6 0 obj ( \n/AA<</O {JS}>> %)\n>>")),
    "Hexfolge mit Klammer": raw_pdf(*changed(), (4, f"<</T <41 obj [1] ( > /AA<</O {JS}>>/U(x)>>")),
    "stream im Verzeichnis": raw_pdf(*changed(), (4, f"<</T 5 stream /AA<</O {JS}>> endstream endobj>>")),
    "Klammern passen nicht": raw_pdf(*changed(), (4, f"[<</V [ >> /AA<</O {JS}>>]")),
    "geschweifte Klammer": raw_pdf(*changed(), (4, "<</S/Launch/X { /EF {}<</F 5 0 R>> } >>")),
    "Schlüssel ohne Namen": raw_pdf(*changed(), (4, "<</S/Launch/JS/(alert)>>")),
    "in einem Datenstrom": raw_pdf(*changed(), (4, stream(b"5 0obj " + PAGE_JS.encode() + b" endobj"))),
    "gepackt, /First mit Null-Byte": raw_pdf(*changed(), (4, packed((3, PAGE_JS), first="/First\0"))),
    "gepackt, Adresse in einem Text": raw_pdf(*changed(), (4, packed((5, "<<>>"), (3, f"(  {PAGE_JS})"), shift=3))),
    "gepackt, doppelter Filter": raw_pdf(*changed(), (4, packed((3, PAGE_JS), entries="/Filter[]/Filter/FlateDecode"))),
    "gepackt, unbekanntes Wort": raw_pdf(*changed(), (4, packed((3, PAGE_JS), entries="/X[foo]/Filter/FlateDecode"))),
    "gepackt, Filter als Verweis": raw_pdf(*changed(), (6, "[]"), (4, packed((3, PAGE_JS), entries="/Filter 6 0 R")), (6, "/FlateDecode"),
                                           table=lambda o: {6: o[2]}),
}


@pytest.mark.parametrize("pdf", HIDDEN.values(), ids=HIDDEN)
def test_content_only_other_viewers_see_is_removed(pdf):
    """pypdf und die PDF-Betrachter lösen ein mehrdeutiges Objektverzeichnis verschieden auf."""
    clean, found = pdfsafe.sanitize(pdf)
    assert {"JavaScript", "Programmstart", "Doppelte Einträge"} & set(found)
    assert pdfsafe.inspect(clean) == set() and b"alert" not in clean
    assert len(PdfReader(io.BytesIO(clean)).pages) == 1


def test_null_byte_in_a_name_is_refused():
    """In PDF ein Leerzeichen; pypdf hält es für einen Teil des Namens und schriebe den Eintrag wieder hinein."""
    pdf = raw_pdf(*changed(o1="<</Type/Catalog/Pages 2 0 R/OpenAction\0" + JS.replace("(", "\0(", 1) + ">>"))
    assert "JavaScript" in pdfsafe.inspect(pdf)
    with pytest.raises(pdfsafe.Unreadable):
        pdfsafe.sanitize(pdf)


def test_damaged_but_harmless_pdf_stays():
    pdf = raw_pdf(*changed(), (3, PLAIN[3]), table=lambda o: {3: o[2] + 3})
    clean, found = pdfsafe.sanitize(pdf)
    assert clean is pdf and found == []


LINK = "<</Subtype/Link/A<</S/URI/URI(https://example.com/JavaScript/\\(x\\)/AA/JS (/Launch ))>>/Contents(% /JS )/Border<2f4a53>>>"


@pytest.mark.parametrize("objects", [
    [(4, LINK)], [(4, packed((5, LINK), (6, "<</BM/Screen>>")))], [(4, "<</Title(Livestream /JS)/First 5 0 R>>"), (5, "<<>>")],
    [(4, "% /JS\n<<>>")],
    [(4, stream(b"\0/JS \0/AA<\0/Launch\0( >".ljust(60))), (5, LINK)],
], ids=["Webadresse", "Webadresse gepackt", "Lesezeichen", "Kommentar", "Bilddaten"])
def test_names_in_texts_and_images_are_no_active_content(objects):
    pdf = raw_pdf(*changed(), *objects)
    for pdf in (pdf, pdf.rstrip()):  # auch ohne Zeilenumbruch am Dateiende
        clean, found = pdfsafe.sanitize(pdf)
        assert clean is pdf and found == []


def page(annots: str) -> str:
    return f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Annots[{annots}]>>"


@pytest.mark.parametrize("objects", [
    changed(o1="<</Type/Catalog/Pages 2 0 R/Dests<</Sound[3 0 R/XYZ 0 0 0]/3D[3 0 R/Fit]>>>>",
            o3=page("<</Subtype/Link/Dest/Sound>><</Subtype/Link/Dest/JS/F 4>>")),
    [*changed(), (4, "<</FT/Btn/V/3D/AS/JS/AP<</N<</3D 5 0 R/Movie 5 0 R>>>>>>"), (5, "<<>>")],
    [*changed(), (4, "<</RoleMap<</Sound/P/JS/P>>/K[<</S/JS/P 4 0 R>>]>>")],
    [*changed(), (4, "<</Type/Encoding/Differences[1/AA 33/JS/EF 40/Sound]>>")],
    [*changed(), (4, packed((5, "<</Launch 6 0 R/D/AA>>")))],
], ids=["Sprungziele", "Formularwerte", "Absatzformate", "Zeichennamen", "gepackt"])
def test_freely_chosen_names_are_no_active_content(objects):
    """Chrome macht aus <h2 id="Sound"> ein Sprungziel mit diesem Namen."""
    pdf = raw_pdf(*objects)
    clean, found = pdfsafe.sanitize(pdf)
    assert clean is pdf and found == []


def test_link_to_a_removed_name_does_not_lead_to_a_refusal():
    pdf = raw_pdf(*changed(o1="<</Type/Catalog/Pages 2 0 R/Dests<</JavaScript[3 0 R/XYZ 0 0 0]>>>>",
                           o3=page("<</Subtype/Link/Dest/JavaScript>>")))
    clean, _ = pdfsafe.sanitize(pdf)
    assert pdfsafe.inspect(clean) == set()


@pytest.mark.parametrize("entry,number,obj", [
    ("", 5, "<</Type/Annot/Subtype/Popup/Rect[0 0 9 9]/Parent 4 0 R>>"),
    ("/StructTreeRoot 5 0 R", 5, "<</Type/StructTreeRoot/K<</Type/StructElem/S/Annot/P 5 0 R/K<</Type/OBJR/Obj 4 0 R>>>>>>"),
], ids=["Kommentarfenster", "Struktur"])
def test_removed_attachment_may_still_be_referred_to(entry, number, obj):
    pdf = raw_pdf(*changed(o1=f"<</Type/Catalog/Pages 2 0 R{entry}>>", o3=page("4 0 R" if entry else "4 0 R 5 0 R")),
                  (4, "<</Type/Annot/Subtype/FileAttachment/Rect[0 0 9 9]/FS<</Type/Filespec/F(a.txt)/EF<</F 6 0 R>>>>>>"),
                  (number, obj), (6, stream(b"geheim")))
    clean, found = pdfsafe.sanitize(pdf)
    assert found == ["Eingebettete Datei"] and pdfsafe.inspect(clean) == set()
    assert b"geheim" not in clean and len(PdfReader(io.BytesIO(clean)).pages) == 1


def test_unreadable_packed_objects_are_refused(monkeypatch):
    broken = packed((3, PAGE_JS)).replace(b"/FlateDecode", b"/FlateDecodx")
    with pytest.raises(pdfsafe.Unreadable):
        pdfsafe.sanitize(raw_pdf(*changed(), (4, broken)))
    monkeypatch.setattr(pdfsafe, "MAX_STREAMS", 100)
    with pytest.raises(pdfsafe.Unreadable):
        pdfsafe.sanitize(raw_pdf(*changed(), (4, packed((5, "(" + "x" * 200 + ")")))))


def test_failed_rewrite_is_a_clear_refusal(monkeypatch):
    def fail(**kwargs):
        raise KeyError("/Pages")

    monkeypatch.setattr(pdfsafe, "PdfWriter", fail)
    with pytest.raises(pdfsafe.Unreadable):
        pdfsafe.sanitize(evil_pdf())
