# Hinweise für Änderungen

* **Architekturbild aktuell halten:** Ändert sich die Architektur (neues Modul, neuer Dienst, neues Volume, neues Backup-Ziel, andere Verschlüsselung, CI), `docs/architektur.py` anpassen und `python docs/architektur.py docs` ausführen. Das erzeugt `docs/architektur.drawio` und `docs/architektur.svg` (im README eingebunden). Beide Dateien im selben PR mitliefern.
