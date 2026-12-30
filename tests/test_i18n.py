"""Deutsch und Englisch: Jeder Text der Oberfläche läuft durch tr(), jede Übersetzung in en.js ist vorhanden und passt.

Der deutsche Text ist der Schlüssel. Fehlt hier etwas, stünde in der englischen App mitten im Satz Deutsch."""
from __future__ import annotations

import ast
import json
import re
from itertools import product
from pathlib import Path
from urllib.parse import unquote

from app import ai_vision, audit, cloud, mail_import, rksv, targets

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
SCRIPTS = ("app.js", "start.js", "widgets.js")
CALL = re.compile(r"""\btr\(\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
# Listen, deren Einträge erst beim Anzeigen übersetzt werden (monthName, tr(WEEKDAYS[…]))
LISTS = re.compile(r"^const (?:MONTHS|WEEKDAYS) = (\[.*\]);$", re.M)
# So steht es auch in der englischen App
SAME = re.compile(r"SlipSnap|SSL/TLS|STARTTLS|PDF|Passkey|Android|Windows|Mac|Deutsch|English|Anna|Rene|XXXX-XXXX-|"
                  r"Content-Type|Enter|\w+Error|INBOX|imap\.example\.com|https://…/v1|SlipSnap-Backup-|[\W\d_]+|[a-z]+|"
                  r"[\w/.]*/[\w/.]*|(?:\w+Error|String|busy|setField|else if ?|m\.trim)\(.*|m\.trim.*", re.S)


def english() -> dict:
    text = (STATIC / "en.js").read_text(encoding="utf-8")
    return json.loads(text[text.index("const EN = ") + len("const EN = "):].rstrip().rstrip(";"))


def code(js: str) -> str:
    """JavaScript ohne Kommentare"""
    js = re.sub(r"(?:^|(?<=\s))/\*.*?\*/", "", js, flags=re.S | re.M)  # nicht accept="image/*"
    return re.sub(r"(?:^|(?<=\s))//(?=\s).*$", "", js, flags=re.M)


def used_keys(js: str) -> set[str]:
    js = code(js)

    def value(literal: str) -> str:
        if literal[0] == "'":
            literal = '"' + literal[1:-1].replace("\\'", "'").replace('"', '\\"') + '"'
        return json.loads(literal)
    keys = {value(m[1]) for m in CALL.finditer(js)}
    for m in LISTS.finditer(js):
        keys |= set(json.loads(m[1]))
    return keys


def left_german(js: str) -> list[str]:
    """Texte, die an tr() vorbei am Bildschirm landen: im HTML, in Attributen und in einzelnen Zeichenketten."""
    js = CALL.sub("tr(0", LISTS.sub("", code(js)))
    word = r"[A-Za-zÄÖÜäöüß]{3,}"
    found = [m[1] for m in re.finditer(rf"[>}}]([^<>{{}}`$=;()']*{word}[^<>{{}}`$=;']*)(?=[<$])", js)]
    found += [m[1] for m in re.finditer(rf"\b(?:placeholder|aria-label|title|alt)=\"([^\"$]*{word}[^\"$]*)", js)]
    found += [m[2] for m in re.finditer(r"""(["'])([A-ZÄÖÜ][a-zäöüß]{2,}[^"'<>]*)\1""", js)]
    found += re.findall(r"[^\n]{0,30}[äöüÄÖÜß„“][^\n]{0,30}", js)
    return [t for t in (t.strip(" \n·,:.…–&;") for t in found) if t and not SAME.fullmatch(t)]


def placeholders(text: str) -> list[str]:
    return sorted(re.findall(r"\{\d\}", text))


def test_every_text_is_translated():
    keys = set().union(*(used_keys((STATIC / name).read_text(encoding="utf-8")) for name in SCRIPTS))
    keys |= set(re.findall(r'data-tr(?:-label)?="([^"]+)"', (STATIC / "index.html").read_text(encoding="utf-8")))
    ui = english()["ui"]
    assert not keys - ui.keys(), "In en.js unter „ui“ ergänzen"
    assert not ui.keys() - keys, "In en.js unter „ui“ entfernen, die App verwendet das nicht mehr"


def test_no_text_bypasses_tr():
    for name in SCRIPTS:
        assert not left_german((STATIC / name).read_text(encoding="utf-8")), f'In {name} durch tr("…") ersetzen'


def test_translations_fit():
    en = english()
    for part in ("ui", "server", "names"):
        for key, value in en[part].items():
            for text in value if isinstance(value, list) else [value]:
                assert text.strip(), key
                assert not re.search("[äöüÄÖÜß„]", text), (key, text)
                # Einzahl darf die Zahl als Wort enthalten
                assert set(placeholders(text)) <= set(placeholders(key)), (key, text)
                if not isinstance(value, list):
                    assert set(placeholders(text)) == set(placeholders(key)), (key, text)
                assert re.findall(r"</?[a-z]+", text) == re.findall(r"</?[a-z]+", key), (key, text)
                assert '"' not in re.sub(r'<[^>]*>', "", text), (key, "gerades Anführungszeichen bricht HTML-Attribute")


# Texte des Servers für die App stehen in raise, unter diesen Schlüsseln, in diesen Argumenten (Funktion → Stelle) und
# in dem, was diese Funktionen zurückgeben
TEXT_KEYS = {"detail", "error", "reason", "title", "text", "label", "placeholder", "note", "message"}
TEXT_ARGS = {"note_skip": 1, "_check": 1}
TEXT_FUNCTIONS = {"_message", "blocker", "which_documents", "left_out_text"}
# Meldungen, die nie in der App ankommen („7“ steht für wechselnde Teile), und warum
NOT_SHOWN = {
    "CBOR nicht zulässig": "nur im Protokoll, die Antwort lautet „Passkey konnte nicht geprüft werden“",
    "webauthn dekodiert CBOR anders als erwartet, app/passkey_cbor.py anpassen": "bricht den Start ab",
    "Bild nicht in der Mail": "mail_pdf: nur im Log",
    "Mailtext hat mehr als 7 Seiten": "mail_pdf: nur im Log",
    "Umwandeln dauerte zu lange": "mail_pdf: nur im Log",
    "Umwandeln fehlgeschlagen: 7": "mail_pdf: nur im Log",
    "Tesseract ist nicht installiert": "nur im Log",
    "ungewöhnlich aufgebaut": "mail_import: nur im Log",
    "zu viele Teile": "mail_import: nur im Log",
    "zu groß": "mail_import: nur im Log",
    "ungültige ID": "nur bei einem Programmfehler",
    "Master-Schlüssel in 7 ist ungültig": "beim Start",
    "Master-Schlüssel in 7 hat falsche Länge": "beim Start",
    "Migration 7: Fremdschlüssel verletzt (7 Zeilen)": "beim Start",
    "Ein Backup wurde eingespielt": "nur im Protokoll, alle Geräte sind dabei abgemeldet",
    "In SlipSnap gesichert": "sieht nur der Kurzbefehl am iPhone",
}
# Namen und Beispiele, die auf Englisch gleich lauten
SERVER_SAME = re.compile(r"[\W\d_]+|OneDrive|Google Drive|Mistral AI|SFTP|SMB \(Windows/NAS\)|Server|Port|Tags|"
                         r"INBOX|SHA256:7|backups?|slipsnap|/[a-z/]+|-----.*-----")
# So setzt der Server Meldungen zusammen
COMBINED = [
    "Value error, Name fehlt",
    "7: Schadsoftware gefunden: 7 – nicht gespeichert",
    "7: PDF ist beschädigt, kann nicht auf Schadcode geprüft werden",
    "7: Virenscan nicht erreichbar (7:7): 7 – E-Mails bleiben ungelesen und werden beim nächsten Abruf geprüft",
    "7: Nur Beilagen, keine Rechnung: 7 (AGB), 7 (Datenschutz), 7 (Widerrufsbelehrung), 7 (Beilage)",
    "OneDrive: Upload zu OneDrive fehlgeschlagen (7): 7. Letztes gutes Backup am 05.12.2026.",
    "Ordner / NFS: Ordner nicht lesbar: 7",
    "Kopie im Datenordner: kein Lauf",
    "Anmeldung am SFTP-Server fehlgeschlagen: Privater Schlüssel nicht lesbar (Ed25519, ECDSA oder RSA ohne Passphrase)",
    "7 Belege fehlen oder sind beschädigt: „Dokument“, „7, 7“, 1 weiterer, 1 privates Dokument von 7, "
    "7 private Dokumente von 7",
    "„7“, „7“, 7 weitere, 7 private Dokumente von 7, 1 privates Dokument von 7. In Backups bis 05.12.2026 noch heil, "
    "das letzte davon bleibt erhalten.",
    "„7“, 7 weitere.",
]


def samples(node, names: dict) -> list[str]:
    """Was ein Ausdruck ergeben kann, wechselnde Teile als „7“. names: Zuweisungen in der Funktion."""
    match node:
        case ast.Constant(value=str(text)):
            return [text]
        case ast.JoinedStr(values=parts):
            return ["".join(p) for p in product(*(samples(v, names) for v in parts))]
        case ast.FormattedValue(value=v):
            return samples(v, names)
        case ast.BinOp(left=a, op=ast.Add(), right=b):
            return [x + y for x in samples(a, names) for y in samples(b, names)]
        case ast.IfExp(body=a, orelse=b):
            return samples(a, names) + samples(b, names)
        case ast.BoolOp(values=values):
            return [x for v in values for x in samples(v, names)]
        case ast.Call(func=ast.Attribute(value=text, attr="replace")):
            return samples(text, names)
        case ast.Name(id=name) if name in names:
            return [x for v in names[name] for x in samples(v, {})]
    return ["7"]


def assigned(nodes, names: dict) -> dict:
    """names mit den Zuweisungen aus nodes; „text += …“ ergibt die Texte mit und ohne Anhängsel."""
    names = {k: list(v) for k, v in names.items()}
    for n in nodes:
        match n:
            case ast.Assign(targets=[ast.Name(id=name)], value=v):
                names.setdefault(name, []).append(v)
            case ast.AugAssign(target=ast.Name(id=name), op=ast.Add(), value=v) if name in names:
                names[name] += [ast.BinOp(old, ast.Add(), v) for old in names[name]]
    return names


def server_texts() -> set[str]:
    """Alle Meldungen aus app/*.py, die in der App landen können"""
    sources = [f.read_text(encoding="utf-8") for f in sorted(STATIC.parent.glob("*.py"))]
    trees = [ast.parse(s) for s in sources]

    def called(node):
        return getattr(node.func, "id", None) or getattr(node.func, "attr", None)
    raised = {called(n.exc) for t in trees for n in ast.walk(t) if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call)}
    out = {unquote(t) for s in sources for t in re.findall(r"[?]fehler=([\w%]+)", s)} | {"abgebrochen", "Herkunft", "QR-Code", "Foto"}
    out |= {*audit.FIELDS.values(), *rksv.VAT_FIELDS, *(p["name"] for p in ai_vision.PRESETS)}
    out |= {t.name for t in (*targets.TARGETS.values(), *cloud.PROVIDERS.values())}
    out |= {f"7 ({label})" for _, label in mail_import.EXTRA_LABELS}
    for tree in trees:
        constants = assigned(tree.body, {})
        for scope in (n for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef))):
            found, whole = [], getattr(scope, "name", "") in TEXT_FUNCTIONS
            for n in ast.walk(scope):
                match n:
                    case ast.Call():
                        if called(n) in raised | {"__init__"} or whole and called(n) == "append":
                            found += n.args
                        elif called(n) in TEXT_ARGS:
                            found.append(n.args[TEXT_ARGS[called(n)]])
                        found += [k.value for k in n.keywords if k.arg == "error"]
                    case ast.Dict():
                        found += [v for k, v in zip(n.keys, n.values) if getattr(k, "value", None) in TEXT_KEYS]
                    case ast.Assign(targets=[ast.Attribute(attr="error") | ast.Subscript(slice=ast.Constant(value="error"))]):
                        found.append(n.value)
                    case ast.Return(value=v) if whole:
                        found.append(v)
            names = constants if isinstance(scope, ast.Module) else assigned(ast.walk(scope), constants)
            out |= {x for v in found for x in samples(v, names)}
    return out - {""}


def german(text: str, en: dict, part: bool = False) -> list[str]:
    """trMsg() nachgebaut: die Teile einer Meldung, die auf Deutsch stehen blieben"""
    if SERVER_SAME.fullmatch(text) or any(isinstance(en[p].get(text), str) for p in (["server"] if part else en)):
        return []
    for key in sorted((k for k in en["server"] if "{0}" in k), key=len, reverse=True):
        if m := re.fullmatch(re.sub(r"\\\{\d\\\}", "(.+?)", re.escape(key)), text, re.S):
            return [rest for p in m.groups() for rest in german(p, en, True)]
    return [text]


def test_every_server_message_is_translated():
    en, texts = english(), server_texts()
    left = {t: rest for t in {*texts, *COMBINED} - NOT_SHOWN.keys() if (rest := german(t, en))}
    assert not left, "In en.js unter „server“ ergänzen (wechselnde Teile als {0}, {1} …) oder in NOT_SHOWN begründen"
    assert not NOT_SHOWN.keys() - texts, "In NOT_SHOWN entfernen, der Server schreibt das nicht mehr"
    for key in en["server"]:  # trMsg() zählt die Lücken der Reihe nach
        assert re.findall(r"\{(\d)\}", key) == [str(i) for i in range(key.count("{"))], key
