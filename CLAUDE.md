# Notes for changes

* **Keep the architecture diagram up to date:** If the architecture changes (new module, new service, new volume, new backup destination, different encryption, CI), adjust `docs/architektur.py` and run `python docs/architektur.py docs`. This generates `docs/architektur.drawio` and `docs/architektur.svg` (embedded in the README). Include both files in the same PR.
