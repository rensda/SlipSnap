-- Dateigeneration der Seiten: steigt, wenn ein Dokument einen neuen Belegschlüssel bekommt
-- (von „für alle“ auf „nur für mich“). Die Dateien heißen dann <Seite>.g<Generation>.bin.
ALTER TABLE documents ADD COLUMN file_gen INTEGER NOT NULL DEFAULT 0;
