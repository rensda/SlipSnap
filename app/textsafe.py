"""Texte aus Mails, Dateien und Anfragen so säubern, dass sie sich immer als UTF-8 speichern und ausliefern lassen."""
from __future__ import annotations


def clean(text: str) -> str:
    """Ersetzt einzelne Surrogate (z. B. aus kaputten Mail-Kopfzeilen) durch „?“ – JSON-Antworten scheitern sonst daran."""
    return text.encode("utf-8", "replace").decode("utf-8")


def clean_all(value):
    """Wie clean, für alle Texte in verschachtelten Listen und Wörterbüchern."""
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return [clean_all(v) for v in value]
    if isinstance(value, dict):
        return {k: clean_all(v) for k, v in value.items()}
    return value
