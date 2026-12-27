"""Backup-Ziele in der Cloud: OneDrive (Microsoft Graph) und Google Drive.

Beide verwenden OAuth 2.0 (Autorisierungscode + PKCE). Die App-Registrierung
(Client-ID/-Secret) legt der Nutzer selbst an; Tokens werden verschlüsselt
in den Einstellungen gespeichert. Nur der App-Ordner bzw. selbst angelegte
Dateien sind zugänglich.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import shutil
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx

from . import backup
from .backup import outdated

UPLOAD_CHUNK = 320 * 1024 * 20  # 6,25 MiB – Vielfaches von 320 KiB (OneDrive) und 256 KiB (Google)
TIMEOUT = httpx.Timeout(60.0, connect=15.0)


class CloudError(Exception):
    pass


def receive(chunks, dest: Path) -> None:
    """Backup vom Ziel in eine Datei schreiben, mit derselben Obergrenze wie beim Hochladen. Der Größe, die ein Server
    nennt, ist nicht zu trauen, und auf einer vollen Platte lässt sich die Datenbank nicht mehr öffnen."""
    dest, size = Path(dest), 0
    with open(dest, "wb") as f:
        for chunk in chunks:
            size += len(chunk)
            check_size(size)
            if shutil.disk_usage(dest.parent).free < backup.RESERVE // 2:
                raise CloudError("Zu wenig Speicherplatz im Datenordner für das Backup und die entpackten Daten")
            f.write(chunk)


def check_size(size: int) -> None:
    if size > backup.MAX_RESTORE_UPLOAD:
        raise CloudError(f"Backup-Datei zu groß (höchstens {backup.MAX_RESTORE_UPLOAD // backup.GIB} GB)")


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class Provider:
    id = ""
    name = ""
    auth_url = ""
    token_url = ""
    scope = ""
    extra_auth: dict = {}

    def __init__(self, store, transport: httpx.BaseTransport | None = None):
        self.store = store  # SettingsStore
        self.transport = transport

    # --- Konfiguration ------------------------------------------------------
    @property
    def key(self) -> str:
        return f"cloud.{self.id}"

    def config(self) -> dict:
        return self.store.get(self.key, {}) or {}

    def save(self, **changes) -> dict:
        return self.store.update(self.key, **changes)

    def client(self) -> httpx.Client:
        return httpx.Client(timeout=TIMEOUT, transport=self.transport, follow_redirects=True)

    def status(self) -> dict:
        c = self.config()
        return {"configured": bool(c.get("client_id")), "connected": bool(c.get("refresh_token")),
                "account": c.get("account"), "last": c.get("last")}

    # --- OAuth --------------------------------------------------------------
    def authorize_url(self, redirect_uri: str, state: str, challenge: str) -> str:
        c = self.config()
        if not c.get("client_id"):
            raise CloudError("Client-ID fehlt")
        params = {"client_id": c["client_id"], "response_type": "code", "redirect_uri": redirect_uri,
                  "scope": self.scope, "state": state, "code_challenge": challenge,
                  "code_challenge_method": "S256", **self.extra_auth}
        return f"{self.auth_url}?{urlencode(params)}"

    def _token(self, data: dict) -> dict:
        c = self.config()
        data = {"client_id": c["client_id"], **({"client_secret": c["client_secret"]} if c.get("client_secret") else {}), **data}
        with self.client() as http:
            r = http.post(self.token_url, data=data)
        if r.status_code != 200:
            raise CloudError(f"Anmeldung bei {self.name} fehlgeschlagen ({r.status_code}): {r.text[:200]}")
        tok = r.json()
        changes = {"access_token": tok["access_token"], "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60}
        if tok.get("refresh_token"):
            changes["refresh_token"] = tok["refresh_token"]
        old = data.get("refresh_token")
        # Während der Anfrage getrennt oder neu verbunden: nicht wieder verbinden bzw. nichts überschreiben
        if old and self.store.update_if(self.key, {"refresh_token": old}, **changes) is None:
            raise CloudError(f"{self.name} ist nicht verbunden")
        if not old:
            self.save(**changes)
        return tok

    def exchange_code(self, code: str, redirect_uri: str, verifier: str) -> None:
        self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                     "code_verifier": verifier})
        self.save(account=self.account_name())

    def access_token(self) -> str:
        c = self.config()
        if not c.get("refresh_token"):
            raise CloudError(f"{self.name} ist nicht verbunden")
        if c.get("access_token") and c.get("expires_at", 0) > time.time():
            return c["access_token"]
        return self._token({"grant_type": "refresh_token", "refresh_token": c["refresh_token"]})["access_token"]

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.access_token()}"}

    def disconnect(self) -> None:
        c = self.config()
        self.store.set(self.key, {k: c[k] for k in ("client_id", "client_secret") if k in c})

    @staticmethod
    def _check(r: httpx.Response, what: str) -> httpx.Response:
        if r.status_code >= 400:
            raise CloudError(f"{what} fehlgeschlagen ({r.status_code}): {r.text[:200]}")
        return r

    # --- von Unterklassen umzusetzen ---------------------------------------
    def account_name(self) -> str | None: ...
    def upload(self, path: Path) -> None: ...
    def list(self) -> list[dict]: ...
    def download(self, file_id: str, dest: Path) -> None: ...
    def delete(self, file_id: str) -> None: ...

    def prune(self, keep: int, hold=()) -> int:
        files = [f for f in self.list() if f["name"].startswith("SlipSnap-Backup-")]
        names = outdated((f["name"] for f in files), keep, hold)
        old = [f for f in files if f["name"] in names]
        for f in old:
            self.delete(f["id"])
        return len(old)


class OneDrive(Provider):
    id = "onedrive"
    name = "OneDrive"
    auth_url = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
    token_url = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
    scope = "offline_access Files.ReadWrite.AppFolder User.Read"
    graph = "https://graph.microsoft.com/v1.0"

    def account_name(self) -> str | None:
        with self.client() as http:
            r = http.get(f"{self.graph}/me", headers=self.headers())
        return (r.json().get("userPrincipalName") or r.json().get("displayName")) if r.status_code == 200 else None

    def upload(self, path: Path) -> None:
        size = path.stat().st_size
        with self.client() as http:
            r = self._check(http.post(f"{self.graph}/me/drive/special/approot:/{path.name}:/createUploadSession",
                                      headers=self.headers(), json={"item": {"@microsoft.graph.conflictBehavior": "replace"}}),
                            "Upload zu OneDrive")
            url = r.json()["uploadUrl"]
            with open(path, "rb") as f:
                pos = 0
                while pos < size or size == 0:
                    chunk = f.read(UPLOAD_CHUNK)
                    end = pos + len(chunk) - 1
                    r = http.put(url, content=chunk, headers={"Content-Range": f"bytes {pos}-{end}/{size}"})
                    self._check(r, "Upload zu OneDrive")
                    pos += len(chunk)
                    if size == 0:
                        break

    def list(self) -> list[dict]:
        with self.client() as http:
            r = self._check(http.get(f"{self.graph}/me/drive/special/approot/children",
                                     params={"$select": "id,name,size,createdDateTime", "$top": "200"},
                                     headers=self.headers()), "Liste von OneDrive")
        return [{"id": i["id"], "name": i["name"], "size": i.get("size", 0), "created": i.get("createdDateTime")}
                for i in r.json().get("value", []) if i["name"].endswith(".slipsnap")]

    def download(self, file_id: str, dest: Path) -> None:
        with self.client() as http, http.stream("GET", f"{self.graph}/me/drive/items/{quote(file_id, safe='')}/content",
                                                 headers=self.headers()) as r:
            self._check(r, "Download von OneDrive")
            receive(r.iter_bytes(), dest)

    def delete(self, file_id: str) -> None:
        with self.client() as http:
            r = http.delete(f"{self.graph}/me/drive/items/{quote(file_id, safe='')}", headers=self.headers())
        if r.status_code not in (204, 404):
            self._check(r, "Löschen auf OneDrive")


class GoogleDrive(Provider):
    id = "gdrive"
    name = "Google Drive"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    scope = "https://www.googleapis.com/auth/drive.file"
    extra_auth = {"access_type": "offline", "prompt": "consent"}
    api = "https://www.googleapis.com/drive/v3"
    upload_api = "https://www.googleapis.com/upload/drive/v3"
    folder_name = "SlipSnap Backups"

    def account_name(self) -> str | None:
        with self.client() as http:
            r = http.get(f"{self.api}/about", params={"fields": "user(emailAddress)"}, headers=self.headers())
        return r.json().get("user", {}).get("emailAddress") if r.status_code == 200 else None

    def _folder(self, http: httpx.Client) -> str:
        c = self.config()
        if c.get("folder_id"):
            r = http.get(f"{self.api}/files/{quote(c['folder_id'], safe='')}", params={"fields": "id,trashed"}, headers=self.headers())
            if r.status_code == 200 and not r.json().get("trashed"):
                return c["folder_id"]
        r = self._check(http.post(f"{self.api}/files", headers=self.headers(), params={"fields": "id"},
                                  json={"name": self.folder_name, "mimeType": "application/vnd.google-apps.folder"}),
                        "Ordner in Google Drive anlegen")
        self.save(folder_id=r.json()["id"])
        return r.json()["id"]

    def upload(self, path: Path) -> None:
        size = path.stat().st_size
        with self.client() as http:
            folder = self._folder(http)
            r = self._check(http.post(f"{self.upload_api}/files", params={"uploadType": "resumable"},
                                      headers={**self.headers(), "X-Upload-Content-Type": "application/octet-stream",
                                               "X-Upload-Content-Length": str(size)},
                                      json={"name": path.name, "parents": [folder]}), "Upload zu Google Drive")
            url = r.headers["Location"]
            with open(path, "rb") as f:
                pos = 0
                while True:
                    chunk = f.read(UPLOAD_CHUNK)
                    end = pos + len(chunk) - 1
                    rng = f"bytes {pos}-{end}/{size}" if chunk else f"bytes */{size}"
                    r = http.put(url, content=chunk, headers={"Content-Range": rng})
                    if r.status_code in (200, 201):
                        return
                    if r.status_code != 308:
                        self._check(r, "Upload zu Google Drive")
                    pos += len(chunk)
                    if not chunk:
                        raise CloudError("Upload zu Google Drive unvollständig")

    def list(self) -> list[dict]:
        with self.client() as http:
            folder = self._folder(http)
            r = self._check(http.get(f"{self.api}/files", headers=self.headers(), params={
                "q": f"'{folder}' in parents and trashed=false", "fields": "files(id,name,size,createdTime)",
                "pageSize": "200", "orderBy": "name"}), "Liste von Google Drive")
        return [{"id": f["id"], "name": f["name"], "size": int(f.get("size", 0)), "created": f.get("createdTime")}
                for f in r.json().get("files", []) if f["name"].endswith(".slipsnap")]

    def download(self, file_id: str, dest: Path) -> None:
        with self.client() as http, http.stream("GET", f"{self.api}/files/{quote(file_id, safe='')}", params={"alt": "media"},
                                                 headers=self.headers()) as r:
            self._check(r, "Download von Google Drive")
            receive(r.iter_bytes(), dest)

    def delete(self, file_id: str) -> None:
        with self.client() as http:
            r = http.delete(f"{self.api}/files/{quote(file_id, safe='')}", headers=self.headers())
        if r.status_code not in (204, 404):
            self._check(r, "Löschen auf Google Drive")


PROVIDERS = {p.id: p for p in (OneDrive, GoogleDrive)}
