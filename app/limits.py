"""Externe Programme (Poppler, Tesseract, heif-convert) mit Speichergrenze starten.

Winzige, präparierte Dateien können diese Programme viele GB belegen lassen. prlimit (util-linux) setzt die Grenze
vor dem Start; preexec_fn wäre im mehrsträngigen Server nicht sicher.
"""
from __future__ import annotations

import os
import subprocess

MEMORY = 2 * 1024 ** 3


def run(cmd: list[str], timeout: float, memory: int = MEMORY, check: bool = False) -> subprocess.CompletedProcess:
    """Wie subprocess.run mit capture_output; über der Grenze bricht das Programm ab (returncode != 0)."""
    # Jeder Thread reserviert sonst einen eigenen Speicherbereich, der auf Servern mit vielen Kernen mitzählt
    env = {**os.environ, "MALLOC_ARENA_MAX": "2"}
    return subprocess.run(["prlimit", f"--as={memory}", "--core=0", "--", *cmd],
                          capture_output=True, timeout=timeout, check=check, env=env)
