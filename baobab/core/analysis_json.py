"""Lecture robuste de la fiche JSON renvoyée par l'IA pour une analyse juridique.

Malgré la consigne « JSON seul, sans ``` », le modèle entoure parfois sa réponse
d'un bloc de code Markdown ou d'une phrase d'introduction. Sans nettoyage, la
fiche n'est pas reconnue et l'utilisateur voit le JSON brut.
"""

from __future__ import annotations

import json
import re

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?(.*?)\n?\s*```\s*$", re.S)


def _strip_fences(text: str) -> str:
    match = _FENCE_RE.match(text)
    if match:
        return match.group(1).strip()
    # Bloc ouvert mais jamais fermé (réponse tronquée).
    if text.lstrip().startswith("```"):
        first_newline = text.find("\n")
        return text[first_newline + 1:].strip() if first_newline != -1 else ""
    return text


def _repair_truncated(text: str) -> str:
    """Ferme les structures restées ouvertes quand la réponse a été coupée."""
    lines = text.rsplit("\n", 1)
    if len(lines) == 2 and not lines[1].strip().endswith(("}", "]", '"', ",")):
        text = lines[0].rstrip().rstrip(",")
    text = text.rstrip().rstrip(",")
    opens = text.count("{") - text.count("}")
    arr_opens = text.count("[") - text.count("]")
    return text + "]" * max(0, arr_opens) + "}" * max(0, opens)


def parse_analysis_json(raw: str | None) -> dict | None:
    """Renvoie la fiche (dict) contenue dans la réponse de l'IA, ou None."""
    if not raw or not raw.strip():
        return None
    text = _strip_fences(raw.strip())

    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1:
        candidates.append(text[start:end + 1] if end > start else text[start:])

    for candidate in candidates:
        for attempt in (candidate, _repair_truncated(candidate)):
            try:
                value = json.loads(attempt)
            except (ValueError, TypeError):
                continue
            if isinstance(value, dict):
                return value
    return None
