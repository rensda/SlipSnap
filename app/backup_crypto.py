"""Verschlüsseltes Backup-Format (Streaming, AES-256-GCM in Blöcken).

Aufbau:  MAGIC | Salz (16) | Argon2-Parameter (t:1, m_kib:4, p:1) | Blöcke
Block:   Länge (4, Big Endian) | Nonce (12) | Chiffretext+Tag
Die zusätzlichen Daten (AAD) jedes Blocks enthalten Kopf, Blocknummer und
ein "letzter Block"-Kennzeichen – Abschneiden oder Umsortieren fällt auf.
"""
from __future__ import annotations

import io
import os
import struct

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"SLIPSNAP-BACKUP1"
CHUNK = 1024 * 1024
T_COST, M_COST, PAR = 3, 64 * 1024, 2
# Beim Einlesen höchstens das Vierfache der Standardwerte zulassen: Die Parameter stehen in der
# (noch nicht geprüften) Datei, ein präpariertes Backup könnte sonst viel Speicher/Rechenzeit erzwingen.
MAX_T_COST, MAX_M_COST, MAX_PAR = 4 * T_COST, 4 * M_COST, 4 * PAR


class BackupError(Exception):
    pass


def derive_key(passphrase: str, salt: bytes, t: int = T_COST, m: int = M_COST, p: int = PAR) -> bytes:
    return hash_secret_raw(passphrase.encode(), salt, time_cost=t, memory_cost=m, parallelism=p,
                           hash_len=32, type=Type.ID)


def _header(salt: bytes, t: int, m: int, p: int) -> bytes:
    return MAGIC + salt + struct.pack(">BIB", t, m, p)


class EncryptingWriter(io.RawIOBase):
    def __init__(self, out, key: bytes, salt: bytes, t: int = T_COST, m: int = M_COST, p: int = PAR):
        self.out, self.aes = out, AESGCM(key)
        self.header = _header(salt, t, m, p)
        self.out.write(self.header)
        self.buf = bytearray()
        self.index = 0
        self._closed = False

    def writable(self):
        return True

    def write(self, data) -> int:
        self.buf += data
        while len(self.buf) > CHUNK:
            self._emit(bytes(self.buf[:CHUNK]), final=False)
            del self.buf[:CHUNK]
        return len(data)

    def _emit(self, chunk: bytes, final: bool) -> None:
        nonce = os.urandom(12)
        aad = self.header + struct.pack(">Q?", self.index, final)
        ct = self.aes.encrypt(nonce, chunk, aad)
        self.out.write(struct.pack(">I", len(ct)) + nonce + ct)
        self.index += 1

    def close(self) -> None:
        if not self._closed and not self.out.closed:  # Datei schon zu: das Backup wurde abgebrochen
            self._emit(bytes(self.buf), final=True)
            self.buf.clear()
            self._closed = True
        super().close()


def read_header(f) -> tuple[bytes, int, int, int, bytes]:
    head = f.read(len(MAGIC) + 16 + 6)
    if len(head) < len(MAGIC) + 22 or not head.startswith(MAGIC):
        raise BackupError("Keine SlipSnap-Backup-Datei")
    salt = head[len(MAGIC):len(MAGIC) + 16]
    t, m, p = struct.unpack(">BIB", head[len(MAGIC) + 16:])
    if not (1 <= t and 8 <= m and 1 <= p):
        raise BackupError("Ungültige Backup-Datei")
    if t > MAX_T_COST or m > MAX_M_COST or p > MAX_PAR:
        raise BackupError("Ungültige Backup-Datei (Schlüsselparameter zu hoch)")
    return salt, t, m, p, head


class DecryptingReader(io.RawIOBase):
    def __init__(self, f, key: bytes, header: bytes):
        self.f, self.aes, self.header = f, AESGCM(key), header
        self.buf = b""
        self.index = 0
        self.done = False

    def readable(self):
        return True

    def _next(self) -> None:
        raw = self.f.read(4)
        if len(raw) < 4:
            raise BackupError("Backup-Datei ist unvollständig")
        (n,) = struct.unpack(">I", raw)
        if n > CHUNK + 16:
            raise BackupError("Ungültige Backup-Datei")
        nonce = self.f.read(12)
        ct = self.f.read(n)
        for final in (False, True):
            aad = self.header + struct.pack(">Q?", self.index, final)
            try:
                self.buf += self.aes.decrypt(nonce, ct, aad)
            except Exception:
                continue
            self.index += 1
            self.done = final
            return
        raise BackupError("Falsche Passphrase oder beschädigte Datei")

    def readinto(self, b) -> int:
        while not self.buf and not self.done:
            self._next()
        n = min(len(b), len(self.buf))
        b[:n] = self.buf[:n]
        self.buf = self.buf[n:]
        return n
