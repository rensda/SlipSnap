"""Verwaltung der Benutzerschlüssel (einpacken / auspacken)."""
from __future__ import annotations

import secrets

from . import crypto

PRF_SALT_INFO = b"SlipSnap PRF v1"


def _aad(user_id: int, kind: str) -> str:
    return f"user-key/{user_id}/{kind}"


def add_wrap(conn, user_id: int, user_key: bytes, kind: str, secret, credential_id: bytes | None = None) -> None:
    salt = secrets.token_bytes(16)
    if kind == "prf":
        wk = crypto.wrap_key_from_prf(secret, salt)
    elif kind == "passphrase":
        wk = crypto.wrap_key_from_passphrase(secret, salt)
    elif kind == "recovery":
        wk = crypto.wrap_key_from_recovery(secret, salt)
    elif kind == "upload":
        wk = crypto.wrap_key_from_token(secret, salt)
    else:
        raise ValueError(kind)
    if kind in ("passphrase", "recovery", "upload"):
        conn.execute("DELETE FROM key_wraps WHERE user_id = ? AND kind = ?", (user_id, kind))
    conn.execute(
        "INSERT INTO key_wraps(user_id, kind, credential_id, salt, wrapped) VALUES (?,?,?,?,?)",
        (user_id, kind, credential_id, salt, crypto.encrypt(wk, user_key, _aad(user_id, kind))),
    )


def unwrap(conn, user_id: int, kind: str, secret, credential_id: bytes | None = None) -> bytes | None:
    if kind == "prf":
        rows = conn.execute(
            "SELECT salt, wrapped FROM key_wraps WHERE user_id=? AND kind='prf' AND credential_id=?",
            (user_id, credential_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT salt, wrapped FROM key_wraps WHERE user_id=? AND kind=?", (user_id, kind)
        ).fetchall()
    for row in rows:
        if kind == "prf":
            wk = crypto.wrap_key_from_prf(secret, row["salt"])
        elif kind == "passphrase":
            wk = crypto.wrap_key_from_passphrase(secret, row["salt"])
        elif kind == "upload":
            wk = crypto.wrap_key_from_token(secret, row["salt"])
        else:
            wk = crypto.wrap_key_from_recovery(secret, row["salt"])
        try:
            return crypto.decrypt(wk, row["wrapped"], _aad(user_id, kind))
        except crypto.DecryptionError:
            continue
    return None


def has_wrap(conn, user_id: int, kind: str, credential_id: bytes | None = None) -> bool:
    if kind == "prf":
        q = conn.execute(
            "SELECT 1 FROM key_wraps WHERE user_id=? AND kind='prf' AND credential_id=?", (user_id, credential_id)
        )
    else:
        q = conn.execute("SELECT 1 FROM key_wraps WHERE user_id=? AND kind=?", (user_id, kind))
    return q.fetchone() is not None
