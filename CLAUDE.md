# Notes for changes

* **Keep the architecture diagram up to date:** If the architecture changes (new module, new service, new volume, new backup destination, different encryption, CI), adjust `docs/architektur.py` and run `python docs/architektur.py docs`. This generates `docs/architektur.drawio` and `docs/architektur.svg` (embedded in the README). Include both files in the same PR.
* **Version number:** Counts up by itself with every merge to `main` (`.github/version.sh`). Change the file `VERSION` only for a bigger step such as `3.0`, and only when Rene asks for it.
* **Two languages:** Write new texts of the app in German and pass them through `tr("…")` in `app/static/app.js` (`trName()` for built-in categories and types, `trMsg()` for messages from the server). Add the English text to `app/static/en.js`. `python -m pytest tests/test_i18n.py` lists every text that is missing.
