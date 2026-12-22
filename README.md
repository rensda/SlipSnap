# SlipSnap

Belege und Dokumente mit dem Handy oder Dekstop Browser erfassen und verschlüsselt archivieren – ein „Paperless Office“ für die Familie, als einzelner Docker-Container auf Unraid. Keine Cloud, keine externen Dienste (außer optional eingeschalteten wie Cloud-Backup oder KI-Erkennung).

## Architektur

![SlipSnap-Architektur](docs/architektur.svg)

Bearbeitbar in [draw.io](https://app.diagrams.net): [`docs/architektur.drawio`](docs/architektur.drawio). Beide Dateien werden mit `python docs/architektur.py docs` aus `docs/architektur.py` erzeugt und bei jeder Architektur-Änderung mit aktualisiert.

## Stand

| Schritt | Inhalt | Status |
|---|---|---|
| 1 | Grundgerüst, Benutzer, Passkeys, Verschlüsselung, PWA, Erfassen | ✅ |
| 2 | OCR (RapidOCR + Tesseract, lokal), Händler/Datum/Betrag erkennen | ✅ |
| 3 | Kategorien, Schlagwörter, Jahr/Monat, Filter, Übersicht mit Summen | ✅ |
| 4 | PDF-Export, Druck, verschlüsseltes Backup (OneDrive, Google Drive, iCloud) | ✅ |

## Bedienung

* **Erfassen im Hintergrund:** Nach „Dokument sichern“ ist das Formular sofort frei für den nächsten Beleg. Solange ein Beleg unterwegs ist, steht er auf „Erfassen“ als „Wird gesichert…“. Kommt er nicht an, bleibt er mit „Nochmal versuchen“ und „Verwerfen“ stehen, und der Kamera-Knopf bekommt einen roten Punkt. Ist die Verbindung oder die Anmeldung wieder da, reicht SlipSnap ihn von selbst nach. Die App bis dahin nicht ganz beenden: Nicht gesicherte Fotos liegen nur im Arbeitsspeicher. „Abmelden“ fragt nach, solange Fotos, laufende Uploads oder geteilte Dateien noch nicht gesichert sind.
* **Schon gespeicherte Dateien:** Sind beim Sichern oder Teilen einzelne Dateien schon gespeichert (gleicher Datei-Hash), lässt SlipSnap nur diese weg und speichert die übrigen. Die App sagt das nach dem Sichern. In der Notiz stehen nur Dateien, die auch in einem Beleg „für alle“ stecken. Sind alle Dateien bekannt, öffnet sich das vorhandene Dokument.
* **Eingaben bleiben erhalten:** Fotos, „Nur für mich“, Titel, Datum, Art und Kategorie bleiben beim Wechsel der Ansicht und nach einer neuen Anmeldung stehen. Meldet sich am selben Gerät jemand anderer an, werden sie verworfen.
* **Dokument bearbeiten:** Schon während der Texterkennung möglich. Erkannte Werte füllen nur Felder, die niemand geändert hat. Wer bei einem Beleg in Fremdwährung schon den umgerechneten Betrag eingetragen hat, behält auch die Währung daneben. „Sichern“ speichert nur geänderte Felder, zwei Personen können also gleichzeitig verschiedene Felder bearbeiten (beim selben Feld gilt die letzte Eingabe).
* **Nicht erreichbar:** Ist der Server nicht erreichbar, sagt SlipSnap das und bietet „Nochmal versuchen“ an. Ist er wieder da, geht es von selbst weiter.
* **Hinweise für Administratoren:** Über der Belegliste steht, wenn das Zertifikat bald abläuft, zu lange kein Backup gelungen ist, Belege beschädigt sind, im Datenordner weniger als 2 GB frei sind, ein Postfach sich nicht abrufen lässt oder Rechnungsmails nicht übernommen wurden. Andere Benutzer sehen diese Hinweise nicht.

## Sicherheit

* **Datenbank:** SQLCipher (AES-256), Schlüssel aus dem Master-Schlüssel abgeleitet.
* **Dokumente:** Jede Datei und alle Metadaten sind mit einem eigenen Schlüssel pro Dokument verschlüsselt (AES-256-GCM).
* **„Nur für mich“:** Der Dokumentschlüssel ist mit dem persönlichen Schlüssel des Besitzers eingepackt. Dieser entsteht beim Anmelden aus dem Passkey (WebAuthn-PRF) und liegt nur im Arbeitsspeicher. Weder andere Benutzer noch Admins noch jemand mit Zugriff auf die Platte können diese Dokumente lesen.
* **„Für alle“:** Dokumentschlüssel mit dem Familienschlüssel eingepackt (aus dem Master-Schlüssel abgeleitet).
* **Wiederherstellungsschlüssel:** Jeder Benutzer erhält bei der Registrierung einen. Ohne ihn sind private Dokumente bei Verlust aller Passkeys nicht mehr lesbar.
* **Geräte ohne PRF-Unterstützung:** Dann wird beim Einrichten eine Passphrase festgelegt (Argon2id).
* Bilder werden beim Speichern von Metadaten (z. B. GPS) befreit und danach automatisch gedreht und zugeschnitten.
* **Ohne root:** Der Server gibt beim Start die root-Rechte ab und läuft als `99:100` (nobody:users, wie bei Unraid üblich). `/data` und `/keys` werden dafür beim Start diesem Benutzer zugeordnet. Andere IDs über `SLIPSNAP_UID`/`SLIPSNAP_GID`.
* **Uploads:** Bilder über 50 Megapixel werden abgelehnt (HEIC schon vor dem Dekodieren) (Schutz vor „Dekompressionsbomben“), PDF-Seiten werden für die Texterkennung auf max. 3600 Pixel begrenzt.
* **Prüfung bei jedem Build:** `pip-audit` (Python-Pakete) und Trivy (Betriebssystem-Pakete im Image); bei bekannten, behebbaren Lücken der Stufe HIGH/CRITICAL schlägt der Build fehl und es wird kein Image veröffentlicht.

## Installation auf Unraid

1. **DNS:** Einen Eintrag wie `belege.deinedomain.at` anlegen, der auf die **interne** IP des Unraid-Servers zeigt.
2. **Zertifikat:** `fullchain.pem` und `privkey.pem` des Wildcard-Zertifikats nach `/mnt/user/appdata/slipsnap/certs/` kopieren. Die Dateien müssen für den Container lesbar sein. Läuft das Zertifikat in weniger als 21 Tagen ab, sehen Administratoren einen Hinweis über der Belegliste, und beim Start steht eine Warnung im Log. Nach dem Austausch der Dateien den Container neu starten, erst dann wird das neue Zertifikat verwendet. (Mit `SLIPSNAP_TLS=off` ist der Reverse Proxy dafür zuständig, dann gibt es keinen Hinweis.)
3. **Template:** `unraid/slipsnap.xml` nach `/boot/config/plugins/dockerMan/templates-user/my-SlipSnap.xml` kopieren, dann in Unraid unter *Docker → Add Container* „SlipSnap“ wählen.
4. **Domain und Adresse** im Template eintragen, z. B. `belege.deinedomain.at` und `https://belege.deinedomain.at:8443`.
5. Container starten, Adresse am Handy öffnen und das Administrator-Konto mit Passkey anlegen.
6. **Wichtig:** `/mnt/user/appdata/slipsnap/keys/master.key` separat sichern (z. B. ausgedruckt oder im Passwort-Manager). Ohne diese Datei sind Datenbank und geteilte Dokumente nicht mehr lesbar.

### Schutz vor Schadsoftware

* **PDFs entschärfen** (immer aktiv): JavaScript, automatische Aktionen, Programmstarts, eingebettete Dateien und Multimedia werden beim Erfassen und Importieren entfernt. PDFs ohne solche Inhalte bleiben byte-gleich, digitale Signaturen bleiben gültig. Beschädigte oder passwortgeschützte PDFs werden abgelehnt.
* **Virenscan (optional):** In Unraid den Container `clamav/clamav:stable` installieren (Port 3310, braucht rund 1 GB RAM), dann in SlipSnap unter *Einstellungen → Virenscan* die IP des Unraid-Servers eintragen. Mit eigenen Schaltern pro Quelle (Erfassen in der App, Teilen vom iPhone, E-Mail-Import). Ist die Prüfung beim E-Mail-Import an und ClamAV nicht erreichbar, wird nichts abgeholt; die E-Mails bleiben ungelesen. „Alle Dokumente prüfen“ scannt den Bestand nachträglich, jeweils mit dem Schlüssel des angemeldeten Benutzers (private Dokumente anderer bleiben unlesbar).
* **Spam/Junk** im E-Mail-Import: nur PDFs, nur mit Prüfung beim E-Mail-Import, Schlagwort „Spam“.
* **Beilagen** im E-Mail-Import: AGB, Widerrufsbelehrung, Datenschutzhinweise u. ä. werden weggelassen (erkannt am Dateinamen oder an der Überschrift auf Seite 1, nie bei Rechnungsmerkmalen wie „Rechnungsnummer“). Was weggelassen wurde, steht in der Notiz des Dokuments; enthält eine Mail nur Beilagen, steht sie mit Grund unter „Nicht übernommen“. Pro Postfach abschaltbar.
* **Rechnung im Mailtext:** Mails ohne Anhang werden als PDF übernommen (Kopfzeilen Von/Datum/Betreff plus Mailtext), wenn der Text nach Rechnung aussieht. Direkt eingegangene Mails brauchen einen Betrag und ein eindeutiges Merkmal: Rechnungsnummer, Beleg oder Bestätigung im Betreff, Summe samt Kaufhinweis, Zahlung (z. B. PayPal, Buchungsbestätigung) oder Zahlungsaufforderung. Bei weitergeleiteten Mails genügt ein Betrag mit einem passenden Wort. Beim Umwandeln (WeasyPrint) wird nichts aus dem Internet geladen, nur in der Mail enthaltene Bilder. Ist der Virenscan für den E-Mail-Import an, wird vorher die ganze Mail geprüft und danach das erzeugte PDF. Pro Postfach abschaltbar; andere Mails stehen mit Grund unter „Nicht übernommen“.
* **Fotos aus der iPhone-Mail-App** (in den Text eingebettet) werden übernommen: JPEG ab 480 Pixel kürzerer Seite oder HEIC, nur aus schlichten Mails ohne anderen Anhang, nicht aus Newslettern, Shopmails, Mails mit Firmensignatur oder Spam-Ordnern.
* **Schon gespeicherte Anhänge** (gleicher Datei-Hash) werden einzeln weggelassen und in der Notiz genannt; sind alle bekannt, wird die Mail abgelehnt.
* **Fehlender Anhang:** Ging das PDF beim Weiterleiten verloren, steht das als Grund unter „Nicht übernommen“; dann die Original-Mail öffnen, bis das PDF angezeigt wird, und nochmals weiterleiten.
* **Ordnernamen mit Umlauten** sind möglich. Gelöschte oder verschobene Mails werden nicht weiter versucht und einmal mit Grund aufgelistet.
* **Container gehärtet:** Das Template startet mit schreibgeschütztem Dateisystem (`--read-only`, `/tmp` im RAM, max. 2 GB, belegt nur, was gerade gebraucht wird, z. B. für ZIP-Export und Texterkennung), ohne zusätzliche Rechte (`no-new-privileges`) und nur mit den Linux-Rechten, die für den Wechsel auf 99:100 nötig sind. Bei bestehenden Containern unter *Erweiterte Ansicht → Extra Parameters* eintragen:
  `--read-only --tmpfs /tmp:rw,nosuid,nodev,size=2g --security-opt no-new-privileges:true --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID --cap-add DAC_OVERRIDE --cap-add FOWNER`

Am Handy über „Zum Home-Bildschirm“ (iPhone: Teilen-Menü, Android: Chrome-Menü) wird SlipSnap wie eine App installiert.

### Privates Image (ghcr.io)

Das Image ist derzeit öffentlich und braucht keine Anmeldung. Wird es privat gestellt, einmalig auf Unraid im Terminal anmelden:

```sh
docker login ghcr.io -u rensda
# Passwort: GitHub-Token (classic) mit dem Recht "read:packages"
```

## Suche, Favoriten und Trends

* **Suche:** Ein Feld für Händler, Text, Zeitraum und Betrag, ganz ohne KI. Beispiele: `Spar Dezember über 50 €`, `Rechnungen 2026`, `letztes Monat`, `letzte 14 Tage`, `1.12. bis 24.12.`, `seit Oktober`, `heuer ab 1.000`, `zwischen 40 und 70 €`, `ca. 50 €`. Unter dem Suchfeld steht, was verstanden wurde.
* **Ohne Jahreszahl** gilt der zuletzt begonnene Zeitraum: „20.12.“ meint im Jänner den vergangenen Dezember. Nur ein einzelner Monatsname („Dezember“) sucht in allen Jahren.
* **Wörter:** Ab vier Buchstaben zählt ein Suchwort auch mitten in einem Wort („versicherung“ findet Haushaltsversicherung), kürzere nur am Anfang oder Ende. Kurze Ladennamen wie Spar, OBI oder dm zählen nur als ganzes Wort: „Spar“ findet auch EUROSPAR und INTERSPAR, aber nicht „gespart“. Umlaute, ß, Akzente und Apostroph dürfen fehlen. Mehrere Wörter müssen alle vorkommen.
* **Gutschriften** findest du unter dem gedruckten Betrag, das Minus ist egal.
* **Favoriten:** „Merken“ speichert die Suche und alle Filter, auch Händler und „Mitzählen“. Nur du siehst deine Favoriten.
* **Trends:** Im laufenden Jahr vergleichen die Prozentwerte mit demselben Zeitraum des Vorjahres. Verschiedene Schreibweisen eines Händlers zählen zusammen. Gutschriften ziehen die Balken unter die Nulllinie. Gibt es im Vergleichszeitraum nichts oder nur eine Gutschrift, steht kein Prozentwert da.

## Kategorien lernen

Neue Belege bekommen automatisch die Kategorie, die die Familie demselben Händler zuletzt von Hand gegeben hat. Einmal zuordnen genügt, auch über „Auswählen“ → „Kategorie“ für mehrere Belege. Ohne eigene Zuordnung gilt eine eingebaute Liste bekannter Ketten. Rechtsform und Land im Namen spielen keine Rolle („T-Mobile Austria GmbH“ = „T-Mobile“). Gelernt wird nur aus Belegen „für alle“, nie aus „Nur für mich“. Ältere Belege ohne Kategorie werden nicht nachträglich zugeordnet.

## Belege nicht mitzählen

Für Belege, die nur aufbewahrt werden (z. B. ausgelegtes Geld, das zurückkommt): Detailansicht → Schalter „In Summen und Statistiken mitzählen“ aus, oder in der Liste „Auswählen“ → „Mitzählen“ für mehrere auf einmal. Der Beleg bleibt gespeichert und durchsuchbar, sein Betrag fehlt aber in allen Summen, der Übersicht, den Trends und den häufigsten Produkten. Die Übersicht zeigt diese Belege gesammelt unter „Nicht mitgezählt“; im Filter heißt die Auswahl „Mitzählen“. Die Markierung liegt verschlüsselt bei den übrigen Angaben des Belegs.

## Export und Druck

* **PDF pro Dokument:** Detailansicht → „Als PDF sichern“ oder „Drucken“. Fotos kommen unverändert ins PDF, der schon erkannte Text liegt unsichtbar darüber (durchsuchbar, die Zeilen liegen aber nicht genau auf den gedruckten Wörtern). Besteht ein Dokument aus genau einem PDF, wird die Datei byte-gleich weitergegeben: Digitale Signaturen (z. B. Amtssignatur) und Formularfelder bleiben erhalten. Mehrere Dateien werden zu einem PDF zusammengefügt, dabei gehen Signaturen verloren.
* **Sammel-Export:** In der Liste „Als ZIP“ – exportiert alle gerade gefilterten Dokumente als PDFs plus `Übersicht.csv` (für Excel, Semikolon-getrennt).

## Backup

Einstellungen → Backup (nur Administratoren).

* **Verschlüsselung:** Jedes Backup ist mit einer eigenen Backup-Passphrase verschlüsselt (Argon2id + AES-256-GCM, in Blöcken authentifiziert). Ohne Passphrase ist ein Backup nicht lesbar.
* **Inhalt:** Datenbank, alle verschlüsselten Dateien samt Prüfsummen und der Master-Schlüssel. Dokumente „nur für mich“ bleiben auch im Backup zusätzlich mit dem persönlichen Schlüssel verschlüsselt; sie sind nach dem Wiederherstellen nur mit dem eigenen Passkey bzw. Wiederherstellungsschlüssel lesbar.
* **iCloud Drive:** Apple bietet keine Schnittstelle für Server. „Backup herunterladen“ am iPhone und in der Dateien-App unter iCloud Drive sichern. Zum Wiederherstellen die Datei wieder auswählen.
* **OneDrive / Google Drive:** Einmal einrichten (siehe unten), dann „Jetzt zu allen Zielen sichern“ oder nach Zeitplan.
* **Im Heimnetz (SMB, SFTP, NFS):** siehe „Backup ins Heimnetz“ unten.
* **Zeitplan und Aufbewahrung pro Ziel:** täglich, wöchentlich (Wochentag) oder monatlich (Tag 1–28) zu einer Uhrzeit; dazu, wie viele SlipSnap-Backups am Ziel bleiben. Ältere werden nach jedem Lauf gelöscht, andere Dateien nie. „Kopie im Datenordner“ (`/data/backups/auto`) hat einen eigenen Zeitplan. Ein früher eingestellter täglicher Zeitplan gilt weiter, bis er pro Ziel geändert wird.
* **Verpasste Backups:** War der Server zur eingestellten Zeit aus oder wurde er während des Backups neu gestartet, holt SlipSnap das Backup nach. Ist ein Ziel nicht erreichbar, versucht es SlipSnap viermal im Abstand von einer Stunde und danach einmal täglich, insgesamt höchstens zehnmal. Danach geht es beim nächsten Termin weiter.
* **Speicherplatz:** Für ein Backup muss im Datenordner so viel frei sein, wie Datenbank und Belege zusammen belegen, plus 1 GB. Wird es eng, löscht SlipSnap ältere Kopien im Datenordner, die neueste bleibt immer. Reicht der Platz trotzdem nicht, entsteht kein Backup, und die Backup-Seite zeigt, wie viel fehlt. Kopien auf anderen Zielen sind davon nicht betroffen.
* **Prüfung der Belege:** Bei jedem Backup prüft SlipSnap, ob die Datenbank heil ist und ob Belegdateien fehlen oder beschädigt sind. Betroffene Belege stehen auf der Backup-Seite, von privaten Belegen nur die Anzahl und der Besitzer. Solange ein Beleg beschädigt ist, bleiben bis zu drei ältere Backups, die ihn noch heil enthalten, zusätzlich zur eingestellten Anzahl erhalten. Das gilt auch nach dem Wiederherstellen: Das Ergebnis der Prüfung steckt im Backup, ein bekannter Schaden wird beim nächsten Backup wieder gemeldet. Vorschaubilder werden nicht geprüft.
* **Was tun bei einem beschädigten Beleg?** Den Beleg neu erfassen und den alten endgültig löschen, oder ein älteres Backup einspielen. Ein Backup ersetzt immer alle Daten, einzelne Belege lassen sich daraus nicht zurückholen.
* **Wiederherstellen:** Ersetzt alle Daten. Eine hochgeladene Backup-Datei darf bis zu 20 GB groß sein; im Datenordner muss dafür das Doppelte der Dateigröße frei sein. Ältere Backups lassen sich weiterhin einspielen, neue Backups aber nicht mit SlipSnap-Versionen vor Dezember 2026. Der alte Stand wird vorher nach `/data/backups/pre-restore-<Zeit>` verschoben, der alte Schlüssel nach `/keys/master.key.pre-restore-<Zeit>`. Auf einer frischen Installation gibt es auf dem Einrichtungsbildschirm „Stattdessen ein Backup wiederherstellen“.

Die Weiterleitungs-URI wird in der App angezeigt, z. B. `https://belege.example.com:8443/api/backup/oauth/callback`. Der Rückruf läuft über den Browser – der Server muss dafür nicht aus dem Internet erreichbar sein.

### OneDrive einrichten

1. [portal.azure.com](https://portal.azure.com) → „App-Registrierungen“ → „Neue Registrierung“.
2. Unterstützte Kontotypen: persönliche Microsoft-Konten (oder „Alle“).
3. Umleitungs-URI: Plattform **Web**, Adresse aus der App.
4. „Zertifikate & Geheimnisse“ → neuen geheimen Clientschlüssel erstellen (Wert kopieren, nicht die ID).
5. „API-Berechtigungen“: Microsoft Graph, delegiert: `Files.ReadWrite.AppFolder`, `User.Read`, `offline_access`.
6. Anwendungs-ID (Client-ID) und Geheimnis in SlipSnap eintragen → „Mit OneDrive verbinden“. Backups landen im Ordner *Apps/<App-Name>*. Der Clientschlüssel läuft ab (max. 24 Monate) und muss dann erneuert werden.

### Google Drive einrichten

1. [console.cloud.google.com](https://console.cloud.google.com) → Projekt anlegen → „Google Drive API“ aktivieren.
2. OAuth-Zustimmungsbildschirm: Typ „Extern“, Bereich `…/auth/drive.file` (nicht sensibel; SlipSnap sieht nur Dateien, die es selbst angelegt hat).
3. **Veröffentlichungsstatus auf „In Produktion“ setzen.** Im Status „Testen“ laufen die Zugriffe nach 7 Tagen ab.
4. „Anmeldedaten“ → OAuth-Client-ID, Typ **Webanwendung**, autorisierte Weiterleitungs-URI aus der App.
5. Client-ID und Clientschlüssel in SlipSnap eintragen → „Mit Google Drive verbinden“. Backups landen im Ordner *SlipSnap Backups*.


### Backup ins Heimnetz

* **SMB (Windows/NAS):** Server, Freigabe, optional Unterordner, Benutzer und Passwort. SMB 2/3 mit NTLM.
* **SFTP:** Server, Port, Benutzer und Passwort *oder* privater Schlüssel (Ed25519, ECDSA, RSA, ohne Passphrase). Der Host-Schlüssel wird beim ersten Verbinden gemerkt (TOFU) und in der App angezeigt; ändert er sich, bricht SlipSnap ab.
* **Ordner / NFS:** SlipSnap verbindet sich nicht selbst mit NFS (dafür bräuchte der Container Root-Rechte). Stattdessen in Unraid die NFS-Freigabe einbinden (Plugin *Unassigned Devices* → „Add Remote SMB/NFS Share“, ergibt z. B. `/mnt/remotes/NAS_backup`), im Container-Template „Add another Path“ mit Container-Pfad `/backup` und diesem Host-Pfad anlegen, und in SlipSnap `/backup` eintragen. Der Ordner muss für Benutzer 99:100 beschreibbar sein.

Nach dem Sichern der Einstellungen schreibt, liest und löscht SlipSnap eine Testdatei. Zugangsdaten liegen verschlüsselt in der Datenbank. Übertragen wird immer zuerst als `.part`-Datei, dann umbenannt.

## Texterkennung

* Nach dem Hochladen erkennt RapidOCR (PaddleOCR-Modelle über ONNX Runtime, im Image enthalten, läuft offline) im Hintergrund den Text. Fehlen danach Händler, Datum oder Betrag, ergänzt Tesseract (Deutsch + Englisch) mit mehreren Lesarten (mit/ohne Schattenausgleich); pro Feld zählt die Mehrheit. Beim Sichern wird ein Foto sofort verschlüsselt abgelegt; Drehen, Begradigen und Zuschneiden laufen danach im Hintergrund, vor der Texterkennung. Zugeschnitten wird nur so, dass kein erkannter Text wegfällt (auch nicht im Schatten). Wird der Server dazwischen neu gestartet, geht es weiter, sobald jemand die Liste öffnet, bei „Nur für mich“ der Besitzer. PDFs mit eingebettetem Text werden direkt gelesen, gescannte PDFs Seite für Seite erkannt. Als Händler gilt nie der Rechnungsempfänger: Zeilen unter „Rechnungsadresse/Lieferadresse“ und Namen von SlipSnap-Benutzern werden übersprungen; steht der Firmenname nur im Logo-Bild, wird die Firmenzeile mit Rechtsform (GmbH, KG, & Co. …) genommen, auch aus der Fußzeile.
* Aus dem Text werden Händler, Datum, Betrag, Währung, Dokumentart und Einzelposten vorgeschlagen. Leere Felder werden automatisch befüllt, eigene Eingaben bleiben unverändert; abweichende Vorschläge lassen sich in der Detailansicht übernehmen.
* **Betrag:** Es gilt, was tatsächlich zu zahlen ist (nach Anzahlung, Gutscheinkarte und Trinkgeld). Bei Skonto bleibt der volle Betrag stehen, außer er wurde schon gekürzt mit Karte bezahlt.
* **Fremdwährungen** (CHF, CZK, HUF, USD, GBP und andere) werden an der Summenzeile erkannt und nicht umgerechnet. Sie fehlen deshalb in den Euro-Summen. In der Detailansicht lassen sich Betrag und Währung ändern, z. B. auf den abgebuchten Euro-Betrag.
* **Gutschriften und Rückgaben** zählen negativ, wenn es sicher ist: Der Beleg heißt selbst „Gutschrift“, „Stornorechnung“ usw., oder das Minus steht direkt an der Summe und die Artikel, die Auszahlung oder ein „Storno“ bestätigen es. Im Zweifel bleibt der Betrag positiv, z. B. bei „Ihr Guthaben“ auf einer Jahresabrechnung oder meist auch beim Bildschirmfoto eines Umsatzes aus der Bank-App. Die ±-Taste neben dem Betrag dreht das Vorzeichen um.
* **Rechnungen aus dem Mailtext:** Händler ist der Absender der Mail. Hat jemand aus der Familie sie weitergeleitet, zählt der Inhalt.
* **Neuauswertung:** Wird die Erkennung mit einem Update besser, wertet SlipSnap gespeicherte Belege einmal aus dem schon erkannten Text neu aus. Selbst geänderte oder gelöschte Felder und Werte der KI bleiben, wie sie sind; gelöschte Werte füllt nur „Text neu“ wieder.
* Der erkannte Text ist wie alles andere mit dem Dokumentschlüssel verschlüsselt. Die Suche durchsucht auch diesen Text.
* Private Dokumente können nur erkannt werden, solange der Besitzer angemeldet ist (der Schlüssel liegt nur dann im Arbeitsspeicher).

### KI-Erkennung (optional)

Zusätzlich zu Tesseract kann SlipSnap das Belegbild an ein KI-Modell (Vision-LLM) eines kostenlosen Anbieters im EU-Raum schicken. Einschalten unter *Einstellungen → Verwaltung → KI-Erkennung* (nur Admins, standardmäßig aus). Es läuft kein zusätzlicher Container und kein lokales Modell.

* **Anbieter** (OpenAI-kompatible Chat-Completions-Schnittstelle, Reihenfolge einstellbar, je Anbieter mehrere Modelle als Rückfall):
  * *OVHcloud AI Endpoints*: ohne Konto und kostenlos, französischer Anbieter, laut OVH kein Training mit den Daten. Eine OVH-Seite nennt den Gratis-Modus „weltweit (nicht EU)“, der Verarbeitungsort ist also nicht eindeutig belegt. Limit 2 Anfragen pro Minute und Modell; bei Limit (HTTP 429) pausiert das Modell kurz und das nächste Modell bzw. der nächste Anbieter kommt dran. Voreingestellt: `Qwen2.5-VL-72B-Instruct`, `qwen3-vl-30b-a3b`. Die Modell-IDs sind änderbar, weil sich der Katalog ändert.
  * *Mistral AI* (Frankreich): API-Schlüssel nötig (gratis „Experiment“-Plan oder bezahlt). Das Modell wählst du aus der Liste, die Mistral für deinen Schlüssel liefert (Modelle mit Bildverständnis zuerst). Antwortet Mistral mit 402 (kein Guthaben bzw. Plan erlaubt es nicht), wird der Anbieter übersprungen und der Fehler in den Einstellungen angezeigt. Das Restguthaben gibt Mistral über die API nicht heraus (nur im Mistral Admin Panel unter Billing → Credits). SlipSnap zeigt stattdessen unter „Verbrauch“ die eigenen Anfragen und Tokens pro Monat und Modell. OCR-Modelle wie `mistral-ocr-latest` spricht SlipSnap über Mistrals eigenen OCR-Endpunkt (`/v1/ocr`) an: Text kommt als Markdown, die Felder über ein JSON-Schema (mehrere Seiten werden als PDF gesendet).
  * *Eigener Anbieter*: beliebige Adresse mit `/chat/completions`, Schlüssel optional.
* **Ablauf:** Im OCR-Auftrag laufen zuerst Tesseract, die Felderkennung und der RKSV-QR-Code wie bisher. Danach wird das Bild (auf 1600 px verkleinert, JPEG) gesendet; das Modell liefert Händler, Datum, Betrag, Währung, Art, Einzelposten und den vollständigen Text als JSON. Die Werte werden geprüft (Datum 1990 bis morgen, Art aus der Liste; ein negatives Vorzeichen nur, wenn der Text des Belegs es bestätigt). Rabatte bleiben als negative Einzelposten erhalten. Gültige KI-Werte haben Vorrang vor der lokalen Erkennung, der QR-Code der Registrierkasse bleibt für Datum und Betrag maßgeblich. Der KI-Text wird nach der Zeile `[KI-Erkennung]` an den erkannten Text angehängt, damit die Suche davon profitiert. In der Detailansicht steht dann „KI: Anbieter · Modell“.
* **Was gesendet wird:** jedes Format: Fotos direkt, PDFs (gescannt oder mit Textebene) als gerenderte Seiten, bis 4 Seiten. Das gilt beim Erfassen und bei jedem „Text neu“. „Nur für mich“-Belege werden nur gesendet, wenn „Auch „Nur für mich“-Belege senden“ eingeschaltet ist (standardmäßig aus).
* **Datenschutz:** Das Belegbild verlässt den Server und geht an den gewählten Anbieter; dessen Datenschutzbedingungen gelten. Schlüssel liegen verschlüsselt in der Datenbank und werden nie an den Browser zurückgegeben. Bilder, Antworten und Schlüssel werden nicht protokolliert. Gespeichert wird nur, welcher Anbieter und welches Modell erkannt hat.
* **Fehler:** Antwortet kein Anbieter (Limit, Zeitüberschreitung nach 60 s, Fehler), bleibt es beim Ergebnis der lokalen Erkennung. „Verbindung testen“ schickt ein kleines Testbild („TESTBON 12,34 EUR“) an jedes Modell und zeigt Ergebnis und Antwortzeit.

## Updates

* Jeder Push auf `main` wird getestet und als `ghcr.io/rensda/slipsnap:latest` veröffentlicht (zusätzlich `sha-…`). Ein Git-Tag `v1.2.3` erzeugt die Tags `1.2.3` und `1.2`.
* Auf Unraid unter *Docker* „Check for Updates“ → „Update“. Eine offene App lädt die neue Version nach der nächsten Anmeldung von selbst, sobald kein Beleg mehr offen ist.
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
