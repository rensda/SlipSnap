from __future__ import annotations

import io
import itertools
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from softauthn import SoftAuthenticator  # noqa: E402

ORIGIN = "https://belege.example.test"
RP_ID = "belege.example.test"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data", master_key_file=tmp_path / "keys" / "master.key", rp_id=RP_ID,
        rp_name="SlipSnap", origin=ORIGIN, version="test", max_upload_mb=5, session_days=1,
    )


@pytest.fixture
def app(settings):
    application = create_app(settings, start_scheduler=False)
    yield application
    # Hintergrundaufträge dieses Tests abschließen, bevor das Verzeichnis verschwindet
    application.state.ctx.ocr.wait(120)


def new_client(app) -> TestClient:
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


_UNIQUE = itertools.count(1)


def jpeg_bytes(color=(200, 50, 50), unique: bool = False) -> bytes:
    """Testbild; unique=True macht jede Datei byte-verschieden (gleiche Dateien legt SlipSnap nur einmal an)."""
    buf = io.BytesIO()
    Image.new("RGB", (800, 1200), color).save(buf, "JPEG", comment=f"test {next(_UNIQUE)}" if unique else b"")
    return buf.getvalue()


class Person:
    """Ein Browser mit eigenem Passkey."""

    def __init__(self, app, prf=True):
        self.client = new_client(app)
        self.auth = SoftAuthenticator(RP_ID, ORIGIN, prf=prf)
        self.recovery_code = None

    def _register(self, begin_resp, passphrase=None):
        assert begin_resp.status_code == 200, begin_resp.text
        data = begin_resp.json()
        cred, cred_id = self.auth.create(data["options"])
        r = self.client.post("/api/register/finish", json={
            "credential": cred, "prf_output": self.auth.prf_output(cred_id, data["prf_salt"]),
            "passphrase": passphrase, "device_name": "Testgerät",
        })
        if r.status_code == 200 and r.json().get("recovery_code"):
            self.recovery_code = r.json()["recovery_code"]
        return r

    def setup(self, username="rene", display_name="Rene", passphrase=None):
        return self._register(self.client.post("/api/setup/begin", json={
            "username": username, "display_name": display_name}), passphrase)

    def accept_invite(self, url, passphrase=None):
        token = url.rsplit("/", 1)[1]
        return self._register(self.client.post("/api/invite/begin", json={"token": token}), passphrase)

    def login(self):
        data = self.client.post("/api/login/begin").json()
        cred, cred_id = self.auth.get(data["options"])
        return self.client.post("/api/login/finish", json={
            "credential": cred, "prf_output": self.auth.prf_output(cred_id, data["prf_salt"])})

    def upload(self, visibility="private", **form):
        return self.client.post(
            "/api/docs", data={"visibility": visibility, **form},
            files=[("files", ("bon.jpg", jpeg_bytes(unique=True), "image/jpeg"))],
        )


@pytest.fixture
def admin(app):
    p = Person(app)
    assert p.setup().status_code == 200
    return p


@pytest.fixture
def family(app, admin):
    r = admin.client.post("/api/users", json={"username": "anna", "display_name": "Anna"})
    assert r.status_code == 200, r.text
    anna = Person(app)
    assert anna.accept_invite(r.json()["invite_url"]).status_code == 200
    return admin, anna
