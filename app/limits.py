"""Externe Programme (Poppler, Tesseract, heif-convert) und die PDF-Prüfung mit Speichergrenze starten.

Winzige, präparierte Dateien können diese Programme viele GB belegen lassen. prlimit (util-linux) setzt die Grenze
vor dem Start; preexec_fn wäre im mehrsträngigen Server nicht sicher.
"""
from __future__ import annotations

import os
import signal
import subprocess
import tempfile

MEMORY = 2 * 1024 ** 3
FILE = 1024 ** 3  # /tmp liegt auf Unraid im Arbeitsspeicher (2 GB)

# Größe einer Anfrage. FastAPI liest und zerlegt JSON, bevor die Anmeldung geprüft wird, und belegt dabei rund das
# Fünfzigfache an Speicher: ohne Grenze legt eine einzige Anfrage den Server lahm.
BODY = 256 * 1024
OWN_BODY = 1024 ** 4  # Uploads zählen selbst mit (_read_upload_form, restore_upload)


def run(cmd: list[str], timeout: float, memory: int = MEMORY, file: int = FILE,
        check: bool = False, stderr: int = subprocess.DEVNULL, **kwargs) -> subprocess.CompletedProcess:
    """Wie subprocess.run; stdout steht im Ergebnis. ``memory`` und ``file`` (Größe je geschriebener Datei, auch stdout)
    in Byte; über einer Grenze bricht das Programm ab (returncode != 0).

    stdout läuft über eine Datei, damit ``file`` dafür gilt, und Meldungen auf stderr werden verworfen: Poppler schreibt zu
    jedem Fehler in einem PDF eine Zeile, 100 KB PDF ergaben so mehrere GB im Speicher des Servers."""
    # Jeder Thread reserviert sonst einen eigenen Speicherbereich, der auf Servern mit vielen Kernen mitzählt
    env = {**os.environ, "MALLOC_ARENA_MAX": "2"}
    # Tesseract: Mehrere Threads warten aktiv aufeinander, sobald andere Programme mitrechnen; eine Seite dauert dann
    # Minuten statt Sekunden, der erkannte Text ist derselbe
    env["OMP_THREAD_LIMIT"] = "1"
    with tempfile.TemporaryFile() as out:
        res = subprocess.run(["prlimit", f"--as={memory}", f"--fsize={file}", "--core=0", "--", *cmd],
                             stdout=out, stderr=stderr, timeout=timeout, check=check, env=env, **kwargs)
        out.seek(0)
        res.stdout = out.read()
    if len(res.stdout) >= file and res.returncode == 0:  # abgeschnitten, ohne dass das Programm es gemeldet hat
        res.returncode = -signal.SIGXFSZ
    return res


def write_stdout(data: bytes) -> None:
    """Für die eigenen Prozesse: sys.stdout schreibt mit PYTHONUNBUFFERED bei voller Platte oder an der Grenze nur einen
    Teil, ohne einen Fehler zu melden."""
    rest = memoryview(data)
    while rest:
        rest = rest[os.write(1, rest):]
