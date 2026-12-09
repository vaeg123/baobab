"""Recherche textuelle tolérante aux accents et aux défauts de numérisation.

Une partie du corpus (notamment les Actes uniformes OHADA numérisés) a perdu
ses accents et contient un mot par ligne : « assemblee\\ngenerale ». Sans
normalisation, une recherche « assemblée générale » ne trouve rien.

``norm_text`` normalise côté Python (accents retirés, minuscules, espaces
réduits) ; ``accent_regex`` produit l'expression régulière PostgreSQL
équivalente, appliquée au texte brut : pas de colonne ni d'extension à ajouter
à la base, et un coût bien inférieur à une normalisation SQL ligne par ligne.
"""

from __future__ import annotations

import re
import unicodedata

_ACCENT_CLASSES = {
    "a": "aàáâãäåAÀÁÂÃÄÅ",
    "c": "cçCÇ",
    "e": "eèéêëEÈÉÊË",
    "i": "iìíîïIÌÍÎÏ",
    "n": "nñNÑ",
    "o": "oòóôõöOÒÓÔÕÖ",
    "u": "uùúûüUÙÚÛÜ",
    "y": "yýÿYÝ",
}

# Mots trop fréquents pour aider à trouver un texte (après normalisation).
STOPWORDS = frozenset("""
a au aux avec ce ces cet cette dans de des du elle en entre est et etre il ils
je la le les leur leurs lui mais me meme mes moi mon ne ni nos notre nous on ou
par pas pour qu que quel quelle quelles quels qui sa sans se ses si son sont sur
ta te tes toi ton tu un une vos votre vous y quoi dont comment combien quand
peut peuvent doit doivent faut faire fait ainsi alors aussi autre autres avant
apres tout tous toute toutes tres plus moins bien cas lorsque selon sous chez
ont avoir ete sera seront serait etait aurait cela celui celle ceux elles
droit loi article articles question regle regles juridique juridiques ohada
risque risques quoi quels est-ce
""".split())


def norm_text(value: str | None) -> str:
    """Normalise un texte : accents retirés, minuscules, espaces réduits."""
    if not value:
        return ""
    value = value.replace("’", "'")
    decomposed = unicodedata.normalize("NFKD", value)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def accent_regex(value: str) -> str:
    """Expression régulière PostgreSQL (à utiliser avec ``~*``) qui retrouve
    ``value`` avec ou sans accents, quels que soient les espaces ou sauts de
    ligne entre les mots et après une apostrophe. Les caractères spéciaux
    saisis par l'utilisateur sont neutralisés."""
    parts: list[str] = []
    for char in norm_text(value):
        if char in _ACCENT_CLASSES:
            parts.append(f"[{_ACCENT_CLASSES[char]}]")
        elif char == " ":
            parts.append(r"\s+")
        elif char == "'":
            parts.append(r"['’]\s*")
        elif char.isalnum():
            parts.append(char)
        else:
            parts.append(re.escape(char))
    return "".join(parts)


def keywords(question: str, limit: int = 8) -> list[str]:
    """Mots significatifs de la question, normalisés, sans doublon."""
    words = re.findall(r"[a-z0-9]+", norm_text(question))
    result: list[str] = []
    for word in words:
        if len(word) < 4 or word in STOPWORDS or word.isdigit():
            continue
        if word not in result:
            result.append(word)
    return result[:limit]


def stems(question: str, limit: int = 8, size: int = 7) -> list[str]:
    """Racines approximatives (début des mots) pour couvrir les variantes :
    « convoque » / « convocation », « annuelle » / « annuel »."""
    result: list[str] = []
    for word in keywords(question, limit=limit):
        stem = word[:size] if len(word) > size else word
        if len(stem) > 5 and stem.endswith(("es", "s")):
            stem = stem.rstrip("s")
        if stem not in result:
            result.append(stem)
    return result


def query_terms(question: str, limit: int = 10) -> list[str]:
    """Mots significatifs avec leurs accents d'origine (pour le plein texte
    PostgreSQL, dont la racinisation française tient compte des accents)."""
    result: list[str] = []
    for token in re.findall(r"\w+", (question or "").replace("’", "'").lower()):
        plain = norm_text(token)
        if len(plain) < 4 or plain in STOPWORDS or plain.isdigit():
            continue
        if token not in result:
            result.append(token)
    return result[:limit]
