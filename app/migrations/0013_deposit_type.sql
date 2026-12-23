-- Art „Pfandbon“ (Bon des Leergutautomaten). deposit = 1: Geld zurück, der Betrag zählt immer als Minus.
-- Wer die Art schon selbst angelegt hat, behält sie samt ihren Dokumenten: Der Name darf nur einmal vorkommen,
-- und der Schlüssel steht verschlüsselt in den Dokumenten.
ALTER TABLE doc_types ADD COLUMN deposit INTEGER NOT NULL DEFAULT 0;
UPDATE doc_types SET deposit = 1 WHERE name IN ('Pfandbon', 'Pfandbons', 'Leergutbon', 'Leergutbons') AND key LIKE 't-%';
INSERT INTO doc_types(key, name, sort, deposit)
  SELECT 'Pfandbon', 'Pfandbon', 1, 1 WHERE NOT EXISTS (SELECT 1 FROM doc_types WHERE deposit = 1);
