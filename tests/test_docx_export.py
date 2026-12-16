"""Export Word des analyses et qualifications (lot D2) : document valide, contenu complet, accès contrôlé."""

import io
import zipfile
from datetime import date

from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.core.docx_export import analysis_docx, filename, qualification_docx

client = TestClient(app)

ANALYSIS = {
    "question": "Voiture d'occasion achetée à un garage, moteur cassé",
    "facts_date": {"date": "2025-01-10", "precision": "jour", "origin": "saisie"},
    "fiche": {
        "type": "analyse", "titre": "Vente d'un véhicule d'occasion", "domaine": "Droit de la consommation",
        "principe": "Le vendeur professionnel répond des **défauts de conformité**.",
        "developpement": "## Garantie de conformité\n- Défaut présumé antérieur\n- Action dans les 2 ans <& \x07>",
        "positions": [{"titre": "Position A", "argument": "Argument"}],
        "jurisprudence": [{"ref": "Cass. 1re civ., 2025-09-03, n° 24-11.383", "apport": "Sous-acquéreur"}],
        "conclusion": "Agir vite.",
        "vigilance": {"delais": [{"objet": "Garantie de conformité", "duree": "2 ans", "point_de_depart": "2025-01-10",
                                  "echeance": "2027-01-10", "etat": "proche", "jours_restants": 26}],
                      "prealables": ["Mise en demeure"], "competence": "Tribunal judiciaire", "preuve": ["Expertise"]},
    },
    "unverified_citations": ["art. 2232 C. civ."],
    "official_sources": [{"source": "legifrance", "ref": "Code civil, art. 1641", "url": "https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000006441924?a=1&b=2"}],
}


def _document_xml(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        assert {"[Content_Types].xml", "word/document.xml", "word/styles.xml", "word/_rels/document.xml.rels"} <= set(z.namelist())
        return z.read("word/document.xml").decode() + z.read("word/_rels/document.xml.rels").decode()


def test_analysis_docx_contains_every_part():
    content, title = analysis_docx(ANALYSIS, today=date(2026, 12, 15))
    xml = _document_xml(content)
    assert title == "Vente d'un véhicule d'occasion"
    for expected in ("Principe", "défauts de conformité", "Garantie de conformité", "Position A", "24-11.383",
                     "Points de vigilance", "10/01/2027", "26 jours", "Mise en demeure", "À vérifier", "2232",
                     "Code civil, art. 1641", "Droit applicable aux faits du 10/01/2025", "15/12/2026"):
        assert expected in xml, expected
    assert "&lt;&amp;" in xml and "\x07" not in xml          # texte échappé, caractères de contrôle retirés
    assert "a=1&amp;b=2" in xml                             # lien externe échappé dans les relations


def test_qualification_docx_lists_statuses():
    data = {"facts": "Récit du client", "faits_retenus": [{"fait": "Achat", "date": "2025-01-10"}],
            "qualifications": [{"titre": "Vices cachés", "solidite": "forte", "pourquoi": "Défaut antérieur",
                                "fondements": [{"label": "Code civil, art. 1641", "status": "verifie", "url": "https://x.fr/a"},
                                               {"label": "Code civil, art. 1648", "status": "non_controle", "url": None}],
                                "arrets": [{"label": "Cass., pourvoi n° 20-13.493", "status": "introuvable"}],
                                "conditions": [{"condition": "Vice antérieur", "etat": "a_prouver", "preuves": "Expertise"}],
                                "delais": [], "juridiction": "Tribunal judiciaire", "prealables": []}],
            "questions": [{"question": "Avez-vous la facture ?", "pourquoi": "Preuve de la date"}],
            "vigilance": ["Conserver le véhicule en l'état"]}
    xml = _document_xml(qualification_docx(data)[0])
    for expected in ("Vices cachés", "Piste solide", "[vérifié]", "non contrôlé : à vérifier", "introuvable : à vérifier",
                     "Vice antérieur", "à prouver", "Avez-vous la facture", "Conserver le véhicule"):
        assert expected in xml, expected


def test_filename_is_ascii():
    assert filename("Vente d'un véhicule d'occasion", date(2026, 12, 15)) == "Baobab-2026-12-15-Vente-d-un-vehicule-d-occasion.docx"


def test_export_route_requires_a_session(monkeypatch):
    async def none(token):
        return None

    async def workspace(token):
        return {"workspace_id": "w1"}

    monkeypatch.setattr("baobab.api.routes.accounts._find_workspace_by_token", none)
    r = client.post("/api/v1/legal/export/docx", json={"kind": "analyse", "data": ANALYSIS}, headers={"X-User-Token": "t"})
    assert r.status_code == 401
    monkeypatch.setattr("baobab.api.routes.accounts._find_workspace_by_token", workspace)
    r = client.post("/api/v1/legal/export/docx", json={"kind": "analyse", "data": ANALYSIS}, headers={"X-User-Token": "t"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument")
    assert 'filename="Baobab-' in r.headers["content-disposition"]
    _document_xml(r.content)


def test_run_properties_follow_the_word_schema_order():
    """Word refuse d'ouvrir un document dont les propriétés de texte sont dans le désordre (couleur avant taille)."""
    import io
    import re
    import zipfile

    from baobab.core.docx_export import DocxBuilder

    doc = DocxBuilder()
    doc.title("Titre")
    doc.heading("Rubrique")
    doc.paragraph("**gras** et note", italic=True, small=True)
    archive = zipfile.ZipFile(io.BytesIO(doc.build("Titre")))
    for part in ("word/document.xml", "word/styles.xml"):
        for props in re.findall(r"<w:rPr>(.*?)</w:rPr>", archive.read(part).decode()):
            tags = re.findall(r"<w:(\w+)", props)
            if "color" in tags and "sz" in tags:
                assert tags.index("color") < tags.index("sz"), (part, props)
