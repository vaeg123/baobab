"""Liseuse des lois et décrets : texte par articles, chronologie, dispositions modifiées,
décrets d'application.

Sources (Légifrance, API PISTE) :
- `/consult/lawDecree {textId, date}` : version consolidée d'une loi ou d'un décret (LEGITEXT) ;
- `/consult/jorf {textCid}` : texte tel que publié au Journal officiel (JORFTEXT) ;
- `/consult/dossierLegislatif {id}` : exposé des motifs, échéancier des mesures d'application.

Formes relevées en production le 2026-12-12 (loi n° 2008-561, loi n° 2023-1196,
décrets n° 2024-1244 et 2026-1090). Aucun appel réseau ici.
"""

from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser

from baobab.core.french_decisions import _iso_from_ms, _iso_from_text, _paragraphs, _plain
from baobab.core.french_law import FRENCH_CODES, legifrance_url

_TEXT_ID = re.compile(r"^(LEGITEXT|JORFTEXT)\d{12}")
_NEVER = "2999-01-01"

_LINK_LABELS = {"CREE": "Créé", "CREATION": "Créé", "MODIFIE": "Modifié", "MODIFICATION": "Modifié",
                "ABROGE": "Abrogé", "ABROGATION": "Abrogé", "TRANSFERE": "Transféré", "TRANSFERT": "Transféré",
                "DEPLACE": "Déplacé", "DEPLACEMENT": "Déplacé", "RENUMEROTE": "Renuméroté",
                "RENUMEROTATION": "Renuméroté", "ANNULE": "Annulé", "ANNULATION": "Annulé"}
_STATES = {"vigueur": "En vigueur", "vigueur_diff": "En vigueur différée", "abroge": "Abrogé",
           "abroge_diff": "Abrogation différée", "perime": "Périmé", "annule": "Annulé",
           "sans etat juridique": "Tel que publié au Journal officiel"}
_CHAMBERS = ("Sénat", "Assemblée nationale", "Conseil constitutionnel", "Congrès")


def _fold(value: str | None) -> str:
    """Minuscules sans accents : « Echéancier » et « Échéancier », « Abrogé » et « ABROGE »."""
    decomposed = unicodedata.normalize("NFD", value or "")
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn").lower().strip()


def text_id(raw: str | None) -> str | None:
    """« LEGITEXT000019014270_19-06-2008 » → « LEGITEXT000019014270 » ; None si invalide."""
    m = _TEXT_ID.match((raw or "").strip())
    return m.group(0) if m else None


def _ms_or_iso(value) -> str | None:
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        return _iso_from_ms(value)
    value = (value or "")[:10]
    return value if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) and value != _NEVER else None


def _code_key(title: str | None) -> str | None:
    name = (title or "").split(" - ")[0].strip().rstrip(".").lower()
    return next((key for key, code in FRENCH_CODES.items() if code["titre"].lower() == name), None)


def _next_day(iso: str) -> str:
    from datetime import date, timedelta
    return (date.fromisoformat(iso) + timedelta(days=1)).isoformat()


# ─── Travaux préparatoires ───────────────────────────────────────────────────

def parliamentary_steps(prep_work_html: str | None) -> list[dict]:
    """« Sénat : … Discussion … et adoption, …, le 11 juillet 2023 » → étapes datées.

    Le texte Légifrance est une suite de lignes : un nom d'assemblée suivi de « : », puis
    le document examiné, les rapports et la ligne « Discussion … adoption le … »."""
    lines = [l.strip(" ;") for l in _paragraphs(prep_work_html).splitlines() if l.strip()]
    steps: list[dict] = []
    chamber, document, readings = None, None, {}
    for line in lines:
        head = line.rstrip(" :").strip()
        if line.endswith(":") and head in _CHAMBERS:
            chamber, document = head, None
            continue
        if chamber == "Conseil constitutionnel" and re.match(r"D[ée]cision", line):
            steps.append({"date": _iso_from_text(line), "label": "Décision du Conseil constitutionnel",
                          "detail": re.sub(r"\s*publiée au Journal officiel.*$", "", line), "kind": "constitutionnel"})
            continue
        if re.match(r"(Projet|Proposition) de loi", line):
            document = line
            continue
        m = re.search(r"adoption\b.*?\ble\s+(\d{1,2}(?:er)?\s+[a-zéû]+\s+\d{4})", line, re.I)
        if m and chamber:
            readings[chamber] = readings.get(chamber, 0) + 1
            cmp = "commission mixte paritaire" in " ".join(lines[max(0, lines.index(line) - 3):lines.index(line)])
            label = f"{chamber} : adoption" + (" (texte de la commission mixte paritaire)" if cmp else
                                                f" ({readings[chamber]}{'re' if readings[chamber] == 1 else 'e'} lecture)")
            accelerated = "procédure accélérée" in line
            steps.append({"date": _iso_from_text(m.group(1)), "label": label,
                          "detail": "; ".join(x for x in [document, "procédure accélérée engagée" if accelerated else ""] if x),
                          "kind": "parlement"})
    return steps


# ─── Échéancier des mesures d'application ────────────────────────────────────

class _Rows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: list[list[dict]] = []
        self._cell: dict | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self._cell = {"text": "", "url": None}
            self.rows[-1].append(self._cell)
        elif tag == "a" and self._cell is not None and not self._cell["url"]:
            self._cell["url"] = dict(attrs).get("href")
        elif tag == "br" and self._cell is not None:
            self._cell["text"] += " "

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["text"] += data


def application_schedule(echeancier_html: str | None) -> list[dict]:
    """Échéancier du dossier législatif → mesures attendues et décrets publiés."""
    parser = _Rows()
    parser.feed(echeancier_html or "")
    measures = []
    for row in parser.rows:
        cells = [{"text": re.sub(r"\s+", " ", c["text"]).strip(), "url": c["url"]} for c in row]
        if len(cells) < 4 or cells[0]["text"].lower().startswith("article") and cells[1]["text"].lower().startswith("base"):
            continue
        published = cells[3]["text"]
        url = cells[3]["url"]
        jorf = re.search(r"(JORFTEXT\d{12})", url or "")
        deferred = re.search(r"(\d{2})/(\d{2})/(\d{4})", cells[4]["text"]) if len(cells) > 4 else None
        measures.append({
            "article": cells[0]["text"],
            "basis": cells[1]["text"] or None,
            "subject": cells[2]["text"],
            "measure": published or None,
            "measure_id": jorf.group(1) if jorf else None,
            "measure_url": url,
            "measure_date": _iso_from_text(published) if jorf or re.match(r"(Décret|Arrêté|Ordonnance)", published) else None,
            # « Mesure déjà appliquée par un texte réglementaire (existant) : Arrêté du 7 septembre 2001 »
            "existing": bool(re.match(r"mesure d[ée]j[àa] appliqu", _fold(published))),
            "in_force": f"{deferred.group(3)}-{deferred.group(2)}-{deferred.group(1)}" if deferred else None,
        })
    return measures


# ─── Dispositions modifiées par le texte ─────────────────────────────────────

def _articles(sections) -> list[dict]:
    out: list[dict] = []
    for section in sections or []:
        out.extend(section.get("articles") or [])
        out.extend(_articles(section.get("sections")))
    return out


def text_effects(law: dict) -> list[dict]:
    """Liens « créé / modifié / abrogé » des articles du texte vers les codes, regroupés par code."""
    groups: dict[str, dict] = {}
    seen = set()
    for article in _articles(law.get("sections")) + list(law.get("articles") or []):
        for link in article.get("lstLienModification") or []:
            title = _plain(link.get("textTitle"))
            if not title:
                continue
            target = re.sub(r"\s*\((?:VD|Ab|V|VT)\)\s*$", "", title.split(" - ", 1)[1] if " - " in title else title)
            key = (title, link.get("linkType"), link.get("articleNum"))
            if key in seen:
                continue
            seen.add(key)
            code_title = title.split(" - ")[0].strip().rstrip(".")
            code_key = _code_key(title)
            group = groups.setdefault(code_title, {"code": code_title, "code_key": code_key, "items": []})
            effective = _ms_or_iso(link.get("dateDebutCible"))
            group["items"].append({
                "action": _LINK_LABELS.get((link.get("linkType") or "").upper(), (link.get("linkType") or "").capitalize()),
                "target": target,
                "num": re.sub(r"\s", "", link.get("articleNum") or "") or None,
                "effective": effective,
                "by_article": article.get("num"),
            })
    for group in groups.values():
        group["items"].sort(key=lambda i: (i["num"] is None, i["target"]))
    return sorted(groups.values(), key=lambda g: -len(g["items"]))


# ─── Fiche du texte ──────────────────────────────────────────────────────────

def _blocks(sections, level: int = 1) -> list[dict]:
    """Arborescence → titres et articles dans l'ordre de lecture."""
    out: list[dict] = []
    for section in sorted(sections or [], key=lambda s: s.get("intOrdre") or 0):
        title = _plain(section.get("title"))
        if title:
            out.append({"type": "heading", "level": min(level, 4), "text": title})
        for article in sorted(section.get("articles") or [], key=lambda a: a.get("intOrdre") or 0):
            out.append(_article_block(article))
        out.extend(_blocks(section.get("sections"), level + 1))
    return out


def _article_block(article: dict) -> dict:
    state = _fold(article.get("etat"))
    return {
        "type": "article",
        "num": article.get("num") or "",
        "id": article.get("id"),
        "state": _STATES.get(state, (article.get("etat") or "").capitalize()) if state and state != "vigueur" else None,
        "text": _paragraphs(article.get("content")),
        "nota": _paragraphs(article.get("nota")) or None,
        "modified_by": _plain(article.get("modificatorTitle")) or None,
        "modified_on": _ms_or_iso(article.get("modificatorDate")),
    }


def text_sheet(law: dict, dossier: dict | None = None, today: str | None = None) -> dict | None:
    """Réponse `/consult/lawDecree` ou `/consult/jorf` (+ dossier législatif) → fiche de lecture."""
    if not isinstance(law, dict) or not (law.get("cid") or law.get("id")):
        return None
    title = re.sub(r"\s*\(\d\)\s*$", "", _plain(law.get("title")))
    nature = (law.get("nature") or "").upper()
    state_raw = _fold(law.get("jurisState") or law.get("etat"))
    state = _STATES.get(state_raw, (law.get("jurisState") or "").capitalize() or None)
    signed = _ms_or_iso(law.get("dateTexte")) or _iso_from_text(title)
    published = _ms_or_iso(law.get("dateParution"))
    version_start = _ms_or_iso(law.get("dateDebutVersion"))
    version_end = _ms_or_iso(law.get("dateFinVersion"))
    lid = text_id(law.get("id")) or text_id(law.get("cid"))
    jorf_id = text_id(law.get("cid"))

    dossier = (dossier or {}).get("dossierLegislatif") or dossier or {}
    sub = {_fold(_plain(s.get("libelleTexte"))): s for s in dossier.get("dossiers") or [] if isinstance(s, dict)}
    echeancier = next((s.get("contenuDossier") for k, s in sub.items() if k.startswith("echeancier")), None)
    schedule = application_schedule(echeancier or dossier.get("echeancier"))
    effects = text_effects(law)

    # Chronologie
    events: list[dict] = list(parliamentary_steps(law.get("prepWork")))
    if not any(e["kind"] == "constitutionnel" for e in events):
        for label in sub:
            if label.startswith("decision du conseil constitutionnel"):
                original = _plain(sub[label].get("libelleTexte"))
                events.append({"date": _iso_from_text(original), "label": "Décision du Conseil constitutionnel",
                               "detail": original,
                               "kind": "constitutionnel"})
    if signed:
        events.append({"date": signed, "label": "Promulgation" if nature == "LOI" else "Signature",
                       "detail": title, "kind": "texte", "current": True})
    if published:
        events.append({"date": published, "label": "Publication au Journal officiel",
                       "detail": _plain(law.get("jorfText")) or None, "kind": "texte"})
    deferred: dict[str, int] = {}
    for group in effects:
        for item in group["items"]:
            # le lendemain de la publication est l'entrée en vigueur ordinaire, pas un report
            if item["effective"] and published and item["effective"] > _next_day(published):
                deferred[item["effective"]] = deferred.get(item["effective"], 0) + 1
    for date, count in sorted(deferred.items()):
        events.append({"date": date, "label": "Entrée en vigueur différée",
                       "detail": f"{count} modifications de codes prennent effet" if count > 1 else "1 modification de code prend effet",
                       "kind": "vigueur", "future": bool(today and date > today)})
    decrees: dict[str, dict] = {}
    for m in schedule:
        # seules les mesures prises pour ce texte : pas un texte antérieur déjà existant
        if m["existing"] or (m["measure_date"] and signed and m["measure_date"] < signed):
            continue
        if m["measure_id"] and m["measure_id"] not in decrees:
            decrees[m["measure_id"]] = {"date": m["measure_date"], "label": "Mesure d'application publiée",
                                        "detail": m["measure"], "kind": "application", "id": m["measure_id"]}
    events.extend(decrees.values())
    for block in _blocks(law.get("sections")) + [_article_block(a) for a in law.get("articles") or []]:
        if block.get("type") == "article" and block.get("modified_by") and block.get("modified_on"):
            events.append({"date": block["modified_on"], "label": f"Article {block['num']} modifié",
                           "detail": block["modified_by"], "kind": "modification"})
    if state_raw.startswith("abroge") and version_end and version_end != _NEVER:
        events.append({"date": version_end, "label": "Abrogation", "detail": None, "kind": "abrogation"})
    events = sorted([e for e in events if e.get("date")], key=lambda e: e["date"]) + [e for e in events if not e.get("date")]

    blocks = _blocks(law.get("sections")) + [_article_block(a) for a in sorted(
        law.get("articles") or [], key=lambda a: a.get("intOrdre") or 0)]
    pending = [m for m in schedule if not m["measure_id"]]
    names = [a for a in dict.fromkeys(_plain(x) for x in law.get("appellations") or []) if a]
    return {
        "source": "legifrance",
        "id": lid,
        "jorf_id": jorf_id,
        "title": title,
        "nature": nature or None,
        "nor": law.get("nor"),
        "eli": law.get("eli"),
        "names": names,
        "state": state,
        "signed": signed,
        "published": published,
        "jorf": _plain(law.get("jorfText")) or None,
        "version_start": version_start,
        "version_end": version_end if version_end != _NEVER else None,
        "quick": ", ".join(x for x in [
            title,
            f"publié au {_plain(law.get('jorfText'))}" if law.get("jorfText") else "",
            state or "",
        ] if x),
        "visa": _paragraphs(law.get("visa")) or None,
        "notice": _paragraphs(law.get("notice")) or None,
        "signers": _paragraphs(law.get("signers")) or None,
        "nota": _paragraphs(law.get("nota")) or None,
        "prep_work": _paragraphs(law.get("prepWork")) or None,
        "motives": _paragraphs(dossier.get("exposeMotif")) or None,
        "chronology": events,
        "effects": effects,
        "schedule": schedule,
        "schedule_pending": len(pending),
        "blocks": blocks,
        "article_count": sum(1 for b in blocks if b["type"] == "article"),
        "url": legifrance_url(jorf_id) or legifrance_url(lid),
        "consolidated_url": legifrance_url(lid) if lid and lid.startswith("LEGITEXT") else None,
    }

