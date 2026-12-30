"""E-Mail-Import mit einem nachgebauten IMAP-Server."""
import contextlib
import dataclasses
import imaplib
import io
import threading
import time
from email.message import EmailMessage

import pytest
import sqlcipher3
from PIL import Image

from app import mail_pdf
from app.mail_import import MailImporter, attachment_lost, attachments

from conftest import jpeg_bytes


def pdf_bytes(color="white"):
    buf = io.BytesIO()
    Image.new("RGB", (600, 800), color).save(buf, "PDF")
    return buf.getvalue()


def message(subject="Ihre Rechnung", parts=()):
    m = EmailMessage()
    m["From"] = "Shop <rechnung@shop.example>"
    m["Subject"] = subject
    m.set_content("Danke für Ihren Einkauf")
    for data, maintype, subtype, name, inline in parts:
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=name,
                         disposition="inline" if inline else "attachment")
    return m.as_bytes()


def imap_search(uids, seen, args):
    """UID SEARCH wie ein echter Server: UNSEEN, ALL oder „UID n:*“ (liefert bei leerem Bereich die höchste UID)."""
    nums = sorted(int(u) for u in uids)
    crit = args[-1]
    if crit == "UNSEEN":
        out = [n for n in nums if str(n).encode() not in seen]
    elif crit == "ALL":
        out = nums
    elif crit.startswith("UID "):
        lo = int(crit[4:].split(":")[0])
        out = [n for n in nums if n >= lo] or nums[-1:]
    else:
        raise AssertionError(crit)
    return "OK", [" ".join(map(str, out)).encode()]


class FakeImap:
    def __init__(self, msgs):
        self.msgs = dict(msgs)  # uid -> bytes
        self.seen = set()
        self.logged_out = False

    def select(self, folder):
        return ("OK", [b"1"]) if folder == '"INBOX"' else ("NO", [b""])

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            return imap_search(self.msgs, self.seen, args)
        if cmd == "FETCH":
            return "OK", [(b"1 (BODY[] {n}", self.msgs[args[0]]), b")"]
        if cmd == "STORE":
            self.seen.add(args[0])
            return "OK", [b""]
        raise AssertionError(cmd)

    def response(self, code):
        return code, [b"42"]

    def logout(self):
        self.logged_out = True


def first(admin):
    return admin.client.get("/api/mail-import").json()["accounts"][0]


def save(admin, body):
    """Erstes Konto anlegen bzw. ändern."""
    accounts = admin.client.get("/api/mail-import").json()["accounts"]
    if accounts:
        return admin.client.put(f"/api/mail-import/accounts/{accounts[0]['id']}", json=body)
    return admin.client.post("/api/mail-import/accounts", json=body)


def test_attachment_filter():
    logo = jpeg_bytes()[:1000]
    msg = message(parts=[(pdf_bytes(), "application", "pdf", "rechnung.pdf", False),
                         (logo, "image", "jpeg", "logo.jpg", True),
                         (b"x" * 100, "text", "plain", "agb.txt", False)])
    import email
    got = attachments(email.message_from_bytes(msg))
    assert [(m, n) for _, m, n in got] == [("application/pdf", "rechnung.pdf")]


def test_import_run(app, family):
    admin, anna = family
    anna_id = next(u["id"] for u in admin.client.get("/api/users").json()["users"] if u["username"] == "anna")
    fake = FakeImap({
        b"1": message(parts=[(pdf_bytes(), "application", "pdf", "rechnung.pdf", False)]),
        b"2": message("Newsletter"),
        b"3": message("Kaputt", parts=[(b"kein Bild" * 5000, "image", "png", "x.png", False)]),
    })
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)

    # Nur Admins; Einschalten nur vollständig
    assert anna.client.get("/api/mail-import").status_code == 403
    r = save(admin, {"enabled": True, "host": "imap.example.com"})
    assert r.status_code == 400
    r = save(admin, {
        "enabled": True, "host": "imap.example.com", "username": "belege@example.com",
        "password": "geheim", "owner_id": anna_id, "interval": 15})
    assert r.status_code == 200 and r.json()["has_password"] is True and "password" not in r.json()
    # Passwort bleibt beim Speichern ohne Passwort erhalten
    r = save(admin, {
        "enabled": True, "host": "imap.example.com", "username": "belege@example.com",
        "owner_id": anna_id, "interval": 30})
    assert r.status_code == 200 and r.json()["has_password"] is True
    assert save(admin, {"interval": 7}).status_code == 422
    assert save(admin, {"host": "evil host;"}).status_code == 422

    r = admin.client.post("/api/mail-import/run").json()
    assert r == {"ok": True, "imported": 1, "skipped": 2, "error": None}
    assert fake.seen == {b"1", b"2", b"3"} and fake.logged_out
    docs = anna.client.get("/api/docs").json()["documents"]
    assert len(docs) == 1
    d = docs[0]
    assert d["visibility"] == "shared" and d["is_owner"] and d["meta"]["tags"] == ["E-Mail"]
    assert d["meta"]["notes"] == "Per E-Mail von rechnung@shop.example: Ihre Rechnung"
    # Zweiter Lauf: nichts Neues
    assert admin.client.post("/api/mail-import/run").json()["imported"] == 0
    assert first(admin)["last_result"]["imported"] == 0


def test_import_errors_are_reported(app, admin):
    ctx = app.state.ctx

    def broken(cfg):
        raise OSError("Verbindung abgelehnt")

    ctx.mail = MailImporter(ctx, connect_fn=broken)
    r = ctx.mail.run()
    assert r["ok"] is False and r["error"] == "Kein E-Mail-Konto eingerichtet"
    ctx.mail.save(host="imap.example.com")
    r = ctx.mail.run()
    assert r["ok"] is False and "Besitzer" in r["error"]
    ctx.mail.save(owner_id=1)
    r = ctx.mail.run()
    assert r["ok"] is False and r["error"].startswith("Server nicht erreichbar")


def test_pdf_with_unusual_type_is_found():
    import email
    pdf = pdf_bytes()
    for maintype, subtype, name in [("application", "octet-stream", None), ("application", "x-pdf", "Rechnung"),
                                    ("binary", "octet-stream", "RE_123"), ("application", "pdf", "rechnung.PDF")]:
        got = attachments(email.message_from_bytes(message(parts=[(pdf, maintype, subtype, name, False)])))
        assert [m for _, m, _ in got] == ["application/pdf"], (maintype, subtype, name)
    # als PDF bezeichnet, aber kein PDF
    fake = message(parts=[(b"<html>nope</html>" * 10, "application", "pdf", "x.pdf", False)])
    assert attachments(email.message_from_bytes(fake)) == []


def test_skipped_mails_are_listed(app, admin):
    fake = FakeImap({b"1": message("Ihre ASFINAG Rechnung")})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    r = ctx.mail.run()
    assert r["skipped"] == 1, r
    log = first(admin)["skipped_log"]
    assert log[0]["subject"] == "Ihre ASFINAG Rechnung" and log[0]["from"] == "rechnung@shop.example"
    assert log[0]["reason"] == "Kein PDF- oder Bild-Anhang, Mailtext sieht nicht nach Rechnung aus" and log[0]["parts"] == ["text/plain"]


class FolderImap:
    """Postfach mit mehreren Ordnern; UIDs und Gelesen-Status je Ordner."""

    def __init__(self, folders):
        self.folders = folders  # name -> {uid: bytes}
        self.seen = set()  # (ordner, uid)
        self.current = None

    def list(self):
        flags = {"Junk": b"\\HasNoChildren \\Junk"}
        return "OK", [b"(" + flags.get(n, b"\\HasNoChildren") + b') "/" "' + n.encode() + b'"' for n in self.folders]

    def select(self, folder):
        name = folder.strip('"')
        if name not in self.folders:
            return "NO", [b""]
        self.current = name
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        msgs = self.folders[self.current]
        if cmd == "SEARCH":
            return imap_search(msgs, {u for f, u in self.seen if f == self.current}, args)
        if cmd == "FETCH":
            return "OK", [(b"1 (BODY[] {n}", msgs[args[0]]), b")"]
        if cmd == "STORE":
            self.seen.add((self.current, args[0]))
            return "OK", [b""]
        raise AssertionError(cmd)

    def logout(self):
        pass


def test_more_folders_and_junk(app, admin):
    pdf = pdf_bytes()
    fake = FolderImap({
        "INBOX": {b"1": message("Newsletter")},
        "Rechnungen": {b"1": message("Strom", parts=[(pdf, "application", "pdf", "strom.pdf", False)])},
        "Junk": {b"7": message("ASFINAG Rechnung", parts=[(pdf_bytes("gray"), "application", "octet-stream", "RE.pdf", False)]),
                 b"5": html_mail("Deine Rechnung von Apple", "<p>Rechnung Nr. 99, Gesamt 9,99 €</p>")},
        "Gesendet": {b"1": message("Antwort", parts=[(pdf, "application", "pdf", "x.pdf", False)])},
    })
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    r = save(admin, {
        "enabled": True, "host": "imap.example.com", "username": "x", "password": "y", "owner_id": me,
        "folder": "INBOX, Rechnungen, Gibtsnicht", "include_junk": True})
    assert r.status_code == 200 and r.json()["include_junk"] is True
    r = admin.client.post("/api/mail-import/run").json()
    assert r["imported"] == 1 and r["skipped"] == 3
    assert r["ok"] is False and r["error"] == "x: Ordner nicht gefunden: Gibtsnicht"
    log = first(admin)["skipped_log"]
    reasons = {e["subject"]: (e["folder"], e["reason"]) for e in log}
    assert reasons["Newsletter"] == ("INBOX", "Kein PDF- oder Bild-Anhang, Mailtext sieht nicht nach Rechnung aus")
    assert reasons["ASFINAG Rechnung"] == ("Junk", "Spam-Ordner: wird nur mit eingeschaltetem Virenscan übernommen")
    assert reasons["Deine Rechnung von Apple"] == ("Junk", "Spam-Ordner: wird nur mit eingeschaltetem Virenscan übernommen")

    # Mit Virenscan: PDF aus dem Spam-Ordner wird übernommen und als „Spam“ markiert, Bilder nicht
    class Scanner:
        enabled = True
        def on(self, source):
            return True
        def blocker(self):
            return None
        def check(self, files, source="app"):
            pass
    ctx.virus = Scanner()
    fake.folders["Junk"][b"8"] = message("ASFINAG Rechnung 2", parts=[(pdf_bytes("yellow"), "application", "pdf", "RE.pdf", False)])
    # dieselbe Datei wie „Strom“: wird nicht nochmals angelegt
    fake.folders["Junk"][b"10"] = message("Strom nochmal", parts=[(pdf, "application", "pdf", "strom.pdf", False)])
    fake.folders["Junk"][b"11"] = html_mail("Deine Rechnung von Apple 2", "<p>Rechnung Nr. 100, Gesamt 19,99 €</p>")
    fake.folders["Junk"][b"9"] = message("Foto", parts=[(jpeg_bytes() * 40, "image", "jpeg", "x.jpg", False)])
    r = admin.client.post("/api/mail-import/run").json()
    assert r["imported"] == 2 and r["skipped"] == 2
    docs = {d["meta"]["notes"]: d["meta"]["tags"] for d in admin.client.get("/api/docs").json()["documents"]}
    assert docs["Per E-Mail von rechnung@shop.example: ASFINAG Rechnung 2"] == ["E-Mail", "Spam"]
    assert docs["Per E-Mail von rechnung@shop.example: Strom"] == ["E-Mail"]
    apple = next(k for k in docs if "Deine Rechnung von Apple 2" in k)
    assert docs[apple] == ["E-Mail", "Spam"] and "Aus dem Mailtext als PDF erstellt" in apple
    log = first(admin)["skipped_log"]
    reasons = {e["subject"]: e["reason"] for e in log}
    assert reasons["Foto"] == "Spam-Ordner: nur PDF-Anhänge werden übernommen"
    assert reasons["Strom nochmal"].startswith("Diese Datei ist schon gespeichert: ")


def test_virus_found_is_reported(app, admin):
    from app import virusscan
    pdf = pdf_bytes()
    fake = FolderImap({"INBOX": {b"1": message("Rechnung", parts=[(pdf, "application", "pdf", "r.pdf", False)])}})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")

    class Scanner:
        enabled = True
        error = virusscan.Infected("Eicar-Test-Signature")
        def on(self, source):
            return True
        def blocker(self):
            return None
        def check(self, files, source="app"):
            raise self.error
    ctx.virus = Scanner()
    # Dienst bricht während des Abrufs weg: Mail bleibt ungelesen, Grund wird angezeigt
    Scanner.error = virusscan.Unavailable("Virenscan nicht erreichbar (clamav:3310)")
    assert ctx.mail.run()["imported"] == 0 and fake.seen == set()
    assert first(admin)["skipped_log"][0]["reason"].startswith("Virenscan nicht erreichbar")
    ctx.mail.run()
    assert len(first(admin)["skipped_log"]) == 1  # Wiederholung nur einmal gelistet
    # Fund: nicht übernommen, als gelesen markiert
    Scanner.error = virusscan.Infected("Eicar-Test-Signature")
    assert ctx.mail.run()["imported"] == 0 and fake.seen == {("INBOX", b"1")}
    assert first(admin)["skipped_log"][0]["reason"] == \
        "Schadsoftware gefunden: Eicar-Test-Signature – nicht gespeichert"
    # Upload in der App ebenso
    r = admin.client.post("/api/docs", data={"visibility": "shared"}, files=[("files", ("r.pdf", pdf_bytes("red"), "application/pdf"))])
    assert r.status_code == 422 and "Eicar" in r.json()["detail"]


def test_mail_waits_while_scanner_is_down(app, admin):
    """Prüfung beim E-Mail-Import an, ClamAV weg: nichts wird abgeholt, E-Mails bleiben ungelesen."""
    calls = []
    fake = FolderImap({"INBOX": {b"1": message("Rechnung", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])}})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: calls.append(1) or fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    ctx.virus.save(enabled=True, host="127.0.0.1", port=1)
    r = ctx.mail.run()
    assert r["ok"] is False and r["error"].startswith("Virenscan nicht erreichbar") and calls == []
    assert first(admin)["last_result"]["error"].startswith("Virenscan nicht erreichbar")
    # Schalter „Beim E-Mail-Import“ aus: wird ohne Prüfung abgeholt
    ctx.virus.save(scan_mail=False)
    assert ctx.mail.run()["imported"] == 1 and calls == [1]


def test_several_accounts_and_migration(app, admin):
    """Mehrere Postfächer; die bisherige Einstellung (ein Konto) bleibt als erstes Konto erhalten."""
    ctx = app.state.ctx
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    # Stand vor dem Update: ein Konto direkt unter dem Einstellungsschlüssel
    ctx.settings_store.set("mail_import", {"enabled": True, "host": "imap.alt.example", "username": "alt",
                                           "password": "pw", "owner_id": me, "folder": "INBOX"})
    boxes = {
        "alt": FolderImap({"INBOX": {b"1": message("Strom", parts=[(pdf_bytes("red"), "application", "pdf", "a.pdf", False)])}}),
        "neu": FolderImap({"INBOX": {b"1": message("Gas", parts=[(pdf_bytes("blue"), "application", "pdf", "b.pdf", False)])}}),
    }
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: boxes[cfg["username"]])
    accounts = admin.client.get("/api/mail-import").json()["accounts"]
    assert [(a["id"], a["host"], a["has_password"]) for a in accounts] == [("1", "imap.alt.example", True)]

    r = admin.client.post("/api/mail-import/accounts", json={
        "name": "Rechnungen Anna", "enabled": True, "host": "imap.neu.example", "username": "neu",
        "password": "pw2", "owner_id": me})
    assert r.status_code == 200 and r.json()["id"] == "2" and "password" not in r.json()
    r = admin.client.post("/api/mail-import/run").json()
    assert r == {"ok": True, "imported": 2, "skipped": 0, "error": None}
    titles = sorted(d["meta"]["notes"] for d in admin.client.get("/api/docs").json()["documents"])
    assert titles == ["Per E-Mail von rechnung@shop.example: Gas", "Per E-Mail von rechnung@shop.example: Strom"]
    accounts = admin.client.get("/api/mail-import").json()["accounts"]
    assert [a["last_result"]["imported"] for a in accounts] == [1, 1]

    # Einzeln abrufen, löschen
    assert admin.client.post("/api/mail-import/accounts/2/run").json()["imported"] == 0
    assert admin.client.delete("/api/mail-import/accounts/1").status_code == 200
    assert [a["id"] for a in admin.client.get("/api/mail-import").json()["accounts"]] == ["2"]
    assert admin.client.put("/api/mail-import/accounts/9", json={}).status_code == 404


def test_oversized_message_is_skipped_with_reason(app, admin):
    from app import mail_import

    big = message("Riesig", parts=[(pdf_bytes(), "application", "pdf", "gross.pdf", False)])
    fetched = []

    class SizeImap(FakeImap):
        def uid(self, cmd, *args):
            if cmd == "FETCH" and "RFC822.SIZE" in args[1]:
                size = mail_import.MAX_MESSAGE + 1 if args[0] == b"1" else len(self.msgs[args[0]])
                head = self.msgs[args[0]].split(b"\n\n")[0]
                return "OK", [(f"1 (UID {args[0].decode()} RFC822.SIZE {size} BODY[HEADER.FIELDS (FROM SUBJECT)] {{n}}".encode(), head), b")"]
            if cmd == "FETCH":
                fetched.append(args[0])
            return super().uid(cmd, *args)

    fake = SizeImap({b"1": big, b"2": message("Klein", parts=[(pdf_bytes("gray"), "application", "pdf", "k.pdf", False)])})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    assert save(admin, {"enabled": True, "host": "imap.example.com", "username": "x", "password": "y",
                        "owner_id": me}).status_code == 200
    r = admin.client.post("/api/mail-import/run").json()
    assert r["imported"] == 1 and r["skipped"] == 1
    assert fetched == [b"2"]  # die große Nachricht wurde nie ganz geladen
    assert fake.seen == {b"1", b"2"}
    e = first(admin)["skipped_log"][0]
    assert e["subject"] == "Riesig" and e["from"] == "rechnung@shop.example"
    assert e["reason"].startswith("Nachricht zu groß") and "höchstens 50 MB" in e["reason"]
    # auch „Original sichern (.eml)“ lädt die übergroße Nachricht nicht in den Speicher
    acc = first(admin)
    r = admin.client.get(f"/api/mail-import/accounts/{acc['id']}/raw", params={"key": e["key"]})
    assert r.status_code == 404 and "zu groß" in r.json()["detail"]
    assert fetched == [b"2"]


def text_pdf(*lines: str, header: str = "", footer: str = "") -> bytes:
    """Einseitiges PDF mit echtem Text (für die Erkennung von Beilagen an der Überschrift).
    header: kleine Zeile ganz oben, zuletzt gezeichnet; footer: ganz unten, zuerst gezeichnet."""
    ops = " ".join(f"BT /F1 12 Tf 50 {780 - 20 * i} Td ({ln}) Tj ET" for i, ln in enumerate(lines))
    if header:
        ops += f" BT /F1 6 Tf 50 820 Td ({header}) Tj ET"
    if footer:
        ops = f"BT /F1 6 Tf 50 30 Td ({footer}) Tj ET " + ops
    stream = ops.encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


def test_extras_are_recognised():
    from app.mail_import import extra_kind
    pdf = pdf_bytes()
    pdf_ = "application/pdf"
    assert extra_kind(pdf, pdf_, "AGB_heise.pdf") == "AGB"
    assert extra_kind(pdf, pdf_, "Allgemeine-Geschaeftsbedingungen.pdf") == "AGB"
    assert extra_kind(pdf, pdf_, "Widerrufsbelehrung.pdf") == "Widerrufsbelehrung"
    assert extra_kind(pdf, pdf_, "Datenschutzhinweise.pdf") == "Datenschutz"
    assert extra_kind(pdf, pdf_, "terms_and_conditions.pdf") == "AGB"
    # Rechnung im Namen gewinnt, ebenso unauffällige Namen ohne passende Überschrift
    assert extra_kind(pdf, pdf_, "Rechnung_inkl_AGB.pdf") is None
    assert extra_kind(pdf, pdf_, "RE_123.pdf") is None
    assert extra_kind(pdf, pdf_, "Magbert.pdf") is None
    # Überschrift auf Seite 1
    agb = text_pdf("Allgemeine Gesch\xe4ftsbedingungen", "\xa7 1 Anwendungsbereich")
    assert extra_kind(agb, pdf_, "dokument_2.pdf") == "AGB"
    wr = text_pdf("Muster-Widerrufsformular", "An Shop GmbH")
    assert extra_kind(wr, pdf_, "anhang.pdf") == "Widerrufsbelehrung"
    inv = text_pdf("Shop GmbH", "Rechnung Nr. 4711", "Gesamtbetrag 19,99 EUR",
                   "Es gelten unsere Allgemeinen Gesch\xe4ftsbedingungen")
    assert extra_kind(inv, pdf_, "dokument_1.pdf") is None
    # Überschrift oben, aber Rechnungsmerkmale auf derselben Seite: bleibt
    both = text_pdf("Allgemeine Gesch\xe4ftsbedingungen und Rechnung", "Rechnungsnummer 4711")
    assert extra_kind(both, pdf_, "dokument_3.pdf") is None


@pytest.mark.parametrize("where", ["header", "footer"])
def test_note_beside_the_invoice_is_no_heading(where):
    """AGB-Hinweis über der Rechnung, im PDF zuletzt gezeichnet, oder Fußzeile, die viele Programme zuerst zeichnen."""
    from app.mail_import import extra_kind
    pdf = text_pdf("Muster Handels GmbH", "Hauptplatz 1, 1010 Wien", "Herrn Max Beispiel", "Nebengasse 2, 1020 Wien",
                   "Rechnung 2026-0815 vom 12.12.2026", "1 Waschmaschine XY 499,00", "Summe EUR 499,00",
                   **{where: "Es gelten unsere Allgemeinen Gesch\xe4ftsbedingungen"})
    assert extra_kind(pdf, "application/pdf", "RE_2026_0815.pdf") is None


def test_extras_are_left_out(app, admin):
    agb = text_pdf("Allgemeine Gesch\xe4ftsbedingungen", "\xa7 1 Anwendungsbereich")
    fake = FakeImap({
        b"1": message("Bestellbest\xe4tigung", parts=[(pdf_bytes("red"), "application", "pdf", "Bestellung.pdf", False),
                                                    (agb, "application", "pdf", "dokument.pdf", False),
                                                    (pdf_bytes("blue"), "application", "pdf", "Widerrufsbelehrung.pdf", False)]),
        b"2": message("Neue AGB", parts=[(agb, "application", "pdf", "agb.pdf", False)]),
    })
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    assert first(admin)["skip_extras"] is True  # Standard: eingeschaltet
    r = ctx.mail.run()
    assert (r["imported"], r["skipped"]) == (1, 1), r
    d = admin.client.get("/api/docs").json()["documents"][0]
    full = admin.client.get(f"/api/docs/{d['id']}").json()
    assert len(full["pages"]) == 1 and full["meta"]["original_names"] == ["Bestellung.pdf"]
    assert "Nicht übernommen: dokument.pdf (AGB), Widerrufsbelehrung.pdf (Widerrufsbelehrung)" in full["meta"]["notes"]
    assert first(admin)["skipped_log"][0]["reason"] == "Nur Beilagen, keine Rechnung: agb.pdf (AGB)"

    # ausgeschaltet: alles wird übernommen
    acc = first(admin)
    ctx.mail.update_account(acc["id"], skip_extras=False)
    fake.msgs[b"3"] = message("Neue AGB 2", parts=[(pdf_bytes("green"), "application", "pdf", "AGB.pdf", False)])
    assert ctx.mail.run()["imported"] == 1


def html_mail(subject, html_body, images=()):
    m = EmailMessage()
    m["From"] = "Shop <noreply@shop.example>"
    m["Subject"] = subject
    m["Date"] = "Sat, 19 Dec 2026 10:15:00 +0100"
    m.set_content("Bitte HTML anzeigen")
    m.add_alternative(html_body, subtype="html")
    for cid, data in images:
        m.get_payload()[1].add_related(data, maintype="image", subtype="png", cid=f"<{cid}>")
    return m.as_bytes()


def test_invoice_in_mail_text_becomes_pdf(app, admin):
    import io as _io

    from pypdf import PdfReader
    png = _io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(png, "PNG")
    invoice = html_mail("Ihre Bestellung 4711", """<html><body><h1>Danke für Ihre Bestellung</h1>
        <img src="cid:logo"><img src="https://tracker.example/pixel.gif">
        <table><tr><td>Kaffee</td><td>12,90 €</td></tr><tr><td>Summe</td><td>12,90 €</td></tr></table></body></html>""",
                        images=[("logo", png.getvalue())])
    fake = FakeImap({
        b"1": invoice,
        b"2": html_mail("Newsletter Dezember", "<p>Unsere Neuheiten im Dezember, jetzt entdecken!</p>"),
    })
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    assert first(admin)["body_pdf"] is True
    r = ctx.mail.run()
    assert (r["imported"], r["skipped"]) == (1, 1), r
    d = admin.client.get("/api/docs").json()["documents"][0]
    full = admin.client.get(f"/api/docs/{d['id']}").json()
    assert full["meta"]["original_names"] == ["Ihre Bestellung 4711.pdf"]
    assert "Aus dem Mailtext als PDF erstellt" in full["meta"]["notes"]
    pdf = admin.client.get(f"/api/docs/{d['id']}/pages/1").content
    text = PdfReader(_io.BytesIO(pdf)).pages[0].extract_text()
    assert "Summe" in text and "Ihre Bestellung 4711" in text and "noreply@shop.example" in text
    log = first(admin)["skipped_log"]
    assert log[0]["subject"] == "Newsletter Dezember"
    assert log[0]["reason"] == "Kein PDF- oder Bild-Anhang, Mailtext sieht nicht nach Rechnung aus"


def test_mail_pdf_loads_nothing_from_outside(monkeypatch):
    import email

    from PIL import Image

    from app import mail_pdf
    from app.mail_import import _text
    calls = []
    import urllib.request
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(OSError()))
    msg = email.message_from_bytes(html_mail("Rechnung", '<link rel="stylesheet" href="https://x.example/a.css">'
                                             '<img src="https://x.example/p.gif"><img src="file:///etc/passwd">Summe 5,00 €'))
    kind, content = mail_pdf.body(msg)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS)  # _render ändert es, danach zurücksetzen
    # im selben Prozess umwandeln, damit der Fallen-Opener greift (to_pdf nutzt einen eigenen Prozess)
    assert mail_pdf._render(mail_pdf._job(msg, kind, content, _text))[:5] == b"%PDF-"
    assert calls == []
    assert mail_pdf.to_pdf(msg, kind, content, _text)[:5] == b"%PDF-"


def test_mail_pdf_page_flood_is_rejected():
    import email

    import pytest

    from app import mail_pdf
    from app.mail_import import _text
    flood = '<p style="break-after:page">x</p>' * (mail_pdf.MAX_PAGES + 5)
    msg = email.message_from_bytes(html_mail("Rechnung", f"Summe 5,00 € {flood}"))
    with pytest.raises(RuntimeError, match="Seiten"):
        mail_pdf.to_pdf(msg, *mail_pdf.body(msg), _text)


def test_invoice_detection():
    from app.mail_pdf import looks_like_invoice
    assert looks_like_invoice("Ihre Rechnung Nr. 5 Gesamtbetrag: 19,99 €")
    assert looks_like_invoice("Order confirmation Total EUR 1.234,50")
    assert not looks_like_invoice("Rechnung folgt in Kürze")
    assert not looks_like_invoice("Nur heute 19,99 € statt 29,99 € – jetzt zugreifen")


def test_invoice_detection_without_currency_sign():
    from app.mail_pdf import looks_like_invoice
    assert looks_like_invoice("Rechnung 100200 Rechnungsdatum: 01.09.2026 Gesamt 2.000,00")
    assert looks_like_invoice("Gesamt 2.400,00 EUR Rechnung 100200")
    assert not looks_like_invoice("Ihr Paket kommt am 01.09.2026, Sendungsnummer 123456")



FOOTER = (" Haben Sie Fragen zu Ihrer Bestellung? Muster Handels GmbH, Auerstrasse 3, 4020 Linz, UID-Nr. ATU99999999, "
          "USt-IdNr. DE999999999. AGB Datenschutz Impressum Newsletter abbestellen")


@pytest.mark.parametrize("subject,text", [
    ("Rechnung Heckenschnitt", "Heckenschnitt inkl. Entsorgung € 480,-- zahlbar binnen 14 Tagen"),
    ("Dein Online-Skiticket", "Bestellnummer 55102 Tageskarte € 69 Tageskarte Kind € 29 Gesamt € 98"),
    ("Auftragsbestätigung 5500123", "Esstisch Eiche 1.249 ,00 €"),
    ("Your receipt from Example Tool", "Receipt number 2245-9917 Total $24.00"),
    ("Honorarnote 2026/311", "für die Mundhygiene vom 1.12.2026 erlaube ich mir € 95,-- zu verrechnen."),
    ("Mitgliedsbeitrag 2027", "Der Beitrag macht 45 Euro aus. Bitte überweisen auf AT12 3456 7890 1234 5678."),
    ("Betriebskosten Jänner", "Die Vorschreibung lautet: Miete 720,00 Betriebskosten 184,10 Summe 904,10 EUR"),
    # Zahlungsbestätigungen ohne Rechnungsnummer
    ("Beleg für Ihre Zahlung an Musterladen", "Sie haben 34,00 € EUR an Musterladen gezahlt."),
    ("Ihre Zahlung an Musterladen", "Sie haben 112,40 € EUR gesendet. Transaktionscode 1XY98765ZW"),
    ("Danke! Ihre Buchung in Linz ist bestätigt", "Bestätigungsnummer: 3311.202.119 Preis € 212,40 Ortstaxe 21,00 €"),
    ("Deine Mitgliedschaft", "Dein Monatsbeitrag von 29,90 € wurde am 01.12.2026 abgebucht."),
    ("Dezember", "Wir buchen am 05.12. den Teilbetrag von 89,00 EUR für Strom von Ihrem Konto ab."),
    # Versandmeldung mit Rechnungsnummer: ist die Rechnung
    ("Ihre Sendung ist unterwegs", "Rechnungsnummer 2026-778812 Roman 14,40 € Gesamtbetrag 14,40 €"),
])
def test_direct_mail_with_invoice_is_recognised(subject, text):
    for footer in ("", FOOTER):
        assert mail_pdf.looks_like_invoice(mail_pdf.plain_text("text", text + footer), subject)


@pytest.mark.parametrize("subject,text", [
    ("Ab Montag: Winterzauber", "Lust auf Winter? Raclette-Grill statt 39,99 € 29,99 € Alle Preise inkl. MwSt."),
    ("Nur heute: -20 % auf alles", "Pullover 63,96 € Kostenloser Versand ab 50,00 € Bestellwert. Kauf auf Rechnung."),
    ("Raus im August", "Lissabon ab 49,99 € Gesamtpreis pro Person ab 89 € inkl. Steuern"),
    ("Dein Warenkorb wartet", "Kaffeemaschine 129,00 €. Jetzt Bestellung abschließen!"),
    ("Dein Paket wurde versandt!", "Bestellnr. 302-1234567 Gesamtbetrag: 54,99 € Zustellung morgen"),
    ("Wie war Ihr Einkauf?", "Sie haben Wanderschuhe um 119,95 € gekauft. Sagen Sie uns Ihre Meinung."),
    ("Kostenvoranschlag Bad", "Material 1.200,00 € Arbeit 1.800,00 € Summe netto 3.000,00 € zzgl. 20 % MwSt."),
    ("Ihre Zahlung konnte nicht verarbeitet werden", "Bitte Zahlungsmethode ändern, damit wir 12,99 € abbuchen können."),
    ("Wir passen unsere Preise an", "ab 15. Jänner kostet dein Abo 14,99 € statt 12,99 €. Eine Rechnung folgt."),
    ("Helfen Sie mit", "Schon 20 Euro helfen. Bitte überweisen Sie auf IBAN AT12 3456 7890 1234 5678. Ihre Spende zählt."),
    ("What's new", "In order to help you we rebuilt search. Plans start at €9.99 per month. Total control."),
    ("Ihre Rechnung ist online", "Bitte melden Sie sich im Kundenportal an."),
])
def test_direct_mail_without_invoice_is_refused(subject, text):
    for footer in ("", FOOTER):
        assert not mail_pdf.looks_like_invoice(text + footer, subject)


@pytest.mark.parametrize("text", [
    "Ticket Wien Gesamtpreis € 58,90", "Rechnung für Reparatur € 204,-- zahlbar 14 Tage", "Betrag: 14,99 € Visa",
    "Der Beitrag macht 45 Euro aus", "Dauer 1:32 h Kosten: 3,60 EUR", "Sie haben 15,00 € EUR an Musterladen gezahlt",
])
def test_forwarded_receipt_needs_only_amount_and_word(text):
    assert mail_pdf.looks_like_invoice(text, "Fwd: Wien") and mail_pdf.looks_like_invoice(text, "WG: Wien")
    assert mail_pdf.looks_like_invoice("Anfang der weitergeleiteten Nachricht: Von: Shop " + text, "Beleg")
    assert not mail_pdf.looks_like_invoice("Sendungsnummer 123456, Zustellung am 01.09.2026", "Fwd: Ihr Paket")


def test_euro_sign_in_mislabelled_charset():
    """Als ISO-8859-1 bezeichnet, aber Windows-1252 gesendet: das €-Zeichen bleibt erhalten, auch im PDF."""
    import email
    raw = ("From: a@shop.example\nSubject: Ihre Bestellung\nContent-Type: text/plain; charset=iso-8859-1\n"
           "Content-Transfer-Encoding: 8bit\n\nGrüner Tee 59,30 €, Summe 59,30 €").encode("cp1252")
    assert mail_pdf.body(email.message_from_bytes(raw)) == ("text", "Grüner Tee 59,30 €, Summe 59,30 €")


FWD_HEAD_HTML = ('<div>Anfang der weitergeleiteten Nachricht:</div><br><blockquote type="cite">'
                 '<div><span><b>Von: </b></span><span>WerksRaeder24 &lt;<a href="mailto:info@shop.example">'
                 'info@shop.example</a>&gt;</span></div>'
                 '<div><span><b>Betreff: </b></span><span><b>Ihre Rechnung 100200 von Werksräder24 GmbH</b></span></div>'
                 '<div><span><b>Datum: </b></span><span>1. September 2026 um 10:00:00 MESZ</span></div>'
                 '<div><span><b>An: </b></span><span>rene@example.com</span></div><br>')


def forwarded_mail():
    """Weiterleitung aus der iPhone-Mail-App: text/plain, dann zwei HTML-Teile; die Rechnung steckt im zweiten."""
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    m = MIMEMultipart("alternative")
    m["From"] = "Rene <rene@example.com>"
    m["Subject"] = "Fwd: Ihre Rechnung 100200 von Werksräder24 GmbH"
    m["Date"] = "Sun, 20 Dec 2026 12:00:00 +0100"
    m.attach(MIMEText("Anfang der weitergeleiteten Nachricht:\n\nVon: WerksRaeder24 <info@shop.example>\n"
                      "Betreff: Ihre Rechnung 100200 von Werksräder24 GmbH\nDatum: 1. September 2026 um 10:00:00 MESZ\n"
                      "An: rene@example.com\n\nGeschäftsführung: X\nAGB: http://x.example/agb/", "plain"))
    mixed = MIMEMultipart("mixed")
    mixed.attach(MIMEText(f"<html><body>{FWD_HEAD_HTML}<div>Geschäftsführung: X</div>"
                          "<div>AGB: http://x.example/agb/</div></blockquote></body></html>", "html"))
    mixed.attach(MIMEText("<html><head><style>td{font-size:9pt}</style></head><body><b>Rechnung 100200</b>"
                          "<table><tr><td>Winterkompletträder</td><td>2.000,00</td></tr>"
                          "<tr><td>Gesamt</td><td>2.400,00 EUR</td></tr></table></body></html>", "html"))
    m.attach(mixed)
    return m.as_bytes()


def imported_pdf_text(app, admin, raw):
    import io as _io

    from pypdf import PdfReader
    fake = FakeImap({b"1": raw})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    r = ctx.mail.run()
    assert (r["imported"], r["skipped"]) == (1, 0), (r, first(admin)["skipped_log"])
    d = admin.client.get("/api/docs").json()["documents"][0]
    full = admin.client.get(f"/api/docs/{d['id']}").json()
    pdf = admin.client.get(f"/api/docs/{d['id']}/pages/1").content
    return full, "\n".join(pg.extract_text() for pg in PdfReader(_io.BytesIO(pdf)).pages)


def test_forwarded_invoice_in_second_html_part_is_imported(app, admin):
    full, text = imported_pdf_text(app, admin, forwarded_mail())
    assert "2.400,00 EUR" in text and "Rechnung 100200" in text
    # nur die Rechnung, nie der Weiterleitungs-Kopf
    assert "weitergeleiteten" not in text and "AGB" not in text and "rene@example.com" not in text
    assert "info@shop.example" in text and "1. September 2026" in text  # Kopfzeilen der Originalnachricht
    assert full["meta"]["original_names"] == ["Ihre Rechnung 100200 von Werksräder24 GmbH.pdf"]


def test_forwarded_invoice_in_one_html_part_drops_forward_head(app, admin):
    raw = html_mail("WG: Ihre Rechnung 77", "<html><body><div>Bitte ablegen</div>"
                    "<div>---------- Forwarded message ---------<br>From: <b>Shop</b> &lt;info@shop.example&gt;<br>"
                    "Date: Mon, 14 Dec 2026<br>Subject: Ihre Rechnung 77<br>To: &lt;rene@example.com&gt;<br></div><br>"
                    "<p>Rechnung 77</p><p>Gesamtbetrag 19,90 €</p></body></html>")
    _, text = imported_pdf_text(app, admin, raw)
    assert "Gesamtbetrag 19,90 €" in text and "Shop <info@shop.example>" in text
    assert "Forwarded" not in text and "Bitte ablegen" not in text and "rene@example.com" not in text


def test_mail_text_is_scanned_before_conversion(app, admin, monkeypatch):
    from app import mail_pdf, virusscan
    invoice = html_mail("Rechnung 77", "<p>Rechnung 77, Summe 9,90 €</p>")
    fake = FakeImap({b"1": invoice})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    converted = []
    real = mail_pdf.to_pdf
    monkeypatch.setattr(mail_pdf, "to_pdf", lambda *a: converted.append(1) or real(*a))

    class Scanner:
        enabled = True
        scanned = []
        error = None
        def on(self, source):
            return True
        def blocker(self):
            return None
        def check(self, files, source="app"):
            self.scanned.append([d[:5] for d, _, _ in files])
            if self.error and files[0][1] == "message/rfc822":
                raise self.error
    sc = Scanner()
    ctx.virus = sc
    # Fund in der Mail: nicht umgewandelt, nicht gespeichert, als gelesen markiert
    sc.error = virusscan.Infected("Eicar-Test-Signature")
    assert ctx.mail.run()["imported"] == 0 and converted == [] and fake.seen == {b"1"}
    assert first(admin)["skipped_log"][0]["reason"] == "Schadsoftware gefunden: Eicar-Test-Signature – nicht gespeichert"
    # Dienst weg: beim nächsten Abruf nochmals versuchen
    fake.msgs[b"2"] = invoice
    sc.error = virusscan.Unavailable("Virenscan nicht erreichbar (clamav:3310)")
    assert ctx.mail.run()["imported"] == 0 and converted == [] and b"2" not in fake.seen
    # sauber: erst die Mail, dann das erzeugte PDF geprüft
    sc.error, sc.scanned[:] = None, []
    assert ctx.mail.run()["imported"] == 1
    assert sc.scanned == [[invoice[:5]], [b"%PDF-"]]


def test_read_mail_is_imported_and_processed_only_once(app, admin):
    """Neue Mails werden übernommen, auch wenn sie im Postfach schon gelesen sind; jede nur einmal."""
    fake = FakeImap({b"1": message("Alt", parts=[(pdf_bytes("red"), "application", "pdf", "a.pdf", False)])})
    fake.seen.add(b"1")  # vor dem ersten Abruf schon gelesen: gehört zum Altbestand, wird nicht geholt
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    assert ctx.mail.run()["imported"] == 0
    fake.msgs[b"2"] = message("Neu", parts=[(pdf_bytes("green"), "application", "pdf", "b.pdf", False)])
    fake.seen.add(b"2")  # z. B. am Handy schon geöffnet
    assert ctx.mail.run()["imported"] == 1
    fake.seen.clear()  # auf ungelesen stellen ändert nichts: schon verarbeitet
    assert ctx.mail.run()["imported"] == 0
    assert ctx.mail.config()["uid_state"]["INBOX"]["last"] == 2


def test_retry_skipped_mail_from_list(app, admin):
    fake = FakeImap({b"1": forwarded_mail()})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y", body_pdf=False)
    assert ctx.mail.run()["imported"] == 0
    acc = first(admin)
    entry = acc["skipped_log"][0]
    assert entry["uid"] == 1 and entry["validity"] == "42"
    ctx.mail.save(body_pdf=True)
    url = f"/api/mail-import/accounts/{acc['id']}/retry"
    assert admin.client.post(url, json={"key": "falsch"}).status_code == 409
    r = admin.client.post(url, json={"key": entry["key"]}).json()
    assert r["ok"] and r["imported"] == 1, r
    assert first(admin)["skipped_log"] == []
    assert len(admin.client.get("/api/docs").json()["documents"]) == 1


def test_delete_entry_from_the_not_added_list(app, family):
    """„Löschen“ entfernt genau diesen Eintrag samt Hinweis; die E-Mail bleibt im Postfach und kommt nicht wieder."""
    admin, anna = family
    fake, mail = mailbox(app, admin, {"INBOX": {b"1": message("Fwd: Rechnung A"), b"2": message("Fwd: Rechnung B")}})
    assert mail.run()["skipped"] == 2
    # Im selben Abruf abgelehnt: der Zeitpunkt unterscheidet die Einträge nicht
    mail.update_account("1", skipped_log=[{**e, "at": "2099-01-01T10:00:00"} for e in mail.config()["skipped_log"]])
    url = {e["subject"][-1]: f"/api/mail-import/accounts/1/skipped/{e['key']}" for e in first(admin)["skipped_log"]}
    assert anna.client.delete(url["B"]).status_code == 403
    assert [e["subject"] for e in admin.client.delete(url["B"]).json()["skipped_log"]] == ["Fwd: Rechnung A"]
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["Fwd: Rechnung A"]
    # Nochmals (Doppeltipp, zweites Gerät): trifft keinen anderen Eintrag, „Original sichern“ auch nicht
    raw = [admin.client.get("/api/mail-import/accounts/1/raw", params={"key": k.rsplit("/", 1)[1]}) for k in url.values()]
    assert {r.status_code: r.content for r in raw}[200] == fake.folders["INBOX"][b"1"] and {r.status_code for r in raw} == {200, 409}
    r = admin.client.delete(url["B"])
    assert r.status_code == 409 and r.json()["detail"] == "Liste hat sich geändert, bitte neu laden"
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["Fwd: Rechnung A"]
    assert admin.client.delete(url["A"]).status_code == 200
    assert first(admin)["skipped_log"] == [] and mail.warnings() == []
    assert mail.run()["skipped"] == 0 and first(admin)["skipped_log"] == []
    assert set(fake.folders["INBOX"]) == {b"1", b"2"}
    assert admin.client.delete("/api/mail-import/accounts/9/skipped/x").status_code == 404


def test_deleted_entry_is_not_retried(app, admin):
    """Wartet eine E-Mail auf den nächsten Versuch, stünde sie sonst nach jedem Abruf wieder in der Liste."""
    from app import virusscan
    pdf = lambda color: (pdf_bytes(color), "application", "pdf", "r.pdf", False)
    fake, mail = mailbox(app, admin, {"INBOX": {b"1": message("A", parts=[pdf("red")]), b"2": message("B", parts=[pdf("blue")])}})

    class Scanner:
        down = True
        def on(self, source):
            return True
        def blocker(self):
            return None
        def check(self, files, source="app"):
            if self.down:
                raise virusscan.Unavailable("Virenscan nicht erreichbar (clamav:3310)")
    app.state.ctx.virus = Scanner()
    assert mail.run()["skipped"] == 2 and uid_state(app)["retry"] == [1, 2]
    entry = next(e for e in first(admin)["skipped_log"] if e["subject"] == "A")
    assert admin.client.delete(f"/api/mail-import/accounts/1/skipped/{entry['key']}").status_code == 200
    assert uid_state(app)["retry"] == [2]
    assert mail.run()["skipped"] == 1
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["B"]
    Scanner.down = False
    assert mail.run()["imported"] == 1 and first(admin)["skipped_log"] == []


def test_deleted_entry_stays_away_after_an_aborted_fetch(app, admin):
    """Bricht die Verbindung bei einer späteren Nachricht ab, sind die davor trotzdem erledigt."""
    class Aborting(SocketLikeImap):
        broken = True

        def uid(self, cmd, *args):
            if cmd == "FETCH" and args[0] == b"3" and self.broken:
                raise imaplib.IMAP4.abort("socket error: EOF")
            return super().uid(cmd, *args)

    fake, mail = mailbox(app, admin, {"INBOX": {b"1": message("Newsletter 1")}})
    mail.run()
    fake = Aborting({"INBOX": {**fake.folders["INBOX"], b"2": message("Newsletter 2"), b"3": message("Newsletter 3"),
                               b"4": message("Newsletter 4")}})
    mail._connect = lambda _: fake
    assert mail.run()["ok"] is False
    entry = first(admin)["skipped_log"][0]
    assert entry["subject"] == "Newsletter 2"
    assert admin.client.delete(f"/api/mail-import/accounts/1/skipped/{entry['key']}").status_code == 200
    mail.run()
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["Newsletter 1"]
    Aborting.broken = False  # die unterbrochene und die folgende gehen nicht verloren
    assert mail.run()["ok"] is True
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["Newsletter 4", "Newsletter 3", "Newsletter 1"]
    assert uid_state(app) == {"validity": "42", "last": 4, "retry": []}


def test_entry_cannot_be_deleted_while_mail_is_fetched(app, admin):
    """Der laufende Abruf schreibt die Liste am Ende neu: der Eintrag käme zurück."""
    fake, mail = mailbox(app, admin, {"INBOX": {b"1": message("Newsletter")}})
    mail.run()
    (entry,) = first(admin)["skipped_log"]
    fake.folders["INBOX"][b"2"] = message("Newsletter 2")
    answers = []

    def during(cfg):
        answers.append(admin.client.delete(f"/api/mail-import/accounts/1/skipped/{entry['key']}"))
        return fake
    mail._connect = during
    mail.run()
    (r,) = answers
    assert r.status_code == 409 and r.json()["detail"] == "Abruf läuft gerade, bitte gleich nochmals versuchen"
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["Newsletter 2", "Newsletter"]


def test_retry_old_entry_without_uid_finds_mail_by_subject(app, admin):
    """Einträge von früher (ohne gemerkte UID) werden über Absender und Betreff im Ordner gesucht."""
    fake = FakeImap({b"7": forwarded_mail(), b"8": message("Anderes")})
    fake.seen.update({b"7", b"8"})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y", skipped_log=[{
        "at": "2026-12-20T15:35:00", "folder": "INBOX", "from": "rene@example.com",
        "subject": "Fwd: Ihre Rechnung 100200 von Werksräder24 GmbH",
        "reason": "Kein PDF- oder Bild-Anhang, Mailtext sieht nicht nach Rechnung aus", "parts": []}])
    r = admin.client.post(f"/api/mail-import/accounts/{first(admin)['id']}/retry",
                          json={"key": first(admin)["skipped_log"][0]["key"]}).json()
    assert r["ok"] and r["imported"] == 1, r
    assert first(admin)["skipped_log"] == []


def test_raw_mail_download_and_html_attachment_counts(app, admin):
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    m = MIMEMultipart("mixed")
    m["From"] = "Shop <info@shop.example>"
    m["Subject"] = "Ihre Rechnung 5"
    m.attach(MIMEText("Anbei Ihre Rechnung.", "plain"))
    inv = MIMEText("<html><body>Rechnung 5<br>Gesamt 12,50 EUR</body></html>", "html")
    inv.add_header("Content-Disposition", "attachment", filename="RE5.html")
    m.attach(inv)
    agb = MIMEText("<html><body>AGB Summe 1,00 EUR</body></html>", "html")
    agb.add_header("Content-Disposition", "attachment", filename="agb.pdf.txt")
    m.attach(agb)
    import email
    from app import mail_pdf
    assert "Gesamt 12,50 EUR" in mail_pdf.detect_text(email.message_from_bytes(m.as_bytes()))
    assert "AGB" not in mail_pdf.detect_text(email.message_from_bytes(m.as_bytes()))
    fake = FakeImap({b"3": message("Newsletter")})
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    ctx.mail.run()
    acc = first(admin)
    r = admin.client.get(f"/api/mail-import/accounts/{acc['id']}/raw", params={"key": acc["skipped_log"][0]["key"]})
    assert r.status_code == 200 and r.content == fake.msgs[b"3"] and r.headers["content-type"].startswith("message/rfc822")
    assert admin.client.get(f"/api/mail-import/accounts/{acc['id']}/raw", params={"key": "x"}).status_code == 409


def test_iphone_forward_single_html_and_wide_table():
    """iPhone-Weiterleitung in einem HTML-Teil, Marker mit Zeilenumbruch; feste 900-px-Tabelle passt aufs PDF."""
    import email
    import io as _io

    from pypdf import PdfReader

    from app import mail_pdf
    from app.mail_import import _text
    body = ('<html><body dir="auto"><div dir="ltr">Von meinem iPhone gesendet</div><div dir="ltr"><br>'
            '<blockquote type="cite">Anfang der\n weitergeleiteten&nbsp;Nachricht:<br><br></blockquote></div>'
            '<blockquote type="cite"><div dir="ltr"><b>Von:</b> Apple &lt;no_reply@email.apple.com&gt;<br>'
            '<b>Datum:</b> 12. Dezember 2026 um 10:00:00 MEZ<br><b>An:</b> rene@example.com<br>'
            '<b>Betreff:</b> <b>Deine Rechnung von Apple</b><br></div></blockquote>'
            '<table width="900" style="width:900px"><tr><td>Apple</td><td align="right">RECHNUNGSENDE</td></tr>'
            '<tr><td>GESAMT</td><td align="right">9,99 €</td></tr></table></body></html>')
    msg = email.message_from_bytes(html_mail("Wtr: Deine Rechnung von Apple", body))
    pdf = mail_pdf.to_pdf(msg, *mail_pdf.body(msg), _text)
    page = PdfReader(_io.BytesIO(pdf)).pages[0]
    text = page.extract_text()
    assert "RECHNUNGSENDE" in text and "9,99 €" in text
    assert "weitergeleiteten" not in text and "iPhone" not in text and "rene@example.com" not in text
    assert "no_reply@email.apple.com" in text and "Deine Rechnung von Apple" in text
    assert float(page.mediabox.width) > 600  # breiter als A4 (595 pt), damit nichts abgeschnitten ist
    assert mail_pdf.file_name("Wtr: Deine Rechnung von Apple") == "Deine Rechnung von Apple.pdf"


@pytest.mark.parametrize("content", [
    "Begin forwarded message:\nVon" + " " * 100_000 + "x",
    "-" * 100_000,
    "anfang<" * 15_000,
    "<body" * 20_000,
    "</style>" + "<style" * 20_000,
    "<head" * 20_000,
    "<" * 100_000,
    "Begin forwarded message:\nVon: " + "<br" * 30_000,
    "1" + ",000" * 25_000 + ",00",
    "rechnung" + " " * 100_000,
    "€" + "1" * 100_000,
    "summe a " * 15_000,
    "Gesamtbetrag ab " * 8_000,
    "wir buchen " * 10_000,
    "Ihre Zahlung an " * 8_000,
    "AT12 1234 " * 10_000,
    "anbei Rechnung " * 8_000,
])
def test_mail_text_analysis_is_linear(content):
    """Präparierte Mailtexte dürfen die Auswertung (läuft im Serverprozess) nicht lahmlegen."""
    import time
    for subtype in ("html", "plain"):
        m = EmailMessage()
        m["From"], m["Subject"] = "a@b.c", "x"
        m.set_content(content, subtype=subtype)
        t = time.monotonic()
        mail_pdf.body(m)
        mail_pdf.looks_like_invoice(mail_pdf.detect_text(m), " ".join(content.split()))
        mail_pdf.forwarded_headers(m)
        attachment_lost(m)
        assert time.monotonic() - t < 2


class SocketLikeImap(FolderImap):
    """Wie ein echter Server: eine nicht (mehr) vorhandene UID wird mit OK ohne Inhalt beantwortet."""

    def uid(self, cmd, *args):
        if cmd == "FETCH" and args[0] not in self.folders[self.current]:
            return "OK", [None]
        return super().uid(cmd, *args)

    def response(self, code):
        return code, [b"42"]


def mailbox(app, admin, folders, **cfg):
    fake = SocketLikeImap(folders)
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda _: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y", enabled=True, **cfg)
    return fake, ctx.mail


def test_known_attachment_does_not_block_new_invoice(app, admin):
    """Jeden Monat dasselbe Infoblatt: die neue Rechnung wird übernommen, das Infoblatt nur einmal gespeichert."""
    info = (pdf_bytes("gray"), "application", "pdf", "Kundeninfo.pdf", False)
    month = lambda n, color: message(f"Rechnung {n}", parts=[(pdf_bytes(color), "application", "pdf", f"Rechnung_{n}.pdf", False), info])
    fake, mail = mailbox(app, admin, {"INBOX": {b"1": month(1, "red"), b"2": month(2, "green"), b"3": month(3, "blue")}})
    r = mail.run()
    assert (r["imported"], r["skipped"]) == (3, 0), r
    docs = {d["meta"]["notes"].splitlines()[0][-1]: admin.client.get(f"/api/docs/{d['id']}").json()["meta"]
            for d in admin.client.get("/api/docs").json()["documents"]}
    assert docs["1"]["original_names"] == ["Rechnung_1.pdf", "Kundeninfo.pdf"]
    assert docs["3"]["original_names"] == ["Rechnung_3.pdf"]
    assert "Nicht übernommen: Kundeninfo.pdf (schon gespeichert)" in docs["3"]["notes"]
    # Ganz bekannte Mails bleiben abgelehnt
    fake.folders["INBOX"].update({b"4": fake.folders["INBOX"][b"2"], b"5": message("Info", parts=[info])})
    r = mail.run()
    assert (r["imported"], r["skipped"]) == (0, 2), r
    assert all(e["reason"].startswith("Diese Datei ist schon gespeichert: ") for e in mail.config()["skipped_log"])


def photo(width=1200, height=1600, fmt="JPEG"):
    buf = io.BytesIO()
    Image.effect_noise((width, height), 60).convert("RGB").save(buf, fmt)
    return buf.getvalue()


def photo_mail(data, name="image0.jpeg", mime="image/jpeg", subject="Bon", html=None, headers=()):
    """Aufbau der iPhone-Mail-App: Text, eingebettetes Foto, Text."""
    from email import encoders
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    m = MIMEMultipart("mixed")
    m["From"], m["Subject"] = "Anna <anna@example.com>", subject
    for k, v in headers:
        m[k] = v
    m.attach(MIMEText(html, "html") if html else MIMEText("\n\n", "plain"))
    part = MIMEBase(*mime.split("/"), name=name)
    part.set_payload(data)
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", "inline", filename=name)
    part.add_header("Content-ID", "<bild1>")
    m.attach(part)
    m.attach(MIMEText("\n\nVon meinem iPhone gesendet", "plain"))
    return m.as_bytes()


def heic_photo():
    from pathlib import Path
    data = (Path(__file__).parent / "fixtures" / "sample.heic").read_bytes()
    return data + (40_000).to_bytes(4, "big") + b"free" + b"\0" * 39_992  # auf Fotogröße aufgefüllt


def test_photo_from_iphone_mail_is_accepted():
    """Die iPhone-Mail-App bettet Fotos ein („inline“) statt sie anzuhängen."""
    import email

    from app.mail_import import inline_photos
    names = lambda raw: [n for _, _, n in inline_photos(email.message_from_bytes(raw))]
    assert names(photo_mail(photo())) == ["image0.jpeg"]
    assert names(photo_mail(photo(480, 640))) == ["image0.jpeg"]
    assert names(photo_mail(heic_photo(), "IMG_0001.heic", "image/heic")) == ["IMG_0001.heic"]
    assert names(photo_mail(photo(), html='<html><body dir="auto"><div>Bon<img src="cid:bild1"></div></body></html>')) == ["image0.jpeg"]
    # Logo, Banner, zu kleines Bild, Newsletter, Shopmail und Firmensignatur
    assert names(photo_mail(photo(800, 500, "PNG"), "logo.png", "image/png")) == []
    assert names(photo_mail(photo(1200, 300))) == [] == names(photo_mail(photo(240, 320)))
    assert names(photo_mail(photo(), headers=[("List-Unsubscribe", "<https://shop.example/x>")])) == []
    assert names(photo_mail(photo(), headers=[("Precedence", "bulk")])) == []
    assert names(photo_mail(photo(), html='<table><tr><td><img src="cid:bild1"></td></tr></table>')) == []
    assert names(photo_mail(photo(), html='<p class="MsoNormal">Termin passt.</p><img src="cid:bild1">')) == []


def test_inline_photo_only_without_other_content(app, admin, monkeypatch):
    monkeypatch.setattr(app.state.ctx.ocr, "enqueue", lambda *a, **k: None)  # das Rauschbild zu lesen dauert lange
    invoice = photo_mail(photo(1300), html="<p>Rechnung Nr. 4711, Gesamtbetrag 12,00 €</p>", subject="Rechnung")
    _, mail = mailbox(app, admin, {
        "INBOX": {b"1": photo_mail(photo()), b"2": invoice}, "Junk": {b"1": photo_mail(photo(1250), subject="Spam-Foto")},
    }, include_junk=True)
    r = mail.run()
    assert (r["imported"], r["skipped"]) == (2, 1), (r, mail.config()["skipped_log"])
    names = sorted(admin.client.get(f"/api/docs/{d['id']}").json()["meta"]["original_names"]
                   for d in admin.client.get("/api/docs").json()["documents"])
    assert names == [["Rechnung.pdf", "image0.jpeg"], ["image0.jpeg"]]  # Rechnung im Mailtext: das Foto kommt dazu
    assert mail.config()["skipped_log"][0]["subject"] == "Spam-Foto"


def iphone_forward(subject, text, between=()):
    """Weiterleitung aus der iPhone-Mail-App: Kopf und Text, Anhänge, leerer HTML-Teil."""
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    m = MIMEMultipart("alternative")
    m["From"], m["Subject"] = "Anna <anna@example.com>", "Fwd: " + subject
    head = f"Anfang der weitergeleiteten Nachricht:\n\nVon: Shop <a@shop.example>\nBetreff: {subject}\n\n"
    m.attach(MIMEText(head + text, "plain"))
    mixed = MIMEMultipart("mixed")
    mixed.attach(MIMEText((head + text).replace("\n", "<br>"), "html"))
    for part in between:
        mixed.attach(part)
    mixed.attach(MIMEText("<html><body><br></body></html>", "html"))
    m.attach(mixed)
    return m.as_bytes()


def test_lost_attachment_gets_its_own_reason(app, admin):
    from email.mime.application import MIMEApplication

    def file(name, subtype):
        part = MIMEApplication(b"PK" + b"x" * 4000, subtype)
        part.add_header("Content-Disposition", "attachment", filename=name)
        return part
    plain = lambda subject, text: html_mail(subject, f"<div>---------- Forwarded message ---------<br>Von: Shop<br><br>{text}</div>")
    lost = "Der Anhang fehlt: beim Weiterleiten wurde das PDF nicht mitgeschickt"
    other = "Kein PDF- oder Bild-Anhang, Mailtext sieht nicht nach Rechnung aus"
    mails = [
        (iphone_forward("Ihre Rechnung 4711", "Vielen Dank für Ihren Auftrag."), lost),
        (iphone_forward("Dezember", "Anbei erhalten Sie Ihre Rechnung."), lost),
        (plain("Fwd: Dezember", "Ihre Rechnung finden Sie im Anhang."), lost),
        # Anhang ist da, nur in einem anderen Format
        (iphone_forward("Ihre Rechnung 1", "Anbei die Rechnung.", [file("Rechnung.zip", "zip")]), other),
        (iphone_forward("Honorarnote", "Anbei die Honorarnote.", [file("Honorarnote.docx", "msword")]), other),
        # kein Hinweis auf eine Rechnung
        (iphone_forward("Ihr Paket", "Ihr Paket kommt morgen."), other),
        (plain("Fwd: Info", "Die neuen Bestimmungen finden Sie im Anhang unserer Website."), other),
        (plain("Fwd: Paket", "Ihr Paket kommt morgen."), other),
        # Rechnung nur im Portal, nicht weitergeleitet
        (plain("Fwd: Rechnung online", "Ihre Rechnung steht im Kundenportal bereit."), other),
        (message("Ihre Rechnung", parts=()), other),
    ]
    _, mail = mailbox(app, admin, {"INBOX": {str(i).encode(): raw for i, (raw, _) in enumerate(mails, start=1)}})
    assert mail.run()["skipped"] == len(mails)
    reasons = {e["uid"]: e["reason"] for e in mail.config()["skipped_log"]}
    for i, (_, reason) in enumerate(mails, start=1):
        assert reasons[i].startswith(reason), i
    assert "nochmals weiterleiten" in reasons[1]


def test_deleted_mails_leave_retry_list(app, admin):
    """Viele vorgemerkte, dann gelöschte Mails halten neue Rechnungen nicht auf; die Liste nennt den Grund."""
    fake, mail = mailbox(app, admin, {"INBOX": {str(i).encode(): message(f"Info {i}") for i in range(1, 121)}})
    mail.run()
    assert len(mail.config()["uid_state"]["INBOX"]["retry"]) == 70
    fake.folders["INBOX"] = {b"121": message("Rechnung", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])}
    assert mail.run()["imported"] == 1
    assert mail.config()["uid_state"]["INBOX"] == {"validity": "42", "last": 121, "retry": []}
    gone = [e for e in mail.config()["skipped_log"] if "nicht mehr im Postfach" in e["reason"]]
    assert len(gone) == 1  # ein Eintrag, nicht 70
    assert mail.run() == {"ok": True, "imported": 0, "skipped": 0, "error": None}


def test_repeated_attempt_replaces_its_entry(app, admin):
    """Gescheiterter Versuch, dann gelöscht bzw. übernommen: der alte Eintrag bleibt nicht daneben stehen."""
    from datetime import datetime, timedelta

    from app import virusscan
    raw = lambda color: message("Rechnung " + color, parts=[(pdf_bytes(color), "application", "pdf", "r.pdf", False)])
    fake, mail = mailbox(app, admin, {"INBOX": {b"1": raw("red"), b"2": raw("green")}})

    class Scanner:
        down = True
        def on(self, source):
            return True
        def blocker(self):
            return None
        def check(self, files, source="app"):
            if self.down:
                raise virusscan.Unavailable("Virenscan nicht erreichbar (clamav:3310)")
    app.state.ctx.virus = Scanner()
    assert mail.run()["skipped"] == 2
    earlier = (datetime.now() - timedelta(days=2)).isoformat(timespec="seconds")
    mail.update_account("1", skipped_log=[{**e, "at": earlier} for e in mail.config()["skipped_log"]])
    mail.run()  # noch immer nicht erreichbar: derselbe Eintrag, kein neuer Zeitpunkt
    assert [e["at"] for e in mail.config()["skipped_log"]] == [earlier] * 2
    Scanner.down = False
    del fake.folders["INBOX"][b"1"]
    assert mail.run()["imported"] == 1
    log = mail.config()["skipped_log"]
    assert [(e["subject"], e["from"], e["reason"]) for e in log] == \
        [("Rechnung red", "rechnung@shop.example", "E-Mail nicht mehr im Postfach (gelöscht oder verschoben)")]
    assert mail.config()["uid_state"]["INBOX"]["retry"] == []
    # „Neu einlesen“ meldet das ebenso und behält den Eintrag
    r = mail.retry("1", 0)
    assert r["ok"] is False and r["error"] == "E-Mail nicht mehr im Postfach gefunden"
    assert mail.config()["skipped_log"] == log
    assert mail.warnings()[0]["title"] == "E-Mail nicht übernommen"  # kein Fehler des Postfachs


def test_folder_names_with_umlauts(app, admin):
    from app.mail_import import _quote
    assert _quote("Rechnungen für uns") == '"Rechnungen f&APw-r uns"'
    assert _quote("Käufe & Belege") == '"K&AOQ-ufe &- Belege"'
    assert _quote("Strom & Gas") == '"Strom &- Gas"'
    assert _quote("Unerw&APw-nscht") == '"Unerw&APw-nscht"'  # Name aus LIST: schon kodiert
    raw = lambda color: message(color, parts=[(pdf_bytes(color), "application", "pdf", "r.pdf", False)])
    fake, mail = mailbox(app, admin, {"INBOX": {}, "Belege f&APw-r uns": {b"1": raw("red")}, "Archiv": {b"1": raw("green")}},
                         folder="INBOX, Belege für uns, Archiv")
    assert mail.run() == {"ok": True, "imported": 2, "skipped": 0, "error": None}


def test_junk_folder_with_umlaut_typed_by_hand_stays_junk(app, admin):
    class JunkImap(SocketLikeImap):
        def list(self):
            return "OK", [b'(\\Junk) "/" "Unerw&APw-nscht"']
    fake, mail = mailbox(app, admin, {}, folder="INBOX, Unerwünscht", include_junk=True)
    fake = JunkImap({"INBOX": {}, "Unerw&APw-nscht": {b"1": message("X", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])}})
    mail._connect = lambda _: fake
    r = mail.run()
    assert (r["imported"], r["skipped"]) == (0, 1), r
    assert mail.config()["skipped_log"][0]["reason"].startswith("Spam-Ordner: ")


def test_warnings_for_refused_invoice_mails(app, admin):
    """Hinweis nur, wenn wahrscheinlich eine Rechnung fehlt; die id ändert sich nur bei etwas Neuem."""
    known = (pdf_bytes(), "application", "pdf", "r.pdf", False)
    fake, mail = mailbox(app, admin, {"INBOX": {b"1": message("Newsletter")}, "Junk": {}}, include_junk=True)
    assert mail.warnings() == []
    mail.run()
    fake.folders["INBOX"][b"2"] = message("Rechnung 1", parts=[known])
    fake.folders["INBOX"][b"3"] = message("Fwd: Rechnung 1", parts=[known])  # schon gespeichert
    fake.folders["Junk"][b"1"] = message("Rechnung überfällig")
    mail.run()
    assert len(mail.config()["skipped_log"]) == 3 and mail.warnings() == []
    fake.folders["INBOX"][b"4"] = message("Fwd: Hallo <b>")
    mail.run()
    (w,) = mail.warnings()
    entry = mail.config()["skipped_log"][0]
    assert w == {"id": "mail-refused-1-INBOX-4", "title": "E-Mail nicht übernommen",
                 "text": f"Fwd: Hallo <b>: {entry['reason']}", "href": "#/email-import/1", "once": True}
    # „Neu einlesen“ ohne Erfolg ist nichts Neues, eine weitere Mail schon
    old = "2099-01-01T10:00:00"
    mail.update_account("1", skipped_log=[{**entry, "at": old}])
    assert mail.retry("1", 0)["skipped"] == 1
    assert mail.config()["skipped_log"][0]["at"] == old and [x["id"] for x in mail.warnings()] == [w["id"]]
    mail.update_account("1", skipped_log=[{**entry, "at": "2020-01-01T10:00:00"}])
    assert mail.warnings() == []  # alte Einträge melden sich nicht mehr
    fake.folders["INBOX"][b"5"] = message("Ihre Honorarnote")
    mail.run()
    assert mail.warnings()[0]["text"].startswith("Ihre Honorarnote: ") and mail.warnings()[0]["id"] != w["id"]
    fake.folders["INBOX"][b"6"] = message("Fwd: Quittung")
    mail.run()
    day = mail.config()["skipped_log"][0]["at"][:10]
    mail.update_account("1", skipped_log=[{**e, "at": f"{day}T{e['at'][11:]}"} for e in mail.config()["skipped_log"][:2]]
                        + [{**entry, "at": "2026-01-01T10:00:00"}])
    assert mail.warnings()[0]["title"] == "2 E-Mails nicht übernommen"  # an diesem Tag
    mail.update_account("1", enabled=False)
    assert mail.warnings() == []


def test_warnings_for_failing_mailbox(app, admin):
    import imaplib
    fake, mail = mailbox(app, admin, {"INBOX": {}}, name="Belege")
    error = [imaplib.IMAP4.error(b"Authentication failed")]  # imaplib reicht die Antwort als Bytes weiter

    def connect(_):
        if error:
            raise error[0]
        return fake
    mail._connect = connect
    mail.run()
    # Falsches Passwort: sofort, bis der Abruf wieder klappt
    assert mail.warnings() == [{"id": "mail-error-1", "title": "E-Mail-Import klappt nicht", "href": "#/email-import/1",
                                "text": "Belege: Anmeldung oder Abruf fehlgeschlagen: Authentication failed"}]
    error.clear()
    mail.run()
    assert mail.warnings() == []
    # Kurzer Ausfall des Servers: erst nach einer Stunde
    error.append(imaplib.IMAP4.abort("socket error: EOF"))
    mail.run()
    assert mail.config()["last_result"]["error"] == "Server nicht erreichbar: socket error: EOF" and mail.warnings() == []
    error[:] = [OSError("Zeitüberschreitung")]
    mail.run()
    assert mail.warnings() == []
    since = mail.config()["failing_since"]
    mail.run()
    assert mail.config()["failing_since"] == since
    mail.update_account("1", failing_since="2026-01-01T00:00:00")
    assert mail.warnings()[0]["text"] == "Belege: Server nicht erreichbar: Zeitüberschreitung"
    error.clear()
    mail.run()
    assert mail.config()["failing_since"] is None and mail.warnings() == []


class RefusingImap(SocketLikeImap):
    """Beantwortet jeden Abruf mit NO, solange refuse gesetzt ist („body“: nur den des Inhalts)."""
    refuse = "all"

    def uid(self, cmd, *args):
        if cmd == "FETCH" and (self.refuse == "all" or self.refuse == "body" and args[1] == "(BODY.PEEK[])"):
            return "NO", [b"Internal error"]
        return super().uid(cmd, *args)


@pytest.mark.parametrize("refuse", ["all", "body"])
def test_entry_is_completed_when_the_mail_becomes_readable(app, admin, refuse):
    """Beim ersten Abruf ließ sich die Mail nicht lesen: Danach stehen Absender, Betreff und Anhänge in der Liste."""
    _, mail = mailbox(app, admin, {})
    fake = RefusingImap({"INBOX": {b"1": message("Fwd: Rechnung A1", parts=[(b"PK", "application", "zip", "rechnung.zip", False)])}})
    fake.refuse = refuse
    mail._connect = lambda _: fake
    mail.run()
    at = "2099-01-01T10:00:00"
    mail.update_account("1", skipped_log=[{**e, "at": at} for e in mail.config()["skipped_log"]])
    fake.refuse = None
    mail.run()
    (e,) = mail.config()["skipped_log"]
    assert (e["at"], e["from"], e["subject"]) == (at, "rechnung@shop.example", "Fwd: Rechnung A1")
    assert "application/zip (rechnung.zip)" in e["parts"] and e["reason"].startswith("Kein PDF- oder Bild-Anhang")
    assert mail.warnings()[0]["title"] == "E-Mail nicht übernommen"


def test_hint_stays_dismissed_for_mails_with_the_same_subject(app, admin):
    """Zwei gleichnamige Mails scheitern bei jedem Abruf: Der einmal geöffnete Hinweis kommt nicht jedes Mal wieder."""
    from datetime import datetime, timedelta
    _, mail = mailbox(app, admin, {})
    fake = RefusingImap({"INBOX": {b"1": message("Ihre Rechnung"), b"2": message("Ihre Rechnung")}})
    fake.refuse = "body"
    mail._connect = lambda _: fake
    ids = set()
    for n in range(3):
        mail.run()
        ids |= {w["id"] for w in mail.warnings()}
        earlier = (datetime.now() - timedelta(days=9 - n)).isoformat(timespec="seconds")
        mail.update_account("1", skipped_log=[{**e, "at": earlier} for e in mail.config()["skipped_log"]])
    assert ids == {"mail-refused-1-INBOX-2"}


def test_broken_subject_from_an_older_version_does_not_block_the_app(app, admin):
    """Ältere Versionen speicherten einzelne Surrogate ungesäubert; der Hinweis daraus steht in /api/status."""
    from datetime import datetime
    _, mail = mailbox(app, admin, {"INBOX": {}})
    mail.update_account("1", skipped_log=[{"at": datetime.now().isoformat(timespec="seconds"), "folder": "INBOX", "from": "a@example.com",
                                           "subject": "Fwd: Rechnung \ud800", "reason": "Kein PDF- oder Bild-Anhang", "parts": []}])
    r = admin.client.get("/api/status")
    assert r.status_code == 200
    assert "Fwd: Rechnung ?: Kein PDF- oder Bild-Anhang" in [w["text"] for w in r.json()["user"]["warnings"]]


def test_long_file_names_do_not_flood_the_hint(app, admin):
    """Der Grund steht als Hinweis auf der Startseite und wird dort übersetzt: Überlange Namen hielten den Browser minutenlang an."""
    name = "AGB " + ": . Letztes gutes Backup am " * 40
    parts = [(text_pdf(f"AGB {i}"), "application", "pdf", f"{name}{i}.pdf", False) for i in range(8)]
    _, mail = mailbox(app, admin, {"INBOX": {b"1": message("Ihre Rechnung", parts=parts)}})
    assert mail.run()["skipped"] == 1
    (entry,) = mail.config()["skipped_log"]
    assert entry["reason"].startswith("Nur Beilagen, keine Rechnung: AGB") and len(entry["reason"]) == 500
    assert max(map(len, entry["parts"])) < 250
    mail.update_account("1", skipped_log=[{**entry, "reason": "x" * 60_000}])  # Eintrag einer älteren Version
    assert len(mail.warnings()[0]["text"]) <= 800


def test_long_address_does_not_shrink_the_pdf():
    import email

    from pypdf import PdfReader

    from app.mail_import import _text
    link = "https://t.shop.example/c/" + "aZ3xK9qLmP" * 25
    text_mail = EmailMessage()
    text_mail["From"], text_mail["Subject"] = "a@shop.example", "Bestellung"
    text_mail.set_content(f"Summe 49,90 EUR\nBestellung verfolgen: {link}\nDanke")
    table = lambda cell: html_mail("Bestellung", '<table width="600" border="1"><tr><td>Kundenservice</td><td><a href="x">Rechnungsübersicht</a></td>'
                                   f'<td>{cell} Bitte bewahren Sie diese Rechnung für Ihre Unterlagen auf, Garantie nur mit Rechnung.</td><td>49,90 €</td></tr></table>')
    for raw in (text_mail.as_bytes(), table(f"<a href='{link}'>{link}</a>"), table(link), table(f"<b>{link}</b>"),
                table(f"<span style='white-space:nowrap'>{link}</span>"), table("Danke")):
        msg = email.message_from_bytes(raw)
        page = PdfReader(io.BytesIO(mail_pdf.to_pdf(msg, *mail_pdf.body(msg), _text))).pages[0]
        assert float(page.mediabox.width) == pytest.approx(595.3, abs=1)  # A4, nicht verkleinert
        words = page.extract_text().split()
        assert "49,90" in words
        if b"<table" in raw:  # kurze Wörter in schmalen Spalten bleiben ganz
            assert {"Kundenservice", "Rechnungsübersicht", "Unterlagen"} <= set(words), words


def _file_mail(params: str) -> bytes:
    """Mail mit einem PDF; params: Rest der Kopfzeile Content-Disposition nach „attachment“."""
    return (b"From: a@b.c\r\nSubject: x\r\nMIME-Version: 1.0\r\nContent-Type: application/pdf\r\n"
            b"Content-Disposition: attachment" + params.encode() + b"\r\n\r\n" + pdf_bytes())


@pytest.mark.parametrize("params", [
    '; filename="' + "=?x?q?a" * 30_000 + '"',
    "".join(f';\r\n filename*{i}="{"=?x?q?a" * 100}"' for i in range(300)),  # kurze Zeilen, setzt Python zusammen
])
def test_unclosed_encoded_words_in_file_name_are_fast(params):
    """Nie geschlossene „=?x?q?“ kosten beim Dekodieren quadratisch Zeit und halten dabei den ganzen Server an."""
    import email
    import time

    from app.mail_import import parts_summary
    msg = email.message_from_bytes(_file_mail(params))
    t = time.monotonic()
    assert [m for _, m, _ in attachments(msg)] == ["application/pdf"]
    parts_summary(msg)
    assert time.monotonic() - t < 1


def test_unclosed_encoded_words_in_subject_and_sender_are_fast():
    import time

    from app.mail_import import _text
    t = time.monotonic()
    assert _text("=?x?q?a" * 30_000).startswith("=?x?q?a")
    assert time.monotonic() - t < 1
    assert _text("=?utf-8?q?Rechnung_f=C3=BCr?= Anna") == "Rechnung für Anna"


def start_import(app, admin, fake, **cfg):
    """Postfach einrichten und die Antwort eines Abrufs liefern."""
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = next(u["id"] for u in admin.client.get("/api/users").json()["users"])
    ctx.mail.save(**{"owner_id": me, "host": "imap.example.com", "username": "x", "password": "y", **cfg})
    return ctx.mail.run()


def test_broken_characters_in_headers_do_not_break_lists(app, admin):
    """Einzelne Surrogate (hier aus utf-7) lassen sich nicht als UTF-8 ausliefern: Listen müssen trotzdem laden."""
    raw = message("PLATZ", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])
    raw = raw.replace(b"Subject: PLATZ", b"Subject: Rechnung =?utf-7?q?+2AA-?=")
    raw = raw.replace(b'filename="r.pdf"', b"filename*=utf-7''r+2AA-.pdf")
    fake = FakeImap({
        b"1": raw,
        b"2": b"From: =?utf-7?q?+2AA-?= <a@b.c>\r\nSubject: =?utf-7?q?+2AA-?=\r\n"
              b"Content-Type: text/x-foo; name*=utf-7''+2AA-\r\n\r\nhi\r\n",
    })
    r = start_import(app, admin, fake)
    assert (r["ok"], r["imported"], r["skipped"]) == (True, 1, 1), r
    docs = admin.client.get("/api/docs").json()["documents"]
    assert docs[0]["meta"]["notes"] == "Per E-Mail von rechnung@shop.example: Rechnung ?"
    assert docs[0]["meta"]["original_names"] == ["r?.pdf"]
    entry = first(admin)["skipped_log"][0]
    assert entry["subject"] == "?" and entry["parts"] == ["text/x-foo (?)"]


def test_undecodable_header_is_returned_clean():
    from app.mail_import import _text
    assert _text("=?undefined?q?x?= \ud800") == "=?undefined?q?x?= ?"


def nested_mail(depth):
    out = b"From: evil@x.example\r\nSubject: Verschachtelt\r\nMIME-Version: 1.0\r\n"
    for i in range(depth):
        out += b"Content-Type: multipart/mixed; boundary=b%d\r\n\r\n--b%d\r\n" % (i, i)
    return out + b"Content-Type: text/plain\r\n\r\nx"


def test_unreadable_mail_does_not_block_the_mailbox(app, admin):
    head = b"From: evil@x.example\r\nMIME-Version: 1.0\r\n"
    fake = FakeImap({
        b"1": head + b"Subject: Zeichensatz\r\nContent-Type: text/plain; charset=undefined\r\n\r\nhallo\r\n",
        b"2": head + b"Subject: Zahl\r\nContent-Type: text/html\r\n\r\n<p>&#" + b"1" * 5000 + b";</p>\r\n",
        b"3": head + b"Subject: Dateiname\r\nContent-Type: application/pdf\r\n"
                     b"Content-Disposition: attachment; filename*" + b"1" * 5000 + b"=x\r\n\r\nx\r\n",
        b"4": nested_mail(1100),
        b"5": b"From: " + b"(" * 900 + b")" * 900 + b"\r\nSubject: Klammern\r\n\r\nhallo\r\n",
        b"6": message("Rechnung", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)]),
    })
    r = start_import(app, admin, fake)
    assert (r["ok"], r["imported"], r["skipped"]) == (True, 1, 5), r
    log = {e["subject"]: e for e in first(admin)["skipped_log"]}
    for subject, uid in (("Zahl", 2), ("Dateiname", 3), ("Verschachtelt", 4)):
        e = log[subject]
        assert (e["reason"], e["from"], e["uid"]) == \
            ("Nachricht konnte nicht gelesen werden", "evil@x.example", uid)
    # unbekannter Zeichensatz oder Absender: der Rest der Nachricht wird trotzdem ausgewertet
    for subject in ("Zeichensatz", "Klammern"):
        assert log[subject]["reason"].startswith("Kein PDF- oder Bild-Anhang")
    # jede nur einmal, „Neu einlesen“ behält den Eintrag
    ctx = app.state.ctx
    assert ctx.mail.run() == {"ok": True, "imported": 0, "skipped": 0, "error": None}
    acc = first(admin)
    index = [e["subject"] for e in acc["skipped_log"]].index("Dateiname")
    assert ctx.mail.retry(acc["id"], index)["ok"] is True
    assert "Dateiname" in [e["subject"] for e in first(admin)["skipped_log"]]


class FailingImap(FakeImap):
    """Wirft beim Abruf des Inhalts der Nachrichten in errors deren Ausnahme."""
    errors: dict = {}

    def uid(self, cmd, *args):
        if cmd == "FETCH" and args[1] == "(BODY.PEEK[])" and args[0] in self.errors:
            raise self.errors[args[0]]
        return super().uid(cmd, *args)


def test_connection_and_database_errors_are_retried(app, admin, monkeypatch):
    import imaplib

    import sqlcipher3

    from app import routes_docs
    fake = FailingImap({b"1": message("Newsletter"),
                        b"2": message("Rechnung", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])})
    ctx = app.state.ctx
    for exc in (imaplib.IMAP4.abort("socket error: EOF"), TimeoutError("timed out")):
        fake.errors = {b"2": exc}
        r = start_import(app, admin, fake)
        assert r["ok"] is False and r["imported"] == 0 and str(exc) in r["error"]
        assert ctx.mail.config()["uid_state"] == {} and b"2" not in fake.seen
    fake.errors = {}

    def locked(*a, **k):
        raise sqlcipher3.OperationalError("database is locked")
    with monkeypatch.context() as m:
        m.setattr(routes_docs, "find_same_file", locked)
        r = ctx.mail.run()
        assert r["ok"] is False and ctx.mail.config()["uid_state"] == {} and b"2" not in fake.seen
    assert ctx.mail.run()["imported"] == 1
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["Newsletter"]


def test_retry_keeps_the_entry_when_the_connection_breaks(app, admin):
    """Bricht „Neu einlesen“ mit einem Verbindungsfehler ab, bleibt die Mail in der Liste sichtbar."""
    fake = FailingImap({b"1": message("Newsletter")})
    start_import(app, admin, fake)
    acc = first(admin)
    fake.errors = {b"1": TimeoutError("timed out")}
    assert app.state.ctx.mail.retry(acc["id"], 0)["ok"] is False
    assert first(admin)["skipped_log"] == acc["skipped_log"]


def test_mail_the_server_cannot_deliver_does_not_block_others(app, admin):
    """Antwortet der Server nur bei einer Nachricht mit BAD, kommen die übrigen dran und sie später nochmals."""
    import imaplib
    fake = FailingImap({b"1": message("Kaputt am Server"), b"2": message("Newsletter")})
    fake.errors = {b"1": imaplib.IMAP4.error("UID command error: BAD [b'Internal error']")}
    r = start_import(app, admin, fake)
    assert r["ok"] is True and r["skipped"] == 2
    log = {e["subject"]: e["reason"] for e in first(admin)["skipped_log"]}
    assert log["Kaputt am Server"] == "Nachricht konnte nicht abgerufen werden"
    assert app.state.ctx.mail.config()["uid_state"]["INBOX"] == {"validity": "42", "last": 2, "retry": [1]}
    fake.errors = {}
    assert app.state.ctx.mail.run()["skipped"] == 1
    assert app.state.ctx.mail.config()["uid_state"]["INBOX"]["retry"] == []


class ExpungeImap(FolderImap):
    """Gelöschte Nachrichten beantwortet ein echter Server bei UID FETCH mit OK ohne Daten."""
    def uid(self, cmd, *args):
        if cmd == "FETCH" and args[0] not in self.folders[self.current]:
            return "OK", [None]
        return super().uid(cmd, *args)


def uid_state(app, folder="INBOX"):
    return app.state.ctx.mail.config()["uid_state"][folder]


def test_too_many_attachments_are_skipped_once(app, admin):
    from app import routes_docs
    many = message("Viele", parts=[(text_pdf(f"Rechnung {i}"), "application", "pdf", f"r{i}.pdf", False)
                                   for i in range(routes_docs.MAX_PAGES + 1)])
    r = start_import(app, admin, FakeImap({b"1": many}))
    assert (r["ok"], r["imported"], r["skipped"]) == (True, 0, 1), r
    assert first(admin)["skipped_log"][0]["reason"] == "Zu viele Anhänge (31, höchstens 30)"
    assert uid_state(app)["retry"] == []
    assert app.state.ctx.mail.run()["skipped"] == 0


def test_too_many_inline_photos_are_not_converted(app, admin, monkeypatch):
    """Eingebettete Fotos zählen wie Anhänge: ablehnen, bevor alle umgewandelt sind."""
    from email import message_from_bytes

    from app import routes_docs
    mail = message_from_bytes(photo_mail(photo(480, 640)))
    mail.get_payload().extend([mail.get_payload(1)] * routes_docs.MAX_PAGES)
    monkeypatch.setattr(routes_docs, "normalize_upload", lambda *_: pytest.fail("umgewandelt"))
    fake = FakeImap({b"1": mail.as_bytes()})
    r = start_import(app, admin, fake)
    assert (r["ok"], r["imported"], r["skipped"]) == (True, 0, 1), r
    assert first(admin)["skipped_log"][0]["reason"] == "Zu viele Anhänge (31, höchstens 30)"
    assert uid_state(app)["retry"] == [] and fake.seen == {b"1"}


def test_only_temporary_save_errors_are_retried(app, admin, monkeypatch):
    from fastapi import HTTPException

    from app import routes_docs
    fake = FakeImap({b"1": message("Rechnung", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])})
    error = RuntimeError("Platte voll")

    def fail(*a, **k):
        raise error
    monkeypatch.setattr(routes_docs, "store_document", fail)
    assert start_import(app, admin, fake)["skipped"] == 1
    assert first(admin)["skipped_log"][0]["reason"] == "Speichern fehlgeschlagen: Platte voll"
    assert uid_state(app)["retry"] == [1] and fake.seen == set()
    error = HTTPException(503, "Gerade nicht möglich")
    app.state.ctx.mail.run()
    assert uid_state(app)["retry"] == [1]
    error = HTTPException(400, "Geht nie")
    app.state.ctx.mail.run()
    assert first(admin)["skipped_log"][0]["reason"] == "Geht nie"
    assert uid_state(app)["retry"] == [] and fake.seen == {b"1"}


def test_new_mails_come_before_retries(app, admin):
    """50 Nachrichten, die immer wieder scheitern, halten neue nicht auf, auch nicht in den folgenden Ordnern."""
    bad = {str(10 + i).encode(): message(f"Alt {i}") for i in range(50)}
    fake = ExpungeImap({"INBOX": {**bad, b"100": message("Neu 1")}, "Archiv": {b"8": message("Neu 2")}})
    old = {"INBOX": {"validity": None, "last": 59, "retry": list(range(10, 60))},
           "Archiv": {"validity": None, "last": 7, "retry": []}}
    order = []
    fetch = fake.uid

    def uid(cmd, *args):
        if cmd == "FETCH" and args[1] == "(BODY.PEEK[])":
            order.append((fake.current, int(args[0])))
            if args[0] in bad:
                return "NO", [b"Internal error"]
        return fetch(cmd, *args)
    fake.uid = uid
    fake.response = lambda code: (code, [None])
    r = start_import(app, admin, fake, folder="INBOX, Archiv", uid_state=old)
    assert r["ok"] is True
    assert order[0] == ("INBOX", 100) and order[-1] == ("Archiv", 8) and len(order) == 51
    # reihum: 59 kam nicht dran und ist beim nächsten Mal zuerst an der Reihe
    assert uid_state(app) == {"validity": None, "last": 100, "retry": [59, *range(10, 59)]}
    order.clear()
    app.state.ctx.mail.run()
    assert order == [("INBOX", u) for u in (59, *range(10, 59))]


def test_deleted_mail_leaves_the_retry_list(app, admin):
    fake = ExpungeImap({"INBOX": {b"9": message("Newsletter")}})
    fake.response = lambda code: (code, [None])
    old = {"INBOX": {"validity": None, "last": 8, "retry": [3, 4]}}
    r = start_import(app, admin, fake, uid_state=old)
    assert r["ok"] is True and uid_state(app) == {"validity": None, "last": 9, "retry": []}
    assert [e["reason"] for e in first(admin)["skipped_log"] if not e["subject"]] == \
        ["E-Mail nicht mehr im Postfach (gelöscht oder verschoben)"]


def form_flood_pdf(calls: int) -> bytes:
    """Winziges PDF, dessen Seite dasselbe stark gepackte Formular calls-mal aufruft (250 KB leere Befehle)."""
    import zlib
    page = zlib.compress(b"/X Do " * calls)
    form = zlib.compress(b"BT /F 1 Tf " + b"[]TJ " * 50_000 + b"ET", 9)
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</XObject<</X 5 0 R>>>>>>",
            b"<</Filter/FlateDecode/Length %d>>stream\n" % len(page) + page + b"\nendstream",
            b"<</Type/XObject/Subtype/Form/BBox[0 0 9 9]/Resources<</Font<</F 6 0 R>>>>/Filter/FlateDecode"
            b"/Length %d>>stream\n" % len(form) + form + b"\nendstream",
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj" % i + o + b"endobj\n"
    xref = len(out)
    out += b"xref\n0 7\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer<</Size 7/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref


def test_reading_page_one_has_a_time_limit(monkeypatch):
    """Ein PDF von rund 1 KB darf den Abruf nicht stundenlang belegen; ohne Text gilt es nicht als Beilage."""
    import time

    from app import mail_import
    monkeypatch.setattr(mail_import, "TEXT_TIMEOUT", 1, raising=False)
    pdf = form_flood_pdf(600)
    assert len(pdf) < 2000
    t = time.monotonic()
    assert mail_import.extra_kind(pdf, "application/pdf", "anhang.pdf") is None
    assert time.monotonic() - t < 5


def test_slow_attachments_share_one_time_limit(monkeypatch):
    """30 langsame PDFs in einer kleinen Mail hielten den Abruf sonst minutenlang auf."""
    import time

    from app import mail_import
    monkeypatch.setattr(mail_import, "TEXT_TIMEOUT", 1)
    files = [(form_flood_pdf(600), "application/pdf", f"anhang{i}.pdf") for i in range(8)] + [(b"", "application/pdf", "AGB.pdf")]
    t = time.monotonic()
    keep, extras = mail_import.split_extras(files)
    assert time.monotonic() - t < 5
    assert len(keep) == 8 and extras == ["AGB.pdf (AGB)"]


PUNYCODE = b"a" * 250_000 + b"-" + b"a" * 250_000  # Pythons Decoder braucht dafür quadratisch Zeit


def test_slow_charsets_do_not_hold_up_the_import(app, admin):
    import base64
    import time
    head = b"From: a@b.c\r\nMIME-Version: 1.0\r\n"
    fake = FakeImap({
        b"1": head + b"Subject: Text\r\nContent-Type: text/plain; charset=punycode\r\n"
              b"Content-Transfer-Encoding: base64\r\n\r\n" + base64.encodebytes(PUNYCODE),
        b"2": head + b"Subject: Dateiname\r\nContent-Type: application/pdf\r\n"
              b"Content-Disposition: attachment; filename*=punycode''" + PUNYCODE + b"\r\n\r\nx",
        b"3": head + b"Subject: Trenner\r\nContent-Type: multipart/mixed; boundary*=punycode''" + PUNYCODE
              + b"\r\n\r\nx",
    })
    t = time.monotonic()
    r = start_import(app, admin, fake)
    assert time.monotonic() - t < 2
    assert (r["ok"], r["skipped"]) == (True, 3), r
    assert all(e["reason"].startswith("Kein PDF- oder Bild-Anhang") for e in first(admin)["skipped_log"])


@pytest.mark.parametrize("charset", ["utf-7", "UNICODE-1-1-UTF-7", "unicode_escape", "raw_unicode_escape", "idna", "undefined"])
def test_mail_text_is_not_decoded_with_exotic_charsets(charset):
    import email
    raw = f"Content-Type: text/plain; charset={charset}\r\n\r\nSumme +2AA- \\ud800 xn--a".encode()
    assert mail_pdf.body(email.message_from_bytes(raw)) == ("text", "Summe +2AA- \\ud800 xn--a")


def test_overlong_attachment_header_keeps_the_attachment():
    from app.mail_import import parse
    got = attachments(parse(_file_mail('; filename="' + "r" * 50_000 + '.pdf"')))
    assert [m for _, m, _ in got] == ["application/pdf"]
    name = "Rechnung für Anna " + "ä" * 230 + ".pdf"  # längster üblicher Dateiname, prozentkodiert
    from urllib.parse import quote
    got = attachments(parse(_file_mail(f"; filename*=utf-8''{quote(name)}")))
    assert [n for _, _, n in got] == [name]


def test_oversized_mail_text_is_skipped_with_reason(app, admin):
    """Riesige Mailtexte werden nicht ausgewertet; der Grund steht in der Liste."""
    big = html_mail("Riesig", "<p>Rechnung 5, Summe 9,90 €</p>" + "x" * mail_pdf.MAX_HTML)
    r = start_import(app, admin, FakeImap({b"1": big}))
    assert (r["ok"], r["imported"], r["skipped"]) == (True, 0, 1), r
    assert first(admin)["skipped_log"][0]["reason"] == "Kein PDF- oder Bild-Anhang, Mailtext zu groß"


def test_mail_text_in_many_parts_is_limited_as_a_whole():
    import email
    part = b"--x\r\nContent-Type: text/plain\r\n\r\n" + b"rechnung no " * 80_000 + b"\r\n"  # knapp 1 MB
    msg = email.message_from_bytes(b"Content-Type: multipart/mixed; boundary=x\r\n\r\n" + part * 5 + b"--x--")
    assert sum(map(len, mail_pdf._texts(msg)["text"])) <= mail_pdf.MAX_HTML
    assert mail_pdf.too_large(msg)


def test_schedule_survives_a_database_error(app, monkeypatch):
    """Ein Datenbankfehler beim Lesen der Konten darf den Zeitplan nicht bis zum Neustart beenden."""
    mail = MailImporter(app.state.ctx)
    rounds = iter([False, False, True])  # zwei Durchgänge, dann Ende
    monkeypatch.setattr(mail._stop, "wait", lambda seconds: next(rounds))
    answers = iter([RuntimeError("database is locked"), [{"id": "1", "enabled": True}]])

    def accounts():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(mail, "accounts", accounts)
    ran = []
    monkeypatch.setattr(mail, "run", ran.append)
    mail._loop()
    assert ran == ["1"]


def test_lone_surrogates_in_mail_headers(app, family, monkeypatch):
    """Kaputte Kopfzeilen (utf-7) ergeben einzelne Surrogate, die sich nicht als JSON ausliefern lassen."""
    from app import ocr

    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: "")
    admin, anna = family
    subject = (b"Subject: BETREFF", b"Subject: =?utf-7?Q?Rechnung_+2AA-?=")
    pdf = (pdf_bytes(), "application", "pdf", "r.pdf", False)
    fake = FakeImap({
        b"1": message("BETREFF", parts=[pdf]).replace(*subject).replace(b'filename="r.pdf"', b"filename*=utf-7''r%2B2AA-.pdf"),
        b"2": message("BETREFF").replace(*subject),
    })
    ctx = app.state.ctx
    ctx.mail = MailImporter(ctx, connect_fn=lambda cfg: fake)
    me = admin.client.get("/api/users").json()["users"][0]["id"]
    ctx.mail.save(owner_id=me, host="imap.example.com", username="x", password="y")
    r = ctx.mail.run()
    assert (r["imported"], r["skipped"]) == (1, 1), r
    assert first(admin)["skipped_log"][0]["subject"] == "Rechnung ?"
    for person in family:
        docs = person.client.get("/api/docs").json()["documents"]
        assert docs[0]["meta"]["notes"].endswith(": Rechnung ?") and docs[0]["meta"]["original_names"] == ["r?.pdf"]


def test_first_run_of_a_big_mailbox_loses_nothing(app, admin, monkeypatch):
    """Beim ersten Abruf warten alle ungelesenen Nachrichten in der Wiederholliste, egal wie viele es sind."""
    ctx = app.state.ctx
    fake = FakeImap({str(i).encode(): b"" for i in range(1, 651)})
    fetched = []
    monkeypatch.setattr(MailImporter, "_one", lambda self, conn, uid, *a, **kw: fetched.append(int(uid)))
    start_import(app, admin, fake)
    for _ in range(12):
        ctx.mail.run()
    assert sorted(fetched) == list(range(1, 651))
    assert uid_state(app) == {"validity": "42", "last": 650, "retry": []}


def test_reread_lists_the_message_only_once(app, admin):
    """Bricht die Verbindung erst nach der neuen Ablehnung ab, darf der alte Eintrag nicht zusätzlich bleiben."""
    class Aborting(FakeImap):
        broken = False

        def uid(self, cmd, *args):
            if cmd == "STORE" and self.broken:
                raise imaplib.IMAP4.abort("socket error: EOF")
            return super().uid(cmd, *args)

    fake = Aborting({b"1": message("Newsletter")})
    start_import(app, admin, fake)
    fake.broken = True
    assert app.state.ctx.mail.retry(first(admin)["id"], 0)["ok"] is False
    assert [e["subject"] for e in first(admin)["skipped_log"]] == ["Newsletter"]


def test_locked_database_while_checking_attachments_is_retried(app, admin, monkeypatch):
    import sqlcipher3

    def locked(*_):
        raise sqlcipher3.OperationalError("database is locked")

    fake = FakeImap({b"1": message("Rechnung", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])})
    with monkeypatch.context() as m:
        m.setattr(app.state.ctx.virus, "check", locked)
        r = start_import(app, admin, fake)
        assert (r["ok"], r["imported"], r["skipped"]) == (False, 0, 0) and not fake.seen
    assert app.state.ctx.mail.run()["imported"] == 1


HEAD = b"From: evil@x.example\r\nSubject: Rechnung\r\nMIME-Version: 1.0\r\n"
MIXED = b"Content-Type: multipart/mixed; boundary=x\r\n\r\n--x\r\n"


@pytest.mark.parametrize("raw", [
    HEAD + MIXED + b"Content-Type: text/plain\r\n" + b":\r\n" * 1_100_000 + b"\r\nx\r\n",  # viele Zeilen
    HEAD + b"\r\n" + b"\r" * 1_100_000,
    HEAD + MIXED + b"\r\n--x\r\n" * 2000,  # viele Teile
    HEAD + b"Content-Type: message/delivery-status\r\n\r\n" + b"a: b\n\n" * 2000,
    nested_mail(200) + b"\r\n" * 900_000,  # jede Zeile gegen jeden offenen Trenner
], ids=["Zeilen", "CR", "Teile", "Zustellbericht", "verschachtelt"])
def test_mail_bombs_are_refused_and_do_not_block_the_mailbox(app, admin, raw):
    good = message("Rechnung", parts=[(pdf_bytes(), "application", "pdf", "r.pdf", False)])
    fake = FakeImap({b"1": raw, b"2": good})
    t = time.monotonic()
    r = start_import(app, admin, fake)
    assert time.monotonic() - t < 10
    assert (r["ok"], r["imported"], r["skipped"]) == (True, 1, 1), r
    (entry,) = first(admin)["skipped_log"]
    assert entry["reason"] == "Nachricht konnte nicht gelesen werden" and b"1" in fake.seen


def test_defects_do_not_pile_up():
    from app.mail_import import attachments, parse
    msg = parse(HEAD + MIXED + b"Content-Type: text/plain\r\n" + b":\r\n" * 1000 + b"\r\nx\r\n")
    assert [p.defects for p in msg.walk()] == [[], []]
    big = message("Rechnung", parts=[(b"%PDF-" + b"x" * 20_000_000, "application", "pdf", "r.pdf", False)])
    assert len(attachments(parse(big))[0][0]) == 20_000_005  # große, normale Mail


def imap_server(answer):
    """IMAP-Server für genau eine Verbindung; answer(cmd) liefert die Zeilen vor dem abschließenden OK."""
    import socket
    import threading
    srv = socket.create_server(("127.0.0.1", 0))

    def serve():
        with srv, srv.accept()[0] as conn, conn.makefile("rb") as lines:
            conn.sendall(b"* OK hallo\r\n")
            try:
                for line in lines:
                    tag, cmd = line.split(b" ", 1)
                    if cmd.startswith(b"CAPABILITY"):
                        conn.sendall(b"* CAPABILITY IMAP4REV1\r\n")
                    for part in answer(cmd):
                        conn.sendall(part)
                    conn.sendall(tag + b" OK fertig\r\n")
            except OSError:
                pass  # der Client hat aufgelegt

    threading.Thread(target=serve, daemon=True).start()
    return srv.getsockname()[1]


@pytest.mark.parametrize("flood", [
    lambda: iter([b"* 1 FETCH (UID 1 BODY[] {3000000}\r\n"] + [b"x" * 100_000] * 30 + [b")\r\n"]),
    lambda: iter([b"* 1 FETCH (UID 1 BODY[] {600000}\r\n" + b"x" * 600_000 + b")\r\n"] * 5),
    lambda: iter([b"* 1 EXISTS\r\n" * 1000] * 100)], ids=["ein Stück", "viele Stücke", "viele Zeilen"])
def test_mail_server_cannot_send_more_than_the_limit(monkeypatch, flood):
    """Die Größe, die der Server vorher nennt, kann falsch sein."""
    import imaplib

    from app import mail_import
    monkeypatch.setattr(mail_import, "MAX_ANSWER", 1024 * 1024)
    ok = b"* 1 FETCH (UID 1 BODY[] {900000}\r\n" + b"y" * 900_000 + b")\r\n"
    port = imap_server(lambda cmd: flood() if b"FETCH 2" in cmd else iter([ok]) if b"FETCH" in cmd else iter([]))
    conn = mail_import._Imap("127.0.0.1", port, timeout=10)
    conn.login("x", "y")
    conn.state = "SELECTED"
    for _ in range(3):  # die Grenze gilt je Befehl
        assert len(conn.uid("FETCH", b"1", "(BODY.PEEK[])")[1][0][1]) == 900_000
    with pytest.raises(imaplib.IMAP4.abort, match="zu groß"):
        conn.uid("FETCH", b"2", "(BODY.PEEK[])")
    conn.shutdown()


def test_unrequested_answers_do_not_pile_up():
    """imaplib behält Antworten, nach denen niemand gefragt hat, sonst bis zum nächsten Ordner."""
    from app import mail_import
    port = imap_server(lambda cmd: iter([b"* JUNK " + b"z" * 100_000 + b"\r\n"]) if b"STORE" in cmd else iter([]))
    conn = mail_import._Imap("127.0.0.1", port, timeout=10)
    conn.login("x", "y")
    conn.state = "SELECTED"
    for _ in range(5):
        conn.uid("STORE", b"1", "+FLAGS", "(\\Seen)")
    assert sum(len(x) for answers in conn.untagged_responses.values() for x in answers) < 200_000
    conn.shutdown()


def test_huge_header_is_cut_before_parsing():
    from app import mail_import

    class Conn:
        def uid(self, *args):
            head = b"From: Shop <shop@example.com>\r\nSubject: Rechnung\r\n" + b"Subject:\r\n" * 2_000_000
            return "OK", [(b"1 (UID 1 RFC822.SIZE 1234 BODY[HEADER.FIELDS (FROM SUBJECT)] {1}", head)]

    start = time.monotonic()
    size, head = mail_import._size_and_header(Conn(), b"1")
    assert size == 1234 and head["Subject"] == "Rechnung" and "shop@example.com" in head["From"]
    assert time.monotonic() - start < 1


def test_message_larger_than_announced_is_refused(app, admin, monkeypatch):
    from app import mail_import
    monkeypatch.setattr(mail_import, "MAX_MESSAGE", 5000)
    monkeypatch.setattr(mail_import, "_size_and_header", lambda conn, uid: (1000, None))
    r = start_import(app, admin, FakeImap({b"1": message("Rechnung") + b"x" * 5000}))
    assert (r["ok"], r["imported"], r["skipped"]) == (True, 0, 1), r


@pytest.mark.parametrize("cmd", [b"LOGIN", b"SEARCH", b"hallo"], ids=["Anmeldung", "Suche", "Begrüßung"])
def test_dripping_mail_server_is_cut_off(monkeypatch, cmd):
    """Der Timeout des Sockets gilt je Paket: ein Byte alle paar Sekunden hielt früher den Import aller Postfächer auf."""
    import imaplib
    import socket
    import threading

    from app import mail_import

    def drip():
        while True:
            time.sleep(0.1)
            yield b"x"

    if cmd == b"hallo":
        srv = socket.create_server(("127.0.0.1", 0))

        def serve():
            with srv, srv.accept()[0] as conn, contextlib.suppress(OSError):
                for part in drip():
                    conn.sendall(part)
        threading.Thread(target=serve, daemon=True).start()
        port = srv.getsockname()[1]
    else:
        port = imap_server(lambda line: drip() if cmd in line else iter([]))
    monkeypatch.setattr(mail_import, "MAX_WAIT", 1)
    start = time.monotonic()
    with pytest.raises(imaplib.IMAP4.abort, match="Zeitüberschreitung"):
        conn = mail_import._Imap("127.0.0.1", port, timeout=10)
        conn.login("x", "y")
        conn.state = "SELECTED"
        conn.uid("SEARCH", None, "ALL")
    assert time.monotonic() - start < 5


def test_flood_of_message_numbers_is_refused(monkeypatch):
    from app import mail_import
    assert sorted(mail_import._uids([b"3 1 2 2", None, b"12345678901 x4 5"])) == [1, 2, 3, 5]
    monkeypatch.setattr(mail_import, "MAX_UIDS", 1000)
    assert len(mail_import._uids([b" ".join(b"%d" % n for n in range(1000))])) == 1000
    with pytest.raises(RuntimeError, match="Zu viele"):
        mail_import._uids([b" ".join(b"%d" % n for n in range(1001))])


def test_restore_during_a_mail_import(app, admin):
    """Der noch laufende Abruf darf seinen Abrufstand nicht in die eingespielten Daten schreiben: Die Mails seit dem
    Backup gälten sonst als erledigt und ihre Rechnungen fehlten für immer."""
    def bill(n, color):
        return message(f"Rechnung {n}", parts=[(pdf_bytes(color), "application", "pdf", f"rechnung{n}.pdf", False)])

    def count():
        return len(admin.client.get("/api/docs").json()["documents"])

    fake = FakeImap({b"1": bill(1, "white")})
    old = app.state.ctx
    old.mail = MailImporter(old, connect_fn=lambda cfg: fake)
    owner = admin.client.get("/api/status").json()["user"]["id"]
    assert save(admin, {"enabled": True, "host": "imap.example.com", "username": "u", "password": "p", "owner_id": owner}).status_code == 200
    old.mail.run()
    old.ocr.wait(60)
    admin.client.post("/api/backup/passphrase", json={"passphrase": "sehr-lange-passphrase"})
    blob = admin.client.get("/api/backup/download").content
    fake.msgs[b"2"] = bill(2, "yellow")
    old.mail.run()
    old.ocr.wait(60)
    assert count() == 2
    fake.msgs[b"3"] = bill(3, "cyan")
    there, go = threading.Event(), threading.Event()

    def slow(cfg):
        there.set()
        assert go.wait(60)
        return fake

    old.mail._connect = slow
    failed = []

    def run():
        try:
            old.mail.run()
        except sqlcipher3.OperationalError as exc:
            failed.append(exc)

    t = threading.Thread(target=run)
    t.start()
    try:
        assert there.wait(10)
        r = admin.client.post("/api/backup/restore", data={"passphrase": "sehr-lange-passphrase"},
                              files={"file": ("b.slipsnap", blob, "application/octet-stream")})
        assert r.status_code == 200, r.text
    finally:
        go.set()
        t.join(60)
    assert failed
    new = app.state.ctx
    admin.login()
    assert count() == 1 and new.mail.config()["uid_state"]["INBOX"]["last"] == 1
    new.mail._connect = lambda cfg: fake
    assert new.mail.run()["imported"] == 2
    new.ocr.wait(60)
    assert count() == 3


def test_mail_text_pdf_has_the_size_limit_of_an_upload(app, admin):
    """WebP-Bilder werden im PDF verlustfrei gepackt: aus wenigen MB Mail wurde rund das 14-Fache."""
    import numpy as np

    m = EmailMessage()
    m["From"], m["Subject"] = "shop@example.com", "Ihre Rechnung"
    m.set_content("x")
    m.add_alternative('<p>Rechnung Nr. 100200 Summe 9,90 EUR</p><img src="cid:i">', subtype="html")
    buf = io.BytesIO()
    noise = np.random.default_rng(1).integers(0, 255, (300, 300, 3), "uint8")
    Image.fromarray(noise).resize((1200, 1200), Image.BICUBIC).save(buf, "WEBP", quality=10)
    m.get_payload()[1].add_related(buf.getvalue(), "image", "webp", cid="<i>")
    assert len(m.as_bytes()) < 500_000
    c = app.state.ctx
    c.settings = dataclasses.replace(c.settings, max_upload_mb=1)
    c.mail = MailImporter(c, connect_fn=lambda cfg: FakeImap({b"1": m.as_bytes()}))
    owner = admin.client.get("/api/status").json()["user"]["id"]
    save(admin, {"enabled": True, "host": "imap.example.com", "username": "u", "password": "p", "owner_id": owner})
    r = c.mail.run()
    assert (r["imported"], r["skipped"]) == (0, 1)
    assert c.mail.config()["skipped_log"][0]["reason"] == "Mailtext konnte nicht als PDF gespeichert werden"


def test_stored_password_is_not_sent_to_another_server(app, admin):
    owner = admin.client.get("/api/status").json()["user"]["id"]
    body = {"enabled": True, "host": "imap.example.com", "username": "u", "password": "geheim", "owner_id": owner}
    assert save(admin, body).status_code == 200
    body.pop("password")
    assert save(admin, {**body, "name": "Neu"}).status_code == 200
    for change in ({"host": "imap.example.org"}, {"port": 1993}, {"host": "imap.example.org", "enabled": False}):
        r = save(admin, {**body, **change})
        assert r.status_code == 400 and "Passwort" in r.json()["detail"]
    acc = app.state.ctx.mail.config()
    assert (acc["host"], acc["password"], acc["name"]) == ("imap.example.com", "geheim", "Neu")
    assert save(admin, {**body, "host": "imap.example.org", "password": "neu"}).status_code == 200
