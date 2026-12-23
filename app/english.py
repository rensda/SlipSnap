"""Englische Namen der mitgelieferten Kategorien und Arten. Sie stehen in static/en.js, damit App und Server dieselben verwenden."""
from __future__ import annotations

import json
from pathlib import Path

_JS = (Path(__file__).parent / "static" / "en.js").read_text(encoding="utf-8")
NAMES: dict[str, str] = json.loads(_JS.split("const EN = ", 1)[1].rstrip().rstrip(";"))["names"]


# Wonach man sonst noch sucht
ALSO = {"Rechnung": "bills", "Behörde": "letters", "Versicherung": "insurances", "Lebensmittel": "grocery food", "Kleidung": "clothes",
        "Drogerie": "drugstore", "Wohnen": "house", "Steuer & Behörden": "taxes", "Auto & Mobilität": "cars",
        "Pfandbon": "deposits slips bottles refunds"}


def name(text: str | None, lang: str = "en") -> str:
    """Name in der Sprache der App; selbst angelegte Kategorien und Arten bleiben, wie sie sind."""
    return (NAMES.get(text, text) if lang == "en" else text) or ""


def search_words(text: str | None) -> str:
    return f"{name(text)} {ALSO.get(text, '')}"
