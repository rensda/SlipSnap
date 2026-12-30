"""PDFs entschärfen: aktive Inhalte entfernen, bevor ein PDF gespeichert wird.

Ein PDF darf Seiten, Text, Bilder und Links enthalten. Entfernt werden Dinge, die ein
PDF-Betrachter beim Öffnen ausführen oder starten könnte: JavaScript, automatische Aktionen,
Programmstarts, eingebettete Dateien, Multimedia und XFA-Formulare.

Enthält ein PDF nichts davon, bleibt es Byte für Byte unverändert (digitale Signaturen
bleiben dann gültig). Nur wenn etwas gefunden wird, wird das PDF neu geschrieben.
"""
from __future__ import annotations

import io
import json
import logging
import re
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, StreamObject, read_object

from . import limits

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
TIMEOUT = 60  # Sekunden je PDF

# Namen, die im Rohtext auf aktive Inhalte hinweisen. /Screen fehlt: so heißt auch eine harmlose Mischmethode,
# und ohne Aktion tut eine solche Anmerkung nichts.
_TYPES = BAD_ACTIONS | BAD_ANNOTS.keys()
RAW_NAMES = {**dict.fromkeys(BAD_ACTIONS, "Aktive Aktion"), **BAD_ANNOTS, **ACTION_LABEL, **BAD_KEYS}
del RAW_NAMES["/Screen"]

# Schreibweise eines PDFs. Chrome trennt auch bei den Bytes 0x80 und 0xFF. Alle Muster mit „*+“/„++“ (ohne Zurückgehen): die
# Laufzeit wächst nur mit der Länge.
_SPACE, _CHAR = rb"[\0\t\n\f\r \x80\xff]", rb"[^\0\t\n\f\r \x80\xff()<>\[\]{}/%]"
_STRING = rb"\((?:[^()\\]++|\\.|\((?:[^()\\]++|\\.|\((?:[^()\\]++|\\.)*+\))*+\))*+\)"
_TEXT = rb"%[^\r\n]*+[\r\n]|" + _STRING + rb"|<[\0\t\n\f\r \x80\xff0-9A-Fa-f]*+>"  # Kommentar, Zeichenkette, Hexfolge
_TEXTS = re.compile(_TEXT, re.S)
_TOKEN = re.compile(_TEXT + rb"|<<|>>|[\[\]{}]|/?" + _CHAR + rb"++|/", re.S)
_SYNTAX = re.compile(rb"(?:" + _SPACE + rb"++|" + _TEXT + rb"|<<|>>|[\[\]{}]|/(?:(?!\\)" + _CHAR + rb")*+|(?!stream(?!" + _CHAR
                     + rb"))(?:(?!\\)" + _CHAR + rb")++)*+", re.S)
_STREAM = re.compile(rb"stream(?!" + _CHAR + rb")")
_ENDSTREAM = re.compile(rb"endstream" + _SPACE + rb"*+endobj(?!" + _CHAR + rb")")
# /First gibt es (außer in Lesezeichen) nur in Objektströmen; #xx steht in Namen für ein beliebiges Zeichen
_NAME = re.compile(rb"/(?:" + "|".join(name[1:] for name in sorted(RAW_NAMES) + ["/First"]).encode()
                   + rb"|(?:(?!#)" + _CHAR + rb")*+#" + _CHAR + rb"*+)(?!" + _CHAR + rb")")
# Ein Wert, der eine Aktion oder Datei enthalten kann, folgt auf den Namen
_VALUE = re.compile(rb"(?:" + _SPACE + rb"++|%[^\r\n]*+[\r\n])*+(?:<|\(|\d{1,10}" + _SPACE + rb"++\d{1,5}" + _SPACE + rb"++R)")
_OBJECT = re.compile(rb"(?<=[\0\t\n\f\r \x80\xff0-9])obj(?=[\0\t\n\f\r \x80\xff<\[(/%])")
_PAIRS = {b">>": b"<<", b"]": b"[", b"}": b"{"}
_NUMBER = re.compile(rb"(\d{1,10})" + _SPACE + rb"+(\d{1,5})" + _SPACE + rb"*obj$")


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
            if fix and _bad_annot(item):  # aus /Annots entfernt, aber ein Kommentarfenster oder die Struktur verweist noch darauf
                del item["/Subtype"]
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


class _Warnings(logging.Handler):
    """Zählt, was pypdf in diesem Thread beim Lesen bemängelt, und sammelt doppelte Schlüssel (beides gibt es nur
    als Log-Meldung aus)."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.owner = threading.get_ident()
        self.keys: set[str] = set()
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        if threading.get_ident() == self.owner:
            self.count += 1
            if str(record.msg).startswith("Multiple definitions"):
                self.keys.add(record.args["key"])


def _name(raw: bytes) -> str:
    """Name im Rohtext ohne #xx. Ein Null-Byte am Ende trennt, pypdf hält es für einen Teil des Namens (#00)."""
    if b"#" in raw:
        raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), raw).rstrip(b"\0")
    return raw.decode("latin-1")


def _names(raw: bytes) -> set[str]:
    """Alle Namen im Rohtext, die auf aktive Inhalte (oder mit /First auf einen Objektstrom) hinweisen."""
    return {_name(m[0]) for m in _NAME.finditer(raw)} & (RAW_NAMES.keys() | {"/First"})


def _effective(text: bytes) -> set[str]:
    """Wie _names, aber nur wo der Name etwas bewirkt. „/JS“ in einer Webadresse zählt nicht, und Sprungziele,
    Formularwerte und Absatzformate dürfen „Sound“ oder „AA“ heißen: /Dest /Sound, /Dests << /Sound [ … ] >>."""
    if not _names(text):
        return set()
    anywhere = _names(_TEXTS.sub(b" ", text))
    names: set[str] = set()
    open_: list[bytes] = []
    before = key = ""
    at_key = False  # steht als Nächstes ein Schlüssel?
    for token in (m[0] for m in _TOKEN.finditer(text)):
        if token.startswith(b"%"):
            continue
        if token.startswith(b"(") and at_key and _names(token):
            return _names(text)  # Chrome liest eine Zeichenkette an der Stelle eines Schlüssels als weitere Schlüssel
        was_key, at_key = at_key, False
        name = _name(token) if token.startswith(b"/") else ""
        if key and token not in _PAIRS and len(name) < 2:
            names.add(key)  # mit einem weiteren Namen als Wert (oder als Wert vor dem nächsten Schlüssel) bewirkt er nichts
        key = ""
        if token in _PAIRS.values():
            open_.append(token)
        elif token in _PAIRS:
            if token == b"}" or not open_ or open_.pop() != _PAIRS[token]:
                return anywhere
        elif name in anywhere:
            if name == "/First" or not open_ or before in ("/S", "/Subtype") and name in _TYPES:
                names.add(name)
            elif name in BAD_KEYS and open_[-1] == b"<<":
                key = name
        at_key = open_[-1:] == [b"<<"] and not (was_key and name)
        before = name
    return anywhere if open_ else names


def _is_dictionary(text: bytes) -> bool:
    """Genau ein vollständiges << … >>? Nur dann beginnt mit „stream“ dahinter wirklich ein Datenstrom."""
    open_, done = [], False
    for token in (m[0] for m in _TOKEN.finditer(text)):
        if token.startswith(b"%"):
            continue
        if done or not open_ and token != b"<<":
            return False
        if token in _PAIRS.values():
            open_.append(token)
        elif token in _PAIRS and open_.pop() != _PAIRS[token]:
            return False
        done = not open_
    return done


def _split(raw: bytes) -> tuple[bytes, bytes | None] | None:
    """(Text, Daten des Datenstroms oder None) eines Objekts; None, wenn die Schreibweise nicht eindeutig ist."""
    end = _SYNTAX.match(raw).end()
    if end == len(raw):
        return raw, None
    head = raw[:end]
    if not _STREAM.match(raw, end) or not _is_dictionary(head):
        return None
    close = raw.find(b"endstream", end)
    if close < 0 or not _ENDSTREAM.match(raw, close) or not _SYNTAX.fullmatch(raw, close):
        return None
    return head + raw[close:], raw[end + len(b"stream"):close]


def _has_reference(obj) -> bool:
    if isinstance(obj, DictionaryObject):
        return any(_has_reference(obj.raw_get(key)) for key in obj)
    if isinstance(obj, ArrayObject):
        return any(_has_reference(list.__getitem__(obj, i)) for i in range(len(obj)))
    return isinstance(obj, IndirectObject)


def _unpack(reader: PdfReader, raw: bytes, body: bytes, head: bytes, warnings: _Warnings) -> tuple[bytes, int, int] | None:
    """(Inhalt, /N, /First) eines Objektstroms; None, wenn ein PDF-Betrachter etwas anderes entpacken könnte als pypdf.
    ``head``: Text davor mit der Objektnummer."""
    before = warnings.count
    try:
        obj = read_object(io.BytesIO(raw.lstrip(b"\0\t\n\f\r ")), reader)
        count, first = int(obj["/N"]), int(obj["/First"])
    except Exception:  # noqa: BLE001
        return None
    if (not isinstance(obj, StreamObject) or not body.strip().startswith(obj._data.strip()) or len(body.strip()) != len(obj._data.strip())
            or any(_has_reference(obj.raw_get(key)) for key in obj if key not in ("/Length", "/Extends"))
            # /F und /DP: Poppler nimmt sie auch hier als Abkürzung für /Filter und /DecodeParms, pypdf nicht. Sonst steht
            # /F für Daten in einer anderen Datei, das hat kein echter Objektstrom
            or any(key in obj for key in ("/F", "/FFilter", "/FDecodeParms", "/DP"))):
        return None
    try:
        if reader.is_encrypted:
            obj = reader._encryption.decrypt_object(obj, *map(int, _NUMBER.search(head).groups()))
        content = obj.get_data()
    except Exception as exc:  # noqa: BLE001
        raise Unreadable("PDF ist beschädigt") from exc
    return None if warnings.count != before else (content, count, first)


def _packed(content: bytes, count: int, first: int) -> set[str]:
    """Namen in den gepackten Objekten eines Objektstroms. Vorne stehen Nummer und Adresse jedes Objekts."""
    everything = _names(content)
    if not everything:
        return set()
    head = content[:max(first, 0)].split()
    if first <= 0 or not head or len(head) < 2 * count or not all(re.fullmatch(rb"\d{1,10}", n) for n in head):
        return everything
    starts = sorted({first, *(first + int(n) for n in head[1::2])})
    if starts[-1] > len(content):
        return everything
    names, clear = set(), True
    for start, end in zip(starts, [*starts[1:], None]):
        part = content[start:end] + (b"\n" if end is None else b"")
        clear = clear and _SYNTAX.fullmatch(part) is not None
        names |= _effective(part) if clear else _names(part)
    return names


def _hidden(reader: PdfReader, data: bytes, warnings: _Warnings) -> set[str]:
    """Aktive Inhalte irgendwo in der Datei, auch wo pypdf nicht hinkommt.

    Ist das Objektverzeichnis fehlerhaft oder mehrdeutig, findet ein PDF-Betrachter womöglich andere Objekte als pypdf,
    und bei Fehlern in einem Objekt übergeht pypdf andere Teile. Durchsucht wird deshalb der Rohtext ab jeder Stelle, an
    der ein Objekt beginnen kann. Zeichenketten und Datenströme (Bilder, Schriften) zählen nicht mit, solange die
    Schreibweise eindeutig ist; ab der ersten unklaren Stelle zählt alles."""
    names: set[str] = set()
    found: set[str] = set()
    clear, unpacked = True, 0
    data += b"\n"  # beendet einen Kommentar (%%EOF) am Dateiende
    starts = [0, *(m.end() for m in _OBJECT.finditer(data)), len(data)]
    if len(starts) > MAX_NODES:
        raise Unreadable("PDF ist zu komplex")
    for start, end in zip(starts, starts[1:]):
        raw = data[start:end]
        parts = _split(raw)
        clear = clear and parts is not None
        if clear:
            here = _effective(parts[0])
        else:
            # Kurze Namen (/AA, /JS) kommen in Bilddaten zufällig vor: Dort zählen sie nur mit einem passenden Wert dahinter
            here = {name for name in _names(raw) if len(name) > 3 or b"stream" not in raw}
            here |= {name for m in _NAME.finditer(raw) if (name := _name(m[0])) in RAW_NAMES and _VALUE.match(raw, m.end())}
        if "/First" in here and (parts[1] is not None if parts else b"stream" in raw):
            packed = _unpack(reader, raw, parts[1], data[max(0, start - 60):start], warnings) if parts else None
            if packed is None:
                found.add("Doppelte Einträge")
            else:
                unpacked += len(packed[0])
                if unpacked > MAX_STREAMS:
                    raise Unreadable("PDF ist zu komplex")
                here |= _packed(*packed)
        names |= here
    return found | {RAW_NAMES[name] for name in names if name in RAW_NAMES}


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
def _warnings():
    sources, handler = [logging.getLogger(f"pypdf.{name}") for name in ("generic._data_structures", "filters")], _Warnings()
    for source in sources:
        source.addHandler(handler)
    try:
        yield handler
    finally:
        for source in sources:
            source.removeHandler(handler)


def _scan(data: bytes) -> tuple[PdfReader, set[str]]:
    with _warnings() as warnings:  # pypdf liest Objekte erst beim Durchlaufen
        reader = _reader(data)
        found = _walk(reader.trailer["/Root"], fix=False) or _hidden(reader, data, warnings)
    if warnings.keys & DUPLICATE_KEYS:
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
    return clean, sorted(found)


_REFUSED = 3  # Rückgabewert des Prüfprozesses: Unreadable, der Grund steht in der Ausgabe


def sanitize_apart(data: bytes, timeout: float = TIMEOUT) -> tuple[bytes, list[str]]:
    """Wie sanitize, aber in einem eigenen Prozess mit Zeit- und Speichergrenze.

    pypdf entpackt alle Objektströme eines PDFs auf einmal und sucht bei kaputtem Inhaltsverzeichnis mit quadratischer
    Laufzeit: Im Server selbst belegen wenige MB viele GB, und wenige KB halten das Hochladen stundenlang auf."""
    try:
        proc = limits.run([sys.executable, "-m", "app.pdfsafe"], timeout=max(timeout, 0.01), input=data,
                          file=4 * len(data) + 64 * 1024 ** 2, stderr=subprocess.PIPE, cwd=Path(__file__).resolve().parent.parent)
    except subprocess.TimeoutExpired as exc:
        raise Unreadable("PDF ist zu komplex") from exc
    if proc.returncode == _REFUSED:
        raise Unreadable(proc.stdout.decode())
    if proc.returncode != 0:
        log.warning("PDF-Prüfung abgebrochen (%s): %s", proc.returncode, proc.stderr[-300:].decode("utf-8", "replace"))
        raise Unreadable("PDF ist zu komplex")
    head, clean = proc.stdout.split(b"\n", 1)
    found = json.loads(head)
    if not found:
        return data, []
    log.info("PDF entschärft: %s", ", ".join(found))
    return clean, found


def _main() -> int:
    """Prüfprozess: PDF auf stdin; auf stdout eine Zeile JSON (entfernte Inhalte), danach das neue PDF."""
    logging.getLogger("pypdf").addHandler(logging.NullHandler())  # sonst auf stderr, ohne Grenze für die Menge
    try:
        clean, found = sanitize(sys.stdin.buffer.read())
    except Unreadable as exc:
        sys.stdout.buffer.write(str(exc).encode())
        return _REFUSED
    limits.write_stdout(json.dumps(found).encode() + b"\n" + (clean if found else b""))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
