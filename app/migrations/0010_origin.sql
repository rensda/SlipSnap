-- Herkunft eines Dokuments: wie es ins System kam (für das Symbol in der Liste).
-- camera = in der App fotografiert, photo = Bild aus Galerie/Dateien, pdf = PDF hochgeladen,
-- share = über das Teilen-Menü bzw. den iPhone-Kurzbefehl, mail = E-Mail-Import.
-- NULL = vor dieser Änderung erfasst und nicht mehr feststellbar.
ALTER TABLE documents ADD COLUMN origin TEXT;

-- Bestand: Quelle steht im Protokoll (nur Erfassungen seit Einführung des Protokolls).
UPDATE documents SET origin = 'mail' WHERE id IN (
    SELECT doc_id FROM audit_log WHERE action = 'create' AND detail LIKE '%"source": "mail"%');
UPDATE documents SET origin = 'share' WHERE id IN (
    SELECT doc_id FROM audit_log WHERE action = 'create' AND detail LIKE '%"source": "share"%');
-- Ältere Dokumente ohne Protokolleintrag: Anzeige leitet E-Mail bzw. PDF aus Notiz und Dateityp ab.
