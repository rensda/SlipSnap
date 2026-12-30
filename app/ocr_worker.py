"""Hintergrund-Verarbeitung: Texterkennung und Felderkennung.

Der Belegschlüssel wird nur für die Dauer des Auftrags im Arbeitsspeicher
gehalten. Private Dokumente werden deshalb nur verarbeitet, solange ihr
Besitzer angemeldet ist (Aufträge entstehen beim Hochladen bzw. Auflisten).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor

from . import ai_vision, crypto, docmeta, extract, ocr, rksv, storage
from . import routes_doc_types as doc_types

log = logging.getLogger("slipsnap.ocr")

# Sekunden je Beleg für die Vorschaubilder. Alle anderen Belege warten so lange, und ein präpariertes PDF braucht je Seite
# bis zur Zeitgrenze. Texterkennung und QR-Suche haben ihre eigenen: ocr.STOP_AFTER, rksv.SCAN_TIME.
THUMB_TIME = 120
FINISH_TIME = 900  # Fotos drehen, begradigen und zuschneiden: Übrige bleiben, wie sie sind
AI_IMAGES_TIME = 120  # Seiten für die KI zeichnen: Was bis dahin nicht fertig ist, sieht die KI nicht
MAX_TEXT = 1_000_000  # Zeichen je Beleg; 30 dicht beschriebene A4-Seiten haben rund 150.000
KEEP_BYTES = 64 * 1024 * 1024  # so viel belegen Fotos vor dem Zuschneiden im Arbeitsspeicher höchstens (für „Rückgängig“)


class Outdated(Exception):
    """Der Beleg wurde inzwischen gelöscht oder neu verschlüsselt."""


def _aad(doc_id: str, what: str) -> str:
    return f"doc/{doc_id}/{what}"


class OcrWorker:
    def __init__(self, ctx):
        self.ctx = ctx
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
        self._lock = threading.Lock()
        # mit Belegschlüssel: nach dem Umschlüsseln wartet der neue Auftrag hinter dem alten, der dann abbricht
        self._queued: dict[tuple[str, bytes], Future] = {}
        self._uncropped: OrderedDict[tuple[str, int], tuple[int, int, str, bytes]] = OrderedDict()
        self.ai_transport = None  # für Tests: httpx-Transport der KI-Erkennung
        ai_vision.set_usage_store(ctx.settings_store)

    def enqueue(self, doc_id: str, dek: bytes, turn: bool = False) -> None:
        """turn: gespeicherte Bilder vor der Erkennung aufrecht drehen, begradigen und zuschneiden, falls nötig."""
        with self._lock:
            if (doc_id, dek) in self._queued:
                return
            self._queued[doc_id, dek] = self._pool.submit(self._run, doc_id, dek, turn)

    def wait(self, timeout: float | None = None) -> None:
        """Für Tests: auf alle laufenden Aufträge warten."""
        with self._lock:
            futures = list(self._queued.values())
        for f in futures:
            f.result(timeout)

    def _people(self) -> tuple[str, ...]:
        """Namen der Benutzer: stehen auf Rechnungen als Empfänger und sind nie der Händler."""
        with self.ctx.db.connect() as conn:
            return tuple(r["display_name"] for r in conn.execute("SELECT display_name FROM users") if r["display_name"])

    def _outdated(self, doc_id: str, dek: bytes) -> bool:
        """Dokument gelöscht oder neu verschlüsselt (Wechsel auf „nur für mich“)?"""
        with self.ctx.db.connect() as conn:
            row = conn.execute("SELECT meta FROM documents WHERE id=?", (doc_id,)).fetchone()
        try:
            return row is None or not crypto.decrypt(dek, row["meta"], _aad(doc_id, "meta"))
        except crypto.DecryptionError:
            return True

    def _run(self, doc_id: str, dek: bytes, turn: bool = False) -> None:
        try:
            self._process(doc_id, dek, turn)
        except Exception:
            if self._outdated(doc_id, dek):
                # Der alte Schlüssel passt nicht mehr. Status bleibt „pending“, der nächste Auftrag läuft mit dem neuen.
                log.info("OCR für %s abgebrochen: Dokument wurde gelöscht oder neu verschlüsselt", doc_id)
                return
            log.exception("OCR für %s fehlgeschlagen", doc_id)
            with self.ctx.db.transaction() as conn:
                conn.execute("UPDATE documents SET ocr_status='failed' WHERE id=?", (doc_id,))
        finally:
            with self._lock:
                self._queued.pop((doc_id, dek), None)

    def _process(self, doc_id: str, dek: bytes, turn: bool = False) -> None:
        c = self.ctx
        with c.db.connect() as conn:
            doc = conn.execute("SELECT file_gen, visibility, meta, ocr_status FROM documents WHERE id=?", (doc_id,)).fetchone()
            pages = conn.execute(
                "SELECT page_no, mime, size, has_thumb FROM document_pages WHERE document_id=? ORDER BY page_no", (doc_id,)
            ).fetchall()
        if doc is None or not pages or doc["ocr_status"] != "pending":
            return  # gelöscht oder schon erledigt
        gen = doc["file_gen"]
        unfinished = docmeta.load(doc["meta"], dek, doc_id).get("unfinished") or []
        contents = []
        end = time.monotonic() + FINISH_TIME
        for p in pages:
            mime, data = p["mime"], c.files.read_page(doc_id, p["page_no"], dek, gen=gen)
            if time.monotonic() > end:
                pass  # „Text neu“ macht sie später fertig
            elif p["page_no"] in unfinished:
                data = self._finish(doc_id, dek, gen, p, data)
            elif turn:
                mime, data = self._turn(doc_id, dek, gen, p["page_no"], mime, data)
            contents.append((mime, data))

        # Vorschaubilder für PDFs nachreichen
        end = time.monotonic() + THUMB_TIME
        for p, (mime, data) in zip(pages, contents):
            if mime == "application/pdf" and not p["has_thumb"] and time.monotonic() < end:
                thumb = ocr.pdf_thumbnail(data)
                if thumb:
                    c.files.write_thumb(doc_id, p["page_no"], dek, thumb, gen)
                    with c.db.transaction() as conn:
                        now = conn.execute("SELECT file_gen FROM documents WHERE id=?", (doc_id,)).fetchone()
                        if now is None or now["file_gen"] != gen:
                            # inzwischen umgeschlüsselt oder gelöscht: nichts mit dem alten Schlüssel liegen lassen
                            c.files.delete_thumb(doc_id, p["page_no"], gen)
                            return
                        conn.execute("UPDATE document_pages SET has_thumb=1 WHERE document_id=? AND page_no=?",
                                     (doc_id, p["page_no"]))

        text = ocr.recognize(contents, cancelled=lambda: self._outdated(doc_id, dek))[:MAX_TEXT]
        found = extract.extract(text, self._people())
        if self._outdated(doc_id, dek):
            return  # inzwischen „nur für mich“: nicht mehr als „für alle“ an die KI senden; der neue Auftrag macht weiter
        ai = self._ai(doc_id, doc["visibility"], gen, contents)
        if ai:
            # Werte der KI bevorzugen, wo sie gültig sind; ihren Volltext für die Suche anhängen
            found, fields = ai_vision.merge(found, ai, text or "")
            ai_meta = ai_vision.stamp(ai, fields)
            if ai.get("text"):
                text = (text or "").rstrip() + ai_vision.AI_TEXT_MARK + ai["text"]
        else:
            ai_meta = None
        # Der QR-/Strichcode der Registrierkasse ist exakter als Texterkennung und KI (in _apply bevorzugt)
        receipt = rksv.scan(contents)

        self._apply(doc_id, dek, text, found, receipt, ai_meta)

    def crop(self, doc_id: str, dek: bytes, page_no: int, user_id: int, check=None) -> bool:
        """Knopf „Zuschneiden“: ein Foto sofort neu drehen, begradigen und zuschneiden, ohne den Text neu zu lesen.
        False, wenn nichts zu tun ist. Das alte Bild bleibt für uncrop() im Arbeitsspeicher, mit dem Belegschlüssel
        verschlüsselt. ``check(conn)`` wirft, wenn der Benutzer inzwischen nicht mehr darf."""
        done = False
        try:
            with self.ctx.db.connect() as conn:
                page = conn.execute("SELECT p.mime, d.file_gen FROM document_pages p JOIN documents d ON d.id=p.document_id "
                                    "WHERE d.id=? AND p.page_no=?", (doc_id, page_no)).fetchone()
            if page and page["mime"] != "application/pdf":
                gen = page["file_gen"]
                data = self.ctx.files.read_page(doc_id, page_no, dek, gen=gen)
                done = self._turn(doc_id, dek, gen, page_no, page["mime"], data, stored=False, check=check)[1] is not data
                if done:
                    self._keep((doc_id, page_no), user_id, gen, page["mime"], crypto.encrypt(dek, data, _aad(doc_id, "uncropped")))
        except Exception:
            if not self._outdated(doc_id, dek):
                raise
        if not done and self._outdated(doc_id, dek):
            raise Outdated
        return done

    def _keep(self, key: tuple[str, int], user_id: int, gen: int, mime: str, data: bytes) -> None:
        with self._lock:
            self._uncropped.pop(key, None)
            self._uncropped[key] = user_id, gen, mime, data
            while len(self._uncropped) > 1 and sum(len(d) for *_, d in self._uncropped.values()) > KEEP_BYTES:
                self._uncropped.popitem(last=False)

    def uncrop(self, doc_id: str, dek: bytes, page_no: int, user_id: int, check=None) -> bool:
        """crop() zurücknehmen; False, wenn das alte Bild nicht mehr da ist (Neustart, neuer Belegschlüssel, Platz).
        Nur wer zugeschnitten hat, darf das: Der Beleg kann danach für alle freigegeben worden sein."""
        with self._lock:
            if self._uncropped.get((doc_id, page_no), (None,))[0] != user_id:
                return False
            _, gen, mime, sealed = self._uncropped.pop((doc_id, page_no))
        try:
            data = crypto.decrypt(dek, sealed, _aad(doc_id, "uncropped"))
        except crypto.DecryptionError:
            return False
        return self._replace(doc_id, dek, gen, page_no, data, storage.make_thumb(storage.open_image(data)), mime, check)

    def _turn(self, doc_id: str, dek: bytes, gen: int, page_no: int, mime: str, data: bytes,
              stored: bool = True, check=None) -> tuple[str, bytes]:
        """Seite neu speichern, wenn sie quer, kopfstehend oder schief liegt oder noch Tisch zu sehen ist."""
        if mime == "application/pdf":
            return mime, data
        try:
            turned = storage.straighten_page(data, stored)
        except Exception:  # noqa: BLE001 – im Zweifel das Bild unverändert lassen
            log.exception("Begradigen von %s/%s fehlgeschlagen", doc_id, page_no)
            return mime, data
        if turned is None:
            return mime, data
        if not self._replace(doc_id, dek, gen, page_no, *turned, check=check):
            return mime, data
        log.info("Seite %s/%s begradigt", doc_id, page_no)
        return "image/jpeg", turned[0]

    def _finish(self, doc_id: str, dek: bytes, gen: int, page, data: bytes) -> bytes:
        """Beim Sichern nur schnell abgelegtes Foto fertigstellen (Lage, Zuschnitt, Größe)."""
        try:
            if len(data) == page["size"]:
                content, thumb = storage.finish_page(data)
            else:  # Absturz nach dem Schreiben der Datei, vor dem Eintrag in der Datenbank: Foto ist schon fertig
                content, thumb = data, storage.make_thumb(storage.open_image(data))
        except Exception:  # noqa: BLE001 – Foto bleibt, wie es ist; „Text neu“ versucht es wieder
            log.exception("Fertigstellen von %s/%s fehlgeschlagen", doc_id, page["page_no"])
            return data
        return content if self._replace(doc_id, dek, gen, page["page_no"], content, thumb) else data

    def _replace(self, doc_id: str, dek: bytes, gen: int, page_no: int, content: bytes, thumb: bytes,
                 mime: str = "image/jpeg", check=None) -> bool:
        """Bearbeitetes Bild speichern; False, wenn das Dokument inzwischen umgeschlüsselt oder gelöscht ist."""
        with self.ctx.db.transaction() as conn:
            if check:
                check(conn)
            now = conn.execute("SELECT file_gen, meta FROM documents WHERE id=?", (doc_id,)).fetchone()
            if now is None or now["file_gen"] != gen:
                return False  # nichts überschreiben
            self.ctx.files.write_page(doc_id, page_no, dek, content, thumb, gen)
            conn.execute("UPDATE document_pages SET mime=?, has_thumb=1, size=? WHERE document_id=? AND page_no=?",
                         (mime, len(content), doc_id, page_no))
            meta = docmeta.load(now["meta"], dek, doc_id)
            if todo := [n for n in meta.pop("unfinished", []) if n != page_no]:
                meta["unfinished"] = todo
            # updated_at bleibt: die Größe in der Bild-Adresse genügt, sonst lädt die App alle Fotos des Belegs neu
            conn.execute("UPDATE documents SET meta=? WHERE id=?",
                         (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")), doc_id))
        return True

    def _ai(self, doc_id: str, visibility: str, gen: int, contents: list[tuple[str, bytes]]) -> dict | None:
        """Optionale KI-Erkennung. Fehler dürfen die Texterkennung nie scheitern lassen."""
        try:
            cfg = ai_vision.normalize(self.ctx.settings_store.get(ai_vision.SETTINGS_KEY))
            if not cfg["enabled"] or (visibility != "shared" and not cfg["include_private"]):
                return None  # „Nur für mich“-Belege werden standardmäßig nie gesendet
            images = self._ai_images(contents)
            if not images:
                return None

            def allowed() -> bool:
                """Texterkennung und jede Anfrage dauern: Der Beleg kann inzwischen auf „nur für mich“ gestellt
                (dann mit neuer Dateigeneration) oder gelöscht worden sein."""
                with self.ctx.db.connect() as conn:
                    now = conn.execute("SELECT visibility, file_gen, deleted_at FROM documents WHERE id=?",
                                       (doc_id,)).fetchone()
                return (now is not None and now["deleted_at"] is None and now["file_gen"] == gen
                        and (now["visibility"] == "shared" or cfg["include_private"]))

            with self.ctx.db.connect() as conn:
                keys = [r["key"] for r in conn.execute("SELECT key FROM doc_types ORDER BY sort")]
                deposits = doc_types.deposits(conn)
            types = list(dict.fromkeys(extract.DEPOSIT if k in deposits else k for k in keys))
            return ai_vision.recognize(images, cfg, transport=self.ai_transport, doc_types=types, allowed=allowed)
        except Exception as exc:  # noqa: BLE001
            log.warning("KI-Erkennung für %s übersprungen (%s)", doc_id, type(exc).__name__)
            return None

    @staticmethod
    def _ai_images(contents: list[tuple[str, bytes]]) -> list[bytes]:
        """Bilder für die KI: Fotos direkt, PDFs (gescannt oder mit Textebene) als gerenderte Seiten.
        Auch Text-PDFs gehen an die KI: deren Text ist zwar exakt, aber das Firmenlogo ist oft nur ein Bild
        und oben steht der Rechnungsempfänger – die KI erkennt den Händler dann zuverlässiger."""
        out: list[bytes] = []
        end = time.monotonic() + AI_IMAGES_TIME
        for mime, data in contents:
            if len(out) >= ai_vision.MAX_PAGES or time.monotonic() > end:
                break
            if mime.startswith("image/"):
                out.append(data)
            elif mime == "application/pdf":
                for page in range(1, min(ocr.pdf_page_count(data), ai_vision.MAX_PAGES - len(out)) + 1):
                    if time.monotonic() > end:
                        break
                    img = ocr.render_pdf_page(data, page, ai_vision.MAX_SIDE)
                    if img:
                        out.append(img)
        return out

    def _apply(self, doc_id: str, dek: bytes, text: str | None, found: dict, receipt: dict | None,
               ai_meta: dict | None = None) -> None:
        c = self.ctx
        with c.db.transaction() as conn:
            row = conn.execute("SELECT d.meta, d.ocr_text, d.origin, p.mime FROM documents d JOIN document_pages p "
                               "ON p.document_id=d.id WHERE d.id=? ORDER BY p.page_no", (doc_id,)).fetchone()
            if row is None:
                return  # inzwischen gelöscht
            meta = docmeta.load(row["meta"], dek, doc_id)
            ocr_text = row["ocr_text"]
            # Kein Code auf den Seiten: ein nachträglich ergänzter QR-Code bleibt maßgeblich
            receipt = receipt or meta.get("rksv")
            rksv.prefer(found, receipt)
            deposits = doc_types.deposits(conn)
            slip = found["doc_type"] == extract.DEPOSIT
            if slip:
                found["doc_type"] = doc_types.deposit_key(conn)
            elif found["doc_type"] in deposits:
                # Eine eingebaute Art wie „Garantie“ heißt hier jetzt „Pfandbon“: Der Beleg ist trotzdem keiner
                found["doc_type"] = None if "Kassenbon" in deposits else "Kassenbon"
            if receipt and ai_meta:
                ai_meta["fields"] = [f for f in ai_meta["fields"] if f not in ("date", "amount", "currency")]
            meta["items"] = found.pop("items", [])
            before = meta.get("extracted") or {}
            meta["extracted"] = found
            meta["extract_version"] = extract.VERSION
            if receipt:
                meta["rksv"] = receipt
            if ai_meta:
                meta["ai"] = ai_meta
            elif text is not None:
                meta.pop("ai", None)  # neu erkannt ohne KI: alter Hinweis gilt nicht mehr
            refresh = text is None
            if refresh:  # nur neu auswerten: gespeicherten Text verwenden
                text = crypto.decrypt(dek, ocr_text, _aad(doc_id, "text")).decode()

            def untouched(field: str, key: str) -> bool:
                """Leer oder noch genau der früher erkannte Wert (vom Benutzer nicht geändert).
                Hat der Benutzer den erkannten Wert gelöscht, füllt ihn nur „Text neu“ wieder ein,
                nicht die automatische Neuauswertung nach einem Update."""
                if not meta.get(field):
                    return not (refresh and before.get(key))
                return meta.get(field) == before.get(key)

            # Nur leere bzw. nicht vom Benutzer gesetzte Felder befüllen; „Text neu“ korrigiert so auch
            # Werte, die eine ältere Erkennung falsch eingetragen hat
            if untouched("title", "merchant") and found["merchant"]:
                meta["title"] = found["merchant"]
            if "merchant" not in meta:
                # Dokument von vor dem Händler-Feld: bisher galt der Titel als Händler, ein vom
                # Benutzer eingegebener Titel bleibt so erhalten und wird nicht durch die Erkennung ersetzt
                meta["merchant"] = meta.get("title") or found["merchant"] or ""
            elif untouched("merchant", "merchant") and found["merchant"]:
                meta["merchant"] = found["merchant"]
            if not docmeta.dated_by_scan(row["origin"], row["mime"]) and untouched("doc_date", "date") and found["date"]:
                meta["doc_date"] = found["date"]
            # Selbst eingetippter Betrag, der nicht zum gelesenen Pfandbon passt: Nach einem Update nicht ungefragt umdrehen
            typed = refresh and meta.get("amount") and not untouched("amount", "amount") \
                and meta["amount"].lstrip("-") != (found["amount"] or "").lstrip("-")
            if untouched("amount", "amount") and found["amount"]:
                if untouched("currency", "currency"):  # selbst korrigierte Währung bleibt
                    meta["currency"] = found["currency"]
                meta["amount"] = found["amount"]
            auto_type = not meta.get("doc_type_set") and (
                meta.get("doc_type_auto") or (before.get("doc_type") and meta.get("doc_type") == before["doc_type"]))
            if slip:
                # Ältere Erkennung kannte keine Pfandbons und ließ die Art oft offen
                if not typed and not meta.get("doc_type_set") and (auto_type or meta.get("doc_type") in (None, "", doc_types.FALLBACK)):
                    meta["doc_type"] = found["doc_type"]
            elif auto_type and found["doc_type"] and conn.execute(
                    "SELECT 1 FROM doc_types WHERE key=?", (found["doc_type"],)).fetchone():
                meta["doc_type"] = found["doc_type"]
            elif auto_type and meta.get("doc_type") in deposits:
                meta["doc_type"] = doc_types.FALLBACK  # doch kein Pfandbon: Das Minus darf nicht stehen bleiben
            meta.pop("doc_type_auto", None)
            # „category_auto“ bleibt stehen, bis jemand die Kategorie selbst wählt
            if meta.get("category_auto") and not (refresh and found["merchant"] == before.get("merchant")):
                merchant = meta.get("merchant") or meta.get("title") or found["merchant"]
                category = self._learned_category(conn, doc_id, merchant) or self._listed_category(conn, merchant, meta.get("doc_type"))
                if category:
                    meta["category_id"] = category
            conn.execute(
                "UPDATE documents SET meta=?, ocr_text=?, ocr_status='done' WHERE id=?",
                (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")),
                 crypto.encrypt(dek, text.encode(), _aad(doc_id, "text")), doc_id),
            )

    @staticmethod
    def _listed_category(conn, merchant: str | None, doc_type: str | None) -> int | None:
        row = conn.execute("SELECT id FROM categories WHERE name=?", (extract.guess_category(merchant, doc_type),)).fetchone()
        return row["id"] if row else None

    def _learned_category(self, conn, doc_id: str, merchant: str | None) -> int | None:
        """Kategorie, die die Familie diesem Händler gibt: die zuletzt von Hand gewählte, sonst die häufigste der
        letzten fünf automatischen. Gelesen werden nur „für alle“-Dokumente – aus privaten darf nichts in
        gemeinsame Belege oder zu anderen Benutzern gelangen."""
        core = extract.merchant_core(merchant)
        if not core:
            return None
        known = {r["id"] for r in conn.execute("SELECT id FROM categories")}
        chosen, auto = ("", None), []
        for r in conn.execute("SELECT id, wrapped_key, meta, created_at FROM documents WHERE visibility='shared' "
                              "AND deleted_at IS NULL AND id<>? ORDER BY created_at DESC, rowid DESC", (doc_id,)):
            try:
                dek = crypto.decrypt(self.ctx.family_key, r["wrapped_key"], _aad(r["id"], "key"))
                m = docmeta.load(r["meta"], dek, r["id"])
            except crypto.DecryptionError:
                continue
            category = m.get("category_id")
            name = m.get("merchant") or m.get("title")
            if category not in known or extract.merchant_core(name) != core:
                continue
            # ältere Belege tragen keinen Merker: dort gilt als gewählt, was nicht aus der Kettenliste stammt
            if m.get("category_set") or not m.get("category_auto") and category != self._listed_category(conn, name, m.get("doc_type")):
                chosen = max(chosen, (m.get("category_set") or r["created_at"].rstrip("Z"), category))
            else:
                auto.append(category)
        return chosen[1] or (max(auto[:5], key=auto[:5].count) if auto else None)

    def refresh(self, doc_id: str, dek: bytes) -> None:
        """Felder aus dem gespeicherten Text neu auswerten (nach einer verbesserten Erkennung), ohne OCR."""
        with self._lock:
            if (doc_id, dek) in self._queued:
                return
            self._queued[doc_id, dek] = self._pool.submit(self._run_refresh, doc_id, dek)

    def _run_refresh(self, doc_id: str, dek: bytes) -> None:
        try:
            with self.ctx.db.connect() as conn:
                row = conn.execute("SELECT meta, ocr_text, ocr_status FROM documents WHERE id=?", (doc_id,)).fetchone()
            if row is None or row["ocr_status"] != "done" or not row["ocr_text"]:
                return
            meta = docmeta.load(row["meta"], dek, doc_id)
            if meta.get("extract_version", 1) >= extract.VERSION:
                return
            text = crypto.decrypt(dek, row["ocr_text"], _aad(doc_id, "text")).decode()
            # nur den lokal erkannten Teil neu auswerten; Felder von der KI bleiben wie erkannt
            local, _, ai_text = text.partition(ai_vision.AI_TEXT_MARK)
            found = extract.extract(local, self._people())
            ai = meta.get("ai")
            if ai:
                before = meta.get("extracted") or {}
                for key in ai.get("fields", []):
                    if key == "items":
                        found["items"] = meta.get("items") or []
                    elif before.get(key):
                        found[key] = before[key]
            with self.ctx.db.connect() as conn:
                deposits = doc_types.deposits(conn)
            if extract.is_deposit_slip(extract.bounded(local), ai_text, found["items"] if ai else ()):
                found["doc_type"] = extract.DEPOSIT  # so nennt sich der Bon selbst, auch wenn die KI eine andere Art genannt hat
            elif found["doc_type"] in deposits:
                found["doc_type"] = extract.guess_type(ai_text or local) or "Kassenbon"
            self._apply(doc_id, dek, None, found, None)  # ein gespeicherter Code gilt weiter (_apply)
        except Exception:
            log.exception("Neuauswertung für %s fehlgeschlagen", doc_id)
        finally:
            with self._lock:
                self._queued.pop((doc_id, dek), None)

    def refresh_shared(self) -> None:
        """Beim Start: alle „für alle“-Dokumente mit älterer Auswertung neu auswerten (Familienschlüssel)."""
        with self.ctx.db.connect() as conn:
            rows = conn.execute("SELECT id, wrapped_key FROM documents WHERE visibility='shared' "
                                "AND ocr_status='done'").fetchall()
        for row in rows:
            try:
                dek = crypto.decrypt(self.ctx.family_key, row["wrapped_key"], _aad(row["id"], "key"))
            except crypto.DecryptionError:
                continue
            self.refresh(row["id"], dek)
