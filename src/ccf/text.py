"""Texto en minúsculas y sin tildes, para comparar."""
import unicodedata


def fold(text: object) -> str:
    text = unicodedata.normalize("NFD", str(text or "").lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn")
