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

# Identifiants Légifrance (LEGITEXT) des codes, vérifiés sur l'API le 2026-12-09.
FRENCH_CODES: dict[str, dict[str, str]] = {
    "travail": {"id": "LEGITEXT000006072050", "titre": "Code du travail"},
    "commerce": {"id": "LEGITEXT000005634379", "titre": "Code de commerce"},
    "civil": {"id": "LEGITEXT000006070721", "titre": "Code civil"},
    "procedure_civile": {"id": "LEGITEXT000006070716", "titre": "Code de procédure civile"},
    "penal": {"id": "LEGITEXT000006070719", "titre": "Code pénal"},
    "consommation": {"id": "LEGITEXT000006069565", "titre": "Code de la consommation"},
    "monetaire_financier": {"id": "LEGITEXT000006072026", "titre": "Code monétaire et financier"},
    "securite_sociale": {"id": "LEGITEXT000006073189", "titre": "Code de la sécurité sociale"},
}

_CODE_NAMES = [
    (r"code\s+du\s+travail", "travail"),
    (r"code\s+de\s+commerce", "commerce"),
    (r"code\s+de\s+proc[ée]dure\s+civile", "procedure_civile"),
    (r"code\s+civil", "civil"),
    (r"code\s+p[ée]nal", "penal"),
    (r"code\s+de\s+la\s+consommation", "consommation"),
    (r"code\s+mon[ée]taire\s+et\s+financier", "monetaire_financier"),
    (r"code\s+de\s+la\s+s[ée]curit[ée]\s+sociale", "securite_sociale"),
]

_FRENCH_HINTS = re.compile(
    r"\b(droit\s+fran[çc]ais|france|code\s+du\s+travail|code\s+de\s+commerce|"
    r"code\s+civil|cour\s+de\s+cassation|cass\.|prud['’]?hom|conseil\s+d['’][ée]tat|"
    r"urssaf|cse\b|smic|rupture\s+conventionnelle|l[ée]gifrance|judilibre|"
    r"eurl|kbis|greffe\s+du\s+tribunal\s+de\s+commerce)",
    re.I,
)

# « L. 1232-1 », « L1232-1 », « R. 1234-9 », « D. 1234-7 », « article L225-38 »
_PREFIXED_ARTICLE = re.compile(r"\b([LRD])\s?\.?\s?(\d{3,4}(?:-\d+){1,3})\b")
# « article 1240 du code civil », « art. 9 du code de procédure civile »
_NUMERIC_ARTICLE = re.compile(r"\bart(?:icle|\.)?\s+(\d{1,4}(?:-\d+)*)\s+(?:du\s+)?(code\s+[^,.;:?!]+)", re.I)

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
}


def is_french_question(question: str, country_code: str | None = None,
                       jurisdiction_code: str | None = None) -> bool:
    """La question relève-t-elle du droit français ?"""
    if (country_code or "").upper() == "FR" or (jurisdiction_code or "").upper().startswith("FR"):
        return True
    return bool(_FRENCH_HINTS.search(question or "") or _PREFIXED_ARTICLE.search(question or ""))


def _code_from_text(text: str) -> str | None:
    for pattern, key in _CODE_NAMES:
        if re.search(pattern, text, re.I):
            return key
    return None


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
        if code:
            refs.append({"code": code, "num": number})

    unique: list[dict[str, str]] = []
    for ref in refs:
        if ref not in unique:
            unique.append(ref)
    return unique[:8]


def normalize_suggested_refs(items) -> list[dict[str, str]]:
    """Valide les articles proposés par le modèle (codes connus, numéros plausibles)."""
    refs: list[dict[str, str]] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip().lower()
        num = re.sub(r"[\s.]", "", str(item.get("num") or "")).upper()
        if code in FRENCH_CODES and re.fullmatch(r"[LRD]?\d{1,4}(?:-\d+){0,3}", num):
            ref = {"code": code, "num": num}
            if ref not in refs:
                refs.append(ref)
    return refs[:8]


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


def article_source(code_key: str, payload: dict) -> dict | None:
    """Met en forme la réponse « getArticleWithIdAndNum » de Légifrance."""
    article = (payload or {}).get("article") or {}
    text = _clean(article.get("texte") or article.get("texteHtml"))
    if not article.get("id") or not text:
        return None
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
        "solution": item.get("solution"),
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
    "DROIT FRANÇAIS : les blocs « Code … art. … — Légifrance » sont le texte officiel "
    "et les blocs « Cass. … » des décisions Judilibre. Fonde la réponse sur ces textes, cite "
    "précisément chaque article (code et numéro) et chaque décision (juridiction, date, numéro). "
    "N'invente aucun article ni aucune décision ; si un point n'est couvert par aucune source "
    "fournie, dis-le explicitement.\n"
)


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
