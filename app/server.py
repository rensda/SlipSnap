"""Startpunkt im Container: HTTPS mit dem eingebundenen Zertifikat."""
from __future__ import annotations

import faulthandler
import logging
import os
import signal
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from cryptography import x509

CERT_DAYS = 21  # so viele Tage vor dem Ablauf des Zertifikats warnen
EXPIRES = "SLIPSNAP_TLS_EXPIRES"  # Ablauf des ausgelieferten Zertifikats, für den Hinweis in der App (health.py)


def _chown_tree(path: Path, uid: int, gid: int) -> None:
    if not path.exists():
        return
    os.chown(path, uid, gid, follow_symlinks=False)
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            os.chown(os.path.join(root, name), uid, gid, follow_symlinks=False)


def drop_privileges(cert: Path | None, key: Path | None) -> tuple[Path | None, Path | None]:
    """Läuft der Container als root, gehören Daten und Schlüssel danach SLIPSNAP_UID:SLIPSNAP_GID
    (Standard 99:100 = nobody:users wie bei Unraid) und der Server läuft ohne root-Rechte.
    Das Zertifikat wird vorher in ein privates Verzeichnis kopiert, weil privkey.pem oft nur root lesen darf."""
    if os.name != "posix" or os.geteuid() != 0:
        return cert, key
    uid = int(os.environ.get("SLIPSNAP_UID", "99"))
    gid = int(os.environ.get("SLIPSNAP_GID", "100"))
    if uid == 0:
        return cert, key
    data_dir = Path(os.environ.get("SLIPSNAP_DATA_DIR", "/data"))
    key_dir = Path(os.environ.get("SLIPSNAP_MASTER_KEY_FILE", "/keys/master.key")).parent
    for d in (data_dir, key_dir):
        d.mkdir(parents=True, exist_ok=True)
        _chown_tree(d, uid, gid)
    if cert and key:
        tls_dir = Path(tempfile.mkdtemp(prefix="slipsnap-tls-"))
        new_cert, new_key = tls_dir / "fullchain.pem", tls_dir / "privkey.pem"
        shutil.copyfile(cert, new_cert)
        shutil.copyfile(key, new_key)
        os.chmod(new_key, 0o600)
        for p in (tls_dir, new_cert, new_key):
            os.chown(p, uid, gid)
        cert, key = new_cert, new_key
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    os.environ["HOME"] = tempfile.gettempdir()
    if os.getuid() == 0 or os.geteuid() == 0:
        sys.exit("SlipSnap: Rechte konnten nicht abgegeben werden")
    return cert, key


def note_expiry(cert: Path) -> None:
    """Merkt sich den Ablauf des Zertifikats, das ab jetzt bis zum nächsten Neustart ausgeliefert wird."""
    try:
        end = x509.load_pem_x509_certificate(cert.read_bytes()).not_valid_after_utc
    except (OSError, ValueError):
        return  # das meldet uvicorn gleich selbst
    os.environ[EXPIRES] = end.isoformat()
    if (end - datetime.now(timezone.utc)).days < CERT_DAYS:
        logging.getLogger("slipsnap").warning(
            "Zertifikat gültig bis %s: bitte erneuern und den Container neu starten, sonst lässt sich SlipSnap "
            "danach nicht mehr öffnen", end.astimezone().strftime("%d.%m.%Y %H:%M"))


def main() -> None:
    os.umask(0o077)
    # Diagnose: `docker kill -s USR1 SlipSnap` schreibt die Stacks aller Threads ins Log
    faulthandler.register(signal.SIGUSR1, all_threads=True)
    cert = Path(os.environ.get("SLIPSNAP_TLS_CERT", "/certs/fullchain.pem"))
    key = Path(os.environ.get("SLIPSNAP_TLS_KEY", "/certs/privkey.pem"))
    port = int(os.environ.get("SLIPSNAP_PORT", "8443"))
    tls = os.environ.get("SLIPSNAP_TLS", "on").lower() != "off"
    kwargs = {}
    if tls:
        missing = [str(p) for p in (cert, key) if not p.is_file()]
        if missing:
            sys.exit(
                "SlipSnap: Zertifikat nicht gefunden: " + ", ".join(missing) + "\n"
                "Passkeys brauchen HTTPS. Bitte Zertifikat nach /certs einbinden oder "
                "SLIPSNAP_TLS=off setzen, wenn ein Reverse Proxy HTTPS übernimmt."
            )
        cert, key = drop_privileges(cert, key)
        note_expiry(cert)
        kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
    else:
        drop_privileges(None, None)
    # h11 statt httptools: httptools sammelt Kopfzeilen ohne Grenze, eine einzige Verbindung ohne Anmeldung konnte so
    # den ganzen Arbeitsspeicher belegen
    uvicorn.run("app.main:create_app", factory=True, host="0.0.0.0", port=port,  # nosec B104 – Container
                http="h11", h11_max_incomplete_event_size=64 * 1024,
                proxy_headers=not tls, forwarded_allow_ips="*" if not tls else None, **kwargs)


if __name__ == "__main__":
    main()
