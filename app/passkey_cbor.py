"""CBOR aus Passkey-Antworten prüfen, bevor die Bibliothek webauthn es dekodiert.

cbor2 löst Verweise auf (Tags 28/29). Eine Anfrage mit rund 200 Byte, in der jede Liste die vorige zweimal enthält, wächst
beim erneuten Kodieren in webauthn auf mehrere GB und hält den ganzen Server an, noch vor der Prüfung der Signatur.
WebAuthn verwendet keine Tags (CTAP2 verbietet sie), daher wird jedes Tag abgelehnt.

Geprüft wird direkt vor cbor2.loads und nicht vorab in der Anfrage: webauthn rechnet mit der Länge der neu kodierten Daten
weiter, der nächste Teil kann deshalb mitten in einer Zeichenkette beginnen.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import cbor2
import webauthn.helpers  # noqa: F401 – lädt das Modul webauthn.helpers.parse_cbor

MAX_ITEMS = 1000  # echte Antworten haben unter hundert
MAX_DEPTH = 16


def check(data: bytes) -> None:
    """ValueError, wenn der erste Eintrag in ``data`` Tags enthält, unvollständig, zu tief oder zu umfangreich ist."""
    pos = items = 0
    # Offene Listen/Zuordnungen: Zahl der noch fehlenden Einträge, None = bis zum Endezeichen
    open_: list[int | None] = [1]
    while open_:
        if open_[-1] == 0:
            open_.pop()
            continue
        if pos >= len(data):
            raise ValueError("CBOR unvollständig")
        first = data[pos]
        pos += 1
        if first == 0xFF:
            if open_[-1] is not None:
                raise ValueError("CBOR: Endezeichen an falscher Stelle")
            open_.pop()
            continue
        items += 1
        if items > MAX_ITEMS:
            raise ValueError("CBOR: zu viele Einträge")
        if open_[-1] is not None:
            open_[-1] -= 1

        major, info = first >> 5, first & 0x1F
        if major == 6:
            raise ValueError("CBOR: Tags sind nicht erlaubt")
        if info < 24:
            value: int | None = info
        elif info < 28:
            size = 1 << (info - 24)
            if pos + size > len(data):
                raise ValueError("CBOR unvollständig")
            value = int.from_bytes(data[pos:pos + size], "big")
            pos += size
        elif info == 31 and 2 <= major <= 5:
            value = None  # Länge offen
        else:
            raise ValueError("CBOR: ungültiges Zeichen")

        if major in (2, 3) and value is not None:
            pos += value
            if pos > len(data):
                raise ValueError("CBOR unvollständig")
        elif 2 <= major <= 5:  # Liste, Zuordnung oder Zeichenkette in Teilen
            if len(open_) > MAX_DEPTH:
                raise ValueError("CBOR: zu tief verschachtelt")
            open_.append(value * 2 if major == 5 and value is not None else value)


def _loads(data: bytes, **kwargs) -> Any:
    check(data)
    return cbor2.loads(data, **kwargs)


# Die einzige Stelle in webauthn, die CBOR dekodiert. Über sys.modules, weil webauthn.helpers.parse_cbor die Funktion ist.
_module = sys.modules["webauthn.helpers.parse_cbor"]
if getattr(_module, "cbor2", None) is not cbor2:  # nach einem Update der Bibliothek lieber nicht starten als ungeprüft
    raise RuntimeError("webauthn dekodiert CBOR anders als erwartet, app/passkey_cbor.py anpassen")
_module.cbor2 = SimpleNamespace(loads=_loads)
