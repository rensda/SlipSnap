-- Einstellungen (Werte mit einem aus dem Master-Schlüssel abgeleiteten Schlüssel verschlüsselt)
CREATE TABLE settings (
    key     TEXT PRIMARY KEY,
    value   BLOB NOT NULL
);
