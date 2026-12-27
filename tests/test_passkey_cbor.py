"""Passkey-Antworten kommen vom Gerät und sind nicht vertrauenswürdig: kleine CBOR-Daten dürfen den Server nicht aufhalten."""
import hashlib
import struct
import time

import pytest
from conftest import ORIGIN, RP_ID
from webauthn.helpers import bytes_to_base64url, encode_cbor, parse_cbor
from webauthn.helpers.exceptions import InvalidCBORData

SHAREABLE, SHAREDREF = b"\xd8\x1c", b"\xd8\x1d"


def _bomb(depth: int) -> bytes:
    """Jede Ebene enthält die vorige zweimal, über Verweise: wenige Byte ergeben beim Kodieren 2^depth Einträge."""
    out = b"\x80"
    for level in range(depth, 0, -1):
        # Die innere Liste steht vollständig im ersten Eintrag, der zweite verweist auf sie
        out = SHAREABLE + b"\x82" + out + SHAREDREF + bytes([0x18, level]) if level < depth else SHAREABLE + b"\x80"
    return b"\xa1\x01" + out


def _auth_data(flags: int, rest: bytes) -> bytes:
    return hashlib.sha256(RP_ID.encode()).digest() + bytes([flags]) + struct.pack(">I", 0) + rest


def _attested(cose: bytes) -> bytes:
    return bytes(16) + struct.pack(">H", 4) + b"abcd" + cose


def _large_map(n: int) -> bytes:
    return b"\xb9" + struct.pack(">H", n) + b"".join(b"\x19" + struct.pack(">H", i) + b"\x00" for i in range(n))


@pytest.mark.parametrize("data", [
    _bomb(22), b"\xc2\x41\x05", b"\xc5\x82\x1a\x7f\xff\xff\xff\x01", b"\x81\xd9\x01\x00\x80", b"\xa1\xd8\x1c\x01\x00",
    b"\x9f\xc0\x60\xff", _large_map(5000), b"\x81" * 40 + b"\x00", b"\x9b" + b"\x7f" + b"\xff" * 7, b"\x9a\x00\x01",
    b"", b"\x1c", b"\xff", b"\x5f\x01\xff", b"\x5f\x41\x00",
], ids=lambda d: d[:6].hex() or "leer")
def test_unexpected_cbor_is_refused_at_once(data):
    start = time.perf_counter()
    with pytest.raises(InvalidCBORData):
        parse_cbor(data)
    assert time.perf_counter() - start < 0.5


@pytest.mark.parametrize("value", [
    {1: 2, 3: -7, -1: 1, -2: b"x" * 32, -3: b"y" * 32},
    {"fmt": "packed", "attStmt": {"alg": -7, "sig": b"s" * 70, "x5c": [b"c" * 900, b"d" * 70000]}, "authData": b"a" * 400},
    {"credProtect": 2, "hmac-secret": True, "x": None, "y": 1.5, "z": [False, -(2 ** 63), 2 ** 64 - 1, ""]},
])
def test_ordinary_cbor_is_read_as_before(value):
    assert parse_cbor(encode_cbor(value)) == value
    assert parse_cbor(encode_cbor(value) + b"\xd8\x1c") == value  # nur der erste Eintrag zählt, dahinter folgt mehr


def test_indefinite_length_is_read_as_before():
    assert parse_cbor(b"\xbf\x61a\x9f\x01\x02\xff\x61b\x5f\x41x\x41y\xff\xff") == {"a": [1, 2], "b": b"xy"}


def _add_passkey(person, att: bytes):
    opts = person.client.post("/api/passkeys/begin").json()["options"]
    cd = person.auth._client_data("webauthn.create", opts["challenge"])
    return person.client.post("/api/register/finish", json={"credential": {
        "id": "YWJjZA", "rawId": "YWJjZA", "type": "public-key",
        "response": {"clientDataJSON": bytes_to_base64url(cd), "attestationObject": bytes_to_base64url(att)},
    }})


def test_bomb_in_new_passkey_does_not_block(family):
    _, anna = family
    att = encode_cbor({"fmt": "none", "attStmt": {}, "authData": _auth_data(0x45, _attested(_bomb(22)))})
    start = time.perf_counter()
    r = _add_passkey(anna, att)
    assert r.status_code == 400 and time.perf_counter() - start < 1
    assert anna.client.get("/api/docs").status_code == 200


def test_bomb_hidden_behind_a_shorter_key_does_not_block(family):
    """Die Bibliothek rechnet mit der Länge des neu kodierten Schlüssels weiter: die Erweiterung beginnt dann mitten
    in den Daten des Schlüssels."""
    _, anna = family
    bomb = _bomb(22)
    bomb += bytes(-len(bomb) % 8)
    n = len(bomb) // 8  # jede 0 in 9 statt 1 Byte: der neu kodierte Schlüssel ist genau um die Bombe kürzer
    cose = b"\xa1\x01\x82" + bytes([0x80 + n]) + (b"\x1b" + bytes(8)) * n + b"\x58" + bytes([len(bomb)]) + bomb
    att = encode_cbor({"fmt": "none", "attStmt": {}, "authData": _auth_data(0xC5, _attested(cose))})
    start = time.perf_counter()
    r = _add_passkey(anna, att)
    assert r.status_code == 400 and time.perf_counter() - start < 1


def test_bomb_in_login_does_not_block(app, admin):
    opts = admin.client.post("/api/login/begin").json()["options"]
    cred, _ = admin.auth.get(opts)
    cred["response"]["authenticatorData"] = bytes_to_base64url(_auth_data(0x85, _bomb(22)))
    start = time.perf_counter()
    r = admin.client.post("/api/login/finish", json={"credential": cred})
    assert r.status_code == 401 and time.perf_counter() - start < 1
    assert admin.login().status_code == 200
