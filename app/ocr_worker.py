"""Hintergrund-Verarbeitung: Texterkennung und Felderkennung.

Der Belegschlüssel wird nur für die Dauer des Auftrags im Arbeitsspeicher
gehalten. Private Dokumente werden deshalb nur verarbeitet, solange ihr
Besitzer angemeldet ist (Aufträge entstehen beim Hochladen bzw. Auflisten).
"""
from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor

from . import crypto, extract, ocr, rksv

log = logging.getLogger("slipsnap.ocr")


def _aad(doc_id: str, what: str) -> str:
    return f"doc/{doc_id}/{what}"


class OcrWorker:
    def __init__(self, ctx):
        self.ctx = ctx
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
        self._lock = threading.Lock()
        self._queued: dict[str, Future] = {}

    def enqueue(self, doc_id: str, dek: bytes) -> None:
        with self._lock:
            if doc_id in self._queued:
                return
            self._queued[doc_id] = self._pool.submit(self._run, doc_id, dek)

    def wait(self, timeout: float | None = None) -> None:
        """Für Tests: auf alle laufenden Aufträge warten."""
        with self._lock:
            futures = list(self._queued.values())
        for f in futures:
            f.result(timeout)

    def _file_gen(self, doc_id: str) -> int | None:
        with self.ctx.db.connect() as conn:
            row = conn.execute("SELECT file_gen FROM documents WHERE id=?", (doc_id,)).fetchone()
        return row["file_gen"] if row else None

    def _run(self, doc_id: str, dek: bytes) -> None:
        gen = self._file_gen(doc_id)
        try:
            self._process(doc_id, dek)
        except Exception:
            if gen is not None and self._file_gen(doc_id) != gen:
                # Während der Erkennung neu verschlüsselt (Wechsel auf „nur für mich“): der alte
                # Schlüssel passt nicht mehr. Status bleibt „pending“, der nächste Auftrag läuft mit dem neuen.
                log.info("OCR für %s abgebrochen: Dokument wurde neu verschlüsselt", doc_id)
                return
            log.exception("OCR für %s fehlgeschlagen", doc_id)
            with self.ctx.db.transaction() as conn:
                conn.execute("UPDATE documents SET ocr_status='failed' WHERE id=?", (doc_id,))
        finally:
            with self._lock:
                self._queued.pop(doc_id, None)

    def _process(self, doc_id: str, dek: bytes) -> None:
        c = self.ctx
        with c.db.connect() as conn:
            doc = conn.execute("SELECT file_gen FROM documents WHERE id=?", (doc_id,)).fetchone()
            pages = conn.execute(
                "SELECT page_no, mime, has_thumb FROM document_pages WHERE document_id=? ORDER BY page_no", (doc_id,)
            ).fetchall()
        if doc is None or not pages:
            return
        gen = doc["file_gen"]
        contents = [(p["mime"], c.files.read_page(doc_id, p["page_no"], dek, gen=gen)) for p in pages]

        # Vorschaubilder für PDFs nachreichen
        for p, (mime, data) in zip(pages, contents):
            if mime == "application/pdf" and not p["has_thumb"]:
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

        text = ocr.recognize(contents)
        found = extract.extract(text)
        receipt = rksv.scan(contents)
        if receipt:
            # Der QR-Code der Registrierkasse ist exakter als die Texterkennung
            found.update(date=receipt["date"], amount=receipt["amount"], currency="EUR",
                         doc_type=found["doc_type"] or "Kassenbon")

        self._apply(doc_id, dek, text, found, receipt)

    def _apply(self, doc_id: str, dek: bytes, text: str | None, found: dict, receipt: dict | None) -> None:
        c = self.ctx
        with c.db.transaction() as conn:
            row = conn.execute("SELECT meta, ocr_text FROM documents WHERE id=?", (doc_id,)).fetchone()
            if row is None:
                return  # inzwischen gelöscht
            meta = json.loads(crypto.decrypt(dek, row["meta"], _aad(doc_id, "meta")))
            ocr_text = row["ocr_text"]
            meta["items"] = found.pop("items", [])
            before = meta.get("extracted") or {}
            meta["extracted"] = found
            meta["extract_version"] = extract.VERSION
            if receipt:
                meta["rksv"] = receipt
            if text is None:  # nur neu auswerten: gespeicherten Text verwenden
                text = crypto.decrypt(dek, ocr_text, _aad(doc_id, "text")).decode()

            def untouched(field: str, key: str) -> bool:
                """Leer oder noch genau der früher erkannte Wert (vom Benutzer nicht geändert)."""
                return not meta.get(field) or (bool(before.get(key)) and meta.get(field) == before.get(key))

            # Nur leere bzw. nicht vom Benutzer gesetzte Felder befüllen; „Text neu“ korrigiert so auch
            # Werte, die eine ältere Erkennung falsch eingetragen hat
            if untouched("title", "merchant") and found["merchant"]:
                meta["title"] = found["merchant"]
            if untouched("doc_date", "date") and found["date"]:
                meta["doc_date"] = found["date"]
            if untouched("amount", "amount") and found["amount"]:
                meta["amount"] = found["amount"]
                meta["currency"] = found["currency"]
            if meta.get("doc_type_auto") and found["doc_type"] and conn.execute(
                    "SELECT 1 FROM doc_types WHERE key=?", (found["doc_type"],)).fetchone():
                meta["doc_type"] = found["doc_type"]
            meta.pop("doc_type_auto", None)
            if meta.get("category_auto"):
                name = extract.guess_category(meta.get("title") or found["merchant"], meta.get("doc_type"))
                cat = conn.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone() if name else None
                if cat:
                    meta["category_id"] = cat["id"]
            meta.pop("category_auto", None)
            conn.execute(
                "UPDATE documents SET meta=?, ocr_text=?, ocr_status='done' WHERE id=?",
                (crypto.encrypt(dek, json.dumps(meta).encode(), _aad(doc_id, "meta")),
                 crypto.encrypt(dek, text.encode(), _aad(doc_id, "text")), doc_id),
            )

    def refresh(self, doc_id: str, dek: bytes) -> None:
        """Felder aus dem gespeicherten Text neu auswerten (nach einer verbesserten Erkennung), ohne OCR."""
        with self._lock:
            if doc_id in self._queued:
                return
            self._queued[doc_id] = self._pool.submit(self._run_refresh, doc_id, dek)

    def _run_refresh(self, doc_id: str, dek: bytes) -> None:
        try:
            with self.ctx.db.connect() as conn:
                row = conn.execute("SELECT meta, ocr_text, ocr_status FROM documents WHERE id=?", (doc_id,)).fetchone()
            if row is None or row["ocr_status"] != "done" or not row["ocr_text"]:
                return
            meta = json.loads(crypto.decrypt(dek, row["meta"], _aad(doc_id, "meta")))
            if meta.get("extract_version", 1) >= extract.VERSION:
                return
            text = crypto.decrypt(dek, row["ocr_text"], _aad(doc_id, "text")).decode()
            found = extract.extract(text)
            receipt = meta.get("rksv")
            if receipt:
                found.update(date=receipt["date"], amount=receipt["amount"], currency="EUR",
                             doc_type=found["doc_type"] or "Kassenbon")
            self._apply(doc_id, dek, None, found, receipt)
        except Exception:
            log.exception("Neuauswertung für %s fehlgeschlagen", doc_id)
        finally:
            with self._lock:
                self._queued.pop(doc_id, None)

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
