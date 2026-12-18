"""E-Mail-Import mit einem nachgebauten IMAP-Server."""
import io
from email.message import EmailMessage

from PIL import Image

from app.mail_import import MailImporter, attachments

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


class FakeImap:
    def __init__(self, msgs):
        self.msgs = dict(msgs)  # uid -> bytes
        self.seen = set()
        self.logged_out = False

    def select(self, folder):
        return ("OK", [b"1"]) if folder == '"INBOX"' else ("NO", [b""])

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            return "OK", [b" ".join(u for u in self.msgs if u not in self.seen)]
        if cmd == "FETCH":
            return "OK", [(b"1 (BODY[] {n}", self.msgs[args[0]]), b")"]
        if cmd == "STORE":
            self.seen.add(args[0])
            return "OK", [b""]
        raise AssertionError(cmd)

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
    assert log[0]["reason"] == "Kein PDF- oder Bild-Anhang" and log[0]["parts"] == ["text/plain"]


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
            return "OK", [b" ".join(u for u in msgs if (self.current, u) not in self.seen)]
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
        "Junk": {b"7": message("ASFINAG Rechnung", parts=[(pdf_bytes("gray"), "application", "octet-stream", "RE.pdf", False)])},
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
    assert r["imported"] == 1 and r["skipped"] == 2
    assert r["ok"] is False and r["error"] == "x: Ordner nicht gefunden: Gibtsnicht"
    log = first(admin)["skipped_log"]
    reasons = {e["subject"]: (e["folder"], e["reason"]) for e in log}
    assert reasons["Newsletter"] == ("INBOX", "Kein PDF- oder Bild-Anhang")
    assert reasons["ASFINAG Rechnung"] == ("Junk", "Spam-Ordner: wird nur mit eingeschaltetem Virenscan übernommen")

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
    fake.folders["Junk"][b"9"] = message("Foto", parts=[(jpeg_bytes() * 40, "image", "jpeg", "x.jpg", False)])
    r = admin.client.post("/api/mail-import/run").json()
    assert r["imported"] == 1 and r["skipped"] == 2
    docs = {d["meta"]["notes"]: d["meta"]["tags"] for d in admin.client.get("/api/docs").json()["documents"]}
    assert docs["Per E-Mail von rechnung@shop.example: ASFINAG Rechnung 2"] == ["E-Mail", "Spam"]
    assert docs["Per E-Mail von rechnung@shop.example: Strom"] == ["E-Mail"]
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
