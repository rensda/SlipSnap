#!/bin/sh
# Versionsnummer des Standes: Die Datei VERSION gibt den Start vor (z. B. 2.0), jeder weitere Merge auf main zählt
# die hintere Zahl um eins hoch. Für einen großen Sprung VERSION auf 3.0 setzen, dann zählt es von dort weiter.
set -eu
if [ "$(git rev-parse --is-shallow-repository)" != false ]; then
  echo "Für die Versionsnummer braucht es die ganze Git-Historie (fetch-depth: 0)" >&2; exit 1
fi
start=$(git show HEAD:VERSION)
if ! printf '%s\n' "$start" | grep -qxE '(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'; then
  echo "VERSION muss eine Nummer wie 2.0 enthalten" >&2; exit 1
fi
since=$(git log -1 --first-parent --format=%H -- VERSION)
echo "${start%.*}.$((${start#*.} + $(git rev-list --count --first-parent "$since..HEAD")))"
