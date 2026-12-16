-- Gespeicherte Suchen/Filter („Favoriten“) pro Benutzer. Name und Filter sind mit dem
-- Benutzerschlüssel verschlüsselt – nur der Benutzer selbst kann sie lesen.
CREATE TABLE saved_filters (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    data        BLOB NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX saved_filters_user ON saved_filters(user_id);
