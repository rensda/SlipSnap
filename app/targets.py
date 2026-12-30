"""Backup-Ziele im Heimnetz: Ordner (z. B. NFS/SMB-Freigabe über Unraid eingebunden), SMB und SFTP.

Alle Ziele haben dieselbe Schnittstelle wie die Cloud-Anbieter in cloud.py:
status(), upload(path), list(), download(id, dest), delete(id), prune(keep), disconnect().
Zugangsdaten liegen verschlüsselt im SettingsStore (Schlüssel ``target.<id>``).
"""
from __future__ import annotations

import base64
import contextlib
import errno
import hashlib
import io
import os
import posixpath
import shutil
import socket
import threading
import time
from pathlib import Path

from .backup import outdated
from .cloud import CloudError, check_size, receive

PREFIX = "SlipSnap-Backup-"
SUFFIX = ".slipsnap"
LIST_MAX, LIST_TIME = 100_000, 300  # Einträge und Sekunden je Verzeichnisliste
CONNECT_TIME = 60  # Sekunden, bis die Anmeldung fertig sein muss
IDLE_TIME = 300  # Sekunden je 4 MB (SMB; bei SFTP wartet paramiko höchstens 120 s auf eine Antwort)
TRANSFER_TIME = 12 * 3600  # Sekunden je Backup-Datei: 20 GB mit 0,5 MB/s


def _is_backup(name: str) -> bool:
    return name.startswith(PREFIX) and name.endswith(SUFFIX)


def _bounded(entries):
    """Verzeichnisliste mit Obergrenze: Ein Server, der endlos Einträge liefert, hielte sonst alle Backups auf."""
    end = time.monotonic() + LIST_TIME
    for n, entry in enumerate(entries):
        if n >= LIST_MAX or time.monotonic() > end:
            raise CloudError("Zu viele Dateien im Backup-Ordner")
        yield entry


@contextlib.contextmanager
def _watch(cut, limit: float, idle: float | None = None):
    """Ruft cut() auf, wenn der Block länger als ``limit`` Sekunden dauert oder sich ``idle`` Sekunden lang niemand
    meldet (Rückgabe: Funktion dafür). Ein Server, der nach der Anmeldung verstummt, hielte sonst alle Backups auf, bis
    der Container neu startet. Danach jede Sekunde wieder: Aufräumen baut vielleicht eine neue Verbindung auf."""
    done, start = threading.Event(), time.monotonic()
    seen = [start]

    def left() -> float:
        end = start + limit if idle is None else min(start + limit, seen[0] + idle)
        return end - time.monotonic()

    def loop() -> None:
        while (wait := left()) > 0:
            if done.wait(wait):
                return
        while True:
            with contextlib.suppress(Exception):
                cut()
            if done.wait(1):
                return

    threading.Thread(target=loop, name="backup-watch", daemon=True).start()
    try:
        yield lambda: seen.__setitem__(0, time.monotonic())
    finally:
        done.set()


def _chunks(src, alive=lambda: None):
    """Datei in Stücken von 4 MB lesen; alive() nach jedem."""
    while chunk := src.read(4 * 1024 * 1024):
        alive()
        yield chunk


def _is_secret(f: dict) -> bool:
    """Passwörter und als ``secret`` markierte Felder (z. B. privater Schlüssel) verlassen den Server nie."""
    return f["type"] == "password" or bool(f.get("secret"))


class Target:
    id = ""
    name = ""
    kind = "lan"
    fields: list[dict] = []  # für die Oberfläche: name, label, type, required, placeholder

    def __init__(self, store, transport=None):
        self.store = store

    @property
    def key(self) -> str:
        return f"target.{self.id}"

    def config(self) -> dict:
        return self.store.get(self.key, {}) or {}

    def save(self, **changes) -> dict:
        return self.store.update(self.key, **changes)

    def configured(self) -> bool:
        c = self.config()
        return all(c.get(f["name"]) for f in self.fields if f.get("required"))

    def status(self) -> dict:
        c = self.config()
        public = {f["name"]: c.get(f["name"]) for f in self.fields if not _is_secret(f)}
        secrets_set = {f["name"]: bool(c.get(f["name"])) for f in self.fields if _is_secret(f)}
        ok = self.configured()
        return {"configured": ok, "connected": ok, "account": self.describe() if ok else None,
                "last": c.get("last"), "settings": public, "secrets_set": secrets_set,
                "host_key": c.get("host_key")}

    def describe(self) -> str:
        return ""

    def configure(self, values: dict) -> None:
        c = self.config()
        new = {k: v for k, v in c.items() if k in ("last", "schedule", "schedule_since", "last_scheduled")}
        kept = []
        for f in self.fields:
            v = values.get(f["name"])
            if _is_secret(f) and (v is None or (isinstance(v, str) and v.strip() == "")):
                v = c.get(f["name"])  # leer lassen = unverändert
                kept += [f] if v else []
            if isinstance(v, str):
                v = v.strip() if f["type"] != "textarea" else v.strip() + "\n"
                if f["type"] == "textarea" and v == "\n":
                    v = ""
            if f["type"] == "number" and v not in (None, ""):
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise CloudError(f"{f['label']}: bitte eine Zahl eingeben") from None
            if f.get("required") and not v:
                raise CloudError(f"{f['label']} fehlt")
            if v not in (None, ""):
                new[f["name"]] = v
        self.validate(new)
        if kept and any(c.get(k) != new.get(k) for k in ("host", "server", "port")):
            # Die gespeicherten Zugangsdaten zeigt SlipSnap nie an, also dürfen sie auch nicht an einen anderen Server gehen
            raise CloudError("Der Server hat sich geändert. Bitte das Passwort bzw. den privaten Schlüssel neu eingeben.")
        if self.id == "sftp" and (c.get("host"), c.get("port")) != (new.get("host"), new.get("port")):
            new.pop("host_key", None)
        elif c.get("host_key"):
            new["host_key"] = c["host_key"]
        self.store.set(self.key, new)

    def validate(self, cfg: dict) -> None:
        pass

    def disconnect(self) -> None:
        self.store.delete(self.key)

    def test(self) -> str:
        """Schreibt, liest und löscht eine kleine Testdatei. Gibt eine Beschreibung zurück."""
        name = f"{PREFIX}test-{os.urandom(4).hex()}.tmp"
        self._put_bytes(name, b"SlipSnap Verbindungstest")
        try:
            names = {f["name"] for f in self._list_raw()}
            if name not in names:
                raise CloudError("Testdatei wurde geschrieben, ist aber nicht sichtbar")
        finally:
            self.delete(name)
        return self.describe()

    def prune(self, keep: int, hold=()) -> int:
        raw = self._list_raw()
        # halbe Übertragungen abgebrochener Läufe
        parts = [f for f in raw if f["name"].startswith(PREFIX) and f["name"].endswith(SUFFIX + ".part")]
        names = set(outdated((f["name"] for f in raw if _is_backup(f["name"])), keep, hold))
        old = [f for f in raw if f["name"] in names]
        end = time.monotonic() + LIST_TIME
        for f in parts + old:
            if time.monotonic() > end:
                break  # den Rest löscht der nächste Lauf
            self.delete(f["id"])
        return len(old)

    def list(self) -> list[dict]:
        return [f for f in self._list_raw() if _is_backup(f["name"])]

    # von Unterklassen umzusetzen
    def _list_raw(self) -> list[dict]: ...
    def _put_bytes(self, name: str, data: bytes) -> None: ...
    def upload(self, path: Path) -> None: ...
    def download(self, file_id: str, dest: Path) -> None: ...
    def delete(self, file_id: str) -> None: ...

    @staticmethod
    def _safe_name(file_id: str) -> str:
        name = posixpath.basename(file_id.replace("\\", "/"))
        if not name.startswith(PREFIX) or name in (".", "..") or "/" in name:
            raise CloudError("Ungültiger Dateiname")
        return name


# ---------------------------------------------------------------- Ordner
class FolderTarget(Target):
    """Ein Ordner im Container – z. B. eine NFS- oder SMB-Freigabe, die Unraid einbindet
    (Unassigned Devices) und per Pfad-Zuordnung als /backup in den Container gibt."""

    id = "folder"
    name = "Ordner / NFS"
    fields = [{"name": "path", "label": "Pfad im Container", "type": "text", "required": True, "placeholder": "/backup"}]

    def _dir(self) -> Path:
        return Path(self.config()["path"])

    def describe(self) -> str:
        return self.config().get("path", "")

    def validate(self, cfg: dict) -> None:
        p = Path(cfg["path"])
        if not p.is_absolute():
            raise CloudError("Bitte einen absoluten Pfad angeben, z. B. /backup")
        resolved = p.resolve()
        for forbidden in ("/data", "/keys", "/app", "/certs", "/proc", "/sys", "/etc", "/usr", "/bin"):
            if resolved == Path(forbidden) or Path(forbidden) in resolved.parents:
                raise CloudError(f"{forbidden} ist als Backup-Ziel nicht erlaubt")
        if not p.is_dir():
            raise CloudError(f"Ordner {p} gibt es im Container nicht – in Unraid eine Pfad-Zuordnung anlegen")
        if not os.access(p, os.W_OK):
            raise CloudError(f"Keine Schreibrechte auf {p} (SlipSnap läuft als Benutzer 99:100)")

    def _list_raw(self) -> list[dict]:
        out = []
        try:
            entries = list(os.scandir(self._dir()))
        except OSError as exc:
            raise CloudError(f"Ordner nicht lesbar: {exc}") from exc
        for e in entries:
            if e.is_file(follow_symlinks=False):
                st = e.stat()
                out.append({"id": e.name, "name": e.name, "size": st.st_size, "created": None})
        return out

    def _put_bytes(self, name: str, data: bytes) -> None:
        with open(self._dir() / name, "xb") as f:
            f.write(data)

    def upload(self, path: Path) -> None:
        self._remove_old_parts()
        dest = self._dir() / path.name
        # Zufälliger Name und „x“ (nur neu anlegen, keinem Link folgen): Ein auf der Freigabe vorbereiteter Link
        # könnte das Schreiben sonst auf Datenbank oder Schlüssel des Servers umleiten
        tmp = dest.with_name(f"{dest.name}.{os.urandom(8).hex()}.part")
        try:
            with open(path, "rb") as src, open(tmp, "xb") as out:
                shutil.copyfileobj(src, out, 4 * 1024 * 1024)
            os.replace(tmp, dest)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise CloudError(f"Kopieren in den Ordner fehlgeschlagen: {exc.strerror or exc}") from exc

    def _remove_old_parts(self) -> None:
        """Reste abgebrochener Läufe. Jüngere bleiben: vielleicht schreibt gerade ein zweiter Server in den Ordner."""
        for p in self._dir().glob(f"{PREFIX}*.part"):
            with contextlib.suppress(OSError):
                if p.lstat().st_mtime < time.time() - 86400:
                    p.unlink()

    def download(self, file_id: str, dest: Path) -> None:
        with open(self._dir() / self._safe_name(file_id), "rb") as src:
            receive(_chunks(src), dest)

    def delete(self, file_id: str) -> None:
        if file_id.startswith(PREFIX) and file_id.endswith(".tmp"):
            (self._dir() / posixpath.basename(file_id)).unlink(missing_ok=True)
            return
        (self._dir() / self._safe_name(file_id)).unlink(missing_ok=True)


# ---------------------------------------------------------------- SFTP
class SftpTarget(Target):
    id = "sftp"
    name = "SFTP"
    fields = [
        {"name": "host", "label": "Server", "type": "text", "required": True, "placeholder": "192.168.1.10"},
        {"name": "port", "label": "Port", "type": "number", "required": False, "placeholder": "22"},
        {"name": "username", "label": "Benutzer", "type": "text", "required": True, "placeholder": "backup"},
        {"name": "password", "label": "Passwort", "type": "password", "required": False, "placeholder": "Passwort"},
        {"name": "private_key", "label": "Privater Schlüssel (statt Passwort)", "type": "textarea", "required": False,
         "secret": True, "placeholder": "-----BEGIN OPENSSH PRIVATE KEY-----"},
        {"name": "path", "label": "Ordner", "type": "text", "required": True, "placeholder": "/backups/slipsnap"},
    ]

    def describe(self) -> str:
        c = self.config()
        return f"{c.get('username')}@{c.get('host')}:{c.get('path')}"

    def validate(self, cfg: dict) -> None:
        if not cfg.get("password") and not cfg.get("private_key"):
            raise CloudError("Bitte Passwort oder privaten Schlüssel angeben")
        if cfg.get("private_key"):
            self._load_key(cfg["private_key"])

    @staticmethod
    def _load_key(text: str):
        import paramiko

        for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
            try:
                return cls.from_private_key(io.StringIO(text))
            except Exception:  # noqa: BLE001 – nächsten Typ probieren
                continue
        raise CloudError("Privater Schlüssel nicht lesbar (Ed25519, ECDSA oder RSA ohne Passphrase)")

    def _connect(self):
        import paramiko

        c = self.config()
        port = int(c.get("port") or 22)
        try:
            sock = socket.create_connection((c["host"], port), timeout=20)
            t = paramiko.Transport(sock)
            t.banner_timeout = 20
            t.start_client(timeout=20)
        except Exception as exc:  # noqa: BLE001
            raise CloudError(f"SFTP-Server nicht erreichbar: {exc}") from exc
        key = t.get_remote_server_key()
        fp = "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        known = c.get("host_key")
        if known and known != fp:
            t.close()
            raise CloudError(f"Host-Schlüssel hat sich geändert ({fp}). Falls gewollt: Ziel neu einrichten.")
        try:
            if c.get("private_key"):
                t.auth_publickey(c["username"], self._load_key(c["private_key"]))
            else:
                t.auth_password(c["username"], c.get("password", ""))
        except Exception as exc:  # noqa: BLE001
            t.close()
            raise CloudError(f"Anmeldung am SFTP-Server fehlgeschlagen: {exc}") from exc
        if not known:
            self.save(host_key=fp)  # beim ersten Verbinden merken (wird in der App angezeigt)
        try:
            with _watch(t.close, CONNECT_TIME):  # paramiko selbst wartet hier unbegrenzt
                sftp = paramiko.SFTPClient.from_transport(t)
            sftp.get_channel().settimeout(120)
        except Exception as exc:  # noqa: BLE001
            t.close()
            raise CloudError(f"SFTP-Server nicht erreichbar: {exc}") from exc
        return t, sftp

    def _dir(self) -> str:
        return self.config()["path"].rstrip("/") or "/"

    def _with(self, fn, limit: float):
        """fn mit einer Verbindung ausführen; nach limit Sekunden wird sie getrennt."""
        t, sftp = self._connect()
        try:
            with _watch(t.close, limit):
                return fn(sftp)
        except CloudError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CloudError(f"SFTP-Fehler: {exc}") from exc
        finally:
            sftp.close()
            t.close()

    def _list_raw(self) -> list[dict]:
        # listdir_iter statt listdir_attr: das glaubt dem Server jede Anzahl. „.“ überspringt es, dafür die Zeitgrenze
        return self._with(lambda s: [{"id": a.filename, "name": a.filename, "size": a.st_size or 0, "created": None}
                                     for a in _bounded(s.listdir_iter(self._dir(), read_aheads=1))
                                     if a.filename.startswith(PREFIX)], LIST_TIME)

    def _put_bytes(self, name: str, data: bytes) -> None:
        self._with(lambda s: s.putfo(io.BytesIO(data), posixpath.join(self._dir(), name), confirm=True), LIST_TIME)

    def upload(self, path: Path) -> None:
        def go(s):
            tmp = posixpath.join(self._dir(), path.name + ".part")
            final = posixpath.join(self._dir(), path.name)
            try:
                s.put(str(path), tmp, confirm=True)
            except Exception:
                try:
                    s.remove(tmp)
                except Exception:  # noqa: BLE001 – Verbindung weg: das räumt der nächste Lauf auf
                    pass
                raise
            try:
                s.posix_rename(tmp, final)
            except Exception:  # noqa: BLE001 – Server ohne posix-rename
                s.rename(tmp, final)
        self._with(go, TRANSFER_TIME)

    def download(self, file_id: str, dest: Path) -> None:
        name = self._safe_name(file_id)

        def go(s):
            with s.open(posixpath.join(self._dir(), name), "rb") as src:
                size = src.stat().st_size or 0
                check_size(size)  # vor prefetch: das legt je 32 KB der genannten Größe einen Eintrag an
                src.prefetch(size, 64)
                receive(_chunks(src), dest)
        self._with(go, TRANSFER_TIME)

    def delete(self, file_id: str) -> None:
        name = posixpath.basename(file_id)
        if not name.startswith(PREFIX):
            raise CloudError("Ungültiger Dateiname")

        def go(s):
            try:
                s.remove(posixpath.join(self._dir(), name))
            except FileNotFoundError:
                pass
        self._with(go, LIST_TIME)


# ---------------------------------------------------------------- SMB
class SmbTarget(Target):
    id = "smb"
    name = "SMB (Windows/NAS)"
    fields = [
        {"name": "server", "label": "Server", "type": "text", "required": True, "placeholder": "192.168.1.10"},
        {"name": "share", "label": "Freigabe", "type": "text", "required": True, "placeholder": "backups"},
        {"name": "path", "label": "Unterordner", "type": "text", "required": False, "placeholder": "slipsnap"},
        {"name": "username", "label": "Benutzer", "type": "text", "required": True, "placeholder": "backup"},
        {"name": "password", "label": "Passwort", "type": "password", "required": True, "placeholder": "Passwort"},
        {"name": "domain", "label": "Domäne", "type": "text", "required": False, "placeholder": ""},
    ]

    def describe(self) -> str:
        c = self.config()
        sub = ("\\" + c["path"].strip("\\/").replace("/", "\\")) if c.get("path") else ""
        return f"\\\\{c.get('server')}\\{c.get('share')}{sub}"

    def _unc(self, name: str = "") -> str:
        base = self.describe()
        return base + ("\\" + name if name else "")

    def _session(self):
        import smbclient

        c = self.config()
        user = f"{c['domain']}\\{c['username']}" if c.get("domain") else c["username"]
        try:
            smbclient.register_session(c["server"], username=user, password=c["password"],
                                       connection_timeout=20, auth_protocol="ntlm")
        except Exception as exc:  # noqa: BLE001
            raise CloudError(f"Anmeldung an der SMB-Freigabe fehlgeschlagen: {exc}") from exc
        return smbclient

    @staticmethod
    def _cut() -> None:
        """Verbindungen trennen: smbclient wartet unbegrenzt auf Antworten. Nur den Socket, close() wartet auf andere
        Threads, die vielleicht gerade nicht weiterkommen."""
        from smbclient import _pool

        for conn in list(_pool._SMB_CONNECTIONS.values()):  # nur dieses Ziel verwendet smbclient
            with contextlib.suppress(OSError, AttributeError):
                conn.transport._sock.shutdown(socket.SHUT_RDWR)

    def _with(self, fn, limit: float, idle: float | None = None):
        """fn(smbclient, alive) ausführen. Nach limit Sekunden oder idle Sekunden ohne alive() wird getrennt."""
        with _watch(self._cut, CONNECT_TIME):
            smb = self._session()
        try:
            with _watch(self._cut, limit, idle) as alive:
                return fn(smb, alive)
        except CloudError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CloudError(f"SMB-Fehler: {exc}") from exc

    def _list_raw(self) -> list[dict]:
        def go(smb, _):
            out = []
            for e in _bounded(smb.scandir(self._unc())):
                if e.name.startswith(PREFIX) and e.is_file():
                    out.append({"id": e.name, "name": e.name, "size": e.stat().st_size, "created": None})
            return out
        return self._with(go, LIST_TIME)

    def _put_bytes(self, name: str, data: bytes) -> None:
        def go(smb, _):
            with smb.open_file(self._unc(name), mode="wb") as f:
                f.write(data)
        self._with(go, LIST_TIME)

    def upload(self, path: Path) -> None:
        def go(smb, alive):
            tmp, final = self._unc(path.name + ".part"), self._unc(path.name)
            try:
                with open(path, "rb") as src, smb.open_file(tmp, mode="wb") as dst:
                    for chunk in _chunks(src, alive):
                        dst.write(chunk)
                smb.replace(tmp, final)  # überschreibt, falls schon vorhanden
            except Exception:
                try:
                    smb.remove(tmp)
                except OSError:
                    pass
                raise
        self._with(go, TRANSFER_TIME, IDLE_TIME)

    def download(self, file_id: str, dest: Path) -> None:
        name = self._safe_name(file_id)

        def go(smb, alive):
            with smb.open_file(self._unc(name), mode="rb") as src:
                receive(_chunks(src, alive), dest)
        self._with(go, TRANSFER_TIME, IDLE_TIME)

    def delete(self, file_id: str) -> None:
        name = posixpath.basename(file_id.replace("\\", "/"))
        if not name.startswith(PREFIX):
            raise CloudError("Ungültiger Dateiname")

        def go(smb, _):
            try:
                smb.remove(self._unc(name))
            except OSError as exc:
                if not _missing(exc):
                    raise
        self._with(go, LIST_TIME)


def _missing(exc: OSError) -> bool:
    """smbclient meldet „nicht gefunden“ als SMBOSError mit errno ENOENT, nicht als FileNotFoundError."""
    return isinstance(exc, FileNotFoundError) or getattr(exc, "errno", None) == errno.ENOENT


TARGETS = {t.id: t for t in (SmbTarget, SftpTarget, FolderTarget)}
