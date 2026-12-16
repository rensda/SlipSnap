"""E-Mail-Import: Rechnungsanhänge aus einem IMAP-Postfach übernehmen.

Läuft am Server ohne angemeldeten Benutzer. Der Server kennt keine Benutzerschlüssel,
daher werden importierte Dokumente immer „für alle“ gespeichert, im Namen des in den
Einstellungen gewählten Benutzers. Der Besitzer kann sie danach auf „nur für mich“ stellen.
"""
from __future__ import annotations

import email
import imaplib
import logging
import ssl
import threading
from datetime import datetime
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parseaddr

log = logging.getLogger("slipsnap.mail")

SETTINGS_KEY = "mail_import"
ALLOWED = {"application/pdf", "image/jpeg", "image/png", "image/heic", "image/heif", "image/webp"}
EXT = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
       ".heic": "image/heic", ".webp": "image/webp"}
MIN_IMAGE = 30 * 1024  # kleinere Bilder sind meist Logos/Signaturen
MAX_PER_RUN = 50
INTERVALS = (5, 15, 30, 60)


def _text(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:  # noqa: BLE001
        return value


def attachments(msg: Message) -> list[tuple[bytes, str, str]]:
    """(Daten, MIME, Dateiname) aller brauchbaren Anhänge."""
    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = _text(part.get_filename()) or ""
        mime = (part.get_content_type() or "").lower()
        if mime == "application/octet-stream" and name:
            mime = EXT.get("." + name.rsplit(".", 1)[-1].lower(), mime)
        if mime not in ALLOWED:
            continue
        data = part.get_payload(decode=True) or b""
        disp = (part.get_content_disposition() or "").lower()
        if mime.startswith("image/") and (disp != "attachment" or len(data) < MIN_IMAGE):
            continue
        out.append((data, mime, name or "anhang"))
    return out


def connect(cfg: dict) -> imaplib.IMAP4:
    host, port = cfg["host"], int(cfg.get("port") or 993)
    ctx = ssl.create_default_context()
    if cfg.get("security", "ssl") == "ssl":
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=30)
    else:
        conn = imaplib.IMAP4(host, port, timeout=30)
        conn.starttls(ssl_context=ctx)
    conn.login(cfg["username"], cfg["password"])
    return conn


class MailImporter:
    def __init__(self, ctx, connect_fn=connect):
        self.ctx = ctx
        self._connect = connect_fn
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- Einstellungen ---------------------------------------------------------
    def config(self) -> dict:
        return self.ctx.settings_store.get(SETTINGS_KEY, {}) or {}

    def save(self, **changes) -> dict:
        return self.ctx.settings_store.update(SETTINGS_KEY, **changes)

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
                cfg = self.config()
                if not cfg.get("enabled"):
                    continue
                last = cfg.get("last_run")
                every = int(cfg.get("interval") or 15)
                if last and (datetime.now() - datetime.fromisoformat(last)).total_seconds() < every * 60:
                    continue
                self.run()
            except Exception:  # noqa: BLE001
                log.exception("E-Mail-Import fehlgeschlagen")

    # --- Abruf -------------------------------------------------------------------
    def run(self) -> dict:
        """Holt ungelesene Nachrichten und legt pro Nachricht mit Anhängen ein Dokument an."""
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "error": "Läuft bereits"}
        try:
            return self._run()
        finally:
            self._lock.release()

    def _run(self) -> dict:
        from . import routes_docs as docs

        cfg = self.config()
        result = {"ok": True, "imported": 0, "skipped": 0, "error": None}
        try:
            owner = self._owner(cfg.get("owner_id"))
            conn = self._connect(cfg)
            try:
                folder = cfg.get("folder") or "INBOX"
                typ, _ = conn.select(_quote(folder))
                if typ != "OK":
                    raise RuntimeError(f"Ordner „{folder}“ nicht gefunden")
                typ, data = conn.uid("SEARCH", None, "UNSEEN")
                uids = (data[0] or b"").split()[:MAX_PER_RUN] if typ == "OK" else []
                for uid in uids:
                    typ, msg_data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                    raw = next((p[1] for p in msg_data or [] if isinstance(p, tuple)), None)
                    if typ != "OK" or raw is None:
                        continue
                    msg = email.message_from_bytes(raw)
                    files = attachments(msg)
                    if files:
                        try:
                            pages = docs.prepare_pages(files)
                        except Exception:  # noqa: BLE001 – unbrauchbarer Anhang: Nachricht überspringen
                            result["skipped"] += 1
                            conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                            continue
                        sender = parseaddr(_text(msg.get("From")))
                        subject = _text(msg.get("Subject")).strip()
                        meta = docs._clean_meta({
                            "notes": f"Per E-Mail von {sender[1] or sender[0]}" + (f": {subject}" if subject else ""),
                            "tags": ["E-Mail"],
                        })
                        docs.store_document(self.ctx, owner, "shared", self.ctx.family_key, pages, meta,
                                            source="mail", actor_id=None)
                        result["imported"] += 1
                    else:
                        result["skipped"] += 1
                    conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            finally:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            log.warning("E-Mail-Import: %s", exc)
            result.update(ok=False, error=_message(exc))
        self.save(last_run=datetime.now().isoformat(timespec="seconds"),
                  last_result={k: result[k] for k in ("ok", "imported", "skipped", "error")})
        return result

    def _owner(self, owner_id) -> int:
        with self.ctx.db.connect() as conn:
            row = conn.execute("SELECT id FROM users WHERE id=? AND status='active'", (owner_id,)).fetchone() \
                if owner_id else None
        if row is None:
            raise RuntimeError("Kein gültiger Besitzer für importierte Dokumente gewählt")
        return row["id"]


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _message(exc: Exception) -> str:
    if isinstance(exc, imaplib.IMAP4.error):
        return "Anmeldung oder Abruf fehlgeschlagen: " + str(exc)[:200]
    if isinstance(exc, (OSError, ssl.SSLError)):
        return "Server nicht erreichbar: " + str(exc)[:200]
    return str(exc)[:300]
