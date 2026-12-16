CREATE TABLE categories (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color   TEXT NOT NULL DEFAULT '#8E8E93',
    sort    INTEGER NOT NULL DEFAULT 0
);
INSERT INTO categories(name, color, sort) VALUES
  ('Lebensmittel',       '#34C759', 1),
  ('Drogerie',           '#FF2D55', 2),
  ('Haushalt',           '#FF9500', 3),
  ('Wohnen',             '#A2845E', 4),
  ('Kleidung',           '#AF52DE', 5),
  ('Elektronik',         '#5856D6', 6),
  ('Auto & Mobilität',   '#007AFF', 7),
  ('Gesundheit',         '#FF3B30', 8),
  ('Freizeit & Essen',   '#FFCC00', 9),
  ('Versicherung',       '#30B0C7', 10),
  ('Steuer & Behörden',  '#636366', 11),
  ('Energie & Telefon',  '#32ADE6', 12),
  ('Sonstiges',          '#8E8E93', 99);
