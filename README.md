# SlipSnap

Belege und Dokumente mit dem Handy erfassen und verschlüsselt archivieren – ein „Paperless Office“ für die Familie, als einzelner Docker-Container auf Unraid. Keine Cloud, keine externen Dienste.

## Stand

| Schritt | Inhalt | Status |
|---|---|---|
| 1 | Grundgerüst, Benutzer, Passkeys, Verschlüsselung, PWA, Erfassen | ✅ |
| 2 | OCR (Tesseract, lokal), Händler/Datum/Betrag erkennen | ✅ |
| 3 | Kategorien, Schlagwörter, Jahr/Monat, Filter, Übersicht mit Summen | ✅ |
| 4 | PDF-Export, Druck, verschlüsseltes Backup (OneDrive, Google Drive, iCloud) | geplant |

## Sicherheit

* **Datenbank:** SQLCipher (AES-256), Schlüssel aus dem Master-Schlüssel abgeleitet.
* **Dokumente:** Jede Datei und alle Metadaten sind mit einem eigenen Schlüssel pro Dokument verschlüsselt (AES-256-GCM).
* **„Nur für mich“:** Der Dokumentschlüssel ist mit dem persönlichen Schlüssel des Besitzers eingepackt. Dieser entsteht beim Anmelden aus dem Passkey (WebAuthn-PRF) und liegt nur im Arbeitsspeicher. Weder andere Benutzer noch Admins noch jemand mit Zugriff auf die Platte können diese Dokumente lesen.
* **„Für alle“:** Dokumentschlüssel mit dem Familienschlüssel eingepackt (aus dem Master-Schlüssel abgeleitet).
* **Wiederherstellungsschlüssel:** Jeder Benutzer erhält bei der Registrierung einen. Ohne ihn sind private Dokumente bei Verlust aller Passkeys nicht mehr lesbar.
* **Geräte ohne PRF-Unterstützung:** Dann wird beim Einrichten eine Passphrase festgelegt (Argon2id).
* Bilder werden beim Speichern gedreht und von Metadaten (z. B. GPS) befreit.

## Installation auf Unraid

1. **DNS:** Einen Eintrag wie `belege.deinedomain.at` anlegen, der auf die **interne** IP des Unraid-Servers zeigt.
2. **Zertifikat:** `fullchain.pem` und `privkey.pem` des Wildcard-Zertifikats nach `/mnt/user/appdata/slipsnap/certs/` kopieren. Die Dateien müssen für den Container lesbar sein.
3. **Template:** `unraid/slipsnap.xml` nach `/boot/config/plugins/dockerMan/templates-user/my-SlipSnap.xml` kopieren, dann in Unraid unter *Docker → Add Container* „SlipSnap“ wählen.
4. **Domain und Adresse** im Template eintragen, z. B. `belege.deinedomain.at` und `https://belege.deinedomain.at:8443`.
5. Container starten, Adresse am Handy öffnen und das Administrator-Konto mit Passkey anlegen.
6. **Wichtig:** `/mnt/user/appdata/slipsnap/keys/master.key` separat sichern (z. B. ausgedruckt oder im Passwort-Manager). Ohne diese Datei sind Datenbank und geteilte Dokumente nicht mehr lesbar.

Am Handy über „Zum Home-Bildschirm“ (iPhone: Teilen-Menü, Android: Chrome-Menü) wird SlipSnap wie eine App installiert.

### Privates Image (ghcr.io)

Das Image ist derzeit öffentlich und braucht keine Anmeldung. Wird es privat gestellt, einmalig auf Unraid im Terminal anmelden:

```sh
docker login ghcr.io -u rensda
# Passwort: GitHub-Token (classic) mit dem Recht "read:packages"
```

## Texterkennung

* Nach dem Hochladen erkennt Tesseract (Deutsch + Englisch) im Hintergrund den Text. PDFs mit eingebettetem Text werden direkt gelesen, gescannte PDFs Seite für Seite erkannt.
* Aus dem Text werden Händler, Datum, Betrag und Dokumentart vorgeschlagen. Leere Felder werden automatisch befüllt, eigene Eingaben bleiben unverändert; abweichende Vorschläge lassen sich in der Detailansicht übernehmen.
* Der erkannte Text ist wie alles andere mit dem Dokumentschlüssel verschlüsselt. Die Suche durchsucht auch diesen Text.
* Private Dokumente können nur erkannt werden, solange der Besitzer angemeldet ist (der Schlüssel liegt nur dann im Arbeitsspeicher).

## Updates

* Jeder Push auf `main` wird getestet und als `ghcr.io/rensda/slipsnap:latest` veröffentlicht (zusätzlich `sha-…`). Ein Git-Tag `v1.2.3` erzeugt die Tags `1.2.3` und `1.2`.
* Auf Unraid unter *Docker* „Check for Updates“ → „Update“.
* Datenbank-Änderungen laufen beim Start automatisch. Vorher wird eine Kopie unter `/data/backups/pre-migration-…` angelegt.
* Wer eine bestimmte Version festhalten will, trägt im Template statt `latest` z. B. `1.2` ein.

## Entwicklung

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
```

Lokal starten (selbstsigniertes Zertifikat, Passkeys funktionieren mit `localhost`):

```sh
SLIPSNAP_DATA_DIR=./data SLIPSNAP_MASTER_KEY_FILE=./keys/master.key \
SLIPSNAP_TLS_CERT=./certs/fullchain.pem SLIPSNAP_TLS_KEY=./certs/privkey.pem \
SLIPSNAP_RP_ID=localhost SLIPSNAP_ORIGIN=https://localhost:8443 python -m app.server
```

Neue Datenbank-Änderungen kommen als `app/migrations/000N_name.sql` dazu.

### Konfiguration

| Variable | Standard | Bedeutung |
|---|---|---|
| `SLIPSNAP_RP_ID` | `localhost` | Hostname für Passkeys |
| `SLIPSNAP_ORIGIN` | `https://localhost:8443` | Adresse genau wie im Browser |
| `SLIPSNAP_DATA_DIR` | `/data` | Datenbank und Dateien |
| `SLIPSNAP_MASTER_KEY_FILE` | `/keys/master.key` | Master-Schlüssel (wird beim ersten Start erzeugt) |
| `SLIPSNAP_TLS` | `on` | `off`, wenn ein Reverse Proxy HTTPS macht |
| `SLIPSNAP_TLS_CERT` / `SLIPSNAP_TLS_KEY` | `/certs/fullchain.pem` / `/certs/privkey.pem` | Zertifikat |
| `SLIPSNAP_PORT` | `8443` | Port im Container |
| `SLIPSNAP_MAX_UPLOAD_MB` | `25` | Maximale Dateigröße |
| `SLIPSNAP_SESSION_DAYS` | `30` | Dauer einer Anmeldung |

Hinweis: Sitzungen liegen nur im Arbeitsspeicher. Nach einem Container-Update meldet man sich einmal neu mit dem Passkey an.
