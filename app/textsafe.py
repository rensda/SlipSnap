"""Texte aus Mails, Dateien und Anfragen so säubern, dass sie sich immer als UTF-8 speichern und ausliefern lassen."""
from __future__ import annotations


def clean(text: str) -> str:
    """Ersetzt einzelne Surrogate (z. B. aus kaputten Mail-Kopfzeilen) durch „?“ – JSON-Antworten scheitern sonst daran."""
    return text.encode("utf-8", "replace").decode("utf-8")
