"""Kryptografie-Bausteine.

Schlüsselhierarchie
-------------------
* Master-Schlüssel (32 Byte, Datei außerhalb von /data):
  - daraus per HKDF der SQLCipher-Schlüssel der Datenbank
  - daraus per HKDF der Familienschlüssel für Belege "für alle"
* Benutzerschlüssel (32 Byte, zufällig pro Benutzer):
  - liegt nie im Klartext auf der Platte
  - ist mehrfach "eingepackt": pro Passkey (WebAuthn-PRF), per Passphrase
    (Argon2id) und per Wiederherstellungsschlüssel
* Belegschlüssel (32 Byte, zufällig pro Beleg):
  - verschlüsselt Dateien und Metadaten des Belegs
  - ist eingepackt mit dem Benutzerschlüssel des Besitzers (privat)
    oder mit dem Familienschlüssel (für alle)
"""
from __future__ import annotations

import base64
import os
import secrets

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_LEN = 32
_VERSION = b"\x01"
NONCE_LEN = 12


class DecryptionError(Exception):
    pass


def random_key() -> bytes:
    return secrets.token_bytes(KEY_LEN)


def hkdf(secret: bytes, info: str, salt: bytes | None = None) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=salt, info=info.encode()).derive(secret)


def encrypt(key: bytes, plaintext: bytes, aad: str) -> bytes:
    nonce = os.urandom(NONCE_LEN)
    return _VERSION + nonce + AESGCM(key).encrypt(nonce, plaintext, aad.encode())


def decrypt(key: bytes, blob: bytes, aad: str) -> bytes:
    if len(blob) < 1 + NONCE_LEN + 16 or blob[:1] != _VERSION:
        raise DecryptionError("Ungültiges Format")
    nonce = blob[1 : 1 + NONCE_LEN]
    try:
        return AESGCM(key).decrypt(nonce, blob[1 + NONCE_LEN :], aad.encode())
    except Exception as exc:  # InvalidTag
        raise DecryptionError("Entschlüsselung fehlgeschlagen") from exc


# --- Einpacken des Benutzerschlüssels -------------------------------------

def wrap_key_from_prf(prf_output: bytes, salt: bytes) -> bytes:
    return hkdf(prf_output, "slipsnap/user-key-wrap/prf", salt)


def wrap_key_from_passphrase(passphrase: str, salt: bytes) -> bytes:
    return hash_secret_raw(
        passphrase.encode(), salt, time_cost=3, memory_cost=64 * 1024, parallelism=2,
        hash_len=KEY_LEN, type=Type.ID,
    )


def wrap_key_from_recovery(code: str, salt: bytes) -> bytes:
    return hkdf(normalize_recovery_code(code).encode(), "slipsnap/user-key-wrap/recovery", salt)


def wrap_key_from_token(token: str, salt: bytes) -> bytes:
    """Upload-Schlüssel (zufällig, 256 Bit) → Hüllschlüssel. Kein langsamer KDF nötig."""
    return hkdf(token.encode(), "slipsnap/user-key-wrap/upload", salt)


# --- Wiederherstellungsschlüssel ------------------------------------------

def new_recovery_code() -> str:
    """160 Bit Zufall, Base32, in 4er-Gruppen (z. B. ABCD-EFGH-...)."""
    raw = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    return "-".join(raw[i : i + 4] for i in range(0, len(raw), 4))


def normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


# --- Master-Schlüssel ------------------------------------------------------

def load_or_create_master_key(path) -> bytes:
    from pathlib import Path

    p = Path(path)
    if p.exists():
        data = p.read_bytes().strip()
        try:
            key = bytes.fromhex(data.decode())
        except ValueError as exc:
            raise RuntimeError(f"Master-Schlüssel in {p} ist ungültig") from exc
        if len(key) != KEY_LEN:
            raise RuntimeError(f"Master-Schlüssel in {p} hat falsche Länge")
        return key
    p.parent.mkdir(parents=True, exist_ok=True)
    key = random_key()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(key.hex() + "\n")
    return key
