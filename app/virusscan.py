"""Virenscan über einen ClamAV-Dienst (clamd) im Netzwerk, z. B. den offiziellen Container clamav/clamav.

Geprüft wird beim Erfassen und beim E-Mail-Import, nie beim Anzeigen, Suchen oder Blättern.
Der Bestand lässt sich nachträglich prüfen: auf Knopfdruck („Alle Dokumente prüfen“) oder nach Zeitplan.
"""
from __future__ import annotations

import logging
import socket
import struct
import threading
from datetime import date, datetime, time, timedelta, timezone
from time import monotonic

from . import crypto, docmeta
from .backup_service import HOURLY_TRIES, BackupService

log = logging.getLogger("slipsnap.virus")
SETTINGS_KEY = "virus_scan"
RUNS_KEY = "virus_scan_runs"  # Ergebnisse der letzten Prüfungen des Bestands
SHARED = "shared"
CHUNK = 64 * 1024
TIMEOUT = 60  # Sekunden je gesendetem Stück und für die ganze Antwort
MAX_REPLY = 64 * 1024


class Unavailable(Exception):
    """Virenscan eingeschaltet, aber nicht erreichbar oder fehlerhaft."""


class Infected(Exception):
    def __init__(self, signature: str):
        super().__init__(f"Schadsoftware gefunden: {signature}")
        self.signature = signature


def _talk(host: str, port: int, command: bytes, payload: bytes | None = None) -> str:
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT) as s:
            s.sendall(command)
            if payload is not None:
                for i in range(0, len(payload), CHUNK):
                    part = payload[i:i + CHUNK]
                    s.sendall(struct.pack("!L", len(part)) + part)
                s.sendall(struct.pack("!L", 0))
            reply, end = b"", monotonic() + TIMEOUT
            while not reply.endswith(b"\0"):
                # Frist für die ganze Antwort: Ein Server, der tröpfelt, hielte die Anfrage sonst beliebig lange auf
                s.settimeout(max(end - monotonic(), 0.001))
                if len(reply) > MAX_REPLY:
                    raise Unavailable("Antwort ist nicht von ClamAV")
                got = s.recv(4096)
                if not got:
                    break
                reply += got
    except OSError as exc:
        raise Unavailable(f"Virenscan nicht erreichbar ({host}:{port}): {exc}") from exc
    return reply.rstrip(b"\0").decode("utf-8", "replace").strip()


def ping(host: str, port: int) -> str:
    """Version des ClamAV-Dienstes, z. B. „ClamAV 1.4.3/27850/…“."""
    if _talk(host, port, b"zPING\0") != "PONG":
        raise Unavailable("Antwort ist nicht von ClamAV")
    return _talk(host, port, b"zVERSION\0")


def scan_bytes(host: str, port: int, data: bytes) -> None:
    """Wirft Infected bei einem Fund, Unavailable bei Problemen mit dem Dienst."""
    reply = _talk(host, port, b"zINSTREAM\0", data)
    # „stream: OK“ | „stream: Eicar-Signature FOUND“ | „INSTREAM size limit exceeded. ERROR“
    if reply.endswith("FOUND"):
        raise Infected(reply.split(":", 1)[-1].rsplit(" ", 1)[0].strip())
    if not reply.endswith("OK"):
        raise Unavailable(f"Virenscan fehlgeschlagen: {reply[:200]}")


def eicar() -> bytes:
    """Harmlose Standard-Testdatei für Virenscanner. Zur Laufzeit zusammengesetzt, damit
    Virenscanner nicht schon den SlipSnap-Programmcode als Fund melden."""
    return ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS" + "-TEST-FILE!$H+H*").encode()


class VirusScanner:
    def __init__(self, ctx):
        self.ctx = ctx
        self.job: ScanJob | None = None  # höchstens eine Prüfung des Bestands gleichzeitig
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def config(self) -> dict:
        return self.ctx.settings_store.get(SETTINGS_KEY, {}) or {}

    def save(self, **changes) -> dict:
        return self.ctx.settings_store.update(SETTINGS_KEY, **changes)

    @property
    def enabled(self) -> bool:
        cfg = self.config()
        return bool(cfg.get("enabled") and cfg.get("host"))

    def on(self, source: str) -> bool:
        """Wird bei dieser Quelle geprüft? app = Erfassen in der App, share = Teilen vom iPhone, mail = E-Mail-Import."""
        return self.enabled and bool(self.config().get(f"scan_{source}", True))

    def blocker(self) -> str | None:
        """Ist die Prüfung beim E-Mail-Import an, aber ClamAV nicht erreichbar, wird gar nichts abgeholt:
        E-Mails bleiben ungelesen. Gibt den Grund zurück, sonst None."""
        if not self.on("mail"):
            return None
        cfg = self.config()
        try:
            ping(cfg["host"], int(cfg.get("port") or 3310))
        except Unavailable as exc:
            return f"{exc} – E-Mails bleiben ungelesen und werden beim nächsten Abruf geprüft"
        return None

    def check(self, files: list[tuple[bytes, str, str]], source: str = "app") -> None:
        """Prüft alle Dateien, wenn der Virenscan für diese Quelle eingeschaltet ist."""
        if not self.on(source):
            return
        cfg = self.config()
        for data, _mime, _name in files:
            scan_bytes(cfg["host"], int(cfg.get("port") or 3310), data)

    # --- Bestand prüfen ------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.job is not None and self.job.running

    def begin(self, keys: dict[str, bytes], started: datetime | None = None) -> ScanJob | None:
        """Neue Prüfung anmelden; None, wenn gerade eine läuft."""
        with self.lock:
            if self.busy:
                return None
            self.job = ScanJob(keys, started or datetime.now())
            return self.job

    def run(self, job: ScanJob) -> None:
        try:
            if job.attempt:
                self.ctx.settings_store.update(RUNS_KEY, attempt=job.attempt)
            try:
                self._scan(job)
            except Unavailable as exc:
                job.error = str(exc)
            except Exception as exc:  # noqa: BLE001 – Ergebnis soll den Abbruch zeigen statt still zu hängen
                log.exception("Prüfung des Bestands abgebrochen")
                job.error = f"Prüfung abgebrochen: {exc.__class__.__name__}"
            if not self._stop.is_set():  # beim Beenden oder Wiederherstellen eines Backups zählt der Lauf nicht
                self._keep(job)
        finally:
            job.keys.clear()
            job.running = False

    def run_async(self, job: ScanJob) -> None:
        threading.Thread(target=self.run, args=(job,), name="virus-scan", daemon=True).start()

    def _scan(self, job: ScanJob) -> None:
        cfg = self.config()
        host, port = cfg["host"], int(cfg.get("port") or 3310)
        with self.ctx.db.connect() as conn:
            rows = [(part, r) for r in conn.execute("SELECT id, owner_id, visibility, wrapped_key, file_gen FROM documents "
                                                    "ORDER BY created_at")
                    if (part := SHARED if r["visibility"] == "shared" else str(r["owner_id"])) in job.parts]
            pages: dict[str, list[int]] = {}
            for p in conn.execute("SELECT document_id, page_no FROM document_pages ORDER BY page_no"):
                pages.setdefault(p["document_id"], []).append(p["page_no"])
        for part, _ in rows:
            job.parts[part]["total"] += 1
        for part, row in rows:
            if part != SHARED and int(part) not in self.ctx.sessions.keys():
                # inzwischen abgemeldet oder gesperrt: der Rest folgt nach der nächsten Anmeldung
                job.keys.pop(part, None)
                job.parts.pop(part, None)
            if part not in job.parts:
                continue
            count, unreadable = job.parts[part], job.parts[part]["unreadable"]
            try:
                dek = crypto.decrypt(job.keys[part], row["wrapped_key"], f"doc/{row['id']}/key")
            except crypto.DecryptionError:
                count["unreadable"] += 1
                count["done"] += 1
                continue
            for page_no in pages.get(row["id"], []):
                if self._stop.is_set():
                    return
                try:
                    data = self.ctx.files.read_page(row["id"], page_no, dek, gen=row["file_gen"])
                except (OSError, crypto.DecryptionError):
                    count["unreadable"] += 1
                    continue
                count["pages"] += 1
                try:
                    scan_bytes(host, port, data)
                except Infected as exc:
                    count["found"].append({"id": row["id"], "page": page_no, "signature": exc.signature})
                    break
            count["done"] += 1
            if count["unreadable"] == unreadable:
                job.checked.add(row["id"])

    def _runs(self) -> dict:
        return self.ctx.settings_store.get(RUNS_KEY, {}) or {}

    def results(self) -> dict[str, dict]:
        """Letztes Ergebnis je Teil: SHARED oder Benutzer-ID. Bleibt über Neustarts erhalten, ohne Titel oder andere
        Inhalte: Die Datenbank kann der Server auch ohne Anmeldung lesen."""
        return self._runs().get("parts") or {}

    def _keep(self, job: ScanJob) -> None:
        """Ergebnis merken. Nach einem Abbruch gilt das letzte vollständige weiter, neue Funde kommen dazu."""
        runs = self._runs()
        with self.ctx.db.connect() as conn:
            known = {SHARED, *(str(r["id"]) for r in conn.execute("SELECT id FROM users"))}
            stored = {r["id"] for r in conn.execute("SELECT id FROM documents")}
        # Ein Fund gilt, bis das Dokument gelöscht oder neu geprüft ist, auch wenn es inzwischen zu einem Teil gehört,
        # der diesmal nicht dran war (privat statt „für alle“)
        parts = {p: {**r, "found": [f for f in r["found"] if f["id"] in stored - job.checked]}
                 for p, r in (runs.get("parts") or {}).items() if p in known}
        finished = _utc(datetime.now())
        for part, new in job.parts.items():
            old = parts.get(part) or {**new, "started": None, "found": []}
            found = list({f["id"]: f for f in [*old["found"], *new["found"]]}.values())
            if job.error:
                parts[part] = {**old, "found": found, "finished": finished, "error": job.error}
            else:
                parts[part] = {**new, "found": found, "started": _utc(job.started), "finished": finished, "error": ""}
        self.ctx.settings_store.set(RUNS_KEY, {"parts": parts, "attempt": runs.get("attempt") if job.error else None})

    def status(self, user_id: int, user_key: bytes) -> dict | None:
        """Laufende Prüfung oder das letzte Ergebnis für die Dokumente, die der Benutzer sehen kann."""
        job = self.job
        if job and job.running:
            # nur eigene Dokumente und „für alle“, sonst verrät der Zähler, wie viele private die anderen haben
            shown = [r for p, r in job.parts.copy().items() if p in (SHARED, str(user_id))]
            return {**_sum(shown), "running": True, "found": [], "error": "", "finished_at": ""}
        parts = self.results()
        shown = [parts[p] for p in (SHARED, str(user_id)) if p in parts]
        shown = [r for r in shown if r["total"] or r["error"]] or shown[:1]
        if not shown:
            return None
        failed = [r for r in shown if r["error"]]
        return {**_sum(shown), "running": False, "found": self._describe(list(parts.values()), user_id, user_key),
                "error": failed[0]["error"] if failed else "",
                # so aktuell ist das Ergebnis mindestens; Ortszeit, sonst zeigt die App um Mitternacht den falschen Tag
                "finished_at": local_time(min(r["finished"] for r in failed or shown)).isoformat(timespec="seconds")}

    def _describe(self, results: list[dict], user_id: int, user_key: bytes) -> list[dict]:
        """Funde mit Titel und Datum, soweit der Benutzer das Dokument jetzt sehen darf."""
        found = {f["id"]: f for r in results for f in r["found"]}
        out = []
        if not found:
            return out
        with self.ctx.db.connect() as conn:
            rows = conn.execute("SELECT id, visibility, wrapped_key, meta, deleted_at, created_at FROM documents "
                                "WHERE visibility='shared' OR owner_id=? ORDER BY created_at", (user_id,)).fetchall()
        for row in rows:
            if row["id"] not in found:
                continue
            try:
                key = self.ctx.family_key if row["visibility"] == "shared" else user_key
                meta = docmeta.load(row["meta"], crypto.decrypt(key, row["wrapped_key"], f"doc/{row['id']}/key"), row["id"])
            except (crypto.DecryptionError, ValueError):
                meta = {}
            out.append({**found[row["id"]], "title": meta.get("title") or "",
                        "date": meta.get("doc_date") or row["created_at"][:10], "in_trash": row["deleted_at"] is not None})
        return out

    # --- Zeitplan ------------------------------------------------------------
    def schedule(self) -> dict:
        return self.config().get("schedule") or {"enabled": False, "freq": "daily", "weekday": 0, "day": 1, "hour": 4}

    def start(self) -> None:
        if not self._thread:
            self._thread = threading.Thread(target=self._loop, name="virus-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(60):
            try:
                self.tick()
            except Exception:
                log.exception("Zeitplan-Fehler")

    def tick(self, now: datetime | None = None) -> bool:
        """Prüft, was seit dem letzten Termin noch nicht geprüft wurde.

        Private Dokumente kann der Server nur entschlüsseln, solange ihr Besitzer angemeldet ist. War er es zum
        Termin nicht, sind sie nach seiner nächsten Anmeldung an der Reihe."""
        now = now or datetime.now()
        sched, since = self.schedule(), self.config().get("schedule_since")
        if not self.enabled or not sched["enabled"] or self.busy:
            return False
        if not since or datetime.fromisoformat(since) > now:  # in der Zukunft: die Uhr ging falsch
            since = now.isoformat(timespec="seconds")
            self.save(schedule_since=since)
        slot = datetime.combine(date.fromisoformat(BackupService.last_slot(sched, now)), time(int(sched["hour"])))
        # Neu eingeschaltet zählt nur ein Termin, dessen Stunde gerade läuft
        if slot <= datetime.fromisoformat(since) - timedelta(hours=1):
            return False
        runs = self._runs()
        tried = runs.get("attempt") or {}
        if (tried.get("slot"), tried.get("since")) != (slot.isoformat(), since):
            tried = {"slot": slot.isoformat(), "since": since, "n": 0, "next": ""}
        if now.isoformat() < tried["next"]:
            return False
        parts = runs.get("parts") or {}
        due = {p: k for p, k in [(SHARED, self.ctx.family_key), *((str(u), k) for u, k in self.ctx.sessions.keys().items())]
               if not _done(parts.get(p), slot, now)}
        job = self.begin(due, now) if due else None
        if not job:
            return False
        # Vor dem Lauf vermerkt: Startet der Container mittendrin neu, folgt der nächste Versuch erst später.
        wait = timedelta(hours=1) if tried["n"] + 1 < HOURLY_TRIES else timedelta(days=1)
        job.attempt = {**tried, "n": tried["n"] + 1, "next": (now + wait).isoformat(timespec="seconds")}
        self.run(job)
        return True


def _utc(local: datetime) -> str:
    return local.astimezone(timezone.utc).isoformat(timespec="seconds")


def local_time(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone().replace(tzinfo=None)


def _done(result: dict | None, slot: datetime, now: datetime) -> bool:
    """Wurde seit dem Termin vollständig geprüft? Liegt der Lauf in der Zukunft, ging die Uhr falsch."""
    return bool(result and result["started"]) and slot <= local_time(result["started"]) <= now


def _sum(results: list[dict]) -> dict:
    return {k: sum(r[k] for r in results) for k in ("total", "done", "pages", "unreadable")}


class ScanJob:
    """Eine Prüfung des Bestands, getrennt gezählt für die Dokumente „für alle“ und die privaten jedes Benutzers.

    ``keys``: Schlüssel je Teil (SHARED oder Benutzer-ID), nur im Arbeitsspeicher. Private Dokumente, für die kein
    Schlüssel da ist, kann der Server nicht entschlüsseln; sie bleiben außen vor."""

    def __init__(self, keys: dict[str, bytes], started: datetime):
        self.keys = keys
        self.started = started
        self.running = True
        self.error = ""
        self.attempt: dict | None = None  # nur nach Zeitplan
        self.checked: set[str] = set()  # vollständig geprüfte Dokumente
        self.parts = {p: {"total": 0, "done": 0, "pages": 0, "unreadable": 0, "found": []} for p in keys}
