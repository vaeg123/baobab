"""Export Word (.docx) d'une analyse ou d'une qualification de faits (lot D2).

Un fichier .docx est une archive ZIP de fichiers XML : il est produit ici avec la bibliothèque
standard, sans dépendance. Rien n'est enregistré : le document est construit à partir du résultat
affiché à l'avocat et renvoyé aussitôt.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from xml.sax.saxutils import escape

# ─── Construction du document ────────────────────────────────────────────────

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""

_ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:lang w:val="fr-FR"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="200"/></w:pPr><w:rPr><w:b/><w:color w:val="1F2937"/><w:sz w:val="36"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="280" w:after="100"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:color w:val="8A5A12"/><w:sz w:val="28"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:sz w:val="24"/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="1D4ED8"/><w:u w:val="single"/></w:rPr></w:style>
</w:styles>"""

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' \
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
_CLEAN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _text(value) -> str:
    return _CLEAN.sub("", str(value if value is not None else "")).strip()


def _runs(text: str, *, italic: bool = False, small: bool = False) -> str:
    """Texte avec **gras** markdown → suite de <w:r>."""
    out = []
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if not part:
            continue
        props = ("<w:b/>" if i % 2 else "") + ("<w:i/>" if italic else "") + ('<w:color w:val="555555"/><w:sz w:val="18"/>' if small else "")
        out.append(f'<w:r>{f"<w:rPr>{props}</w:rPr>" if props else ""}<w:t xml:space="preserve">{escape(part)}</w:t></w:r>')
    return "".join(out)


class DocxBuilder:
    def __init__(self) -> None:
        self.body: list[str] = []
        self.links: list[str] = []

    def title(self, text: str) -> None:
        self.body.append(f'<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr>{_runs(_text(text))}</w:p>')

    def heading(self, text: str, level: int = 1) -> None:
        self.body.append(f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>{_runs(_text(text))}</w:p>')

    def paragraph(self, text: str, *, italic: bool = False, small: bool = False) -> None:
        if _text(text):
            self.body.append(f"<w:p>{_runs(_text(text), italic=italic, small=small)}</w:p>")

    def bullet(self, text: str, level: int = 0) -> None:
        if _text(text):
            indent = 360 + 360 * level
            self.body.append(f'<w:p><w:pPr><w:spacing w:after="60"/><w:ind w:left="{indent}" w:hanging="240"/></w:pPr>'
                             f'{_runs("• " + _text(text))}</w:p>')

    def link(self, label: str, url: str, prefix: str = "") -> None:
        if not url or not re.match(r"^https?://", url):
            self.bullet(prefix + label)
            return
        self.links.append(url)
        rid = f"rIdL{len(self.links)}"
        self.body.append(
            f'<w:p><w:pPr><w:spacing w:after="60"/><w:ind w:left="360" w:hanging="240"/></w:pPr>{_runs("• " + _text(prefix))}'
            f'<w:hyperlink r:id="{rid}"><w:r><w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>'
            f'<w:t xml:space="preserve">{escape(_text(label))}</w:t></w:r></w:hyperlink></w:p>')

    def markdown(self, text: str) -> None:
        """Paragraphes, listes « - » et intertitres « # » du texte rédigé par le modèle."""
        for line in _text(text).split("\n"):
            line = line.strip()
            if not line:
                continue
            if re.match(r"^#{1,4}\s+", line):
                self.heading(re.sub(r"^#{1,4}\s+", "", line), 2)
            elif re.match(r"^[-*•]\s+", line):
                self.bullet(re.sub(r"^[-*•]\s+", "", line))
            elif re.match(r"^\d+[.)]\s+", line):
                self.bullet(line)
            else:
                self.paragraph(line)

    def build(self, title: str) -> bytes:
        document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {_W}><w:body>'
                    + "".join(self.body)
                    + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                      '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" w:header="708" w:footer="708" w:gutter="0"/>'
                      "</w:sectPr></w:body></w:document>")
        rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rIdS" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                + "".join(f'<Relationship Id="rIdL{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                          f'Target="{escape(url, {chr(34): "&quot;"})}" TargetMode="External"/>' for i, url in enumerate(self.links, 1))
                + "</Relationships>")
        core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>' + escape(_text(title)[:200]) + "</dc:title>"
                "<dc:creator>Baobab</dc:creator></cp:coreProperties>")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", _CONTENT_TYPES)
            z.writestr("_rels/.rels", _ROOT_RELS)
            z.writestr("word/document.xml", document)
            z.writestr("word/styles.xml", _STYLES)
            z.writestr("word/_rels/document.xml.rels", rels)
            z.writestr("docProps/core.xml", core)
        return buffer.getvalue()


# ─── Contenu ─────────────────────────────────────────────────────────────────

# Rubriques des fiches dans l'ordre de lecture ; les autres champs sont rendus ensuite, tels quels.
_FICHE_FIELDS = [
    ("reponse_directe", "Réponse"), ("principe", "Principe"), ("identite", "Identification"),
    ("introduction", "Introduction"), ("explication", "Explication"), ("texte_article", "Texte"),
    ("corps", "Développement"), ("developpement", "Développement"), ("etapes", "Étapes"),
    ("points_cles", "Points clés"), ("positions", "Positions"), ("juges", "Motifs des juges"),
    ("jurisprudence", "Jurisprudence"), ("jurisprudence_associee", "Jurisprudence associée"),
    ("textes_applicables", "Textes applicables"), ("textes_lies", "Textes liés"), ("delais", "Délais"),
    ("sanctions", "Sanctions"), ("cout_indicatif", "Coût indicatif"), ("organisme_competent", "Organisme compétent"),
    ("applicabilite", "Applicabilité"), ("points_attention", "Points d'attention"), ("historique", "Historique"),
    ("passe", "Avant"), ("present", "Aujourd'hui"), ("futur", "Évolutions"), ("solidite", "Solidité"),
    ("conclusion", "Conclusion"), ("limites", "Limites"), ("avertissement", "Avertissement"),
]
_SKIP = {"type", "titre", "domaine", "vigilance", "trajectoire", "schema", "reference"}
_ETATS = {"expire": "expiré", "proche": "échéance proche", "en_cours": "en cours", "a_calculer": "à calculer"}
_STATUTS = {"verifie": "vérifié", "introuvable": "introuvable : à vérifier", "non_controle": "non contrôlé : à vérifier",
            "hors_limite": "non vérifié (limite atteinte) : à vérifier"}
_ITEM_TITLE = ("titre", "ref", "label", "objet", "condition", "question", "fait", "numero")


def _date_fr(value) -> str:
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return _text(value)


def _value(doc: DocxBuilder, value, level: int = 0) -> None:
    """Rendu générique : texte, liste ou objet."""
    if value is None or value == "" or value == []:
        return
    if isinstance(value, str):
        doc.markdown(value) if level == 0 else doc.bullet(value, level)
    elif isinstance(value, (int, float)):
        doc.paragraph(str(value)) if level == 0 else doc.bullet(str(value), level)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                head = next((_text(item[k]) for k in _ITEM_TITLE if item.get(k)), "")
                rest = [f"{_text(v)}" for k, v in item.items()
                        if k not in _ITEM_TITLE and k not in {"id", "numero"} and isinstance(v, (str, int, float)) and _text(v)]
                doc.bullet((f"**{head}**" + (" — " if rest else "") if head else "") + " ; ".join(rest), level)
            else:
                doc.bullet(_text(item), level)
    elif isinstance(value, dict):
        for key, sub in value.items():
            if isinstance(sub, (str, int, float)) and _text(sub):
                doc.bullet(f"**{key.replace('_', ' ').capitalize()}** : {_text(sub)}", level)
            elif sub:
                doc.bullet(f"**{key.replace('_', ' ').capitalize()}**", level)
                _value(doc, sub, level + 1)


def _deadlines(doc: DocxBuilder, items: list) -> None:
    for d in items or []:
        if not isinstance(d, dict):
            continue
        parts = [f"**{_text(d.get('objet') or 'Délai')}**"]
        if d.get("duree"):
            parts.append(_text(d["duree"]))
        if d.get("point_de_depart"):
            parts.append(f"à compter du {_date_fr(d['point_de_depart'])}")
        elif d.get("point_de_depart_libelle"):
            parts.append(f"à compter de : {_text(d['point_de_depart_libelle'])}")
        if d.get("echeance"):
            parts.append(f"échéance le **{_date_fr(d['echeance'])}**")
        etat = _ETATS.get(d.get("etat"), "")
        if etat:
            parts.append(etat + (f" ({d['jours_restants']} jours)" if d.get("jours_restants") is not None and d.get("etat") != "expire" else ""))
        if d.get("fondement"):
            parts.append(f"fondement : {_text(d['fondement'])}")
        doc.bullet(" — ".join(parts))


def _vigilance(doc: DocxBuilder, vigilance) -> None:
    if not vigilance:
        return
    doc.heading("Points de vigilance")
    if isinstance(vigilance, list):  # qualification : liste de points
        for item in vigilance:
            doc.bullet(_text(item))
        return
    if vigilance.get("delais"):
        doc.heading("Délais", 2)
        _deadlines(doc, vigilance["delais"])
    for key, label in (("prealables", "Préalables"), ("competence", "Juridiction compétente"), ("preuve", "Preuve")):
        if vigilance.get(key):
            doc.heading(label, 2)
            _value(doc, vigilance[key])
    doc.paragraph("Les échéances sont calculées par Baobab à partir des faits indiqués : vérifiez le point de départ et les causes "
                  "d'interruption ou de suspension avant de vous y fier.", italic=True, small=True)


def _header(doc: DocxBuilder, title: str, kind: str, today: date, facts_date: dict | None, question: str | None) -> None:
    doc.title(title or kind)
    doc.paragraph(f"{kind} établie par Baobab le {today.strftime('%d/%m/%Y')}", italic=True, small=True)
    if facts_date and facts_date.get("date"):
        origin = "saisie" if facts_date.get("origin") == "saisie" else "déduite de la question, à vérifier"
        doc.paragraph(f"**Droit applicable aux faits du {_date_fr(facts_date['date'])}** ({origin}).")
    if question:
        doc.heading("Question")
        doc.markdown(question)


def _sources(doc: DocxBuilder, sources: list) -> None:
    if not sources:
        return
    doc.heading("Sources officielles")
    for s in sources:
        if not isinstance(s, dict) or not s.get("ref"):
            continue
        extra = []
        if s.get("role") == "current":
            extra.append("version actuelle")
        elif s.get("valid_from"):
            extra.append(f"version du {_date_fr(s['valid_from'])}")
        if s.get("landmark"):
            extra.append("arrêt de principe")
        doc.link(_text(s["ref"]) + (f" ({', '.join(extra)})" if extra else ""), _text(s.get("url")))


_DISCLAIMER = ("Document de travail produit avec l'assistance d'une intelligence artificielle à partir des sources officielles "
               "citées (Légifrance, Judilibre, DILA). Il ne constitue pas une consultation : vérifiez les textes, leur version "
               "applicable et la jurisprudence avant tout usage.")


def analysis_docx(data: dict, today: date | None = None) -> tuple[bytes, str]:
    today = today or date.today()
    fiche = data.get("fiche") if isinstance(data.get("fiche"), dict) else {}
    title = _text(fiche.get("titre")) or "Analyse juridique"
    doc = DocxBuilder()
    _header(doc, title, "Analyse", today, data.get("facts_date"), data.get("question"))
    if fiche.get("domaine"):
        doc.paragraph(_text(fiche["domaine"]), italic=True)
    if fiche:
        shown = set()
        for key, label in _FICHE_FIELDS:
            if fiche.get(key) and key not in shown:
                shown.add(key)
                if key == "corps" and fiche.get("developpement"):
                    shown.add("developpement")
                doc.heading(label)
                _value(doc, fiche[key])
        for key, value in fiche.items():
            if key not in shown and key not in _SKIP and value:
                doc.heading(key.replace("_", " ").capitalize())
                _value(doc, value)
        _vigilance(doc, fiche.get("vigilance"))
    elif data.get("analysis"):
        doc.heading("Analyse")
        doc.markdown(data["analysis"])
    unverified = data.get("unverified_citations") or []
    if unverified:
        doc.heading("À vérifier")
        doc.paragraph("Références citées dans la réponse sans figurer dans les sources officielles réunies par Baobab : "
                      + " · ".join(_text(u) for u in unverified))
    _sources(doc, data.get("official_sources") or [])
    doc.paragraph(_DISCLAIMER, italic=True, small=True)
    return doc.build(title), title


_SOLIDITES = {"forte": "solide", "moyenne": "à étayer", "faible": "fragile"}
_CONDITIONS = {"etabli": "établi", "a_prouver": "à prouver", "douteux": "douteux"}


def qualification_docx(data: dict, today: date | None = None) -> tuple[bytes, str]:
    today = today or date.today()
    title = "Qualification des faits"
    doc = DocxBuilder()
    _header(doc, title, "Qualification", today, data.get("date_faits"), data.get("facts"))
    if data.get("faits_retenus"):
        doc.heading("Faits retenus")
        for f in data["faits_retenus"]:
            doc.bullet((f"{_date_fr(f['date'])} — " if f.get("date") else "") + _text(f.get("fait")))
    for i, q in enumerate(data.get("qualifications") or [], 1):
        doc.heading(f"{i}. {_text(q.get('titre'))}")
        if q.get("solidite"):
            doc.paragraph(f"**Piste {_SOLIDITES.get(q['solidite'], q['solidite'])}**" + (f" — {_text(q['pourquoi'])}" if q.get("pourquoi") else ""))
        if q.get("fondements"):
            doc.heading("Fondements", 2)
            for f in q["fondements"]:
                doc.link(_text(f.get("label")), _text(f.get("url")), prefix=f"[{_STATUTS.get(f.get('status'), 'à vérifier')}] ")
        if q.get("arrets"):
            doc.heading("Jurisprudence", 2)
            for a in q["arrets"]:
                doc.bullet(f"[{_STATUTS.get(a.get('status'), 'à vérifier')}] {_text(a.get('label'))}")
        if q.get("conditions"):
            doc.heading("Conditions", 2)
            for c in q["conditions"]:
                detail = " ; ".join(_text(c[k]) for k in ("faits", "preuves") if c.get(k))
                doc.bullet(f"**{_text(c.get('condition'))}** ({_CONDITIONS.get(c.get('etat'), 'à prouver')})" + (f" — {detail}" if detail else ""))
        if q.get("delais"):
            doc.heading("Délais", 2)
            _deadlines(doc, q["delais"])
        if q.get("juridiction"):
            doc.heading("Juridiction", 2)
            doc.paragraph(_text(q["juridiction"]))
        if q.get("prealables"):
            doc.heading("Préalables", 2)
            _value(doc, q["prealables"])
    if data.get("questions"):
        doc.heading("Questions à poser au client")
        for q in data["questions"]:
            doc.bullet(_text(q.get("question")) + (f" — {_text(q['pourquoi'])}" if q.get("pourquoi") else ""))
    _vigilance(doc, data.get("vigilance"))
    doc.paragraph(_DISCLAIMER, italic=True, small=True)
    return doc.build(title), title


def filename(title: str, today: date | None = None) -> str:
    today = today or date.today()
    slug = re.sub(r"[^A-Za-z0-9]+", "-", _ascii(title)).strip("-")[:60] or "baobab"
    return f"Baobab-{today.isoformat()}-{slug}.docx"


def _ascii(text: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
