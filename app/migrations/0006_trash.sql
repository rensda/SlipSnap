-- Papierkorb: gelöschte Dokumente bleiben 30 Tage wiederherstellbar.
ALTER TABLE documents ADD COLUMN deleted_at TEXT;
ALTER TABLE documents ADD COLUMN deleted_by INTEGER;
CREATE INDEX documents_deleted ON documents(deleted_at);
