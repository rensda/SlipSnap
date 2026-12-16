ALTER TABLE documents ADD COLUMN ocr_status TEXT NOT NULL DEFAULT 'pending';  -- pending | done | failed
ALTER TABLE documents ADD COLUMN ocr_text BLOB;                               -- verschlüsselter Text
