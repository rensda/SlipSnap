"""PDFs entschärfen: aktive Inhalte entfernen, bevor ein PDF gespeichert wird.

Ein PDF darf Seiten, Text, Bilder und Links enthalten. Entfernt werden Dinge, die ein
PDF-Betrachter beim Öffnen ausführen oder starten könnte: JavaScript, automatische Aktionen,
Programmstarts, eingebettete Dateien, Multimedia und XFA-Formulare.

Enthält ein PDF nichts davon, bleibt es Byte für Byte unverändert (digitale Signaturen
bleiben dann gültig). Nur wenn etwas gefunden wird, wird das PDF neu geschrieben.
"""
from __future__ import annotations

import io
import logging
import re
import threading
from contextlib import contextmanager

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, StreamObject, read_object

log = logging.getLogger("slipsnap.pdfsafe")

# Aktionen, die etwas ausführen, starten, nachladen oder Daten senden
BAD_ACTIONS = {"/JavaScript", "/Launch", "/ImportData", "/SubmitForm", "/GoToE", "/GoToR",
               "/RichMediaExecute", "/Rendition", "/Movie", "/Sound"}
# Schlüssel, die immer entfernt werden
BAD_KEYS = {"/JS": "JavaScript", "/JavaScript": "JavaScript", "/OpenAction": "Automatische Aktion",
            "/AA": "Automatische Aktion", "/EmbeddedFiles": "Eingebettete Datei", "/EF": "Eingebettete Datei",
            "/XFA": "XFA-Formular", "/RichMediaContent": "Multimedia"}
BAD_ANNOTS = {"/FileAttachment": "Eingebettete Datei", "/RichMedia": "Multimedia", "/Screen": "Multimedia",
              "/Movie": "Multimedia", "/Sound": "Multimedia", "/3D": "Multimedia"}
ACTION_LABEL = {"/JavaScript": "JavaScript", "/Launch": "Programmstart", "/ImportData": "Datenimport",
                "/SubmitForm": "Formular-Versand", "/GoToE": "Eingebettete Datei", "/GoToR": "Verweis auf andere Datei"}
# Bei doppelten Schlüsseln wertet pypdf den ersten aus, manche PDF-Betrachter den letzten. Nur bei diesen
# Schlüsseln wird das PDF deshalb neu geschrieben: harmlose Doppelungen (z. B. in den Dokumentinfos) sind häufig.
# Führt ein anderer doppelter Schlüssel zu aktiven Inhalten, findet sie _hidden.
DUPLICATE_KEYS = {"/Names", "/A", "/AA", "/OpenAction", "/Next", "/S", "/JS"}
MAX_NODES = 500_000  # Schutz gegen absichtlich riesige Objektbäume
MAX_STREAMS = 512 * 1024 ** 2  # Bytes; entpackte Objektströme zusammen

# Namen, die im Rohtext auf aktive Inhalte hinweisen. /Screen fehlt: so heißt auch eine harmlose Mischmethode,
# und ohne Aktion tut eine solche Anmerkung nichts.
RAW_NAMES = {**dict.fromkeys(BAD_ACTIONS, "Aktive Aktion"), **BAD_ANNOTS, **ACTION_LABEL, **BAD_KEYS}
del RAW_NAMES["/Screen"]
_CHAR = rb"[^\0\t\n\f\r ()<>\[\]{}/%]"
# /First gibt es (außer in Lesezeichen) nur in Objektströmen; #xx steht in Namen für ein beliebiges Zeichen
_NAME = re.compile(rb"/(?:" + "|".join(name[1:] for name in sorted(RAW_NAMES) + ["/First"]).encode()
                   + rb"|(?:(?!#)" + _CHAR + rb")*+#" + _CHAR + rb"*+)(?!" + _CHAR + rb")")
_OBJECT = re.compile(rb"(?<=[\0\t\n\f\r ])obj(?=[\0\t\n\f\r <\[(/%])")
_NUMBER = re.compile(rb"(\d{1,10})[\0\t\n\f\r ]+(\d{1,5})[\0\t\n\f\r ]+obj$")


class Unreadable(Exception):
    """PDF lässt sich nicht prüfen (beschädigt oder mit Passwort geschützt)."""


def _deref(obj):
    return obj.get_object() if isinstance(obj, IndirectObject) else obj


def _bad_action(obj) -> str | None:
    obj = _deref(obj)
    if isinstance(obj, DictionaryObject):
        s = _deref(obj.get("/S"))
        if isinstance(s, NameObject) and s in BAD_ACTIONS:
            return ACTION_LABEL.get(s, "Aktive Aktion")
    return None


def _bad_annot(obj) -> str | None:
    obj = _deref(obj)
    if isinstance(obj, DictionaryObject):
        sub = _deref(obj.get("/Subtype"))
        if isinstance(sub, NameObject):
            return BAD_ANNOTS.get(sub)
    return None


def _labels(obj) -> set[str]:
    """Art der Aktionen in einem /OpenAction- oder /AA-Eintrag (nur für die Meldung)."""
    obj = _deref(obj)
    out = set()
    if (label := _bad_action(obj)):
        out.add(label)
    elif isinstance(obj, DictionaryObject):
        out |= {lab for v in obj.values() if (lab := _bad_action(v))}
    return out


def _walk(root, fix: bool, seen: set | None = None) -> set[str]:
    """Findet aktive Inhalte; mit fix=True werden sie dabei entfernt. In ``seen`` stehen die Nummern der
    schon besuchten Objekte (für mehrere Aufrufe über dasselbe PDF gemeinsam nutzbar)."""
    found: set[str] = set()
    seen = set() if seen is None else seen
    stack = [root]
    nodes = 0
    while stack:
        item = stack.pop()
        if isinstance(item, IndirectObject):
            key = (item.idnum, item.generation)
            if key in seen:
                continue
            seen.add(key)
            item = item.get_object()
        nodes += 1
        if nodes > MAX_NODES:
            raise Unreadable("PDF ist zu komplex")
        if isinstance(item, DictionaryObject):
            if (label := _bad_action(item)):  # an anderer Stelle als /A und /Next
                found.add(label)
                if fix:
                    del item["/S"]  # ohne /S ist es keine Aktion mehr
            for k in list(item.keys()):
                if k in BAD_KEYS:
                    found.add(BAD_KEYS[k])
                    if k in ("/OpenAction", "/AA"):
                        action = item.raw_get(k)
                        # tausende Einträge können auf dieselbe große Aktionsliste zeigen: nur einmal ansehen
                        key = ("Aktion", action.idnum, action.generation) if isinstance(action, IndirectObject) else None
                        if key is None or key not in seen:
                            seen.add(key)
                            found |= _labels(action)
                    if fix:
                        del item[k]
                    continue
                if k in ("/A", "/Next") and (label := _bad_action(item[k])):
                    found.add(label)
                    if fix:
                        del item[k]
                    continue
                # auch /Parent und /P folgen: Formularfelder können nur darüber erreichbar sein
                # (Zyklen fängt ``seen`` ab). ``raw_get`` statt ``item[k]``: ``item[k]`` löst
                # Verweise auf, dann griffe ``seen`` nicht und gemeinsam genutzte Objekte (Seiten,
                # Schriften) würden bei getaggten PDFs tausendfach erneut durchlaufen.
                stack.append(item.raw_get(k))
            # Ein /Filespec ohne /EF ist nur ein Dateiname (z. B. in /AF); der Inhalt steckt in /EF
            # bzw. im /EmbeddedFile-Stream und wird dort erkannt und entfernt.
            if _deref(item.get("/Subtype")) == "/EmbeddedFile":
                found.add("Eingebettete Datei")
        elif isinstance(item, ArrayObject):
            # Annotationen in /Annots, Folgeaktionen in /Next
            labels = [_bad_annot(entry) or _bad_action(entry) for entry in item]
            if any(labels):
                found.update(label for label in labels if label)
                if fix:
                    item[:] = [entry for entry, label in zip(item, labels) if not label]
            stack.extend(item)
    return found


class _DuplicateKeys(logging.Handler):
    """Sammelt Schlüssel, die pypdf in diesem Thread als doppelt meldet (es gibt sie nur als Log-Meldung aus)."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.owner = threading.get_ident()
        self.keys: set[str] = set()
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        if threading.get_ident() == self.owner and str(record.msg).startswith("Multiple definitions"):
            self.keys.add(record.args["key"])
            self.count += 1


def _names(raw: bytes) -> set[str]:
    """Namen im Rohtext, die auf aktive Inhalte (oder mit /First auf einen Objektstrom) hinweisen."""
    names = {re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), m[0]).decode("latin-1") for m in _NAME.finditer(raw)}
    return names & (RAW_NAMES.keys() | {"/First"})


def _hidden(reader: PdfReader, data: bytes, seen: set, duplicates: _DuplicateKeys) -> set[str]:
    """Aktive Inhalte irgendwo in der Datei, auch wo pypdf nicht hinkommt.

    Bei einem fehlerhaften oder mehrdeutigen Objektverzeichnis findet ein PDF-Betrachter womöglich andere Objekte als
    pypdf. Geprüft wird deshalb jede Stelle, an der ein Objekt beginnt, egal was im Verzeichnis steht."""
    found: set[str] = set()
    unpacked = 0
    starts = [0, *(m.end() for m in _OBJECT.finditer(data)), len(data)]
    if len(starts) > MAX_NODES:
        raise Unreadable("PDF ist zu komplex")
    for start, end in zip(starts, starts[1:]):
        raw = data[start:end].lstrip(b"\0\t\n\f\r ")  # nur bis zum nächsten Objekt: sonst würde dieselbe Stelle beliebig oft gelesen
        if not _names(raw):
            continue
        rest, before, obj = raw, duplicates.count, None
        if start:
            try:
                stream = io.BytesIO(raw)
                obj = read_object(stream, reader)
                if isinstance(obj, (DictionaryObject, ArrayObject)):  # sonst kann es der Name zu einem /S sein
                    rest = raw[stream.tell():]
            except Exception:  # noqa: BLE001 – dann zählen alle Namen darin
                obj = None
        if obj is not None:
            found |= _walk(obj, fix=False, seen=seen)
        if isinstance(obj, StreamObject) and "/First" in obj:  # Objektstrom: gepackte Objekte
            try:
                if reader.is_encrypted:
                    number, generation = map(int, _NUMBER.search(data[max(0, start - 60):start]).groups())
                    obj = reader._encryption.decrypt_object(obj, number, generation)
                content = obj.get_data()
            except Exception as exc:  # noqa: BLE001
                raise Unreadable("PDF ist beschädigt") from exc
            unpacked += len(content)
            if unpacked > MAX_STREAMS:
                raise Unreadable("PDF ist zu komplex")
            found |= {RAW_NAMES[name] for name in _names(content) if name in RAW_NAMES}
        if duplicates.count != before:
            rest = raw  # pypdf hat Einträge übergangen
        found |= {RAW_NAMES[name] for name in _names(rest) if name in RAW_NAMES}
    return found


def _reader(data: bytes) -> PdfReader:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("PDF ist mit einem Passwort geschützt")
        _ = len(reader.pages)
        return reader
    except Unreadable:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Unreadable("PDF ist beschädigt") from exc


@contextmanager
def _duplicate_keys():
    source, handler = logging.getLogger("pypdf.generic._data_structures"), _DuplicateKeys()
    source.addHandler(handler)
    try:
        yield handler
    finally:
        source.removeHandler(handler)


def _scan(data: bytes) -> tuple[PdfReader, set[str]]:
    with _duplicate_keys() as duplicates:  # pypdf liest Objekte erst beim Durchlaufen
        reader = _reader(data)
        seen: set = set()
        found = _walk(reader.trailer["/Root"], fix=False, seen=seen)
        if not found:
            found = _hidden(reader, data, seen, duplicates)
    if duplicates.keys & DUPLICATE_KEYS:
        found.add("Doppelte Einträge")
    return reader, found


def inspect(data: bytes) -> set[str]:
    """Welche aktiven Inhalte enthält das PDF? (leer = keine)"""
    return _scan(data)[1]


def sanitize(data: bytes) -> tuple[bytes, list[str]]:
    """Gibt (PDF, entfernte Inhalte) zurück. Ohne Fund kommt das Original unverändert zurück."""
    reader, found = _scan(data)
    if not found:
        return data, []
    try:
        writer = PdfWriter(clone_from=reader)
        seen: set = set()  # gemeinsam: von jeder Seite führt /Parent wieder zum ganzen Dokument
        _walk(writer.root_object, fix=True, seen=seen)
        for number, obj in enumerate(list(writer._objects), 1):  # auch nicht mehr verknüpfte Objekte bereinigen
            if obj is not None:
                _walk(IndirectObject(number, 0, writer), fix=True, seen=seen)
        writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)
        # Namensbaum ohne JavaScript/Dateien zurücklassen
        names = _deref(writer.root_object.get("/Names"))
        if isinstance(names, DictionaryObject):
            for k in ("/JavaScript", "/EmbeddedFiles"):
                names.pop(k, None)
        out = io.BytesIO()
        writer.write(out)
    except Unreadable:
        raise
    except Exception as exc:  # noqa: BLE001 – beschädigte Stellen stören erst hier
        raise Unreadable("PDF ist beschädigt") from exc
    clean = out.getvalue()
    check, left = _scan(clean)
    if len(check.pages) != len(reader.pages) or left:
        raise Unreadable("PDF konnte nicht entschärft werden")
    log.info("PDF entschärft: %s", ", ".join(sorted(found)))
    return clean, sorted(found)
