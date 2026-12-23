-- Art „Pfandbon“ (Bon des Leergutautomaten): Geld zurück, der Betrag zählt immer als Minus.
-- Eigene Tabelle statt einer Spalte in doc_types: Die Schlüssel stehen verschlüsselt in den Dokumenten und gelten
-- auch noch, wenn jemand die Art löscht. renamed = 1: gewöhnliche Art, die nur durch Umbenennen so heißt.
CREATE TABLE deposit_types (
    key     TEXT PRIMARY KEY,
    renamed INTEGER NOT NULL DEFAULT 0
);
-- Wer die Art schon selbst angelegt hat, behält sie samt ihren Dokumenten. Sonst kommt sie neu dazu.
INSERT INTO deposit_types(key) SELECT key FROM doc_types WHERE name IN ('Pfandbon', 'Pfandbons', 'Leergutbon', 'Leergutbons');
INSERT INTO doc_types(key, name, sort) SELECT 'Pfandbon', 'Pfandbon', 1 WHERE NOT EXISTS (SELECT 1 FROM deposit_types);
INSERT OR IGNORE INTO deposit_types(key) VALUES ('Pfandbon');
