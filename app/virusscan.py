"""Virenscan über einen ClamAV-Dienst (clamd) im Netzwerk, z. B. den offiziellen Container clamav/clamav.

Geprüft wird nur beim Erfassen und beim E-Mail-Import, nie beim Anzeigen, Suchen oder Blättern.
"""
from __future__ import annotations

import socket
import struct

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

    def config(self) -> dict:
        return self.ctx.settings_store.get(SETTINGS_KEY, {}) or {}

    def save(self, **changes) -> dict:
        return self.ctx.settings_store.update(SETTINGS_KEY, **changes)

    @property
    def enabled(self) -> bool:
        cfg = self.config()
        return bool(cfg.get("enabled") and cfg.get("host"))

    def check(self, files: list[tuple[bytes, str, str]]) -> None:
        """Prüft alle Dateien, wenn der Virenscan eingeschaltet ist."""
        cfg = self.config()
        if not (cfg.get("enabled") and cfg.get("host")):
            return
        for data, _mime, _name in files:
            scan_bytes(cfg["host"], int(cfg.get("port") or 3310), data)
