"""Startpunkt im Container: HTTPS mit dem eingebundenen Zertifikat."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn


def main() -> None:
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
        kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
    uvicorn.run("app.main:create_app", factory=True, host="0.0.0.0", port=port,
                proxy_headers=not tls, forwarded_allow_ips="*" if not tls else None, **kwargs)


if __name__ == "__main__":
    main()
