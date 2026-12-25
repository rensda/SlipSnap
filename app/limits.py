"""Externe Programme (Poppler, Tesseract, heif-convert) und die PDF-Prüfung mit Speichergrenze starten.

Winzige, präparierte Dateien können diese Programme viele GB belegen lassen. prlimit (util-linux) setzt die Grenze
vor dem Start; preexec_fn wäre im mehrsträngigen Server nicht sicher.
"""
from __future__ import annotations

import os
import subprocess

MEMORY = 2 * 1024 ** 3
FILE = 1024 ** 3  # /tmp liegt auf Unraid im Arbeitsspeicher (2 GB)

# Größe einer Anfrage. FastAPI liest und zerlegt JSON, bevor die Anmeldung geprüft wird, und belegt dabei rund das
# Fünfzigfache an Speicher: ohne Grenze legt eine einzige Anfrage den Server lahm.
BODY = 256 * 1024
OWN_BODY = 1024 ** 4  # Uploads zählen selbst mit (_read_upload_form, restore_upload)


def run(cmd: list[str], timeout: float, memory: int = MEMORY, file: int = FILE,
        check: bool = False, **kwargs) -> subprocess.CompletedProcess:
    """Wie subprocess.run mit capture_output. ``memory`` und ``file`` (Größe je geschriebener Datei) in Byte;
    über einer Grenze bricht das Programm ab (returncode != 0)."""
    # Jeder Thread reserviert sonst einen eigenen Speicherbereich, der auf Servern mit vielen Kernen mitzählt
    env = {**os.environ, "MALLOC_ARENA_MAX": "2"}
    # Tesseract: Mehrere Threads warten aktiv aufeinander, sobald andere Programme mitrechnen; eine Seite dauert dann
    # Minuten statt Sekunden, der erkannte Text ist derselbe
    env["OMP_THREAD_LIMIT"] = "1"
    return subprocess.run(["prlimit", f"--as={memory}", f"--fsize={file}", "--core=0", "--", *cmd],
                          capture_output=True, timeout=timeout, check=check, env=env, **kwargs)
