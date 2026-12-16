"""Ein minimaler Software-Authenticator für Tests (fmt "none", ES256)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import struct

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, encode_cbor


class SoftAuthenticator:
    def __init__(self, rp_id: str, origin: str, prf: bool = True):
        self.rp_id, self.origin, self.prf = rp_id, origin, prf
        self.creds: dict[bytes, dict] = {}

    def _client_data(self, typ: str, challenge: str) -> bytes:
        return json.dumps({"type": typ, "challenge": challenge, "origin": self.origin, "crossOrigin": False}).encode()

    def prf_output(self, cred_id: bytes, salt_b64: str) -> str | None:
        if not self.prf:
            return None
        secret = self.creds[cred_id]["prf_secret"]
        return bytes_to_base64url(hmac.new(secret, base64url_to_bytes(salt_b64), hashlib.sha256).digest())

    def create(self, options: dict) -> tuple[dict, bytes]:
        key = ec.generate_private_key(ec.SECP256R1())
        nums = key.public_key().public_numbers()
        cred_id = os.urandom(32)
        cose = encode_cbor({1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")})
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x45]) + struct.pack(">I", 0)
            + bytes(16) + struct.pack(">H", len(cred_id)) + cred_id + cose
        )
        att = encode_cbor({"fmt": "none", "attStmt": {}, "authData": auth_data})
        self.creds[cred_id] = {
            "key": key, "count": 0, "user_handle": options["user"]["id"], "prf_secret": os.urandom(32),
        }
        cd = self._client_data("webauthn.create", options["challenge"])
        return {
            "id": bytes_to_base64url(cred_id), "rawId": bytes_to_base64url(cred_id), "type": "public-key",
            "response": {"clientDataJSON": bytes_to_base64url(cd), "attestationObject": bytes_to_base64url(att),
                         "transports": ["internal"]},
            "clientExtensionResults": {},
        }, cred_id

    def get(self, options: dict, cred_id: bytes | None = None) -> tuple[dict, bytes]:
        cred_id = cred_id or next(iter(self.creds))
        c = self.creds[cred_id]
        c["count"] += 1
        auth_data = hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x05]) + struct.pack(">I", c["count"])
        cd = self._client_data("webauthn.get", options["challenge"])
        sig = c["key"].sign(auth_data + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": bytes_to_base64url(cred_id), "rawId": bytes_to_base64url(cred_id), "type": "public-key",
            "response": {"clientDataJSON": bytes_to_base64url(cd), "authenticatorData": bytes_to_base64url(auth_data),
                         "signature": bytes_to_base64url(sig), "userHandle": c["user_handle"]},
            "clientExtensionResults": {},
        }, cred_id
