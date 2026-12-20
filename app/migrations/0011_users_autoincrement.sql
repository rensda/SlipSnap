-- Benutzer-IDs nie wiederverwenden. Ohne AUTOINCREMENT vergibt SQLite nach dem Löschen des
-- Benutzers mit der höchsten ID dieselbe Nummer neu – alte Protokolleinträge, Papierkorb-Einträge
-- („gelöscht von“) und Mail-Konten zeigten dann auf den neuen Benutzer.
-- Läuft mit ausgeschalteten Fremdschlüsseln (siehe Database.migrate), sonst würde DROP TABLE
-- die abhängigen Tabellen per ON DELETE CASCADE leeren.
CREATE TABLE users_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name    TEXT NOT NULL,
    is_admin        INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'invited',  -- invited | active | disabled
    webauthn_handle BLOB NOT NULL UNIQUE,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
INSERT INTO users_new(id, username, display_name, is_admin, status, webauthn_handle, created_at)
    SELECT id, username, display_name, is_admin, status, webauthn_handle, created_at FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;

-- Zähler auf die höchste jemals benutzte ID setzen, auch von bereits gelöschten Benutzern,
-- soweit sie im Protokoll oder im Papierkorb noch vorkommen.
DELETE FROM sqlite_sequence WHERE name = 'users';
INSERT INTO sqlite_sequence(name, seq) SELECT 'users', COALESCE(MAX(m), 0) FROM (
    SELECT MAX(id) AS m FROM users
    UNION ALL SELECT MAX(user_id) FROM audit_log
    UNION ALL SELECT MAX(owner_id) FROM audit_log
    UNION ALL SELECT MAX(deleted_by) FROM documents
);
