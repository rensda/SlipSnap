-- Kategorie-IDs nie wiederverwenden (wie bei den Benutzern, Migration 11). Belege behalten die ID einer
-- gelöschten Kategorie in ihren verschlüsselten Angaben; ohne AUTOINCREMENT bekam die nächste neue
-- Kategorie dieselbe Nummer und damit still alle Belege der gelöschten.
CREATE TABLE categories_new (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color   TEXT NOT NULL DEFAULT '#8E8E93',
    sort    INTEGER NOT NULL DEFAULT 0
);
INSERT INTO categories_new(id, name, color, sort) SELECT id, name, color, sort FROM categories;
DROP TABLE categories;
ALTER TABLE categories_new RENAME TO categories;

-- Welche Nummern schon gelöschte Kategorien hatten, steht nur verschlüsselt in den Belegen: deshalb Abstand halten.
DELETE FROM sqlite_sequence WHERE name = 'categories';
INSERT INTO sqlite_sequence(name, seq) SELECT 'categories', COALESCE(MAX(id), 0) + 100 FROM categories;
