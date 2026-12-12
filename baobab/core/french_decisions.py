"""Liseuse des décisions françaises : texte découpé, chronologie de l'affaire, visas.

Deux sources :
- Judilibre (ordre judiciaire : Cour de cassation, cours d'appel, tribunaux,
  conseils de prud'hommes) : texte pseudonymisé découpé en zones, décision
  attaquée, frise (`timeline`), décision suivante, visas, documents associés ;
- Légifrance (`/consult/juri` : Conseil d'État et juridictions administratives,
  Conseil constitutionnel, juridictions financières, fonds JURI ; `/consult/cnil`).

Aucun appel réseau ici : ce module met en forme les réponses, la route
`/api/v1/legal-fr/decision` se charge des appels.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime

from baobab.core.french_law import (
    FRENCH_CODES,
    plausible_date,
    _CHAMBERS,
    _JURISDICTIONS,
    _code_from_text,
    legifrance_url,
    location_label,
)

_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre"]
_MONTH_NUMBERS = {name: i + 1 for i, name in enumerate(_MONTHS)} | {"fevrier": 2, "aout": 8, "decembre": 12}

# Zones Judilibre, dans l'ordre de lecture.
_ZONES = [
    ("introduction", "En-tête"),
    ("expose", "Exposé du litige"),
    ("moyens", "Moyens"),
    ("motivations", "Motivation"),
    ("dispositif", "Dispositif"),
    ("annexes", "Annexes"),
]

_PUBLICATION = {"b": "Publié au Bulletin", "r": "Publié au Rapport", "l": "Lettres de chambre",
                "c": "Communiqué de presse", "n": "Non publié"}
_SOLUTIONS = {"rejet": "Rejet", "cassation": "Cassation", "cassation_partielle": "Cassation partielle",
              "annulation": "Annulation", "irrecevabilite": "Irrecevabilité", "non-lieu": "Non-lieu à statuer",
              "qpc": "QPC", "avis": "Avis", "designation": "Désignation", "renvoi": "Renvoi",
              "other": ""}
_FILE_TYPES = {"prep_rapp": "Rapport du conseiller rapporteur", "prep_avis": "Avis de l'avocat général",
               "prep_oral": "Avis oral", "comm_comm": "Communiqué", "comm_note": "Note explicative",
               "comm_nora": "Notice au rapport annuel", "comm_lett": "Lettre de chambre",
               "comm_trad": "Traduction"}
_RECUEIL = {"A": "Publié au recueil Lebon", "B": "Mentionné dans les tables du recueil Lebon",
            "C": "Inédit au recueil Lebon"}


def long_date(iso: str | None) -> str:
    """2026-12-10 → « 10 décembre 2026 » ; 2026-12-01 → « 1er décembre 2026 »."""
    try:
        year, month, day = (int(part) for part in (iso or "")[:10].split("-"))
        name = _MONTHS[month - 1]
    except (ValueError, IndexError):
        return ""
    return f"{'1er' if day == 1 else day} {name} {year}"


def _iso_from_text(text: str) -> str | None:
    """« 27 novembre 2023 » ou « 1er juillet 2022 » → ISO ; None sinon."""
    m = re.search(r"\b(\d{1,2})(?:er)?\s+([a-zéû]+)\s+(\d{4})\b", text or "", re.I)
    if not m:
        return None
    month = _MONTH_NUMBERS.get(m.group(2).lower())
    if not month:
        return None
    return f"{int(m.group(3)):04d}-{month:02d}-{int(m.group(1)):02d}"


def _iso_from_ms(value) -> str | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=UTC).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _plain(text: str | None) -> str:
    """HTML → texte brut sur une ligne."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _paragraphs(text_html: str | None) -> str:
    """HTML Légifrance → texte brut en paragraphes."""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text_html or "")
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _one_line(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\n", " — ")).strip(" —")


# ─── Visas ────────────────────────────────────────────────────────────────────

def visa_entries(visas) -> list[dict]:
    """Visas Judilibre (HTML avec liens Légifrance) → texte et articles ouvrables en fiche.

    « Articles <a>1646-1</a> et <a>2270</a> du code civil » → articles 1646-1 et 2270,
    code civil (fiche article de Baobab si le code est connu)."""
    entries = []
    for visa in visas or []:
        raw = (visa or {}).get("title") if isinstance(visa, dict) else str(visa or "")
        text = _plain(raw)
        if not text:
            continue
        nums = [_plain(n) for n in re.findall(r"<a[^>]*>(.*?)</a>", raw or "", re.S)]
        if not nums:
            nums = re.findall(r"\b([LRD]\.?\s?\d{1,4}(?:-\d+)*|\d{1,4}(?:-\d+)+)\b", text)
        code_key = _code_from_text(text)
        articles = []
        for num in nums:
            num = re.sub(r"[\s.]", "", num).upper()
            if re.fullmatch(r"[LRD]?\d{1,4}(?:-\d+){0,3}", num):
                articles.append({"num": num, "code": code_key if code_key in FRENCH_CODES else None})
        entries.append({"text": text, "articles": articles})
    return entries


# ─── Chronologie ─────────────────────────────────────────────────────────────

def _event_from_link(link: dict, role: str) -> dict | None:
    if not isinstance(link, dict):
        return None
    date = (link.get("date") or "")[:10] or None
    title = _one_line(link.get("title"))
    jurisdiction = _one_line(link.get("jurisdiction")) or title
    chamber = _one_line(link.get("chamber"))
    if not (date or title):
        return None
    ident = link.get("id") or (link.get("url") if re.fullmatch(r"[0-9a-f]{24}", link.get("url") or "") else None)
    return {
        "date": date,
        "court": jurisdiction,
        "chamber": chamber,
        "number": link.get("number") or None,
        "solution": _one_line(link.get("solution")) or None,
        "role": role,
        "id": ident,
        "ongoing": bool(link.get("ongoing")),
    }


def deferred_decision_from_text(text: str | None) -> dict | None:
    """« Décision déférée à la Cour : Jugement du 12 janvier 2024 - Tribunal judiciaire de Paris - RG n° 21/1234 »."""
    flat = re.sub(r"\s+", " ", text or "")
    m = re.search(r"D[ée]cision d[ée]f[ée]r[ée]e(?: [àa] la [Cc]our)?\s*:\s*(.{10,300}?)(?=\s(?:APPELANT|INTIM|REQU[ÉE]RANT|DEMANDEUR|D[ÉE]FENDEUR|PARTIES|COMPOSITION|ENTRE|DÉBATS|DEBATS)|$)", flat)
    if not m:
        return None
    description = m.group(1).strip(" .-:")
    if len(description) > 240:  # pas de rubrique suivante reconnue : couper après la date
        cut = re.search(r"\d{4}\b", description)
        description = description[: cut.end()] if cut else description[:240]
    number = re.search(r"\b(?:RG|R\.G\.|n°)\s*(?:n°\s*)?([0-9]{2}/[0-9]{3,6}|[0-9A-Z\-/]{5,})", description)
    return {
        "date": _iso_from_text(description),
        "court": description,
        "chamber": None,
        "number": number.group(1) if number else None,
        "solution": None,
        "role": "Décision attaquée (d'après le texte)",
        "id": None,
        "ongoing": False,
    }


def build_chronology(decision: dict, current: dict) -> list[dict]:
    """Décision attaquée, étapes de la frise, cette décision, décision suivante — par date."""
    events: list[dict] = []
    contested = _event_from_link(decision.get("contested"), "Décision attaquée")
    if contested:
        events.append(contested)
    elif decision.get("jurisdiction") != "cc":
        from_text = deferred_decision_from_text(decision.get("text"))
        if from_text:
            events.append(from_text)
    for link in decision.get("timeline") or []:
        event = _event_from_link(link, "Étape de la procédure")
        if event:
            events.append(event)
    forward = _event_from_link(decision.get("forward"), "Décision suivante")
    if forward:
        events.append(forward)

    def same_as_current(event: dict) -> bool:
        if event.get("id") and event["id"] == current.get("id"):
            return True
        if event.get("date") != current.get("date"):
            return False
        numbers = {re.sub(r"\W", "", n or "").lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for n in current.get("numbers") or []}
        return re.sub(r"\W", "", event.get("number") or "").lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") in numbers or not event.get("number")

    merged: list[dict] = []
    for event in events:
        if same_as_current(event):
            continue
        twin = next((e for e in merged if e["date"] == event["date"] and (e["number"] == event["number"] or e["court"] == event["court"])), None)
        if twin:
            # garder la version la plus précise (rôle « attaquée », identifiant ouvrable)
            if not twin.get("id") and event.get("id"):
                twin["id"] = event["id"]
            continue
        merged.append(event)
    merged.append({
        "date": current.get("date"), "court": current.get("court"), "chamber": current.get("chamber"),
        "number": current.get("number"), "solution": current.get("solution"), "role": "Cette décision",
        "id": current.get("id"), "ongoing": False, "current": True,
    })
    return sorted(merged, key=lambda e: (e.get("date") or "9999", 0 if e.get("role") != "Cette décision" else 1))


# ─── Fiche Judilibre ─────────────────────────────────────────────────────────

def _sections_from_zones(text: str, zones: dict | None) -> list[dict]:
    sections = []
    for key, label in _ZONES:
        parts = [text[s.get("start", 0):s.get("end", 0)].strip()
                 for s in (zones or {}).get(key) or [] if isinstance(s, dict)]
        body = "\n\n".join(p for p in parts if p)
        if body:
            sections.append({"key": key, "label": label, "text": body})
    covered = sum(len(s["text"]) for s in sections)
    if not sections or covered < 0.5 * len(text.strip()):
        return [{"key": "texte", "label": "Texte intégral", "text": text.strip()}]
    return sections


def judilibre_sheet(decision: dict, locations: dict[str, str] | None = None) -> dict:
    """Réponse Judilibre `/decision` → fiche de lecture."""
    decision = {**decision, "decision_date": plausible_date(decision.get("decision_date"))}
    code = decision.get("jurisdiction") or ""
    place = location_label(decision.get("location"), locations) if code != "cc" else ""
    court_full = (locations or {}).get(decision.get("location") or "") or (
        "Cour de cassation" if code == "cc" else f"{_JURISDICTIONS.get(code, code.upper())} {place}".strip())
    chamber_key = decision.get("chamber") or ""
    chamber = _CHAMBERS.get(chamber_key, "") if code == "cc" else chamber_key
    solution = decision.get("solution_alt") if decision.get("solution") == "other" else (
        _SOLUTIONS.get(decision.get("solution") or "", (decision.get("solution") or "").replace("_", " ").capitalize()))
    numbers = decision.get("numbers") or ([decision["number"]] if decision.get("number") else [])
    short_court = "Cass." if code == "cc" else f"{_JURISDICTIONS.get(code, code.upper())} {place}".strip()
    ref = ", ".join(p for p in [" ".join(x for x in [short_court, chamber if code == "cc" else ""] if x),
                                long_date(decision.get("decision_date")),
                                f"n° {decision['number']}" if decision.get("number") else ""] if p)
    text = decision.get("text") or ""
    summaries = []
    for block in decision.get("titlesAndSummaries") or []:
        if isinstance(block, dict) and (block.get("titles") or block.get("summary")):
            summaries.append({"titles": [_plain(t) for t in block.get("titles") or []],
                              "summary": _plain(block.get("summary"))})
    if not summaries and (decision.get("summary") or decision.get("themes")):
        summaries.append({"titles": [_plain(t) for t in decision.get("themes") or []],
                          "summary": _plain(decision.get("summary"))})
    current = {"id": decision.get("id"), "date": decision.get("decision_date"), "court": court_full,
               "chamber": chamber or None, "number": decision.get("number"), "numbers": numbers,
               "solution": solution or None}
    return {
        "source": "judilibre",
        "id": decision.get("id"),
        "ref": ref,
        "court": court_full,
        "jurisdiction": code,
        "location": decision.get("location"),
        "chamber": chamber or None,
        "formation": decision.get("formation"),
        "date": decision.get("decision_date"),
        "number": decision.get("number"),
        "numbers": numbers,
        "ecli": decision.get("ecli"),
        "type": decision.get("type"),
        "solution": solution or None,
        "publication": [_PUBLICATION[p] for p in decision.get("publication") or [] if p in _PUBLICATION and p != "n"],
        "bulletin": decision.get("bulletin"),
        "particular_interest": bool(decision.get("particularInterest")),
        "partial": bool(decision.get("partial")),
        "summaries": summaries,
        "sections": _sections_from_zones(text, decision.get("zones")),
        "visas": visa_entries(decision.get("visa")),
        "chronology": build_chronology(decision, current),
        "related": [e for e in (_event_from_link(r, "Rapprochement") for r in decision.get("rapprochements") or []) if e],
        "files": [{"name": _FILE_TYPES.get(f.get("type"), f.get("name") or "Document"),
                   "url": f.get("rawUrl") or f.get("url"), "size": f.get("size"), "date": f.get("date")}
                  for f in decision.get("files") or [] if isinstance(f, dict) and (f.get("rawUrl") or f.get("url"))],
        "url": f"https://www.courdecassation.fr/decision/{decision.get('id')}",
    }


# ─── Fiche Légifrance (juri / cnil) ──────────────────────────────────────────

def legifrance_decision_sheet(payload: dict) -> dict | None:
    """Réponse Légifrance `/consult/juri` ou `/consult/cnil` → fiche de lecture."""
    t = (payload or {}).get("text") or {}
    if not t.get("id"):
        return None
    date = _iso_from_ms(t.get("dateTexte")) or _iso_from_ms(t.get("dateDecision"))
    court = _one_line(t.get("juridiction")) or ("CNIL" if (t.get("id") or "").startswith("CNIL") else "")
    body = _paragraphs(t.get("texteHtml")) or (t.get("texte") or "").strip()
    summaries = []
    for item in t.get("sommaire") or []:
        if not isinstance(item, dict):
            continue
        summary = _plain(item.get("resumePrincipal") or item.get("abstrats"))
        if summary:
            summaries.append({"titles": [], "summary": summary})
    titrages = [_plain(x.get("titre") if isinstance(x, dict) else x) for x in t.get("titrages") or []]
    if titrages and summaries:
        summaries[0]["titles"] = [x for x in titrages if x]
    attacked = t.get("decisionAttaquee")
    chronology = []
    if isinstance(attacked, dict) and (attacked.get("formation") or attacked.get("date")):
        chronology.append({"date": _iso_from_ms(attacked.get("date")), "court": _one_line(attacked.get("formation")),
                           "chamber": None, "number": None, "solution": None, "role": "Décision attaquée",
                           "id": None, "ongoing": False})
    elif isinstance(attacked, str) and attacked.strip():
        chronology.append({"date": _iso_from_text(attacked), "court": _one_line(attacked), "chamber": None,
                           "number": None, "solution": None, "role": "Décision attaquée", "id": None, "ongoing": False})
    chronology.append({"date": date, "court": court, "chamber": _one_line(t.get("formation")) or None,
                       "number": t.get("num") or None, "solution": _one_line(t.get("solution")) or None,
                       "role": "Cette décision", "id": t.get("id"), "ongoing": False, "current": True})
    publication = [_RECUEIL[t["publicationRecueil"]]] if t.get("publicationRecueil") in _RECUEIL else []
    visas = [{"text": _plain(link.get("title")), "articles": []}
             for link in t.get("liens") or [] if isinstance(link, dict) and _plain(link.get("title"))]
    if t.get("visas"):
        visas.insert(0, {"text": _plain(t.get("visas")), "articles": []})
    cited = _paragraphs(t.get("citationJpHtml")) or _plain(t.get("citationJp"))
    return {
        "source": "legifrance",
        "id": t.get("id"),
        "ref": _one_line(t.get("titre")) or t.get("id"),
        "court": court,
        "jurisdiction": None,
        "chamber": _one_line(t.get("formation")) or None,
        "date": date,
        "number": t.get("num") or t.get("numeroAffaire") or None,
        "numbers": [n for n in [t.get("num")] if n],
        "ecli": t.get("ecli"),
        "solution": _one_line(t.get("solution")) or None,
        "publication": publication,
        "particular_interest": False,
        "partial": False,
        "summaries": summaries,
        "sections": [{"key": "texte", "label": "Texte intégral", "text": body}] if body else [],
        "visas": visas,
        "cited_case_law": cited or None,
        "chronology": sorted(chronology, key=lambda e: e.get("date") or "9999"),
        "related": [],
        "files": [],
        "url": legifrance_url(t.get("id")) or legifrance_url(t.get("cid")),
    }


# ─── Suites de l'affaire retrouvées par citation ─────────────────────────────

def _with_article(label: str) -> str:
    """« Cour d'appel de Paris » → « la cour d'appel de Paris » ; « Tribunal judiciaire de Lyon » → « le tribunal… »."""
    lowered = label[:1].lower() + label[1:]
    feminine = lowered.startswith(("cour", "chambre"))
    return f"{'la' if feminine else 'le'} {lowered}"


def _next_day(iso: str | None) -> str | None:
    try:
        from datetime import date, timedelta
        return (date.fromisoformat((iso or "")[:10]) + timedelta(days=1)).isoformat()
    except ValueError:
        return None


def _highlights(item: dict) -> list[str]:
    """Passages surlignés d'un résultat Judilibre, en minuscules, sans balises."""
    raw = item.get("highlights") or {}
    values: list[str] = []
    if isinstance(raw, dict):
        for v in raw.values():
            values.extend(v if isinstance(v, list) else [v])
    elif isinstance(raw, list):
        for entry in raw:
            v = entry.get("value") if isinstance(entry, dict) else entry
            values.extend(v if isinstance(v, list) else [v])
    out = []
    for v in values:
        text = re.sub(r"<[^>]+>", "", str(v or "")).replace("’", "'")
        out.append(re.sub(r"\s+", " ", text).lower())
    return out


def cites(item: dict, query: dict) -> bool:
    """Le résultat cite-t-il vraiment la décision ? (la recherche « exacte » de Judilibre
    n'est pas stricte : vérification sur les passages surlignés)."""
    passages = _highlights(item)
    if not passages and not query.get("number"):
        return True  # pas de passage renvoyé : le contrôle du numéro d'affaire tranchera
    if query.get("number"):
        return any(query["number"] in p for p in passages)
    date, place = query.get("date_words", ""), query.get("place", "")
    if not date or not place:
        return False
    for p in passages:
        for m in re.finditer(re.escape(date), p):
            window = p[max(0, m.start() - 160): m.end() + 160]
            if place in window:
                return True
    return False


def _norm_number(value: str | None) -> str:
    return re.sub(r"\W", "", value or "").lower()


def same_case(candidate: dict, sheet: dict) -> bool:
    """La décision postérieure (réponse `/decision` complète) vise-t-elle bien celle-ci ?

    Une grande cour rend des dizaines de décisions le même jour : la date et la ville ne
    suffisent pas. On exige le même identifiant ou le même numéro (RG) dans la décision
    attaquée, ou ce numéro dans le texte (« Décision déférée … RG n° 19/14773 »)."""
    number = _norm_number(sheet.get("number"))
    contested = candidate.get("contested") if isinstance(candidate.get("contested"), dict) else {}
    if contested.get("id") and contested.get("id") == sheet.get("id"):
        return True
    if not number or len(number) < 4:
        return False
    if _norm_number(contested.get("number")) == number:
        return True
    text = re.sub(r"\s*/\s*", "/", candidate.get("text") or "")
    raw = re.sub(r"\s*/\s*", "/", sheet.get("number") or "")
    return bool(raw) and re.search(r"(?<![\w/])" + re.escape(raw) + r"(?![\w/])", text, re.I) is not None


def followup_queries(sheet: dict) -> list[dict]:
    """Recherches exactes qui retrouvent les décisions postérieures citant celle-ci.

    - arrêt de la Cour de cassation : décisions citant le numéro de pourvoi (renvoi, second pourvoi) ;
    - arrêt d'une cour d'appel : pourvoi (« … rendu le 10 décembre 2026 par la cour d'appel de Paris ») ;
    - jugement d'un tribunal ou d'un conseil de prud'hommes : appel."""
    date = long_date(sheet.get("date"))
    court = sheet.get("court") or ""
    code = sheet.get("jurisdiction")
    if sheet.get("source") != "judilibre" or not date:
        return []
    if code == "cc":
        number = sheet.get("number") or ""
        if not re.fullmatch(r"\d{2}-\d{2}\.\d{3}", number):
            return []
        return [{"query": number, "jurisdiction": ["ca", "cc"], "role": "Cite ce pourvoi (renvoi, nouveau pourvoi…)",
                 "number": number, "date_start": _next_day(sheet.get("date"))}]
    if not court or court.upper() == court:
        return []
    target = ["cc"] if code == "ca" else ["ca"]
    role = "Pourvoi en cassation" if code == "ca" else "Appel"
    place = location_label(sheet.get("location"), {sheet.get("location") or "": court}).lower().replace("’", "'")
    common = {"jurisdiction": target, "role": role, "date_words": date.lower(), "place": place,
              "date_start": _next_day(sheet.get("date"))}
    queries = [
        {"query": f"{date} par {_with_article(court)}", **common},
        {"query": f"{date} {court}", **common},
    ]
    if code == "ca":
        # forme des arrêts de cassation : « Selon l'arrêt attaqué (Aix-en-Provence, 7 juillet 2022) »
        town = location_label(sheet.get("location"), {sheet.get("location") or "": court})
        if town:
            queries.insert(0, {"query": f"{town}, {date}", **common})
    return queries
