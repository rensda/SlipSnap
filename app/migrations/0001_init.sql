CREATE TABLE users (
    id              INTEGER PRIMARY KEY,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name    TEXT NOT NULL,
    is_admin        INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'invited',  -- invited | active | disabled
    webauthn_handle BLOB NOT NULL UNIQUE,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE invites (
    token_hash  BLOB PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at  TEXT NOT NULL
);

CREATE TABLE credentials (
    id              BLOB PRIMARY KEY,           -- WebAuthn credential id
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    public_key      BLOB NOT NULL,
    sign_count      INTEGER NOT NULL DEFAULT 0,
    transports      TEXT,
    name            TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    last_used_at    TEXT
);

-- Der Benutzerschlüssel, eingepackt auf verschiedene Arten.
CREATE TABLE key_wraps (
    id              INTEGER PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,              -- prf | passphrase | recovery
    credential_id   BLOB REFERENCES credentials(id) ON DELETE CASCADE,
    salt            BLOB NOT NULL,
    wrapped         BLOB NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX key_wraps_user ON key_wraps(user_id);

CREATE TABLE documents (
    id              TEXT PRIMARY KEY,           -- zufällige ID
    owner_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    visibility      TEXT NOT NULL CHECK (visibility IN ('private','shared')),
    wrapped_key     BLOB NOT NULL,              -- Belegschlüssel, eingepackt
    meta            BLOB NOT NULL,              -- verschlüsseltes JSON
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX documents_owner ON documents(owner_id);

CREATE TABLE document_pages (
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no         INTEGER NOT NULL,
    mime            TEXT NOT NULL,
    size            INTEGER NOT NULL,
    has_thumb       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (document_id, page_no)
);
