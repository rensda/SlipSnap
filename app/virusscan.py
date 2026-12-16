"""Virenscan über einen ClamAV-Dienst (clamd) im Netzwerk, z. B. den offiziellen Container clamav/clamav.

Geprüft wird beim Erfassen und beim E-Mail-Import, nie beim Anzeigen, Suchen oder Blättern.
Der Bestand lässt sich auf Wunsch nachträglich prüfen („Alle Dokumente prüfen“).
"""
from __future__ import annotations

import socket
import struct
import threading

SETTINGS_KEY = "virus_scan"
CHUNK = 64 * 1024
TIMEOUT = 60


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
            reply = b""
            while not reply.endswith(b"\0"):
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
        self.jobs: dict[int, "ScanAll"] = {}
        self.lock = threading.Lock()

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


class ScanAll:
    """Prüft nachträglich alle Dokumente, die ein Benutzer sehen und entschlüsseln kann.

    Läuft im Hintergrund mit dem Schlüssel aus der Sitzung des Benutzers. Private Dokumente anderer
    Benutzer kann der Server nicht entschlüsseln; sie werden nur gezählt."""

    def __init__(self):
        self.running = False
        self.total = 0
        self.done = 0
        self.pages = 0
        self.found: list[dict] = []
        self.unreadable = 0
        self.others_private = 0
        self.error = ""
        self.started_at = ""
        self.finished_at = ""

    def public(self) -> dict:
        return {k: getattr(self, k) for k in ("running", "total", "done", "pages", "found", "unreadable",
                                              "others_private", "error", "started_at", "finished_at")}
