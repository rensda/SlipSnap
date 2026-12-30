"""Backup erstellen und wiederherstellen.

Ein Backup enthält Master-Schlüssel, Datenbank, alle (bereits
verschlüsselten) Dokumentdateien und deren Prüfsummen. Das Ganze wird zusätzlich mit einem aus
der Backup-Passphrase abgeleiteten Schlüssel verschlüsselt. Private
Dokumente bleiben darin weiterhin mit den Benutzerschlüsseln geschützt.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import secrets
import shutil
import tarfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import sqlcipher3

from . import backup_crypto as bc
from . import crypto, docmeta
from .db import Database, latest_version

log = logging.getLogger("slipsnap.backup")
SETTINGS_KEY = "backup"
MIN_PASSPHRASE = 12
GIB = 1024 ** 3
RESERVE = GIB  # so viel bleibt im Datenordner immer frei: auf einer vollen Platte lässt sich die Datenbank nicht öffnen
MAX_HELD = 3  # so viele Backups bleiben zusätzlich zur Aufbewahrung, solange nur sie beschädigte Belege heil enthalten
MAX_RESTORE_UPLOAD = 20 * GIB  # größte hochladbare Backup-Datei
MAX_RESTORE_TOTAL = 50 * GIB  # höchstens so viele Bytes werden beim Wiederherstellen entpackt
CHECKSUMS = "checksums.json"
SMALL_FILES = {Path("manifest.json"), Path("keys/master.key")}  # werden ganz in den Speicher gelesen
MAX_SMALL_FILE = 1024 * 1024
DATABASE = {Path("db/slipsnap.db"), Path("db/slipsnap.db-wal")}
MAX_ENTRIES = 2_000_000  # auch leere Dateien kosten Zeit und Einträge im Dateisystem
MAX_CHECKSUMS = 64 * 1024 * 1024  # rund 500.000 Seiten


def backup_config(ctx) -> dict:
    return ctx.settings_store.get(SETTINGS_KEY, {}) or {}


def set_passphrase(ctx, passphrase: str) -> None:
    if len(passphrase) < MIN_PASSPHRASE:
        raise ValueError(f"Die Backup-Passphrase braucht mindestens {MIN_PASSPHRASE} Zeichen")
    salt = secrets.token_bytes(16)
    key = bc.derive_key(passphrase, salt)
    ctx.settings_store.update(SETTINGS_KEY, salt=salt.hex(), key=key.hex(),
                              params=[bc.T_COST, bc.M_COST, bc.PAR],
                              passphrase_set_at=datetime.now().isoformat(timespec="seconds"))


def backup_name(now: datetime | None = None) -> str:
    return f"SlipSnap-Backup-{(now or datetime.now()).strftime('%Y-%m-%d_%H%M%S')}.slipsnap"


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = int(time.time())
    tar.addfile(info, io.BytesIO(data))


def auto_dir(settings) -> Path:
    """Ordner der Kopien, die nach Zeitplan im Datenordner entstehen."""
    return settings.backups_dir / "auto"


def cleanup(settings) -> None:
    """Entfernt halbe Dateien, die ein abgebrochener Lauf (Neustart, Stromausfall) hinterlassen hat."""
    data = settings.data_dir
    for p in (*auto_dir(settings).glob("*.part"), *data.glob("slipsnap-dl-*"), *data.glob("slipsnap-restore-*"),
              data / ".restore-staging"):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)


def _space_needed(settings) -> int:
    need = RESERVE
    for f in (settings.db_path, Path(f"{settings.db_path}-wal"), *settings.files_dir.rglob("*.bin")):
        try:
            need += f.stat().st_size
        except FileNotFoundError:
            pass  # inzwischen gelöscht
    return need


def _no_space(need: int, free: int) -> ValueError:
    return ValueError("Zu wenig Speicherplatz im Datenordner: Für ein Backup müssen "
                      f"{need / GIB:.1f} GB frei sein, es sind {free / GIB:.1f} GB".replace(".", ","))


def _make_room(settings, dest_dir: Path, hold: list[str]) -> None:
    """Reicht der Platz nicht, werden ältere Kopien im Datenordner gelöscht; die neueste bleibt immer.
    Würde auch das nicht genügen, bleibt alles, wie es ist, und das Backup wird gar nicht erst begonnen."""
    need = _space_needed(settings)
    old = _outdated_files(auto_dir(settings), 1, hold)
    free = shutil.disk_usage(dest_dir).free
    if free + sum(f.stat().st_size for f in old) < need:
        raise _no_space(need, free)
    for f in old:
        if shutil.disk_usage(dest_dir).free >= need:
            break
        f.unlink(missing_ok=True)


def create_backup(ctx, dest_dir: Path) -> Path:
    cfg = backup_config(ctx)
    if not cfg.get("key"):
        raise ValueError("Bitte zuerst eine Backup-Passphrase festlegen")
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / backup_name()
    # Auch das neueste bis jetzt halten: Eines aus der Zukunft (die Uhr ging vor) sähe nach dem Namen neuer aus
    _make_room(ctx.settings, dest_dir, [*held(ctx), final.name])
    tmp = final.with_suffix(".part")
    try:
        for _ in range(3):
            pages, seen, checks = _write_archive(ctx, cfg, tmp, final.name)
            if not _changed_meanwhile(ctx, pages, seen):
                _remember(ctx, checks)
                break
        os.replace(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)  # sonst bliebe bei voller Platte der Rest liegen
        raise
    return final


def _write_archive(ctx, cfg: dict, tmp: Path, own_name: str) -> tuple[dict, dict, dict]:
    """Schreibt das Backup. Gibt zurück, welche Belegseiten laut Datenbank da sein müssen (Datei → Dokument,
    Dateigeneration), Änderungszeit und Prüfsumme der tatsächlich gelesenen und das Ergebnis von _check_files."""
    s = ctx.settings
    seen: dict[str, tuple[int, str]] = {}
    master = s.master_key_file.read_bytes()
    with open(tmp, "wb") as raw:
        t, m, p = cfg["params"]
        enc = bc.EncryptingWriter(raw, bytes.fromhex(cfg["key"]), bytes.fromhex(cfg["salt"]), t, m, p)
        # ohne gzip: Datenbank und Belege sind verschlüsselt und lassen sich nicht weiter verkleinern
        with tarfile.open(fileobj=enc, mode="w|") as tar:
            # Datenbank konsistent kopieren: Schreibsperre halten, Hauptdatei + WAL sichern
            with ctx.db.transaction() as conn:
                if not _database_ok(conn):
                    raise ValueError("Die Datenbank ist beschädigt. Bitte ein älteres Backup wiederherstellen")
                version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
                docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
                rows = conn.execute("SELECT d.id, d.file_gen, p.page_no FROM documents d "
                                    "JOIN document_pages p ON p.document_id=d.id").fetchall()
                for suffix in ("", "-wal"):
                    f = Path(str(s.db_path) + suffix)
                    if f.exists():
                        _add_bytes(tar, f"db/slipsnap.db{suffix}", f.read_bytes())
            _add_bytes(tar, "manifest.json", json.dumps({
                "format": 1, "app_version": s.version, "schema_version": version, "documents": docs,
                "created": datetime.now().isoformat(timespec="seconds"),
            }).encode())
            _add_bytes(tar, "keys/master.key", master)
            pages = {ctx.files.page_name(r["id"], r["page_no"], r["file_gen"]): (r["id"], r["file_gen"]) for r in rows}
            if s.files_dir.exists():
                for f in sorted(s.files_dir.rglob("*.bin")):
                    if (free := shutil.disk_usage(tmp.parent).free) < RESERVE // 2:
                        raise _no_space(RESERVE, free)  # inzwischen füllt etwas anderes die Platte
                    name = f.relative_to(s.files_dir).as_posix()
                    try:
                        mtime, data = f.stat().st_mtime_ns, f.read_bytes()
                    except FileNotFoundError:
                        continue  # während des Backups gelöscht
                    if data and name in pages:
                        seen[name] = (mtime, hashlib.sha256(data).hexdigest())
                    _add_bytes(tar, "files/" + name, data)
            checks = _check_files(ctx, own_name, pages, seen)
            _add_bytes(tar, CHECKSUMS, json.dumps(checks).encode())
        enc.close()
    return pages, seen, checks


def _database_ok(conn) -> bool:
    try:
        return conn.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlcipher3.DatabaseError:
        return False


# --- Fehlende und beschädigte Belege ------------------------------------------

def _checksum_file(settings) -> Path:
    return settings.backups_dir / CHECKSUMS


def _last_check(settings) -> dict:
    """Ergebnis von _check_files beim letzten Backup."""
    try:
        last = json.loads(_checksum_file(settings).read_text())
    except (OSError, ValueError):
        return {}
    return last if isinstance(last, dict) else {}


def _damaged(ctx, last: dict) -> dict:
    """Beschädigte Dokumente und das Backup, das sie zuletzt heil enthielt. Wurde das Backup eingespielt, das den Schaden
    entdeckt hat, steht er noch nicht in dessen Datenbank, nur in den Prüfsummen."""
    return {**last.get("damaged", {}), **(backup_config(ctx).get("damaged") or {})}


def _changed_meanwhile(ctx, pages: dict, seen: dict) -> bool:
    """Wurde ein Beleg neu verschlüsselt oder gelöscht, nachdem die Datenbank schon im Backup war? Dann passen
    Datenbank und Dateien darin nicht zusammen."""
    missing = {pages[n] for n in pages if n not in seen}
    if not missing:
        return False
    with ctx.db.connect() as conn:
        now = {(r["id"], r["file_gen"]) for r in conn.execute("SELECT id, file_gen FROM documents")}
    return not missing <= now


def _check_files(ctx, name: str, pages: dict, seen: dict) -> dict:
    """Vergleicht die Belegseiten mit dem letzten Backup: welche Dokumente betroffen sind und welches Backup sie zuletzt
    heil enthielt. Geht auch bei privaten Dokumenten, weil kein Schlüssel nötig ist: SlipSnap ersetzt Dateien immer
    ganz, anderer Inhalt bei gleicher Änderungszeit ist also ein Schaden.

    Das Ergebnis steht auch im Backup selbst: Nach dem Einspielen, auch auf einem neuen Server, sind bekannte Schäden
    sonst vergessen, der kaputte Inhalt gilt als heil und die Aufbewahrung löscht die letzte heile Kopie."""
    last = _last_check(ctx.settings)
    known = last.get("files", {})
    now, damaged = {}, {}
    before = _damaged(ctx, last)
    for n, (doc_id, _gen) in pages.items():
        mtime, digest = seen.get(n, (None, None))
        # „?“: Prüfsummen fehlen ganz, ein bekannter Schaden bleibt gemeldet
        old_mtime, old_digest = known.get(n) or (None, "?" if not known and doc_id in before else None)
        # Änderungszeit None: war schon beschädigt, dann zählt nur noch der ursprüngliche Inhalt
        if digest is None or old_digest and digest != old_digest and old_mtime in (None, mtime):
            good = before.get(doc_id) or (last.get("backup") if old_digest else None)
            damaged[doc_id] = damaged.get(doc_id) or good
            now[n] = (None, old_digest)
        else:
            now[n] = (mtime, digest)
    return {"backup": name, "files": now, "damaged": damaged}


def _remember(ctx, checks: dict) -> None:
    path, damaged = _checksum_file(ctx.settings), checks["damaged"]
    path.parent.mkdir(parents=True, exist_ok=True)
    ctx.files._atomic(path, json.dumps(checks).encode())
    if damaged:
        log.error("Belegdateien fehlen oder sind beschädigt: %s", ", ".join(sorted(damaged)[:50]))
    if damaged != (backup_config(ctx).get("damaged") or {}):
        ctx.settings_store.update(SETTINGS_KEY, damaged=damaged)


def damaged_text(ctx) -> str | None:
    """Welche Belege fehlen oder beschädigt sind, für Administratoren."""
    return which_documents(ctx, backup_config(ctx).get("damaged") or {})


def which_documents(ctx, ids) -> str | None:
    """Dokumente für einen Hinweis an Administratoren aufzählen: Titel nur von Dokumenten „für alle“, von privaten nur
    die Anzahl je Besitzer. None, wenn es keines davon mehr gibt."""
    if not ids:
        return None
    with ctx.db.connect() as conn:
        rows = [r for r in conn.execute(
            "SELECT d.id, d.visibility, d.wrapped_key, d.meta, u.display_name FROM documents d "
            "JOIN users u ON u.id=d.owner_id ORDER BY d.created_at DESC") if r["id"] in ids]
    shared = [r for r in rows if r["visibility"] == "shared"]
    out = [f"„{_title(ctx, r)}“" for r in shared[:5]]
    if more := len(shared[5:]):
        out.append(f"{more} weitere{'r' if more == 1 else ''}")
    for owner, n in Counter(r["display_name"] for r in rows if r["visibility"] != "shared").items():
        out.append(f"{n} {'privates Dokument' if n == 1 else 'private Dokumente'} von {owner}")
    return ", ".join(out) or None


def _title(ctx, row) -> str:
    dek = crypto.decrypt(ctx.family_key, row["wrapped_key"], f"doc/{row['id']}/key")
    meta = docmeta.load(row["meta"], dek, row["id"])
    return meta.get("title") or meta.get("doc_type") or "Dokument"


def held(ctx) -> list[str]:
    """Backups, die beschädigte Belege zuletzt heil enthielten (höchstens MAX_HELD, die mit den meisten Belegen)."""
    good = _damaged(ctx, _last_check(ctx.settings)).values()
    return [name for name, _ in Counter(g for g in good if g).most_common(MAX_HELD)]


def outdated(names, keep: int, hold=()) -> list[str]:
    """Welche Backups über die Aufbewahrung hinausgehen. Zu jedem Backup in ``hold`` bleibt das neueste, das nicht
    jünger ist: Ziele haben eigene Zeitpläne und damit nicht jedes Backup."""
    names = sorted(set(names))
    safe = {max((n for n in names if n <= h), default=None) for h in hold}
    return [n for n in (names[:-keep] if keep > 0 else []) if n not in safe]


def _outdated_files(folder: Path, keep: int, hold=()) -> list[Path]:
    return [folder / n for n in outdated((f.name for f in folder.glob("SlipSnap-Backup-*.slipsnap")), keep, hold)]


def prune_local(dest_dir: Path, keep: int, hold=()) -> None:
    for f in _outdated_files(dest_dir, keep, hold):
        f.unlink(missing_ok=True)


# --- Wiederherstellen --------------------------------------------------------

def _safe_member(name: str) -> bool:
    p = Path(name)
    if p.parts[:1] == ("db",):  # apply() leitet den Zielnamen ab: ein anderer Name überschriebe die geprüfte Datenbank
        return p in DATABASE
    return not p.is_absolute() and ".." not in p.parts and p.parts and p.parts[0] in (
        "db", "keys", "files", "manifest.json", CHECKSUMS)


class _PlainTarInfo(tarfile.TarInfo):
    """Weist Zusatzköpfe (PAX, lange Namen, Sparse) ab. SlipSnap schreibt keine, und tarfile läse sie
    ganz in den Speicher, bevor extract() die Größe prüfen kann."""

    def _proc_member(self, tar):
        if self.type in (tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.SOLARIS_XHDTYPE, tarfile.GNUTYPE_LONGNAME,
                         tarfile.GNUTYPE_LONGLINK, tarfile.GNUTYPE_SPARSE):
            raise bc.BackupError("Backup ist beschädigt (unerwarteter Eintrag)")
        return super()._proc_member(tar)


def extract(src, passphrase: str, staging: Path) -> dict:
    """Entschlüsselt und entpackt ein Backup nach staging. Gibt das Manifest zurück."""
    salt, t, m, p, header = bc.read_header(src)
    key = bc.derive_key(passphrase, salt, t, m, p)
    reader = io.BufferedReader(bc.DecryptingReader(src, key, header), buffer_size=bc.CHUNK)
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    total = 0
    gz = reader.peek(2)[:2] == b"\x1f\x8b"  # ältere Backups sind zusätzlich mit gzip gepackt
    # stream: gelesene Einträge nicht merken, Millionen leerer Einträge füllten sonst den Speicher
    with tarfile.open(fileobj=reader, mode="r|gz" if gz else "r|", tarinfo=_PlainTarInfo, stream=True) as tar:
        for n, member in enumerate(tar):
            # auch übersprungene Einträge müssen gelesen und entschlüsselt werden
            if member.size < 0 or total + member.size > MAX_RESTORE_TOTAL or n >= MAX_ENTRIES:
                raise bc.BackupError(f"Backup ist zu groß (höchstens {MAX_RESTORE_TOTAL // GIB} GB entpackt)")
            if not member.isfile() or not _safe_member(member.name):
                total += member.size
                continue
            limit = MAX_CHECKSUMS if Path(member.name) == Path(CHECKSUMS) else MAX_SMALL_FILE
            if Path(member.name) in {*SMALL_FILES, Path(CHECKSUMS)} and member.size > limit:
                raise bc.BackupError("Backup ist beschädigt (unerwarteter Eintrag)")
            target = staging / member.name
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with tar.extractfile(member) as fsrc, open(target, "wb") as fdst:
                while chunk := fsrc.read(bc.CHUNK):
                    written += len(chunk)
                    if written > member.size:
                        raise bc.BackupError("Backup ist beschädigt (Datei größer als angegeben)")
                    if shutil.disk_usage(staging).free < RESERVE // 2:
                        # Mit gzip gepackt ist ein Backup entpackt bis zu 1000-mal so groß wie die Datei
                        raise bc.BackupError("Zu wenig Speicherplatz im Datenordner für das Backup und die entpackten Daten")
                    fdst.write(chunk)
            if written != member.size:
                raise bc.BackupError("Backup ist beschädigt (Datei unvollständig)")
            total += written
    while reader.read(bc.CHUNK):  # Füllmaterial nach dem Ende des Archivs
        pass
    if not reader.raw.done:
        raise bc.BackupError("Backup-Datei ist unvollständig")
    manifest_path = staging / "manifest.json"
    if not manifest_path.exists() or not (staging / "keys/master.key").exists() or not (staging / "db/slipsnap.db").exists():
        raise bc.BackupError("Backup ist unvollständig")
    manifest = json.loads(manifest_path.read_text())
    # Lässt sich die Datenbank mit dem enthaltenen Master-Schlüssel öffnen?
    master = bytes.fromhex((staging / "keys/master.key").read_text().strip())
    db = Database(staging / "db/slipsnap.db", master, staging / "tmp")
    if db.current_version() > latest_version():
        raise bc.BackupError("Das Backup stammt aus einer neueren Version von SlipSnap. Bitte zuerst SlipSnap aktualisieren.")
    db.migrate()  # schon hier: Scheiterte es erst nach apply(), startete der Server nicht mehr
    return manifest


def prepare(settings, staging: Path) -> Path:
    """Erledigt vor apply() alles, was z. B. an einer vollen Platte scheitern kann: Schlüssel schreiben und den Ordner
    für die bisherigen Daten anlegen (Rückgabe). Bräche erst apply() ab, stünde der Server ohne Daten da."""
    aside = settings.backups_dir / f"pre-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    aside.mkdir(parents=True, exist_ok=True)
    key = settings.master_key_file
    if key.exists():
        shutil.copy2(key, key.with_name(f"master.key.{aside.name}"))
    new_key = key.with_suffix(".tmp")
    try:
        new_key.write_bytes((staging / "keys/master.key").read_bytes())
        os.chmod(new_key, 0o600)
    except BaseException:
        new_key.unlink(missing_ok=True)
        raise
    return aside


def apply(settings, staging: Path, aside: Path) -> None:
    """Ersetzt die aktuellen Daten durch das entpackte Backup. Alte Daten werden nach aside gelegt (siehe prepare)."""
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(settings.db_path) + suffix)
        if f.exists():
            shutil.move(str(f), aside / f.name)
    if settings.files_dir.exists():
        shutil.move(str(settings.files_dir), aside / "files")
    for f in (staging / "db").iterdir():
        shutil.move(str(f), Path(str(settings.db_path) + f.name[len("slipsnap.db"):]))
    if (staging / "files").exists():
        shutil.move(str(staging / "files"), settings.files_dir)
    else:
        settings.files_dir.mkdir(parents=True, exist_ok=True)
    os.replace(settings.master_key_file.with_suffix(".tmp"), settings.master_key_file)
    if (staging / CHECKSUMS).is_file():  # ältere Backups enthalten keine: dann gelten die bisherigen weiter
        os.replace(staging / CHECKSUMS, _checksum_file(settings))
    shutil.rmtree(staging, ignore_errors=True)
