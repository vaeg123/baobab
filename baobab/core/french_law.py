"""Droit français : repérage des articles cités et mise en forme des sources officielles.

Les textes viennent de Légifrance (API PISTE de la DILA) et les décisions de
Judilibre (Cour de cassation), réutilisables sous Licence Ouverte avec mention
de la source. Ce module ne fait aucun appel réseau : il prépare les demandes et
met en forme les réponses, ce qui le rend testable sans identifiants PISTE.
"""

from __future__ import annotations

import html
import re
import json
from datetime import UTC, date, datetime

# Identifiants Légifrance (LEGITEXT) des codes en vigueur : les 8 premiers vérifiés sur
# l'API le 2026-12-09, les autres relevés dans les résultats de recherche Légifrance le
# 2026-12-15 (titre officiel et identifiant du texte).
FRENCH_CODES: dict[str, dict[str, str]] = {
    "travail": {"id": "LEGITEXT000006072050", "titre": "Code du travail"},
    "commerce": {"id": "LEGITEXT000005634379", "titre": "Code de commerce"},
    "civil": {"id": "LEGITEXT000006070721", "titre": "Code civil"},
    "procedure_civile": {"id": "LEGITEXT000006070716", "titre": "Code de procédure civile"},
    "penal": {"id": "LEGITEXT000006070719", "titre": "Code pénal"},
    "consommation": {"id": "LEGITEXT000006069565", "titre": "Code de la consommation"},
    "monetaire_financier": {"id": "LEGITEXT000006072026", "titre": "Code monétaire et financier"},
    "securite_sociale": {"id": "LEGITEXT000006073189", "titre": "Code de la sécurité sociale"},
    "procedure_penale": {"id": "LEGITEXT000006071154", "titre": "Code de procédure pénale"},
    "impots": {"id": "LEGITEXT000006069577", "titre": "Code général des impôts"},
    "procedures_fiscales": {"id": "LEGITEXT000006069583", "titre": "Livre des procédures fiscales"},
    "impositions_biens_services": {"id": "LEGITEXT000044595989", "titre": "Code des impositions sur les biens et services"},
    "assurances": {"id": "LEGITEXT000006073984", "titre": "Code des assurances"},
    "mutualite": {"id": "LEGITEXT000006074067", "titre": "Code de la mutualité"},
    "urbanisme": {"id": "LEGITEXT000006074075", "titre": "Code de l'urbanisme"},
    "construction": {"id": "LEGITEXT000006074096", "titre": "Code de la construction et de l'habitation"},
    "sante_publique": {"id": "LEGITEXT000006072665", "titre": "Code de la santé publique"},
    "action_sociale": {"id": "LEGITEXT000006074069", "titre": "Code de l'action sociale et des familles"},
    "environnement": {"id": "LEGITEXT000006074220", "titre": "Code de l'environnement"},
    "rural": {"id": "LEGITEXT000022197698", "titre": "Code rural et de la pêche maritime"},
    "forestier": {"id": "LEGITEXT000025244092", "titre": "Code forestier (nouveau)"},
    "energie": {"id": "LEGITEXT000023983208", "titre": "Code de l'énergie"},
    "minier": {"id": "LEGITEXT000023501962", "titre": "Code minier (nouveau)"},
    "propriete_intellectuelle": {"id": "LEGITEXT000006069414", "titre": "Code de la propriété intellectuelle"},
    "justice_administrative": {"id": "LEGITEXT000006070933", "titre": "Code de justice administrative"},
    "relations_public_administration": {"id": "LEGITEXT000031366350", "titre": "Code des relations entre le public et l'administration"},
    "collectivites": {"id": "LEGITEXT000006070633", "titre": "Code général des collectivités territoriales"},
    "commande_publique": {"id": "LEGITEXT000037701019", "titre": "Code de la commande publique"},
    "propriete_personnes_publiques": {"id": "LEGITEXT000006070299", "titre": "Code général de la propriété des personnes publiques"},
    "fonction_publique": {"id": "LEGITEXT000044416551", "titre": "Code général de la fonction publique"},
    "expropriation": {"id": "LEGITEXT000006074224", "titre": "Code de l'expropriation pour cause d'utilité publique"},
    "organisation_judiciaire": {"id": "LEGITEXT000006071164", "titre": "Code de l'organisation judiciaire"},
    "procedures_civiles_execution": {"id": "LEGITEXT000025024948", "titre": "Code des procédures civiles d'exécution"},
    "juridictions_financieres": {"id": "LEGITEXT000006070249", "titre": "Code des juridictions financières"},
    "penitentiaire": {"id": "LEGITEXT000045476241", "titre": "Code pénitentiaire"},
    "justice_militaire": {"id": "LEGITEXT000006071360", "titre": "Code de justice militaire (nouveau)"},
    "etrangers": {"id": "LEGITEXT000006070158", "titre": "Code de l'entrée et du séjour des étrangers et du droit d'asile"},
    "securite_interieure": {"id": "LEGITEXT000025503132", "titre": "Code de la sécurité intérieure"},
    "defense": {"id": "LEGITEXT000006071307", "titre": "Code de la défense"},
    "douanes": {"id": "LEGITEXT000006071570", "titre": "Code des douanes"},
    "route": {"id": "LEGITEXT000006074228", "titre": "Code de la route"},
    "voirie_routiere": {"id": "LEGITEXT000006070667", "titre": "Code de la voirie routière"},
    "transports": {"id": "LEGITEXT000023086525", "titre": "Code des transports"},
    "education": {"id": "LEGITEXT000006071191", "titre": "Code de l'éducation"},
    "recherche": {"id": "LEGITEXT000006071190", "titre": "Code de la recherche"},
    "patrimoine": {"id": "LEGITEXT000006074236", "titre": "Code du patrimoine"},
    "sport": {"id": "LEGITEXT000006071318", "titre": "Code du sport"},
    "tourisme": {"id": "LEGITEXT000006074073", "titre": "Code du tourisme"},
    "postes_communications": {"id": "LEGITEXT000006070987", "titre": "Code des postes et des communications électroniques"},
    "cinema": {"id": "LEGITEXT000020908868", "titre": "Code du cinéma et de l'image animée"},
    "electoral": {"id": "LEGITEXT000006070239", "titre": "Code électoral"},
    "pensions_retraite": {"id": "LEGITEXT000006070302", "titre": "Code des pensions civiles et militaires de retraite"},
    "pensions_invalidite": {"id": "LEGITEXT000031712069", "titre": "Code des pensions militaires d'invalidité et des victimes de guerre"},
    "ports_maritimes": {"id": "LEGITEXT000006074233", "titre": "Code des ports maritimes"},
    "service_national": {"id": "LEGITEXT000006071335", "titre": "Code du service national"},
    "domaine_etat": {"id": "LEGITEXT000006070208", "titre": "Code du domaine de l'Etat"},
    "domaine_fluvial": {"id": "LEGITEXT000006074237", "titre": "Code du domaine public fluvial et de la navigation intérieure"},
}

# Abréviations usuelles des praticiens.
_CODE_ABBREVIATIONS = {
    "cgi": "impots", "lpf": "procedures_fiscales", "cpp": "procedure_penale", "cpc": "procedure_civile",
    "csp": "sante_publique", "css": "securite_sociale", "cja": "justice_administrative",
    "cgct": "collectivites", "cpi": "propriete_intellectuelle", "cch": "construction",
    "cmf": "monetaire_financier", "crpa": "relations_public_administration", "ceseda": "etrangers",
    "cpce": "procedures_civiles_execution", "cgppp": "propriete_personnes_publiques",
    "cgfp": "fonction_publique", "casf": "action_sociale", "cojud": "organisation_judiciaire",
}


def _fold(text: str) -> str:
    """Minuscules sans accents ni ponctuation superflue, pour comparer des intitulés."""
    import unicodedata
    text = (text or "").replace("’", "'").replace("°", "o")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\((?:nouveau|ancien)\)", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# Intitulés repliés, du plus long au plus court (« code de procédure pénale » avant « code pénal »).
_CODE_TITLES = sorted(((_fold(c["titre"]), key) for key, c in FRENCH_CODES.items()),
                      key=lambda item: -len(item[0]))

_FRENCH_HINTS = re.compile(
    r"\b(droit\s+fran[çc]ais|france|code\s+du\s+travail|code\s+de\s+commerce|"
    r"code\s+civil|cour\s+de\s+cassation|cass\.|prud['’]?hom|conseil\s+d['’][ée]tat|"
    r"urssaf|cse\b|smic|rupture\s+conventionnelle|l[ée]gifrance|judilibre|"
    r"eurl|kbis|greffe\s+du\s+tribunal\s+de\s+commerce)",
    re.I,
)

# « L. 1232-1 », « L1232-1 », « R. 1234-9 », « D. 1234-7 », « article L225-38 »
_PREFIXED_ARTICLE = re.compile(r"\b([LRD])\s?\.?\s?(\d{3,4}(?:-\d+){1,3})\b")
# « article 1240 du code civil », « art. 9 du code de procédure civile », « article 8 du CPP »
_NUMERIC_ARTICLE = re.compile(
    r"\bart(?:icle|\.)?\s+(\d{1,4}(?:-\d+)*(?-i:\s[A-Z]{1,2}\b)?)\s+(?:du\s+|de\s+la\s+|de\s+l['’]\s*)?"
    r"((?:code|livre)\s+[^,.;:?!]+|[A-Z]{3,6}\b)", re.I)
# « article 3 de la loi n° 85-677 », « art. 9 de l'ordonnance n° 2016-131 », « article 2 du décret n° 2023-1391 »
_TEXT_ARTICLE = re.compile(
    r"\bart(?:icle|\.)?\s+(\d{1,4}(?:-\d+)*(?:\s?(?:bis|ter|quater))?)\s+(?:de\s+la\s+|de\s+l['’]\s*|du\s+)"
    r"(loi|ordonnance|d[ée]cret)(?:\s+organique)?\s+(?:n[°o]\s*)?(\d{2,4}-\d{1,5})", re.I)
_TEXT_NATURES = {"loi": "loi", "ordonnance": "ordonnance", "decret": "decret", "décret": "decret"}
_NATURE_TITLES = {"loi": "Loi", "ordonnance": "Ordonnance", "decret": "Décret"}


def normalize_article_num(value) -> str:
    """« L. 1234-9 » → « L1234-9 » ; « 150-0 a » → « 150-0 A » ; « 9-1 » inchangé."""
    num = re.sub(r"\.", "", str(value or "")).strip()
    num = re.sub(r"^(?:art(?:icle)?\s+)", "", num, flags=re.I)
    num = re.sub(r"^([LRDA])\s+(?=\d)", r"\1", num, flags=re.I)
    num = re.sub(r"\s+", " ", num)
    match = re.fullmatch(r"([LRDA]?)(\d{1,4}(?:-\d+){0,4})(?:\s?(bis|ter|quater|[A-Z]{1,2}))?", num, re.I)
    if not match:
        return ""
    prefix, digits, suffix = match.groups()
    suffix = (suffix or "")
    suffix = suffix.lower() if suffix.lower() in {"bis", "ter", "quater"} else suffix.upper()
    return f"{prefix.upper()}{digits}" + (f" {suffix}" if suffix else "")

_JURISDICTIONS = {"cc": "Cass.", "ca": "CA", "tj": "TJ", "tcom": "T. com.", "cph": "CPH"}

# Juridictions judiciaires de Judilibre (libellés de repli : la liste réelle
# est lue en direct par GET /taxonomy?id=jurisdiction).
JUDILIBRE_JURISDICTIONS = {
    "cc": "Cour de cassation",
    "ca": "Cours d'appel",
    "tj": "Tribunaux judiciaires",
    "tcom": "Tribunaux de commerce",
    "cph": "Conseils de prud'hommes",
}
# Juridictions dont Judilibre connaît les sièges (GET /taxonomy?id=location).
JUDILIBRE_LOCATION_CONTEXTS = ("ca", "tj", "tcom", "cph")
_CHAMBERS = {
    "soc": "soc.", "civ1": "1re civ.", "civ2": "2e civ.", "civ3": "3e civ.",
    "comm": "com.", "cr": "crim.", "mi": "ch. mixte", "pl": "ass. plén.",
    "creun": "ch. réunies", "ordo": "ordonnance", "allciv": "civ.",
}

# Solutions Judilibre en clair ; « other » n'apporte rien et n'est pas affiché.
_SOLUTIONS = {
    "rejet": "rejet", "cassation": "cassation", "annulation": "annulation", "irrecevabilite": "irrecevabilité",
    "nonlieu": "non-lieu à statuer", "desistement": "désistement", "qpcother": "QPC",
    "qpc_renvoi": "QPC (renvoi)", "qpc_nonlieu": "QPC (non-lieu à renvoi)", "avis": "avis",
    "cassation_partielle": "cassation partielle", "irrecevabilite_partielle": "irrecevabilité partielle",
    "other": None, "autre": None,
}


def solution_label(value: str | None) -> str | None:
    if not value:
        return None
    key = str(value).strip().lower()
    return _SOLUTIONS[key] if key in _SOLUTIONS else value


def is_french_question(question: str, country_code: str | None = None,
                       jurisdiction_code: str | None = None) -> bool:
    """La question relève-t-elle du droit français ?"""
    if (country_code or "").upper() == "FR" or (jurisdiction_code or "").upper().startswith("FR"):
        return True
    return bool(_FRENCH_HINTS.search(question or "") or _PREFIXED_ARTICLE.search(question or ""))


def _code_from_text(text: str) -> str | None:
    """Code nommé dans un texte : le premier cité, intitulé complet ou abréviation (CGI, CPP…)."""
    folded = _fold(text)
    best: tuple[int, int, str] | None = None
    for title, key in _CODE_TITLES:
        position = folded.find(title)
        if position >= 0 and (best is None or (position, -len(title)) < best[:2]):
            best = (position, -len(title), key)
    for match in re.finditer(r"\b([a-z]{3,6})\b", folded):
        key = _CODE_ABBREVIATIONS.get(match.group(1))
        if key and (best is None or match.start() < best[0]):
            best = (match.start(), 0, key)
            break
    return best[2] if best else None


def extract_article_refs(question: str) -> list[dict[str, str]]:
    """Articles de codes cités dans la question : [{"code": "travail", "num": "L1232-1"}]."""
    text = question or ""
    refs: list[dict[str, str]] = []

    for match in _PREFIXED_ARTICLE.finditer(text):
        prefix, number = match.groups()
        # Le code nommé juste après l'article (« L. 110-1 du code du travail ») prime.
        tail = text[match.end():match.end() + 50]
        code = _code_from_text(tail) if re.match(r"\s*(?:du|de\s+la)\s+code\b", tail, re.I) else None
        if code is None:
            # Code du travail : 4 chiffres avant le tiret (L1232-1) ;
            # code de commerce : 3 chiffres (L225-38).
            code = "travail" if len(number.split("-")[0]) == 4 else "commerce"
        refs.append({"code": code, "num": f"{prefix.upper()}{number}"})

    for number, code_text in _NUMERIC_ARTICLE.findall(text):
        code = _code_from_text(code_text)
        if code and normalize_article_num(number):
            refs.append({"code": code, "num": normalize_article_num(number)})

    for number, nature, text_number in _TEXT_ARTICLE.findall(text):
        num = normalize_article_num(number)
        if num:
            refs.append({"nature": _TEXT_NATURES[_fold(nature)], "numero": text_number, "num": num})

    unique: list[dict[str, str]] = []
    for ref in refs:
        if ref not in unique:
            unique.append(ref)
    return unique[:8]


def normalize_suggested_refs(items, limit: int = 10) -> list[dict[str, str]]:
    """Valide les articles proposés par le modèle : articles de codes connus
    ({"code", "num"}) ou de lois, ordonnances et décrets non codifiés ({"nature", "numero", "num"})."""
    refs: list[dict[str, str]] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        num = normalize_article_num(item.get("num"))
        if not num:
            continue
        code = str(item.get("code") or "").strip().lower()
        nature = _TEXT_NATURES.get(_fold(str(item.get("nature") or "")))
        numero = str(item.get("numero") or "").strip()
        if code in FRENCH_CODES:
            ref = {"code": code, "num": num}
        elif nature and re.fullmatch(r"\d{2,4}-\d{1,5}", numero):
            ref = {"nature": nature, "numero": numero, "num": num}
        else:
            continue
        if ref not in refs:
            refs.append(ref)
    return refs[:limit]


def text_short_title(title: str | None) -> str:
    """« LOI n° 85-677 du 5 juillet 1985 tendant à… » → « Loi n° 85-677 du 5 juillet 1985 »."""
    title = _clean(title)
    match = re.match(r"((?:loi|ordonnance|d[ée]cret)(?:\s+organique)?\s+n[°o]\s*\d{2,4}-\d{1,5}\s+du\s+\d{1,2}(?:er)?\s+\S+\s+\d{4})",
                     title, re.I)
    short = match.group(1) if match else title
    return re.sub(r"^(LOI|ORDONNANCE|D[ÉE]CRET)\b", lambda m: m.group(1).capitalize(), short)


def pick_text_result(results: list[dict], nature: str, numero: str) -> dict | None:
    """Parmi des résultats de recherche Légifrance (fonds LODA), le texte portant ce numéro."""
    pattern = re.compile(rf"^{nature[:3]}\w*(?:\s+organique)?\s+no?\s*{re.escape(numero)}\b")
    for result in results:
        title = _fold(result.get("title") or "")
        if pattern.match(title) and str(result.get("id") or "").startswith("LEGITEXT"):
            return result
    return None


def _iso_from_ms(value) -> str | None:
    try:
        moment = datetime.fromtimestamp(int(value) / 1000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    if moment.year >= 2999:  # Légifrance code « sans fin » le 01/01/2999
        return None
    return moment.date().isoformat()


def _clean(text: str | None) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def article_source(code_key: str | None, payload: dict, text_title: str | None = None) -> dict | None:
    """Met en forme la réponse « getArticleWithIdAndNum » ou « getArticle » de Légifrance :
    article d'un code (code_key) ou d'un texte non codifié (text_title)."""
    article = (payload or {}).get("article") or {}
    text = _clean(article.get("texte") or article.get("texteHtml"))
    if not article.get("id") or not text:
        return None
    if not code_key:
        title = text_short_title(text_title or ((article.get("textTitles") or [{}])[0] or {}).get("titre"))
        status = _STATUS_LABELS.get(article.get("etat") or "", (article.get("etat") or "").lower() or "état inconnu")
        return {
            "source": "legifrance",
            "ref": f"{title}, art. {article.get('num')}",
            "code": title,
            "num": article.get("num"),
            "status": status,
            "valid_from": _iso_from_ms(article.get("dateDebut")),
            "valid_until": _iso_from_ms(article.get("dateFin")),
            "text": text,
            "url": f"https://www.legifrance.gouv.fr/loda/article_lc/{article['id']}",
            "legifrance_id": article["id"],
        }
    code = FRENCH_CODES[code_key]
    status = {"VIGUEUR": "en vigueur", "ABROGE": "abrogé", "MODIFIE": "modifié"}.get(
        article.get("etat") or "", (article.get("etat") or "").lower() or "état inconnu"
    )
    return {
        "source": "legifrance",
        "ref": f"{code['titre']}, art. {article.get('num')}",
        "code": code["titre"],
        "num": article.get("num"),
        "status": status,
        "valid_from": _iso_from_ms(article.get("dateDebut")),
        "valid_until": _iso_from_ms(article.get("dateFin")),
        "text": text,
        "url": f"https://www.legifrance.gouv.fr/codes/article_lc/{article['id']}",
        "legifrance_id": article["id"],
    }


def location_label(code: str | None, locations: dict[str, str] | None = None) -> str:
    """Siège d'une juridiction : « ca_paris » → « Paris » (libellé Judilibre si connu)."""
    if not code:
        return ""
    label = (locations or {}).get(code)
    if label:
        # « Cour d'appel de Paris » → « Paris » ; « Tribunal judiciaire de Lyon » → « Lyon »
        short = re.sub(r"^(cour d['’]appel|tribunal judiciaire|tribunal de commerce|tribunal des activit[ée]s [ée]conomiques|conseil de prud['’]hommes)\s+(de\s+la\s+|de\s+l['’]|d['’]|de\s+|du\s+|des\s+)?",
                       "", label.strip(), flags=re.I)
        return short or label
    tail = code.split("_", 1)[1] if "_" in code else ""
    return tail.replace("_", " ").replace("-", " ").title() if tail and not tail.isdigit() else code


def decision_source(item: dict, locations: dict[str, str] | None = None) -> dict | None:
    """Met en forme un résultat de recherche Judilibre (toutes juridictions)."""
    if not isinstance(item, dict) or not item.get("id"):
        return None
    code = item.get("jurisdiction") or ""
    jurisdiction = _JURISDICTIONS.get(code, code.upper())
    if code != "cc":
        place = location_label(item.get("location"), locations)
        if place:
            jurisdiction = f"{jurisdiction} {place}"
    chamber = _CHAMBERS.get(item.get("chamber") or "", "") if code == "cc" else ""
    number = item.get("number") or ", ".join(item.get("numbers") or [])
    date = plausible_date(item.get("decision_date")) or ""
    label = " ".join(part for part in [jurisdiction, chamber] if part)
    ref = ", ".join(part for part in [label, date, f"n° {number}" if number else ""] if part)
    summary = _clean(item.get("summary"))
    if not summary:
        highlights = (item.get("highlights") or {}).get("text") or []
        summary = _clean(" … ".join(highlights[:3]))
    return {
        "source": "judilibre",
        "id": item["id"],
        "ref": ref,
        "date": date,
        "solution": solution_label(item.get("solution")),
        "ecli": item.get("ecli"),
        "published": bool(set(item.get("publication") or []) & {"b", "r", "l"}),
        "jurisdiction": code,
        "location": item.get("location"),
        "text": summary,
        "url": f"https://www.courdecassation.fr/decision/{item['id']}",
    }


def _period(source: dict) -> str:
    start, end = source.get("valid_from"), source.get("valid_until")
    if start and end and end < "2999":
        return f"version du {start} au {end}"
    if start:
        return f"version en vigueur depuis le {start}"
    return source.get("status") or "période non précisée"


def context_block(source: dict) -> str:
    """Bloc de contexte transmis au modèle pour une source officielle française."""
    if source["source"] == "legifrance":
        role = source.get("role")
        if role == "applicable":
            label = f"VERSION APPLICABLE AUX FAITS du {source['as_of']} — {_period(source)}"
        elif role == "current":
            label = f"VERSION EN VIGUEUR AUJOURD'HUI (postérieure aux faits) — {_period(source)}"
        elif source.get("status") != "en vigueur":
            label = f"{source['status']}" + (f" (fin : {source['valid_until']})" if source.get("valid_until") else "")
        else:
            label = f"en vigueur depuis le {source['valid_from']}" if source.get("valid_from") else source["status"]
        header = f"{source['ref']} — {label} — Légifrance {source['legifrance_id']}"
        limit = 1200 if role == "current" else 2500
        return f"--- [{header}] ---\n{source['text'][:limit]}"
    header = f"{source['ref']} — {source.get('solution') or 'solution non précisée'}"
    if source.get("published"):
        header += " — publiée" if source["source"] == "legifrance_juri" else " — publiée au Bulletin"
    if source.get("landmark"):
        header += " — arrêt de principe"
    if source.get("ecli"):
        header += f" — {source['ecli']}"
    return f"--- [{header}] ---\n{source['text'][:1500]}"


def french_prompt_rules(facts: dict | None = None) -> str:
    """Règles du prompt ; avec une date des faits, raisonnement sur les versions applicables."""
    if not facts or not facts.get("date"):
        return FRENCH_PROMPT_RULES
    origin = ("saisie par l'utilisateur" if facts.get("origin") == "saisie"
              else "déduite de la question, à confirmer par l'avocat")
    precision = {"mois": " (connue au mois près)", "annee": " (connue à l'année près)"}.get(facts.get("precision"), "")
    return FRENCH_PROMPT_RULES + (
        f"DATE DES FAITS : {facts['date']}{precision}, {origin}. Applique les blocs « VERSION APPLICABLE "
        "AUX FAITS » : ce sont les textes en vigueur à cette date. Quand un bloc « VERSION EN VIGUEUR "
        "AUJOURD'HUI » est fourni pour le même article, signale explicitement que la règle a changé depuis "
        "les faits et en quoi, sans appliquer la version actuelle aux faits (sauf disposition transitoire "
        "ou loi d'application immédiate expressément établie par les sources). Si un article n'a pas de "
        "version applicable à cette date, dis qu'il n'existait pas encore. Indique en tête de la réponse "
        "la date des faits retenue. Pour la jurisprudence, signale qu'une décision peut porter sur une "
        "version différente du texte.\n"
    )


FRENCH_PROMPT_RULES = (
    "DROIT FRANÇAIS : les blocs « … art. … — Légifrance » sont le texte officiel (codes, lois, "
    "ordonnances, décrets) et les autres blocs des décisions officielles (Cour de cassation, cours "
    "d'appel, Conseil d'État, Conseil constitutionnel). Fonde la réponse sur ces textes, cite "
    "précisément chaque article (texte et numéro) et chaque décision (juridiction, date, numéro). "
    "N'invente aucun article ni aucune décision ; si un point n'est couvert par aucune source "
    "fournie, dis-le explicitement. Un article ou une décision que tu cites sans qu'il figure dans "
    "les sources sera signalé à l'avocat comme « à vérifier » : limite-les à ce qui est indispensable.\n"
    "Donne plus de poids aux décisions de chambre mixte, d'assemblée plénière et aux arrêts publiés "
    "au Bulletin, et signale un revirement quand les sources en montrent un. Un revirement de "
    "jurisprudence s'applique en principe aux situations nées avant lui (la jurisprudence n'est pas "
    "soumise à la non-rétroactivité des lois), sauf si la décision a expressément différé ses effets.\n"
    "Quand une réforme a créé des régimes distincts (procédure, date d'entrée en vigueur, type de "
    "contrat, circuit procédural), présente chaque régime et dis lequel s'applique ou de quoi cela dépend.\n"
    "POINTS DE VIGILANCE : ajoute TOUJOURS au JSON un champ « vigilance » : {\"delais\": [{\"objet\": "
    "\"Prescription de l'action\", \"annees\": 5, \"mois\": 0, \"jours\": 0, \"point_de_depart\": "
    "\"AAAA-MM-JJ ou null\", \"point_de_depart_libelle\": \"…\", \"fondement\": \"C. civ., art. 2224\"}], "
    "\"prealables\": [\"mise en demeure, conciliation, médiation obligatoire…\"], \"competence\": "
    "\"juridiction compétente\", \"preuve\": [\"charge de la preuve et pièces à réunir\"]}. Donne les "
    "durées en nombres ; Baobab calcule lui-même les dates limites. Sans objet : listes vides.\n"
)


def normalize_vigilance(raw, today: date | None = None) -> dict | None:
    """Points de vigilance d'une analyse : délais recalculés par Baobab, listes bornées."""
    if not isinstance(raw, dict):
        return None

    def strings(values):
        return [_clean(str(v))[:300] for v in (values if isinstance(values, list) else []) if _clean(str(v or ""))][:6]

    result = {
        "delais": [compute_deadline(d, today) for d in (raw.get("delais") or [])[:6] if isinstance(d, dict)],
        "prealables": strings(raw.get("prealables")),
        "competence": _clean(str(raw.get("competence") or ""))[:300] or None,
        "preuve": strings(raw.get("preuve")),
    }
    return result if any(result.values()) else None


# ─── Rubrique « Droit français » : recherche et fiche article ──────────────────

_LEGIFRANCE_PATHS = {
    "LEGIARTI": "codes/article_lc",
    "JORFTEXT": "jorf/id",
    "JORFARTI": "jorf/article_jo",
    "LEGITEXT": "loda/id",
    "JURITEXT": "juri/id",
    "CETATEXT": "ceta/id",
    "CONSTEXT": "cons/id",
    "KALITEXT": "conv_coll/id",
    "JUFITEXT": "jufi/id",
    "CNILTEXT": "cnil/id",
}

# Périmètres de recherche Légifrance proposés dans la rubrique.
LEGIFRANCE_SCOPES = {
    "code_travail": {"fond": "CODE_DATE", "code": "Code du travail"},
    "code_commerce": {"fond": "CODE_DATE", "code": "Code de commerce"},
    "codes": {"fond": "CODE_DATE", "code": None},
    "lois": {"fond": "LODA_DATE", "code": None},
    "jorf": {"fond": "JORF", "code": None},
    "conventions": {"fond": "KALI", "code": None},
    # Jurisprudence publiée sur Légifrance (hors Judilibre).
    "cetat": {"fond": "CETAT", "code": None, "label": "Conseil d'État, cours administratives d'appel, tribunaux administratifs"},
    "constit": {"fond": "CONSTIT", "code": None, "label": "Conseil constitutionnel"},
    "juri": {"fond": "JURI", "code": None, "label": "Jurisprudence judiciaire (fonds Légifrance)"},
    "jufi": {"fond": "JUFI", "code": None, "label": "Juridictions financières"},
    "cnil": {"fond": "CNIL", "code": None, "label": "CNIL (délibérations)"},
}

# Périmètres Légifrance qui sont de la jurisprudence (affichés comme des décisions).
LEGIFRANCE_CASE_LAW_SCOPES = ("cetat", "constit", "juri", "jufi", "cnil")

JUDILIBRE_CHAMBERS = {"soc", "comm", "civ1", "civ2", "civ3", "cr", "mi", "pl"}


def legifrance_url(identifier: str | None) -> str | None:
    if not identifier:
        return None
    path = _LEGIFRANCE_PATHS.get(identifier[:8])
    return f"https://www.legifrance.gouv.fr/{path}/{identifier}" if path else None


def legifrance_search_body(query: str, scope: str, page: int, page_size: int,
                           criterion: str, as_of_ms: int) -> dict:
    """Corps de la requête « /search » de l'API Légifrance pour un périmètre."""
    config = LEGIFRANCE_SCOPES[scope]
    filters: list[dict] = []
    if config["code"]:
        filters.append({"facette": "NOM_CODE", "valeurs": [config["code"]]})
    if config["fond"] in {"CODE_DATE", "LODA_DATE"}:
        filters.append({"facette": "DATE_VERSION", "singleDate": as_of_ms})
    return {
        "fond": config["fond"],
        "recherche": {
            "champs": [{
                "typeChamp": "ALL",
                "criteres": [{"typeRecherche": criterion, "valeur": query, "operateur": "ET"}],
                "operateur": "ET",
            }],
            "filtres": filters,
            "pageNumber": page + 1,
            "pageSize": page_size,
            "operateur": "ET",
            "sort": "SIGNATURE_DATE_DESC" if config["fond"] == "JORF" else "PERTINENCE",
            "typePagination": "ARTICLE" if config["fond"] == "CODE_DATE" else "DEFAUT",
        },
    }


def code_key_from_title(title: str | None) -> str | None:
    for key, code in FRENCH_CODES.items():
        if (title or "").strip().lower() == code["titre"].lower():
            return key
    return None


def plausible_date(iso: str | None) -> str | None:
    """Date ISO crédible pour une décision ou un texte (Judilibre déclare par erreur
    une décision du « 0201-02-24 ») ; None sinon."""
    value = (iso or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    return value if 1790 <= int(value[:4]) <= date.today().year + 1 else None


_STATUS_LABELS = {"VIGUEUR": "en vigueur", "ABROGE": "abrogé", "MODIFIE": "modifié",
                  "VIGUEUR_DIFF": "en vigueur différée", "PERIME": "périmé", "ANNULE": "annulé"}


def legifrance_results(payload: dict) -> list[dict]:
    """Résultats de recherche Légifrance : un résultat par article de code,
    un résultat par texte pour les autres fonds (JORF, lois, conventions)."""
    results: list[dict] = []
    for item in (payload or {}).get("results") or []:
        titles = item.get("titles") or []
        main = titles[0] if titles else {}
        title = _clean(main.get("title") or item.get("title"))
        text_id = main.get("id") or main.get("cid") or item.get("id")
        # « LEGITEXT000019014270_19-06-2008 » : le suffixe désigne la version, pas le texte
        text_id = re.sub(r"_\d{2}-\d{2}-\d{4}$", "", text_id or "") or None
        code_key = code_key_from_title(title)
        extracts = [
            (section, extract)
            for section in item.get("sections") or []
            for extract in section.get("extracts") or []
        ]
        articles = [(s, e) for s, e in extracts if code_key and e.get("num")]
        for section, extract in articles:
            results.append({
                "kind": "article",
                "title": f"{title}, art. {extract['num']}",
                "subtitle": _clean(section.get("title")),
                "text": _clean(" … ".join(extract.get("values") or [])),
                "status": _STATUS_LABELS.get(extract.get("legalStatus") or ""),
                "url": legifrance_url(extract.get("id")) or legifrance_url(text_id),
                "code": code_key,
                "num": extract["num"],
                "id": extract.get("id"),
            })
        if articles:
            continue
        snippets = [item.get("text") or ""] + [
            value for _, extract in extracts for value in extract.get("values") or []
        ] + [value for extract in item.get("extracts") or [] for value in extract.get("values") or []]
        raw_date = item.get("date") or item.get("datePublication") or item.get("dateSignature") or item.get("dateDecision")
        if isinstance(raw_date, (int, float)) or (isinstance(raw_date, str) and raw_date.isdigit()):
            raw_date = _iso_from_ms(raw_date)
        case_law = (text_id or "")[:8] in {"JURITEXT", "CETATEXT", "CONSTEXT", "JUFITEXT", "CNILTEXT"}
        results.append({
            "kind": "jurisprudence" if case_law else "texte",
            "title": title or "Texte",
            "subtitle": _clean(item.get("nature") or main.get("nature")),
            "text": _clean(" … ".join(v for v in snippets if v))[:800],
            "date": raw_date,
            "status": _STATUS_LABELS.get(item.get("etat") or main.get("etat") or ""),
            "url": legifrance_url(text_id),
            "id": text_id,
        })
    return results


def article_versions(article: dict) -> list[dict]:
    """Versions successives d'un article Légifrance, de la plus récente à la plus ancienne."""
    versions = []
    for version in article.get("articleVersions") or []:
        versions.append({
            "id": version.get("id"),
            "status": {"VIGUEUR": "en vigueur", "ABROGE": "abrogé", "MODIFIE": "modifié"}.get(
                version.get("etat") or "", (version.get("etat") or "").lower()
            ),
            "valid_from": _iso_from_ms(version.get("dateDebut")),
            "valid_until": _iso_from_ms(version.get("dateFin")),
            "version": version.get("version"),
            "url": legifrance_url(version.get("id")),
        })
    return sorted(versions, key=lambda v: v["valid_from"] or "", reverse=True)


def version_id_at(article: dict, as_of: str) -> str | None:
    """Identifiant LEGIARTI de la version d'un article Légifrance applicable à une date (ISO)."""
    for version in article.get("articleVersions") or []:
        start = _iso_from_ms(version.get("dateDebut"))
        end = _iso_from_ms(version.get("dateFin"))
        if (not start or start <= as_of) and (not end or as_of < end):
            return version.get("id")
    return None


def facts_date(value, precision: str | None = None) -> dict | None:
    """Date des faits retenue : ISO crédible et non future ; précision jour, mois ou année."""
    iso = plausible_date(str(value or ""))
    if not iso or iso > date.today().isoformat():
        return None
    return {"date": iso, "precision": precision if precision in {"jour", "mois", "annee"} else "jour"}


def article_modifications(article: dict) -> list[dict]:
    """Textes qui ont modifié, créé ou abrogé l'article."""
    links = []
    for link in article.get("lienModifications") or []:
        links.append({
            "title": _clean(link.get("textTitle")),
            "type": (link.get("linkType") or "").lower(),
            "date": link.get("datePubliTexte"),
            "url": legifrance_url(link.get("textCid")),
        })
    return links


def citing_query(code_key: str, num: str) -> str:
    """Formule exacte utilisée par la Cour de cassation : « article L. 1234-9 du code du travail »."""
    pretty = re.sub(r"^([LRD])(\d)", r"\1. \2", num)
    return f"article {pretty} du {FRENCH_CODES[code_key]['titre'].lower()}"


# ─── Base locale (fonds LEGI de la DILA, table legal_fr_articles) ─────────────

def _iso(value) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else (value or None)


def pick_version(rows: list[dict], as_of: date | None = None) -> dict | None:
    """Version applicable à une date (ou la version en vigueur, à défaut la plus récente)."""
    if not rows:
        return None
    if as_of:
        for row in rows:
            start, end = row.get("valid_from"), row.get("valid_until")
            if (start is None or start <= as_of) and (end is None or as_of < end):
                return row
        return None
    in_force = [row for row in rows if row.get("status") == "VIGUEUR"]
    return (in_force or sorted(rows, key=lambda r: r.get("valid_from") or date.min, reverse=True))[0]


def local_article_source(code_key: str, row: dict) -> dict:
    """Ligne de legal_fr_articles mise au format des sources officielles."""
    code = FRENCH_CODES[code_key]
    return {
        "source": "legifrance",
        "ref": f"{code['titre']}, art. {row['num']}",
        "code": code["titre"],
        "num": row["num"],
        "status": _STATUS_LABELS.get(row.get("status") or "", (row.get("status") or "").lower()),
        "valid_from": _iso(row.get("valid_from")),
        "valid_until": _iso(row.get("valid_until")),
        "text": row["content"],
        "url": legifrance_url(row["legiarti_id"]),
        "legifrance_id": row["legiarti_id"],
        "origin": "dila",
    }


def local_article_sheet(code_key: str, rows: list[dict], as_of: date | None = None) -> dict | None:
    """Fiche article construite depuis la base locale : version choisie, historique, textes modificateurs."""
    current = pick_version(rows, as_of)
    if not current:
        return None
    ordered = sorted(rows, key=lambda r: r.get("valid_from") or date.min, reverse=True)
    modifications: list[dict] = []
    for row in ordered:
        links = row.get("modified_by") or []
        if isinstance(links, str):
            links = json.loads(links)
        for link in links:
            entry = {"title": link.get("title"), "type": link.get("type"), "date": link.get("date"),
                     "url": legifrance_url(link.get("text_id"))}
            if entry not in modifications:
                modifications.append(entry)
    return {
        **local_article_source(code_key, current),
        "section": current.get("section_path"),
        "nota": current.get("nota"),
        "as_of": _iso(as_of),
        "versions": [{
            "id": row["legiarti_id"],
            "status": _STATUS_LABELS.get(row.get("status") or "", (row.get("status") or "").lower()),
            "valid_from": _iso(row.get("valid_from")),
            "valid_until": _iso(row.get("valid_until")),
            "version": None,
            "url": legifrance_url(row["legiarti_id"]),
            "text": row["content"],
        } for row in ordered],
        "modifications": modifications,
    }


# ─── Contrôle des citations d'une réponse ──────────────────────────────────────

_CITED_ARTICLE = re.compile(
    r"\bart(?:icles?|\.)\s*((?:[LRDA]\.?\s?)?\d{1,4}(?:-\d{1,3}(?!\d))*(?-i:\s[A-Z]\b)?)", re.I)
_CITED_POURVOI = re.compile(r"\b\d{2}-\d{2}\.\d{3}\b")
_CITED_RG = re.compile(r"\b\d{2}/\d{5}\b")
_CITED_CE = re.compile(r"\b(?:CE|Conseil d['’]État)\b[^;\n]{0,60}?n[°o]\s*(\d{5,6})\b")


def _flatten(value) -> str:
    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_flatten(v) for v in value)
    return str(value or "")


def _compact(text: str) -> str:
    return re.sub(r"([LRDA])\.\s?(?=\d)", r"\1", re.sub(r"\s+", " ", text))


def unverified_citations(answer, sources: list[dict]) -> list[str]:
    """Articles et décisions cités dans la réponse qui ne viennent d'aucune source officielle
    transmise (ni comme source, ni dans le texte d'une source). Ils sont affichés « à vérifier »."""
    text = _compact(_flatten(answer))
    known_articles = {normalize_article_num(s.get("num")) for s in sources if s.get("source") == "legifrance"}
    corpus = _compact(" ".join(f"{s.get('ref', '')} {s.get('text', '')}" for s in sources))
    corpus_nums = set(re.findall(r"[LRDA]?\d{1,4}(?:-\d{1,3}(?!\d))*", corpus))
    flagged: list[str] = []

    def flag(label: str):
        if label not in flagged:
            flagged.append(label)

    for raw in _CITED_ARTICLE.findall(text):
        num = normalize_article_num(raw)
        if num and num not in known_articles and num not in corpus_nums and num.split(" ")[0] not in corpus_nums:
            flag(f"art. {num}")
    for number in _CITED_POURVOI.findall(text) + _CITED_RG.findall(text):
        if number not in corpus:
            flag(f"n° {number}")
    for number in _CITED_CE.findall(text):
        if number not in corpus:
            flag(f"CE n° {number}")
    return flagged[:20]


# ─── Références tapées dans la recherche ───────────────────────────────────────

_REF_POURVOI = re.compile(r"\b(\d{2}-\d{2}\.\d{3})\b")
_REF_RG = re.compile(r"\b(\d{2}/\d{5})\b")
_REF_CE = re.compile(r"^(?:CE|conseil\s+d['’]\s?[ée]tat)\b[\s,.]*(?:n[°o]\s*)?(\d{5,6})$", re.I)
_REF_TEXT = re.compile(r"^(loi|ordonnance|d[ée]cret)(?:\s+organique)?\s*(?:n[°o]\s*)?(\d{2,4}-\d{1,5})\b", re.I)
# « 1240 code civil », « 150-0 A CGI », « 8 CPP » (article sans le mot « article »)
_REF_BARE_ARTICLE = re.compile(
    r"^((?:[LRD]\.?\s?)?\d{1,4}(?:-\d+)*(?-i:\s[A-Z]{1,2}\b)?)\s+(?:du\s+|de\s+la\s+|de\s+l['’]\s*)?((?:code|livre)\b.+|[A-Za-z]{3,6})$", re.I)


def parse_reference(query: str) -> dict | None:
    """Référence précise tapée dans la recherche : article de code, loi/ordonnance/décret,
    numéro de pourvoi, numéro d'affaire (RG) ou numéro du Conseil d'État ; None sinon."""
    text = re.sub(r"\s+", " ", (query or "").strip().strip("\"'«» "))
    if not text or len(text) > 90:
        return None
    if _REF_CE.match(text):
        return {"kind": "ce", "number": _REF_CE.match(text).group(1)}
    texts = [r for r in extract_article_refs(text) if r.get("nature")]
    if texts:
        return {"kind": "text", **texts[0]}
    match = _REF_TEXT.match(text)
    if match:
        return {"kind": "text", "nature": _TEXT_NATURES[_fold(match.group(1))], "numero": match.group(2)}
    articles = [r for r in extract_article_refs(text) if r.get("code")]
    if not articles:
        bare = _REF_BARE_ARTICLE.match(re.sub(r"^art(?:icle|\.)?\s*", "", text, flags=re.I))
        code = _code_from_text(bare.group(2)) if bare else None
        num = normalize_article_num(bare.group(1)) if bare else ""
        if code and num:
            articles = [{"code": code, "num": num}]
    if articles and len(text.split()) <= 8:
        return {"kind": "article", **articles[0]}
    match = _REF_POURVOI.search(text)
    if match and len(text.split()) <= 6:
        return {"kind": "pourvoi", "number": match.group(1)}
    match = _REF_RG.search(text)
    if match and len(text.split()) <= 6:
        return {"kind": "rg", "number": match.group(1)}
    return None


# ─── Des faits au droit : délais calculés ──────────────────────────────────────

def add_duration(start: date, years: int = 0, months: int = 0, days: int = 0) -> date:
    """Date de fin d'un délai exprimé en années, mois et jours (le mois trop court s'arrête
    à son dernier jour : 31 janvier + 1 mois = 28 ou 29 février)."""
    import calendar
    from datetime import timedelta
    total = start.year * 12 + (start.month - 1) + years * 12 + months
    year, month = divmod(total, 12)
    month += 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day) + timedelta(days=days)


def _int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def compute_deadline(item: dict, today: date | None = None) -> dict:
    """Délai proposé par le modèle ({objet, annees, mois, jours, point_de_depart, …}) complété
    par Baobab : date limite et état (expiré, à échéance proche, en cours, à calculer)."""
    today = today or date.today()
    years, months, days = _int(item.get("annees")), _int(item.get("mois")), _int(item.get("jours"))
    parts = [f"{years} an{'s' if years > 1 else ''}" if years else "",
             f"{months} mois" if months else "",
             f"{days} jour{'s' if days > 1 else ''}" if days else ""]
    result = {
        "objet": _clean(str(item.get("objet") or "Délai")),
        "duree": " ".join(p for p in parts if p) or None,
        "point_de_depart": None,
        "point_de_depart_libelle": _clean(str(item.get("point_de_depart_libelle") or "")) or None,
        "fondement": _clean(str(item.get("fondement") or "")) or None,
        "echeance": None,
        "etat": "a_calculer",
        "jours_restants": None,
    }
    start = facts_date(item.get("point_de_depart"))
    if not start or not (years or months or days):
        return result
    begin = date.fromisoformat(start["date"])
    end = add_duration(begin, years, months, days)
    remaining = (end - today).days
    result.update(point_de_depart=begin.isoformat(), echeance=end.isoformat(), jours_restants=remaining,
                  etat="expire" if remaining < 0 else "proche" if remaining <= 60 else "en_cours")
    return result


QUALIFY_PROMPT = """Tu es BAOBAB et tu aides un avocat français à passer des faits au droit.
L'avocat raconte les faits en langage courant ; ta tâche est la QUALIFICATION JURIDIQUE :
proposer 2 à 4 qualifications possibles, de la plus solide à la plus fragile, y compris celles
qu'invoquerait l'adversaire, et identifier les faits manquants dont dépend la solution.
Aujourd'hui : {today}.

Pour chaque qualification :
- « fondements » : articles de codes {{"code": "<clé>", "num": "<numéro>"}} (clés : {codes}) ou de
  textes non codifiés {{"nature": "loi|ordonnance|decret", "numero": "85-677", "num": "3"}} ; au plus 5 ;
- « arrets_de_principe » : numéros de pourvoi (forme 00-45.387) d'arrêts de principe dont tu es sûr ; sinon [] ;
- « conditions » : chaque condition à prouver, son « etat » (etabli, a_prouver ou douteux) au vu des
  faits racontés, les « faits » qui s'y rapportent et les « preuves » utiles (pièces à réunir) ;
- « delais » : prescription et délais pour agir, avec la durée en nombres (« annees », « mois »,
  « jours »), le « point_de_depart » (date AAAA-MM-JJ tirée des faits, sinon null) et son libellé,
  et le « fondement » ; Baobab calcule lui-même la date limite ;
- « juridiction » compétente et « prealables » (mise en demeure, conciliation, médiation…).
« questions » : 3 à 5 questions sur les faits manquants qui changent la qualification ou la solution,
avec « pourquoi » et des « choix » courts.
« vigilance » : pièges de procédure ou de preuve communs à toutes les pistes.
N'affirme rien que tu ne saurais fonder ; les fondements et arrêts seront vérifiés sur Légifrance
et Judilibre, et ceux qui n'existent pas seront signalés à l'avocat.

Réponds UNIQUEMENT par un objet JSON, sans texte autour :
{{"faits_retenus": [{{"fait": "…", "date": "2024-05-02"}}],
  "date_faits": "2024-05-02", "precision_date": "jour",
  "qualifications": [{{"titre": "…", "solidite": "forte|moyenne|faible", "pourquoi": "…",
    "fondements": [{{"code": "civil", "num": "1242"}}], "arrets_de_principe": [],
    "conditions": [{{"condition": "…", "etat": "a_prouver", "faits": "…", "preuves": "…"}}],
    "delais": [{{"objet": "Prescription de l'action", "annees": 5, "mois": 0, "jours": 0,
      "point_de_depart": "2024-05-02", "point_de_depart_libelle": "jour du dommage", "fondement": "C. civ., art. 2224"}}],
    "juridiction": "…", "prealables": ["…"]}}],
  "questions": [{{"question": "…", "pourquoi": "…", "choix": ["Oui", "Non", "Je ne sais pas"]}}],
  "vigilance": ["…"]}}

Faits racontés par l'avocat :
{facts}"""


_ETATS = {"etabli", "a_prouver", "douteux"}
_SOLIDITES = {"forte", "moyenne", "faible"}


def normalize_qualification(raw: dict, today: date | None = None) -> dict:
    """Met en forme la qualification proposée par le modèle : champs bornés, délais calculés.
    La vérification des fondements et des arrêts se fait ensuite sur Légifrance et Judilibre."""
    raw = raw if isinstance(raw, dict) else {}

    def text(value, limit=600):
        return _clean(str(value or ""))[:limit]

    def strings(values, limit=6):
        return [text(v, 300) for v in (values if isinstance(values, list) else []) if text(v, 300)][:limit]

    qualifications = []
    for item in (raw.get("qualifications") or [])[:4]:
        if not isinstance(item, dict) or not text(item.get("titre")):
            continue
        conditions = []
        for c in (item.get("conditions") or [])[:8]:
            if isinstance(c, dict) and text(c.get("condition")):
                etat = str(c.get("etat") or "").strip().lower()
                conditions.append({"condition": text(c.get("condition"), 300),
                                   "etat": etat if etat in _ETATS else "a_prouver",
                                   "faits": text(c.get("faits"), 400) or None,
                                   "preuves": text(c.get("preuves"), 300) or None})
        solidite = str(item.get("solidite") or "").strip().lower()
        qualifications.append({
            "titre": text(item.get("titre"), 160),
            "solidite": solidite if solidite in _SOLIDITES else "moyenne",
            "pourquoi": text(item.get("pourquoi"), 500) or None,
            "fondements_proposes": normalize_suggested_refs(item.get("fondements"), limit=5),
            "arrets_proposes": [n for n in (re.findall(r"\d{2}-\d{2}\.\d{3}", " ".join(map(str, item.get("arrets_de_principe") or []))))][:3],
            "conditions": conditions,
            "delais": [compute_deadline(d, today) for d in (item.get("delais") or [])[:4] if isinstance(d, dict)],
            "juridiction": text(item.get("juridiction"), 300) or None,
            "prealables": strings(item.get("prealables"), 4),
        })
    questions = []
    for q in (raw.get("questions") or [])[:5]:
        if isinstance(q, dict) and text(q.get("question")):
            questions.append({"question": text(q.get("question"), 300), "pourquoi": text(q.get("pourquoi"), 300) or None,
                              "choix": strings(q.get("choix"), 5) or ["Oui", "Non", "Je ne sais pas"]})
    facts = [{"fait": text(f.get("fait"), 300), "date": (facts_date(f.get("date")) or {}).get("date")}
             for f in (raw.get("faits_retenus") or [])[:10] if isinstance(f, dict) and text(f.get("fait"))]
    return {
        "faits_retenus": facts,
        "date_faits": facts_date(raw.get("date_faits"), raw.get("precision_date")),
        "qualifications": qualifications,
        "questions": questions,
        "vigilance": strings(raw.get("vigilance"), 6),
    }


# ─── Index local de jurisprudence (fonds CASS et CONSTIT de la DILA) ───────────

def local_decision_source(row: dict) -> dict | None:
    """Décision de l'index local mise en forme comme une source Judilibre. Le texte est le
    titrage et le sommaire officiels ; le texte intégral se lit sur Légifrance ou Judilibre."""
    if not row or not row.get("decision_id"):
        return None
    code = row.get("jurisdiction") or ""
    day = row.get("decision_date")
    day = day.isoformat() if hasattr(day, "isoformat") else str(day or "")
    numbers = list(row.get("numbers") or [])
    if code == "constit":
        label = "Cons. const."
        path = "cons/id"
    else:
        label = " ".join(p for p in ["Cass.", _CHAMBERS.get(row.get("chamber") or "", "")] if p)
        path = "juri/id"
    ref = ", ".join(p for p in [label, day, f"n° {', '.join(numbers)}" if numbers else ""] if p)
    text = "\n".join(p for p in [row.get("titrage"), row.get("sommaire")] if p)
    return {
        "source": "dila",
        "id": row["decision_id"],
        "ref": ref,
        "date": day,
        "numbers": numbers,
        "solution": solution_label((row.get("solution") or "").lower()) if row.get("solution") else None,
        "ecli": row.get("ecli"),
        "published": code == "cc",
        "bulletin": row.get("bulletin"),
        "jurisdiction": code,
        "text": _clean(text),
        "url": f"https://www.legifrance.gouv.fr/{path}/{row['decision_id']}",
    }
