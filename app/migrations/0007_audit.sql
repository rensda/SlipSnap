-- Protokoll für Admins: wer hat wann welches Dokument erfasst, geändert oder gelöscht.
-- Bewusst ohne Inhalte: kein Titel, kein Betrag, kein Text. Bei privaten Dokumenten
-- werden auch die geänderten Felder nicht gespeichert.
CREATE TABLE audit_log (
    id          INTEGER PRIMARY KEY,
    at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    user_id     INTEGER,                    -- NULL = System (z. B. E-Mail-Import, Papierkorb)
    user_name   TEXT,                       -- bleibt lesbar, auch wenn der Benutzer gelöscht wird
    action      TEXT NOT NULL,
    doc_id      TEXT,
    visibility  TEXT,
    owner_id    INTEGER,
    detail      TEXT                        -- JSON, nur Feldnamen / Quelle / Anzahl
);
CREATE INDEX audit_log_at ON audit_log(at);
