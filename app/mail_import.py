"""E-Mail-Import: Rechnungsanhänge aus einem IMAP-Postfach übernehmen.

Läuft am Server ohne angemeldeten Benutzer. Der Server kennt keine Benutzerschlüssel,
daher werden importierte Dokumente immer „für alle“ gespeichert, im Namen des in den
Einstellungen gewählten Benutzers. Der Besitzer kann sie danach auf „nur für mich“ stellen.
"""
from __future__ import annotations

import base64
import contextlib
import email
import hashlib
import imaplib
import io
import itertools
import json
import logging
import re
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.message import Message
from email.parser import BytesHeaderParser
from email.policy import Compat32
from email.utils import parseaddr
from pathlib import Path

import sqlcipher3

from . import limits, mail_pdf, ocr, textsafe

log = logging.getLogger("slipsnap.mail")

SETTINGS_KEY = "mail_import"
ALLOWED = {"application/pdf", "image/jpeg", "image/png", "image/heic", "image/heif", "image/webp"}
EXT = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
       ".heic": "image/heic", ".webp": "image/webp"}
MIN_IMAGE = 30 * 1024  # kleinere Bilder sind meist Logos/Signaturen
MAX_REASON = 500  # Zeichen; der Grund nennt Dateinamen aus der Mail
MAX_PER_RUN = 50
MAX_MESSAGE = 50 * 1024 * 1024  # größere Nachrichten werden nicht abgeholt (Schutz vor Speicher-Überlauf)
# Python legt je Zeile, Kopfzeile und Teil Objekte an (bis zum 150-Fachen der Größe) und prüft jede Zeile gegen alle
# offenen Trenner. Eine echte Mail mit 50 MB hat höchstens 850.000 Zeilen, eine Handvoll „multipart“ und Teile.
MAX_LINES = 1_000_000
MAX_ANSWER = MAX_MESSAGE + 10 * 1024 * 1024  # Antwort des Mailservers auf einen Befehl
MAX_WAIT = 1800  # Sekunden, die eine Verbindung insgesamt auf den Mailserver warten darf
MAX_UIDS = 1_000_000  # Nachrichten je Ordner
MAX_MULTIPART = 100
MAX_HEAD = 64 * 1024  # Byte; Absender und Betreff
MAX_PARTS = 1000
SKIP_LOG = 20  # so viele nicht übernommene Nachrichten werden zur Kontrolle angezeigt
MAX_HEADER = 2000  # Zeichen je Kopfzeile; decode_header braucht quadratisch Zeit und hält dabei alle Threads an
MAX_CONTENT_HEADER = 10_000  # Zeichen; reicht für jeden echten Dateinamen, auch prozentkodiert
# Absender schreiben PDF-Anhänge oft mit falschem oder allgemeinem Typ
PDF_ALIASES = {"application/x-pdf", "application/acrobat", "application/vnd.pdf", "text/pdf", "text/x-pdf",
               "application/octet-stream", "binary/octet-stream", "application/download",
               "application/force-download", "application/x-download", "application/unknown"}
INTERVALS = (5, 15, 30, 60)
GONE = "E-Mail nicht mehr im Postfach (gelöscht oder verschoben)"
KNOWN = "Diese Datei ist schon gespeichert"  # Anfang der Meldung aus routes_docs.known_files


def _text(value: str | None) -> str:
    if not value:
        return ""
    value = str(value)[:MAX_HEADER]
    try:
        return textsafe.clean(str(make_header(decode_header(value))))
    except Exception:  # noqa: BLE001
        return textsafe.clean(value)


class _Policy(Compat32):
    """Kürzt überlange Content-Kopfzeilen: Trenner, Zeichensatz und Dateiname zerlegt Python mit quadratischem Aufwand."""

    def header_source_parse(self, sourcelines):
        name, value = super().header_source_parse(sourcelines)
        return name, value[:MAX_CONTENT_HEADER] if name.lower() in ("content-type", "content-disposition") else value

    def register_defect(self, obj, defect):
        """Verwerfen: jede fehlerhafte Zeile gäbe sonst ein Objekt."""


def parse(raw: bytes) -> Message:
    """Nachricht zerlegen. ValueError, wenn sie so gebaut ist, dass das Zerlegen Speicher oder Minuten kostet."""
    lines = raw.count(b"\n") + raw.count(b"\r") - raw.count(b"\r\n")
    if lines > MAX_LINES or len(re.findall(rb"(?i)multipart/", raw)) > MAX_MULTIPART:
        raise ValueError("ungewöhnlich aufgebaut")
    parts = itertools.count(1)

    def part(policy):
        if next(parts) > MAX_PARTS:
            raise ValueError("zu viele Teile")
        return Message(policy=policy)

    return email.message_from_bytes(raw, policy=_Policy(message_factory=part))


def _sender(msg: Message) -> str:
    """Adresse des Absenders, sonst sein Name."""
    value = _text(msg.get("From"))
    try:
        name, addr = parseaddr(value)
    except RecursionError:  # hunderte verschachtelte Klammern
        return value[:200]
    return addr or name


def _sniff(data: bytes) -> str | None:
    if data[:5] == b"%PDF-":
        return "application/pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


def parts_summary(msg: Message) -> list[str]:
    """Kurzbeschreibung aller Teile einer Nachricht, für die Anzeige „nicht übernommen“."""
    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = (_text(part.get_filename()) or "")[:200]
        out.append(f"{(part.get_content_type() or '?').lower()}{f' ({name})' if name else ''}")
    return out[:10]


def attachments(msg: Message) -> list[tuple[bytes, str, str]]:
    """(Daten, MIME, Dateiname) aller brauchbaren Anhänge."""
    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = _text(part.get_filename()) or ""
        mime = (part.get_content_type() or "").lower()
        if mime not in ALLOWED and name:
            mime = EXT.get("." + name.rsplit(".", 1)[-1].lower(), mime)
        if mime not in ALLOWED and (mime in PDF_ALIASES or name):
            sniffed = _sniff(part.get_payload(decode=True) or b"")
            mime = sniffed or mime
        if mime not in ALLOWED:
            continue
        data = part.get_payload(decode=True) or b""
        if mime == "application/pdf" and data[:5] != b"%PDF-" and b"%PDF-" not in data[:1024]:
            continue  # als PDF bezeichnet, ist aber keins
        disp = (part.get_content_disposition() or "").lower()
        if mime.startswith("image/") and (disp != "attachment" or len(data) < MIN_IMAGE):
            continue
        out.append((data, mime, name or "anhang"))
    return out


MIN_PHOTO_SIDE = 480  # kürzere Seite in Pixeln (iPhone-Größe „Mittel“); Logos und Banner sind schmäler
BULK_HEADERS = ("List-Unsubscribe", "List-Id", "Auto-Submitted")
# Gestaltete Mail oder Firmensignatur (Outlook, Gmail, Thunderbird): eingebettete Bilder gehören dort zum Layout
DESIGNED = re.compile(r"<table|class=[\"']?(?:msonormal|gmail_signature|moz-signature)", re.I)


def _is_photo(data: bytes) -> bool:
    """HEIC (kommt nur aus der Kamera) oder ein Bild in Fotogröße; liest nur die Kopfdaten, ohne zu dekodieren."""
    from PIL import Image

    from .storage import is_heif, jpeg_bomb
    if len(data) < MIN_IMAGE:
        return False
    if is_heif(data):
        return True
    if jpeg_bomb(data):
        return False
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG",)) as im:
            return min(im.size) >= MIN_PHOTO_SIDE
    except Exception:  # noqa: BLE001
        return False


def inline_photos(msg: Message) -> list[tuple[bytes, str, str]]:
    """Fotos, die die iPhone-Mail-App in den Text einbettet („inline“) statt sie anzuhängen.

    Nur JPEG/HEIC in Fotogröße aus schlichten, persönlichen Mails, keine Newsletter, Shopmails und Signaturen."""
    if any(msg.get(h) for h in BULK_HEADERS) or (msg.get("Precedence") or "").strip().lower() in ("bulk", "list", "junk") \
            or any(DESIGNED.search(p) for p in mail_pdf.html_parts(msg)):
        return []
    out = []
    for part in msg.walk():
        mime = (part.get_content_type() or "").lower()
        if part.is_multipart() or mime not in ("image/jpeg", "image/heic", "image/heif"):
            continue
        data = part.get_payload(decode=True) or b""
        if _is_photo(data):
            out.append((data, mime, _text(part.get_filename()) or "foto"))
    return out


_BILL = r"(?:rechnung|honorarnote|vorschreibung|quittung|beleg|invoice|receipt)"
_ENCLOSED = r"\b(?:anbei|beiliegend|im anhang|angehängt|als pdf|als anhang|attached|attachment)\b"
ENCLOSED_BILL = re.compile(rf"{_ENCLOSED}.{{0,80}}{_BILL}|{_BILL}.{{0,80}}{_ENCLOSED}", re.I)


def attachment_lost(msg: Message) -> bool:
    """Weitergeleitete Rechnungsmail, bei der das PDF beim Weiterleiten verloren ging?

    Nur wenn die Mail ausschließlich aus Text besteht und eine beigelegte Rechnung ankündigt oder eine Lücke hat:
    Apple Mail setzt vor und nach jedem Anhang einen HTML-Teil, zwei direkt hintereinander heißen, dass dazwischen
    etwas fehlt."""
    parts = [p for p in msg.walk() if not p.is_multipart()]
    kinds = [(p.get_content_type() or "").lower() for p in parts]
    if any(k not in ("text/plain", "text/html") for k in kinds) or any(p.get_filename() for p in parts):
        return False
    text, subject = mail_pdf.detect_text(msg), _text(msg.get("Subject"))
    if not mail_pdf.is_forwarded(text, subject):
        return False
    gap = any(a == b == "text/html" for a, b in zip(kinds, kinds[1:]))
    return bool(ENCLOSED_BILL.search(text) or (gap and re.search(_BILL, subject, re.I)))


# Beilagen, die mit Rechnungen mitgeschickt werden (AGB, Widerrufsbelehrung, Datenschutz …).
# Erkannt am Dateinamen oder an der Überschrift auf Seite 1 eines PDFs.
INVOICE_NAME = re.compile(r"rechnung|invoice|beleg|quittung|receipt|gutschrift|bestell|order|faktura|lieferschein", re.I)
EXTRA_NAME = re.compile(
    r"(?<![a-zäöü])agbs?(?![a-zäöü])|gesch(ä|ae)ftsbedingungen|bedingungen|terms|conditions|"
    r"widerruf|r(ü|ue)cktritt|datenschutz|privacy|dsgvo|gdpr|impressum|cancellation|withdrawal|"
    r"preisblatt|preisliste|produktinformation|leistungsbeschreibung", re.I)
EXTRA_HEADING = re.compile(
    r"allgemeinen? gesch(ä|ae)ftsbedingungen|(nutzungs|vertrags|liefer|teilnahme)bedingungen|"
    r"widerrufs(belehrung|formular|recht)|muster-widerrufsformular|datenschutz(erkl(ä|ae)rung|hinweise?|information(en)?)|"
    r"terms (and|&) conditions|terms of (service|use|sale)|privacy (policy|notice)|general terms", re.I)
# Rechnungsmerkmale: steht eines davon auf Seite 1, ist es keine reine Beilage
INVOICE_TEXT = re.compile(r"rechnungs?[- ]?(nummer|nr)|rechnung nr|invoice (no|number|#)|gesamtbetrag|zahlbetrag|"
                          r"rechnungsbetrag|summe brutto|total amount", re.I)
EXTRA_LABELS = (("agb", "AGB"), ("bedingungen", "AGB"), ("terms", "AGB"), ("conditions", "AGB"),
                ("widerruf", "Widerrufsbelehrung"), ("withdrawal", "Widerrufsbelehrung"),
                ("cancellation", "Widerrufsbelehrung"), ("datenschutz", "Datenschutz"), ("privacy", "Datenschutz"))


TEXT_TIMEOUT = 10  # Sekunden für den Text von Seite 1 aller PDFs einer Mail; ein PDF von 8 KB kann sonst Stunden dauern


def _first_page_text(data: bytes, timeout: float | None, *options: str) -> str:
    try:
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "doc.pdf"
            pdf.write_bytes(data)
            res = limits.run(["pdftotext", *options, "-l", "1", str(pdf), "-"], timeout=timeout or TEXT_TIMEOUT,
                             file=ocr.MAX_PDF_TEXT)
        return res.stdout.decode("utf-8", "replace") if res.returncode == 0 else ""
    except (subprocess.SubprocessError, OSError):  # unlesbar: lieber übernehmen
        return ""


def _label(text: str) -> str:
    low = text.lower()
    return next((lbl for key, lbl in EXTRA_LABELS if key in low), "Beilage")


def extra_kind(data: bytes, mime: str, name: str, timeout: float | None = None) -> str | None:
    """Art der Beilage (z. B. „AGB“), wenn der Anhang keine Rechnung ist, sonst None."""
    plain = re.sub(r"[_\-.]+", " ", name.rsplit(".", 1)[0])
    if INVOICE_NAME.search(plain):
        return None
    if EXTRA_NAME.search(plain):
        return _label(plain)
    if mime != "application/pdf" or (timeout is not None and timeout <= 0):
        return None
    # Überschrift ganz oben, nicht ein Verweis im Fließtext – sowohl nach der Lage auf der Seite als auch in der
    # Reihenfolge des PDFs (-raw): Hinweise am Rand oder in der Fußzeile einer Rechnung stehen nur in einer davon oben
    for options in ((), ("-raw",)):
        text = " ".join(_first_page_text(data, timeout, *options).split())
        m = EXTRA_HEADING.search(text[:150])
        if not m or INVOICE_TEXT.search(text):
            return None
    return _label(m.group(0))


def split_extras(files: list[tuple[bytes, str, str]]) -> tuple[list, list[str]]:
    """Trennt Beilagen ab. Ergebnis: (übrige Anhänge, ["agb.pdf (AGB)", …])."""
    keep, extras = [], []
    end = time.monotonic() + TEXT_TIMEOUT
    for f in files:
        kind = extra_kind(*f, timeout=end - time.monotonic())
        if kind:
            extras.append(f"{f[2]} ({kind})")
        else:
            keep.append(f)
    return keep, extras


class _Bounded:
    """Begrenzt, was der Mailserver auf einen Befehl hin senden darf: imaplib sammelt sonst alles im Speicher,
    egal welche Größe er vorher genannt hat. Auch die Wartezeit: Der Timeout des Sockets gilt nur je Paket, ein Byte alle
    20 Sekunden hielte den Import aller Postfächer auf."""
    _left = MAX_ANSWER
    _waited = 0.0

    @contextlib.contextmanager
    def _limited(self):
        late, start = threading.Event(), time.monotonic()

        def cut():
            late.set()
            # Nur trennen, nicht schließen (siehe ai_vision._fetch); bei TLS am Socket darunter
            with contextlib.suppress(OSError):
                socket.socket.shutdown(self.sock, socket.SHUT_RDWR)

        timer = threading.Timer(max(MAX_WAIT - self._waited, 0), cut)
        timer.daemon = True
        timer.start()
        try:
            yield
        except (OSError, imaplib.IMAP4.error) as exc:
            if late.is_set():
                raise self.abort("Zeitüberschreitung") from exc
            raise
        finally:
            timer.cancel()
            self._waited += time.monotonic() - start

    def _connect(self):  # Begrüßung
        with self._limited():
            super()._connect()

    def _simple_command(self, name, *args):
        with self._limited():
            return super()._simple_command(name, *args)

    def _count(self, n: int) -> None:
        self._left -= n
        if self._left < 0:
            raise self.abort("Antwort des Mailservers zu groß")

    def send(self, data):
        self._left = MAX_ANSWER
        self.untagged_responses.clear()  # Unverlangtes sammelt imaplib sonst bis zum nächsten Ordner
        super().send(data)

    def read(self, size):
        self._count(size)
        return super().read(size)

    def readline(self):
        line = super().readline()
        self._count(len(line) + 100)  # auch viele kurze Zeilen belegen Speicher
        return line


class _Imap(_Bounded, imaplib.IMAP4):
    pass


class _ImapSsl(_Bounded, imaplib.IMAP4_SSL):
    pass


def connect(cfg: dict) -> imaplib.IMAP4:
    host, port = cfg["host"], int(cfg.get("port") or 993)
    ctx = ssl.create_default_context()
    if cfg.get("security", "ssl") == "ssl":
        conn = _ImapSsl(host, port, ssl_context=ctx, timeout=30)
    else:
        conn = _Imap(host, port, timeout=30)
        conn.starttls(ssl_context=ctx)
    conn.login(cfg["username"], cfg["password"])
    return conn


class MailImporter:
    def __init__(self, ctx, connect_fn=connect):
        self.ctx = ctx
        self._connect = connect_fn
        self._lock = threading.Lock()
        self._cfg_lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- Einstellungen ---------------------------------------------------------
    # Gespeichert wird {"accounts": [Konto, …]}. Ein Konto enthält Zugangsdaten, Ordner, Besitzer, Intervall,
    # letzten Abruf und die Liste „Nicht übernommen“. Ältere Installationen hatten ein einziges Konto direkt
    # unter SETTINGS_KEY: das wird beim Lesen zum ersten Konto (id „1“).
    def accounts(self) -> list[dict]:
        cfg = self.ctx.settings_store.get(SETTINGS_KEY, {}) or {}
        if "accounts" in cfg:
            return list(cfg["accounts"])
        if any(cfg.get(k) for k in ("host", "username", "password", "owner_id", "enabled")):
            return [{**cfg, "id": "1"}]
        return []

    def _write(self, accounts: list[dict]) -> None:
        self.ctx.settings_store.set(SETTINGS_KEY, {"accounts": accounts})

    def account(self, account_id: str) -> dict | None:
        return next((a for a in self.accounts() if a["id"] == account_id), None)

    def add_account(self, **fields) -> dict:
        with self._cfg_lock:
            accounts = self.accounts()
            new_id = str(max((int(a["id"]) for a in accounts if str(a["id"]).isdigit()), default=0) + 1)
            acc = {**fields, "id": new_id}
            self._write(accounts + [acc])
            return acc

    def update_account(self, account_id: str, **changes) -> dict:
        with self._cfg_lock:
            accounts = self.accounts()
            for i, a in enumerate(accounts):
                if a["id"] == account_id:
                    accounts[i] = {**a, **changes, "id": account_id}
                    self._write(accounts)
                    return accounts[i]
        raise KeyError(account_id)

    def delete_account(self, account_id: str) -> bool:
        with self._cfg_lock:
            accounts = self.accounts()
            rest = [a for a in accounts if a["id"] != account_id]
            self._write(rest)
            return len(rest) != len(accounts)

    def config(self) -> dict:
        """Erstes Konto (für Tests und einfache Aufrufer)."""
        accounts = self.accounts()
        return accounts[0] if accounts else {}

    def save(self, **changes) -> dict:
        """Erstes Konto ändern bzw. anlegen."""
        first = self.config()
        return self.update_account(first["id"], **changes) if first else self.add_account(**changes)

    # --- Hinweise für Admins -----------------------------------------------------
    def warnings(self) -> list[dict]:
        """Hinweise für die Startseite: Postfach lässt sich nicht abrufen, Rechnungsmail wurde nicht übernommen.

        „once“: der Browser blendet den Hinweis nach dem Öffnen aus, bis sich die id ändert."""
        out = []
        now = datetime.now()
        hour_ago, month_ago = ((now - d).isoformat() for d in (timedelta(hours=1), timedelta(days=30)))
        for acc in self.accounts():
            if not acc.get("enabled"):
                continue
            href = f"#/email-import/{acc['id']}"
            last = acc.get("last_result") or {}
            error = last.get("error") or "Fehler"
            # Mailserver oder Virenscan kurz weg: erst melden, wenn es länger dauert
            if last and not last.get("ok") and not (
                    "nicht erreichbar" in error and (acc.get("failing_since") or "") > hour_ago):
                name = acc.get("name") or acc.get("username") or acc.get("host") or "Postfach"
                out.append({"id": f"mail-error-{acc['id']}", "title": "E-Mail-Import klappt nicht",
                            "text": f"{name}: {error}", "href": href})
            missed = [e for e in acc.get("skipped_log") or [] if e.get("at", "") > month_ago and _worth_a_hint(e)]
            if missed:
                newest = max(missed, key=lambda e: e["at"])
                n = sum(e["at"][:10] == newest["at"][:10] for e in missed)  # am selben Tag
                # mit UID statt Zeitpunkt: gleichnamige Mails verdrängen sich in der Liste, „at“ wäre jedes Mal neu
                out.append({"id": f"mail-refused-{acc['id']}-{newest['folder']}-{newest.get('uid') or newest['at']}",
                            "title": f"{n} E-Mails nicht übernommen" if n > 1 else "E-Mail nicht übernommen",
                            "text": f"{newest['subject']}: {newest['reason']}"[:MAX_REASON + 300], "href": href, "once": True})
        return textsafe.clean_all(out)  # Einträge älterer Versionen sind nicht gesäubert

    # --- Zeitplan ----------------------------------------------------------------
    def start(self) -> None:
        if not self._thread:
            self._thread = threading.Thread(target=self._loop, name="mail-import", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(60):
            try:
                accounts = self.accounts()
            except Exception:  # noqa: BLE001
                log.exception("E-Mail-Import fehlgeschlagen")
                continue
            for acc in accounts:
                try:
                    if not acc.get("enabled"):
                        continue
                    last = acc.get("last_run")
                    every = int(acc.get("interval") or 15)
                    if last and (datetime.now() - datetime.fromisoformat(last)).total_seconds() < every * 60:
                        continue
                    self.run(acc["id"])
                except Exception:  # noqa: BLE001
                    log.exception("E-Mail-Import fehlgeschlagen")

    # --- Abruf -------------------------------------------------------------------
    def run(self, account_id: str | None = None) -> dict:
        """Holt ungelesene Nachrichten und legt pro Nachricht mit Anhängen ein Dokument an.

        Ohne account_id: das erste Konto (bzw. bei run_all alle eingeschalteten)."""
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "error": "Läuft bereits"}
        try:
            acc = self.account(account_id) if account_id else self.config()
            if not acc:
                return {"ok": False, "imported": 0, "skipped": 0,
                        "error": "Konto nicht gefunden" if account_id else "Kein E-Mail-Konto eingerichtet"}
            return self._run(acc)
        finally:
            self._lock.release()

    def run_all(self) -> dict:
        """Alle eingeschalteten Konten nacheinander abrufen; Summen und erster Fehler."""
        total = {"ok": True, "imported": 0, "skipped": 0, "error": None}
        for acc in self.accounts():
            if not acc.get("enabled"):
                continue
            r = self.run(acc["id"])
            total["imported"] += r.get("imported", 0)
            total["skipped"] += r.get("skipped", 0)
            if not r.get("ok"):
                total["ok"] = False
                label = acc.get("name") or acc.get("username") or acc["id"]
                total["error"] = total["error"] or f"{label}: {r.get('error')}"
        return total

    def _run(self, cfg: dict) -> dict:
        account_id = cfg["id"]
        result = {"ok": True, "imported": 0, "skipped": 0, "error": None}
        skipped_log = list(cfg.get("skipped_log") or [])
        cur: dict = {}  # UID und UIDVALIDITY der gerade bearbeiteten Nachricht (für „Neu einlesen“)
        open_: list = []  # ihr früherer Eintrag und der Zählerstand zu Beginn

        def begin(uid, validity, folder, old=None):
            """Nächste Nachricht. Ein früherer Eintrag dazu (old bzw. gleiche UID) kommt weg; bleibt sie abgelehnt,
            behält der neue Eintrag Zeitpunkt, Absender und Betreff."""
            cur.clear()
            where = {"folder": folder, "uid": uid, "validity": validity}
            old = old or next((e for e in skipped_log if all(e.get(k) == v for k, v in where.items())), None)
            open_[:] = [old, result["imported"] + result["skipped"]]
            if old:
                skipped_log[:] = [e for e in skipped_log if e != old]
                cur.update({k: old[k] for k in ("at", "from", "subject", "parts") if old.get(k)})
            cur.update(uid=uid, validity=validity)
            if folder in self._junk:
                cur["junk"] = True

        def note_skip(msg, reason, folder, parts=None):
            result["skipped"] += 1
            entry = {"at": datetime.now().isoformat(timespec="seconds"), "folder": folder,
                     "from": _sender(msg)[:200] if msg is not None else "",
                     "subject": _text(msg.get("Subject")).strip()[:200] if msg is not None else "",
                     "reason": reason[:MAX_REASON],
                     "parts": parts if parts is not None else (parts_summary(msg) if msg is not None else []),
                     **cur}
            same = ("folder", "from", "subject", "reason")  # wiederholte Versuche nur einmal anzeigen
            skipped_log[:] = [e for e in skipped_log if any(e.get(k) != entry[k] for k in same)]
            skipped_log.insert(0, entry)

        def finish(**changes):
            now = datetime.now().isoformat(timespec="seconds")
            if not cfg.get("_retry"):  # „Neu einlesen“ einer einzelnen Mail ist kein Abruf des Postfachs
                changes.update(last_run=now, last_result={k: result[k] for k in ("ok", "imported", "skipped", "error")},
                               failing_since=None if result["ok"] else cfg.get("failing_since") or now)
            self.update_account(account_id, **changes)
            return result

        blocked = self.ctx.virus.blocker()  # Anhänge werden immer zuerst auf Viren geprüft
        if blocked:
            # Ohne Virenscan wird nichts abgeholt: die E-Mails kommen beim nächsten Abruf dran.
            result.update(ok=False, error=blocked)
            return finish()
        state = dict(cfg.get("uid_state") or {})
        retry_entry = cfg.get("_retry")  # „Neu einlesen“ einer einzelnen Nachricht
        try:
            owner = self._owner(cfg.get("owner_id"))
            conn = self._connect(cfg)
            try:
                if retry_entry:
                    self._retry_one(conn, cfg, retry_entry, owner, result, note_skip, begin)
                else:
                    self._new_messages(conn, cfg, state, owner, result, note_skip, begin)
            finally:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            log.warning("E-Mail-Import: %s", exc)
            result.update(ok=False, error=_message(exc))
            if open_ and open_[0] and result["imported"] + result["skipped"] == open_[1]:
                skipped_log.append(open_[0])  # Verbindung weg: die Nachricht bleibt in der Liste
        skipped_log.sort(key=lambda e: e.get("at") or "", reverse=True)
        return finish(skipped_log=skipped_log[:SKIP_LOG], uid_state=state)

    def _new_messages(self, conn, cfg, state, owner, result, note_skip, begin) -> None:
        """Neue Nachrichten aller Ordner verarbeiten, egal ob gelesen oder ungelesen.

        SlipSnap merkt sich je Ordner die höchste verarbeitete UID (samt UIDVALIDITY) und Nachrichten, die
        nochmals versucht werden sollen. Beim allerersten Abruf eines Ordners (oder wenn der Server die UIDs
        neu vergeben hat) werden wie früher nur ungelesene Nachrichten geholt, damit nicht das ganze Postfach
        auf einmal importiert wird."""
        folders = self.folders(conn, cfg)
        missing = []
        budget = MAX_PER_RUN
        for folder in folders:
            typ, _ = conn.select(_quote(folder))
            if typ != "OK":
                missing.append(folder)
                continue
            validity = _uidvalidity(conn)
            st = state.get(folder)
            again: list[int] = []
            known = bool(st) and st.get("validity") == validity and "last" in st
            if not known:
                typ, data = conn.uid("SEARCH", None, "UNSEEN")
                todo = _uids(data) if typ == "OK" else []
                typ, data = conn.uid("SEARCH", None, "ALL")
                top = max(_uids(data) or [0]) if typ == "OK" else 0
                st = {"validity": validity, "last": 0, "retry": []}
                start_last = top
            else:
                typ, data = conn.uid("SEARCH", None, f"UID {int(st['last']) + 1}:*")
                todo = [u for u in (_uids(data) if typ == "OK" else []) if u > int(st["last"])]
                again = [int(u) for u in st.get("retry") or []]
                if again:
                    # Inzwischen gelöscht oder verschoben: vermerken und nicht weiter versuchen
                    typ, data = conn.uid("SEARCH", None, "ALL")
                    gone = set(again) - set(_uids(data)) if typ == "OK" else set()
                    for uid in sorted(gone):
                        begin(uid, validity, folder)
                        note_skip(None, GONE, folder)
                    again = [u for u in again if u not in gone]  # Reihenfolge bleibt: reihum
                start_last = int(st["last"])
            # Neue Nachrichten zuerst, und nur sie zählen für die folgenden Ordner: sonst hielten 50 Nachrichten,
            # die immer wieder scheitern, alle neuen auf
            todo = sorted(todo) + again
            run_now = todo[:budget]
            budget -= min(budget, len(todo) - len(again))
            retry = []

            def save(done):
                """Was noch nicht dran kam: neuere über „last“, ältere über die Wiederholliste."""
                last = max([start_last] + run_now[:done])
                state[folder] = {"validity": validity, "last": last,
                                 "retry": [u for u in todo[done:] if u <= last] + retry}

            for done, uid in enumerate(run_now, 1):
                begin(uid, validity, folder)
                outcome = self._one(conn, str(uid).encode(), folder, owner, result, note_skip,
                                    junk=folder in self._junk, skip_extras=cfg.get("skip_extras", True),
                                    body_pdf=cfg.get("body_pdf", True))
                if outcome == "retry":
                    retry.append(uid)
                if known:  # damit sie auch erledigt ist, wenn die Verbindung bei einer späteren abbricht
                    save(done)
            save(len(run_now))
            if budget <= 0:
                break
        if missing:
            result.update(ok=False, error="Ordner nicht gefunden: " + ", ".join(missing))

    def retry(self, account_id: str, index: int) -> dict:
        """Eine Nachricht aus der Liste „Nicht übernommen“ neu einlesen (unabhängig von gelesen/ungelesen)."""
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "imported": 0, "skipped": 0, "error": "Läuft bereits"}
        try:
            acc = self.account(account_id)
            if not acc:
                return {"ok": False, "imported": 0, "skipped": 0, "error": "Konto nicht gefunden"}
            log_ = acc.get("skipped_log") or []
            if not 0 <= index < len(log_):
                return {"ok": False, "imported": 0, "skipped": 0, "error": "Eintrag nicht gefunden"}
            return self._run({**acc, "_retry": log_[index]})
        finally:
            self._lock.release()

    def raw(self, account_id: str, index: int) -> bytes:
        """Original-E-Mail (.eml) eines Eintrags in „Nicht übernommen“, zur Fehlersuche."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Abruf läuft gerade, bitte gleich nochmals versuchen")
        try:
            acc = self.account(account_id)
            entries = (acc or {}).get("skipped_log") or []
            if not 0 <= index < len(entries):
                raise LookupError("Eintrag nicht gefunden")
            entry = entries[index]
            conn = self._connect(acc)
            try:
                folder = entry.get("folder") or "INBOX"
                typ, _ = conn.select(_quote(folder))
                if typ != "OK":
                    raise LookupError(f"Ordner nicht gefunden: {folder}")
                validity = _uidvalidity(conn)
                uid = entry.get("uid") if entry.get("uid") and entry.get("validity") == validity else _find(conn, entry)
                if uid is None:
                    raise LookupError("E-Mail nicht mehr im Postfach gefunden")
                size, _ = _size_and_header(conn, str(uid).encode())
                if size is not None and size > MAX_MESSAGE:  # nicht erst ganz in den Speicher laden
                    raise LookupError("E-Mail zu groß")
                typ, data = conn.uid("FETCH", str(uid).encode(), "(BODY.PEEK[])")
                raw = next((x[1] for x in data or [] if isinstance(x, tuple)), None)
                if typ != "OK" or raw is None:
                    raise LookupError("E-Mail konnte nicht abgerufen werden")
                if len(raw) > MAX_MESSAGE:
                    raise LookupError("E-Mail zu groß")
                return raw
            finally:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    pass
        finally:
            self._lock.release()

    def dismiss(self, account_id: str, key: str) -> dict:
        """Einen Eintrag aus „Nicht übernommen“ löschen. Die E-Mail bleibt im Postfach, wird aber nicht nochmals
        versucht: sonst stünde sie nach dem nächsten Abruf wieder da."""
        if not self._lock.acquire(blocking=False):  # ein laufender Abruf schreibt die Liste am Ende neu
            raise RuntimeError("Abruf läuft gerade, bitte gleich nochmals versuchen")
        try:
            acc = self.account(account_id) or {}
            entries = acc.get("skipped_log") or []
            entry = next((e for e in entries if entry_key(e) == key), None)
            if entry is None:
                raise LookupError("Liste hat sich geändert, bitte neu laden")
            state = dict(acc.get("uid_state") or {})
            st = state.get(entry.get("folder"))
            if st and st.get("validity") == entry.get("validity"):
                state[entry["folder"]] = {**st, "retry": [u for u in st.get("retry") or [] if u != entry.get("uid")]}
            return self.update_account(account_id, skipped_log=[e for e in entries if e is not entry], uid_state=state)
        finally:
            self._lock.release()

    def _retry_one(self, conn, cfg, entry, owner, result, note_skip, begin) -> None:
        folder = entry.get("folder") or "INBOX"
        self.folders(conn, cfg)  # Spam/Junk-Ordner erkennen
        typ, _ = conn.select(_quote(folder))
        if typ != "OK":
            result.update(ok=False, error=f"Ordner nicht gefunden: {folder}")
            return
        validity = _uidvalidity(conn)
        uid = entry.get("uid") if entry.get("uid") and entry.get("validity") == validity else None
        if uid is None or uid not in _uids(conn.uid("SEARCH", None, "ALL")[1]):
            uid = _find(conn, entry)
        if uid is None:
            result.update(ok=False, error="E-Mail nicht mehr im Postfach gefunden")
            return
        begin(int(uid), validity, folder, old=entry)
        self._one(conn, str(uid).encode(), folder, owner, result, note_skip, junk=folder in self._junk,
                  skip_extras=cfg.get("skip_extras", True), body_pdf=cfg.get("body_pdf", True))

    def folders(self, conn, cfg: dict) -> list[str]:
        """Eingestellte Ordner (durch Komma getrennt), auf Wunsch plus Spam/Junk-Ordner des Postfachs."""
        out = [f.strip() for f in (cfg.get("folder") or "INBOX").split(",") if f.strip()] or ["INBOX"]
        self._junk = set()
        if cfg.get("include_junk"):
            typed = {_utf7(f): f for f in out}  # LIST nennt „Unerwünscht“ als „Unerw&APw-nscht“
            for name in junk_folders(conn):
                self._junk.add(typed.get(name, name))
                if name not in typed:
                    out.append(name)
        return out

    def _one(self, conn, uid, folder, owner, result, note_skip, **options) -> str | None:
        """Eine Nachricht übernehmen oder mit Grund als „nicht übernommen“ vermerken.

        Gibt „retry“ zurück, wenn die Nachricht beim nächsten Abruf nochmals versucht werden soll
        (Virenscan nicht erreichbar, Abruf oder Speichern fehlgeschlagen). Eine unlesbare Nachricht wird nur
        vermerkt, damit sie die folgenden nicht aufhält."""
        size, head = _size_and_header(conn, uid)
        try:
            return self._take(conn, uid, size, head, folder, owner, result, note_skip, **options)
        except (imaplib.IMAP4.abort, OSError, sqlcipher3.DatabaseError):
            raise  # Verbindung oder Datenbank weg: Abruf beenden, der nächste holt die Nachrichten nochmals
        except imaplib.IMAP4.error as exc:
            log.warning("E-Mail-Import: Nachricht nicht abrufbar: %s", exc)
            note_skip(head, "Nachricht konnte nicht abgerufen werden", folder, parts=[])
            return "retry"
        except Exception as exc:  # noqa: BLE001
            log.warning("E-Mail-Import: Nachricht nicht lesbar: %s", exc)
            # Nur Absender und Betreff anzeigen: die übrigen Kopfzeilen können dieselbe Ausnahme nochmals auslösen
            note_skip(head, "Nachricht konnte nicht gelesen werden", folder, parts=[])
            conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")

    def _take(self, conn, uid, size, head, folder, owner, result, note_skip, junk: bool = False,
              skip_extras: bool = True, body_pdf: bool = True) -> str | None:
        """Inhalt der Nachricht abrufen, prüfen und speichern (Rückgabe wie bei _one).

        Aus Spam/Junk-Ordnern nur PDFs und nur mit eingeschaltetem Virenscan; sie bekommen das Schlagwort „Spam“."""
        from fastapi import HTTPException

        from . import routes_docs as docs

        if size is not None and size > MAX_MESSAGE:
            note_skip(head, f"Nachricht zu groß ({size / 1024 / 1024:.0f} MB, höchstens "
                            f"{MAX_MESSAGE // 1024 // 1024} MB)", folder, parts=[])
            conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            return
        typ, msg_data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
        raw = next((p[1] for p in msg_data or [] if isinstance(p, tuple)), None)
        # OK ganz ohne Daten: so antwortet der Server, wenn es die UID nicht mehr gibt
        if typ == "OK" and head is None and not any(msg_data or []):
            note_skip(None, GONE, folder)
            return
        if typ != "OK" or raw is None:
            note_skip(head, "Nachricht konnte nicht abgerufen werden", folder, parts=[])
            return "retry"  # nächster Versuch beim nächsten Abruf
        if len(raw) > MAX_MESSAGE:  # der Server hatte keine oder eine falsche Größe genannt
            raise ValueError("zu groß")
        msg = parse(raw)
        files = attachments(msg)
        if len(files) > docs.MAX_PAGES:
            note_skip(msg, f"Zu viele Anhänge ({len(files)}, höchstens {docs.MAX_PAGES})", folder)
            conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            return
        extras: list[str] = []
        if skip_extras and files:
            files, extras = split_extras(files)
        photos = inline_photos(msg) if not files and not extras and not junk else []
        from_body = False
        if not files and body_pdf:
            # Rechnung im Mailtext: die Mail selbst als PDF übernehmen, wenn sie nach Rechnung aussieht.
            # Aus Spam/Junk nur mit eingeschaltetem Virenscan (wie PDF-Anhänge), Schlagwort „Spam“.
            found = mail_pdf.body(msg)
            invoice = bool(found) and mail_pdf.looks_like_invoice(mail_pdf.detect_text(msg), _text(msg.get("Subject")))
            if invoice and junk and not self.ctx.virus.on("mail"):
                note_skip(msg, "Spam-Ordner: wird nur mit eingeschaltetem Virenscan übernommen", folder)
                conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                return
            if invoice:
                # Erst die ganze Mail (Text, HTML, eingebettete Bilder) auf Schadsoftware prüfen, dann umwandeln.
                # Das fertige PDF wird danach wie jeder Anhang nochmals geprüft und entschärft.
                from .virusscan import Infected, Unavailable
                try:
                    self.ctx.virus.check([(raw, "message/rfc822", "mail.eml")], "mail")
                except Infected as exc:
                    note_skip(msg, f"{exc} – nicht gespeichert", folder)
                    conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                    return
                except Unavailable as exc:
                    note_skip(msg, str(exc), folder)
                    return "retry"  # beim nächsten Abruf nochmals
                try:
                    pdf = mail_pdf.to_pdf(msg, *found, _text, self.ctx.settings.max_upload_mb * 1024 * 1024)
                except Exception as exc:  # noqa: BLE001
                    log.warning("E-Mail-Import: Mailtext nicht umwandelbar: %s", exc)
                    note_skip(msg, "Mailtext konnte nicht als PDF gespeichert werden", folder)
                    conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                    return
                files = [(pdf, "application/pdf", mail_pdf.file_name(_text(msg.get("Subject"))))]
                from_body = True
        if photos:
            files += photos  # neben einer Rechnung im Mailtext als weitere Seiten, damit kein Foto verloren geht
            if len(files) > docs.MAX_PAGES:
                note_skip(msg, f"Zu viele Anhänge ({len(files)}, höchstens {docs.MAX_PAGES})", folder)
                conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                return
        if not files and extras:
            note_skip(msg, f"Nur Beilagen, keine Rechnung: {', '.join(extras)}", folder)
            conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            return
        if junk and files:
            if not self.ctx.virus.on("mail"):
                note_skip(msg, "Spam-Ordner: wird nur mit eingeschaltetem Virenscan übernommen", folder)
                conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                return
            if any(m != "application/pdf" for _, m, _ in files):
                note_skip(msg, "Spam-Ordner: nur PDF-Anhänge werden übernommen", folder)
                conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                return
        same = docs.find_same_file(self.ctx, files) if files else None
        if same and len(files) > 1:
            # Nur einzelne Dateien bekannt (z. B. jeden Monat dasselbe Infoblatt): die neuen übernehmen
            fresh = [f for f in files if not docs.find_same_file(self.ctx, [f])]
            if fresh:
                extras += [f"{f[2]} (schon gespeichert)" for f in files if f not in fresh]
                files, same = fresh, None
        if same:
            note_skip(msg, same["message"], folder)
        elif not files and attachment_lost(msg):
            note_skip(msg, "Der Anhang fehlt: beim Weiterleiten wurde das PDF nicht mitgeschickt. Bitte die Original-Mail "
                           "öffnen, bis das PDF angezeigt wird, und nochmals weiterleiten", folder)
        elif not files:
            note_skip(msg, "Kein PDF- oder Bild-Anhang" + (
                ", Mailtext zu groß" if body_pdf and mail_pdf.too_large(msg) else
                ", Mailtext sieht nicht nach Rechnung aus" if body_pdf and mail_pdf.body(msg) else ""), folder)
        else:
            removed: list[str] = []
            try:
                pages = docs.prepare_pages(files, self.ctx, removed, source="mail")
            except HTTPException as exc:
                note_skip(msg, str(exc.detail), folder)
                if exc.status_code == 503:
                    return "retry"  # Virenscan nicht erreichbar: beim nächsten Abruf nochmals
                conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                return
            except sqlcipher3.DatabaseError:
                raise  # nur vorübergehend: beim nächsten Abruf nochmals
            except Exception:  # noqa: BLE001 – unbrauchbarer Anhang: Nachricht überspringen
                note_skip(msg, "Anhang konnte nicht gelesen werden", folder)
            else:
                subject = _text(msg.get("Subject")).strip()
                note = f"Per E-Mail von {_sender(msg)}" + (f": {subject}" if subject else "")
                if from_body:
                    note += "\nAus dem Mailtext als PDF erstellt (ohne Bilder aus dem Internet)"
                meta = docs._clean_meta({
                    "notes": "\n".join(x for x in (note, f"Nicht übernommen: {', '.join(extras)}" if extras else "",
                                                    docs.security_note(removed)) if x),
                    "tags": ["E-Mail", "Spam"] if junk else ["E-Mail"],
                })
                try:
                    docs.store_document(self.ctx, owner, "shared", self.ctx.family_key, pages, meta,
                                        source="mail", actor_id=None, origin="mail")
                except HTTPException as exc:
                    note_skip(msg, str(exc.detail), folder)
                    if exc.status_code >= 500:
                        return "retry"
                    conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                    return
                except Exception as exc:  # noqa: BLE001
                    log.warning("E-Mail-Import: Speichern fehlgeschlagen: %s", exc)
                    note_skip(msg, f"Speichern fehlgeschlagen: {str(exc)[:150]}", folder)
                    return "retry"  # später nochmals versuchen
                result["imported"] += 1
        conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")

    def _owner(self, owner_id) -> int:
        with self.ctx.db.connect() as conn:
            row = conn.execute("SELECT id FROM users WHERE id=? AND status='active'", (owner_id,)).fetchone() \
                if owner_id else None
        if row is None:
            raise RuntimeError("Kein gültiger Besitzer für importierte Dokumente gewählt")
        return row["id"]


_SIZE = re.compile(rb"RFC822\.SIZE\s+(\d+)")


def _size_and_header(conn, uid) -> tuple[int | None, Message | None]:
    """Größe (RFC822.SIZE) und Absender/Betreff einer Nachricht, ohne den Inhalt zu laden.

    Liefert der Server keine Größe, ist sie None (dann wird normal abgeholt)."""
    try:
        typ, data = conn.uid("FETCH", uid, "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
    except Exception:  # noqa: BLE001
        return None, None
    if typ != "OK":
        return None, None
    size, head = None, None
    for item in data or []:
        meta = item[0] if isinstance(item, tuple) else item
        if isinstance(meta, bytes) and size is None:
            m = _SIZE.search(meta)
            size = int(m.group(1)) if m else None
        if isinstance(item, tuple) and head is None and isinstance(item[1], bytes):
            head = BytesHeaderParser(policy=_Policy()).parsebytes(item[1][:MAX_HEAD])
    return size, head


JUNK_NAMES = re.compile(r"^(spam|junk|junk[- ]?e-?mails?|bulk[- ]?mail|spamverdacht|werbung)$", re.I)
_LIST_LINE = re.compile(rb'^\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.+)$')


def junk_folders(conn) -> list[str]:
    """Spam-/Junk-Ordner per IMAP LIST: Kennzeichen \\Junk (RFC 6154) oder üblicher Name."""
    try:
        typ, data = conn.list()
    except Exception:  # noqa: BLE001
        return []
    if typ != "OK":
        return []
    out = []
    for item in data or []:
        if isinstance(item, tuple):  # Name als Literal
            head, name = item[0], item[1]
            m = _LIST_LINE.match(head.split(b"{")[0].strip() + b" x")
            flags, delim = (m.group("flags"), m.group("delim")) if m else (b"", b"NIL")
        else:
            m = _LIST_LINE.match(item or b"")
            if not m:
                continue
            flags, delim, name = m.group("flags"), m.group("delim"), m.group("name").strip()
            if name.startswith(b'"') and name.endswith(b'"'):
                name = name[1:-1].replace(b'\\"', b'"').replace(b"\\\\", b"\\")
        name_s = name.decode("utf-8", "replace")
        sep = delim.strip(b'"').decode() if delim != b"NIL" else ""
        last = name_s.rsplit(sep, 1)[-1] if sep else name_s
        if b"\\junk" in flags.lower() or JUNK_NAMES.match(last):
            out.append(name_s)
    return out


def _uids(data) -> list[int]:
    out: set[int] = set()
    for x in data or []:
        for u in re.finditer(rb"(?<!\S)\d{1,10}(?!\S)", x) if isinstance(x, bytes) else ():  # split() kostete bis zu 1 GB
            out.add(int(u.group()))
            if len(out) > MAX_UIDS:
                raise RuntimeError("Zu viele Nachrichten im Ordner")
    return list(out)


def _uidvalidity(conn) -> str | None:
    """UIDVALIDITY des gewählten Ordners (ändert sie sich, gelten gemerkte UIDs nicht mehr)."""
    try:
        typ, data = conn.response("UIDVALIDITY")
        value = (data or [None])[-1]
        return value.decode() if isinstance(value, bytes) else (str(value) if value is not None else None)
    except Exception:  # noqa: BLE001
        return None


FIND_LIMIT = 500  # so viele der neuesten Nachrichten werden beim Suchen nach einem alten Eintrag geprüft


def _find(conn, entry: dict) -> int | None:
    """UID einer Nachricht anhand von Absender und Betreff (für Einträge ohne gemerkte UID)."""
    typ, data = conn.uid("SEARCH", None, "ALL")
    uids = sorted(_uids(data) if typ == "OK" else [], reverse=True)[:FIND_LIMIT]
    for uid in uids:
        _, head = _size_and_header(conn, str(uid).encode())
        if head is None:
            continue
        if (_text(head.get("Subject")).strip()[:200] == entry.get("subject", "")
                and _sender(head)[:200] == entry.get("from", "")):
            return uid
    return None


def entry_key(entry: dict) -> str:
    """Kennung eines Eintrags in „Nicht übernommen“. Stelle und Zeitpunkt reichen nicht: nach dem Löschen rücken die
    übrigen nach, und Einträge aus demselben Abruf haben oft denselben Zeitpunkt."""
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()[:16]


def _worth_a_hint(entry: dict) -> bool:
    """Fehlt hier wahrscheinlich eine Rechnung? Weitergeleitet oder Beleg im Betreff; nicht Spam, nicht schon gespeichert."""
    subject = entry.get("subject") or ""
    return (not entry.get("junk") and not entry.get("reason", "").startswith(KNOWN)
            and bool(mail_pdf.FORWARD_SUBJECT.match(subject) or mail_pdf.SUBJECT_INVOICE.search(subject)))


def _utf7(name: str) -> str:
    """Ordnername für IMAP (RFC 3501, „modified UTF-7“): Umlaute und & kodiert; Namen aus LIST sind es schon."""
    if name.isascii():
        return re.sub(r"&(?![A-Za-z0-9+,]*-)", "&-", name)
    return re.sub(r"[^\x20-\x7e]+|&", lambda m: "&-" if m.group() == "&" else
                  "&" + base64.b64encode(m.group().encode("utf-16-be")).decode().rstrip("=").replace("/", ",") + "-", name)


def _quote(folder: str) -> str:
    return '"' + _utf7(folder).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _message(exc: Exception) -> str:
    if isinstance(exc, imaplib.IMAP4.abort):  # Verbindung abgerissen, keine Antwort des Servers
        return "Server nicht erreichbar: " + str(exc)[:200]
    if isinstance(exc, imaplib.IMAP4.error):
        answer = exc.args[0] if exc.args else ""
        return "Anmeldung oder Abruf fehlgeschlagen: " + (
            answer.decode("utf-8", "replace") if isinstance(answer, bytes) else str(exc))[:200]
    if isinstance(exc, (OSError, ssl.SSLError)):
        return "Server nicht erreichbar: " + str(exc)[:200]
    return str(exc)[:300]
