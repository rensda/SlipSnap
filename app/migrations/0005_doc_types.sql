-- Dokumentarten, gemeinsam für die Familie. Dokumente speichern den unveränderlichen
-- Schlüssel (key) in ihren verschlüsselten Metadaten; der Name darf sich ändern.
CREATE TABLE doc_types (
    id      INTEGER PRIMARY KEY,
    key     TEXT NOT NULL UNIQUE,
    name    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    sort    INTEGER NOT NULL DEFAULT 0
);
INSERT INTO doc_types(key, name, sort) VALUES
  ('Kassenbon',    'Kassenbon',    1),
  ('Rechnung',     'Rechnung',     2),
  ('Vertrag',      'Vertrag',      3),
  ('Versicherung', 'Versicherung', 4),
  ('Behörde',      'Behörde',      5),
  ('Bank',         'Bank',         6),
  ('Garantie',     'Garantie',     7),
  ('Gesundheit',   'Gesundheit',   8),
  ('Urkunde',      'Urkunde',      9),
  ('Sonstiges',    'Sonstiges',    99);
