"""E-Mail-Import mit einem nachgebauten IMAP-Server."""
import io
from email.message import EmailMessage

from PIL import Image

from app.mail_import import MailImporter, attachments

from conftest import jpeg_bytes


def pdf_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (600, 800), "white").save(buf, "PDF")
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
    r = admin.client.post("/api/mail-import", json={"enabled": True, "host": "imap.example.com"})
    assert r.status_code == 400
    r = admin.client.post("/api/mail-import", json={
        "enabled": True, "host": "imap.example.com", "username": "belege@example.com",
        "password": "geheim", "owner_id": anna_id, "interval": 15})
    assert r.status_code == 200 and r.json()["has_password"] is True and "password" not in r.json()
    # Passwort bleibt beim Speichern ohne Passwort erhalten
    r = admin.client.post("/api/mail-import", json={
        "enabled": True, "host": "imap.example.com", "username": "belege@example.com",
        "owner_id": anna_id, "interval": 30})
    assert r.status_code == 200 and r.json()["has_password"] is True
    assert admin.client.post("/api/mail-import", json={"interval": 7}).status_code == 422
    assert admin.client.post("/api/mail-import", json={"host": "evil host;"}).status_code == 422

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
    assert admin.client.get("/api/mail-import").json()["last_result"]["imported"] == 0


def test_import_errors_are_reported(app, admin):
    ctx = app.state.ctx

    def broken(cfg):
        raise OSError("Verbindung abgelehnt")

    ctx.mail = MailImporter(ctx, connect_fn=broken)
    r = ctx.mail.run()
    assert r["ok"] is False and "Besitzer" in r["error"]
    ctx.mail.save(owner_id=1)
    r = ctx.mail.run()
    assert r["ok"] is False and r["error"].startswith("Server nicht erreichbar")
