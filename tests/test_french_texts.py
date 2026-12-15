"""Liseuse des lois et décrets (formes Légifrance relevées en production le 2026-12-12)."""

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.api.routes import legal_fr
from baobab.core.french_law import legifrance_results
from baobab.core.french_texts import application_schedule, parliamentary_steps, text_effects, text_id, text_sheet

PREP = ('<p align="left"><br/>(1) Travaux préparatoires : loi n° 2023-1196.<br/>Sénat :<br/>Projet de loi n° 710 (2022-2023) ;'
        "<br/>Rapport de Mme Pascale Gruny, au nom de la commission des affaires sociales, n° 801 (2022-2023) ;"
        "<br/>Texte de la commission n° 802 (2022-2023) ;"
        "<br/>Discussion les 10 et 11 juillet 2023 et adoption, après engagement de la procédure accélérée, le 11 juillet 2023 (TA n° 158, 2022-2023)."
        "<br/>Assemblée nationale :<br/>Projet de loi, adopté par le Sénat, n° 1528 ;"
        "<br/>Rapport de M. Paul Christophe et Mme Christine Le Nabour, au nom de la commission des affaires sociales, n° 1673 ;"
        "<br/>Discussion les 25, 26, 27, 28 et 29 septembre et les 2, 3 et 4 octobre 2023 et adoption le 10 octobre 2023 (TA n° 170)."
        "<br/>Sénat :<br/>Projet de loi, modifié par l'Assemblée nationale, n° 30 (2023-2024) ;"
        "<br/>Rapport de Mme Pascale Gruny, au nom de la commission mixte paritaire n° 57 (2023-2024) ;"
        "<br/>Texte de la commission n° 58 (2023-2024) ;<br/>Discussion et adoption le 9 novembre 2023 (TA n° 17, 2023-2024)."
        "<br/>Assemblée nationale :<br/>Rapport de M. Paul Christophe et Mme Christine Le Nabour, au nom de la commission mixte paritaire, n° 1786 ;"
        "<br/>Discussion et adoption le 14 novembre 2023 (TA n° 181).<br/>Conseil constitutionnel :"
        "<br/>Décision n° 2023-858 DC du 14 décembre 2023 publiée au Journal officiel de ce jour.</p>")

ECHEANCIER = ("<table><tr><th>Article</th><th>Base légale</th><th>Objet</th><th>Objectif initial de publication /Mesures publiées / Observations</th><th>Entrée en vigueur différée</th></tr>"
              "<tr><td>Article 1er, I, 2°</td><td>Article L. 5411-5-1, IV, code du travail</td><td>Conditions d'orientation</td><td></td><td>01/01/2025</td></tr>"
              "<tr><td>Article 1er, I, 2°</td><td>Article L. 5411-5-2, III, code du travail</td><td>Modalités d'application</td>"
              "<td><a href=\"https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000050871742\">Décret n° 2024-1244 du 30 décembre 2024</a></td><td>01/01/2025</td></tr>"
              "<tr><td>Article 1er, II</td><td></td><td>Date d'entrée en vigueur</td><td>Publication éventuelle</td><td></td></tr></table>")

LAW = {
    "id": "LEGITEXT000048582985_20-12-2023", "cid": "JORFTEXT000048581935",
    "title": "LOI n° 2023-1196 du 18 décembre 2023 pour le plein emploi (1)", "nature": "LOI", "nor": "MTRD2313163L",
    "jorfText": "JORF n°0294 du 19 décembre 2023", "jurisState": "Vigueur", "dateParution": 1702944000000, "dateTexte": None,
    "dateDebutVersion": "2023-12-20", "dateFinVersion": "2999-01-01", "appellations": [],
    "visa": '<p align="left"><br/> L\'Assemblée nationale et le Sénat ont adopté,<br/> Le Président de la République promulgue la loi dont la teneur suit :</p>',
    "prepWork": PREP,
    "dossiersLegislatifs": [{"id": "JORFDOLE000047803444"}],
    "sections": [{"title": "TITRE IER : UN ACCOMPAGNEMENT PLUS PERSONNALISÉ", "intOrdre": 1, "sections": [], "articles": [
        {"num": "1", "id": "LEGIARTI000048582990", "etat": "VIGUEUR", "intOrdre": 1,
         "content": "<p>I.-Le chapitre Ier du titre Ier du livre IV de la cinquième partie du code du travail est ainsi modifié :</p>",
         "lstLienModification": [
             {"textCid": "LEGITEXT000006072050", "textTitle": "Code du travail - art. L5411-1 (VD)", "linkType": "MODIFIE",
              "linkOrientation": "source", "articleNum": "L5411-1", "dateDebutCible": "2025-01-01"},
             {"textCid": "LEGITEXT000006072050", "textTitle": "Code du travail - art. L5411-5-1 (VD)", "linkType": "CREE",
              "linkOrientation": "source", "articleNum": "L5411-5-1", "dateDebutCible": "2025-01-01"},
             {"textCid": "LEGITEXT000006072050", "textTitle": "Code du travail - art. L5411-1 (VD)", "linkType": "MODIFIE",
              "linkOrientation": "source", "articleNum": "L5411-1", "dateDebutCible": "2025-01-01"}]},
        {"num": "2", "id": "LEGIARTI000048582999", "etat": "VIGUEUR", "intOrdre": 2, "content": "<p>Texte 2</p>",
         "modificatorTitle": "LOI n° 2025-127 du 14 février 2025", "modificatorDate": "2025-02-16",
         "lstLienModification": [{"textTitle": "Code de l'action sociale et des familles - art. L262-28", "linkType": "ABROGE",
                                  "articleNum": "L262-28", "dateDebutCible": "2023-12-20"}]}]}],
    "articles": [],
}
DOSSIER = {"dossierLegislatif": {"id": "JORFDOLE000047803444", "type": "LOI_PUBLIEE",
                                 "exposeMotif": "<p>Après une première étape…</p>",
                                 "dossiers": [{"libelleTexte": "LOI n° 2023-1196 du 18 décembre 2023 pour le plein emploi", "contenuDossier": ""},
                                              {"libelleTexte": "Décision du Conseil constitutionnel n° 2023-858 DC du 14 décembre 2023 (partiellement conforme)", "contenuDossier": ""},
                                              {"libelleTexte": "Echéancier", "contenuDossier": ECHEANCIER}]}}


def test_text_id():
    assert text_id("LEGITEXT000019014270_19-06-2008") == "LEGITEXT000019014270"
    assert text_id("JORFTEXT000048581935") == "JORFTEXT000048581935"
    assert text_id("LEGIARTI000006419305") is None and text_id("../x") is None


def test_parliamentary_steps():
    steps = parliamentary_steps(PREP)
    assert [(s["date"], s["label"]) for s in steps] == [
        ("2023-07-11", "Sénat : adoption (1re lecture)"),
        ("2023-10-10", "Assemblée nationale : adoption (1re lecture)"),
        ("2023-11-09", "Sénat : adoption (texte de la commission mixte paritaire)"),
        ("2023-11-14", "Assemblée nationale : adoption (texte de la commission mixte paritaire)"),
        ("2023-12-14", "Décision du Conseil constitutionnel"),
    ]
    assert "procédure accélérée" in steps[0]["detail"] and steps[0]["detail"].startswith("Projet de loi n° 710")
    assert steps[-1]["detail"] == "Décision n° 2023-858 DC du 14 décembre 2023"


def test_application_schedule():
    rows = application_schedule(ECHEANCIER)
    assert len(rows) == 3
    assert rows[1]["measure_id"] == "JORFTEXT000050871742" and rows[1]["measure_date"] == "2024-12-30"
    assert rows[1]["in_force"] == "2025-01-01" and rows[1]["basis"].startswith("Article L. 5411-5-2")
    assert rows[0]["measure"] is None and rows[2]["measure"] == "Publication éventuelle"


def test_text_effects_grouped_by_code_without_duplicates():
    groups = text_effects(LAW)
    assert groups[0]["code"] == "Code du travail" and groups[0]["code_key"] == "travail"
    assert [(i["action"], i["num"], i["effective"]) for i in groups[0]["items"]] == [
        ("Modifié", "L5411-1", "2025-01-01"), ("Créé", "L5411-5-1", "2025-01-01")]
    assert groups[1]["code_key"] == "action_sociale" and groups[1]["items"][0]["action"] == "Abrogé"


def test_text_sheet_chronology_and_reading():
    sheet = text_sheet(LAW, DOSSIER, today="2026-12-12")
    assert sheet["title"] == "LOI n° 2023-1196 du 18 décembre 2023 pour le plein emploi"
    assert sheet["id"] == "LEGITEXT000048582985" and sheet["jorf_id"] == "JORFTEXT000048581935"
    assert sheet["state"] == "En vigueur" and sheet["signed"] == "2023-12-18" and sheet["published"] == "2023-12-19"
    labels = [(e["date"], e["label"]) for e in sheet["chronology"]]
    assert labels == [
        ("2023-07-11", "Sénat : adoption (1re lecture)"),
        ("2023-10-10", "Assemblée nationale : adoption (1re lecture)"),
        ("2023-11-09", "Sénat : adoption (texte de la commission mixte paritaire)"),
        ("2023-11-14", "Assemblée nationale : adoption (texte de la commission mixte paritaire)"),
        ("2023-12-14", "Décision du Conseil constitutionnel"),
        ("2023-12-18", "Promulgation"),
        ("2023-12-19", "Publication au Journal officiel"),
        ("2024-12-30", "Mesure d'application publiée"),
        ("2025-01-01", "Entrée en vigueur différée"),
        ("2025-02-16", "Article 2 modifié"),
    ]
    assert sheet["chronology"][7]["id"] == "JORFTEXT000050871742"
    assert sheet["schedule_pending"] == 2
    assert sheet["motives"] == "Après une première étape…"
    assert [b["type"] for b in sheet["blocks"]] == ["heading", "article", "article"]
    assert sheet["article_count"] == 2
    assert sheet["url"] == "https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000048581935"
    assert sheet["visa"].startswith("L'Assemblée nationale et le Sénat ont adopté,")


def test_decree_from_jorf_and_abrogated_text():
    decree = {"id": "JORFTEXT000050871742_01-01-2999", "cid": "JORFTEXT000050871742", "nature": "DECRET",
              "title": "Décret n° 2024-1244 du 30 décembre 2024 relatif aux délais d'orientation",
              "jorfText": "JORF n°0309 du 31 décembre 2024", "dateParution": 1735603200000, "dateTexte": 1735516800000,
              "jurisState": "Sans état juridique", "notice": "<p>Publics concernés : demandeurs d'emploi.</p>",
              "sections": [], "articles": [{"num": "1", "id": "JORFARTI000050871750", "content": "<p>Article 1</p>", "intOrdre": 1}]}
    sheet = text_sheet(decree)
    assert sheet["state"] == "Tel que publié au Journal officiel"
    assert [(e["date"], e["label"]) for e in sheet["chronology"]] == [("2024-12-30", "Signature"), ("2024-12-31", "Publication au Journal officiel")]
    assert sheet["notice"] == "Publics concernés : demandeurs d'emploi." and sheet["consolidated_url"] is None
    abrogated = text_sheet({**decree, "jurisState": "Abrogé", "dateFinVersion": "2026-01-01"})
    assert abrogated["chronology"][-1]["label"] == "Abrogation" and abrogated["state"] == "Abrogé"
    assert text_sheet({}) is None


def test_search_results_drop_the_version_suffix():
    payload = {"results": [{"titles": [{"id": "LEGITEXT000019014270_19-06-2008", "title": "LOI n° 2008-561 du 17 juin 2008"}]}]}
    item = legifrance_results(payload)[0]
    assert item["id"] == "LEGITEXT000019014270"
    assert item["url"] == "https://www.legifrance.gouv.fr/loda/id/LEGITEXT000019014270"


@pytest.fixture
def client(monkeypatch):
    async def allow(token, service):
        return {}
    monkeypatch.setattr(legal_fr, "require_workspace_service", allow)
    return TestClient(app)


def test_text_route(client, monkeypatch):
    calls = []
    async def fake_post(base, path, body):
        calls.append((path, body))
        return DOSSIER if path == "/consult/dossierLegislatif" else LAW
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    r = client.get("/api/v1/legal-fr/text", params={"id": "LEGITEXT000048582985_20-12-2023"})
    assert r.status_code == 200 and r.json()["schedule"][1]["measure_id"] == "JORFTEXT000050871742"
    assert calls[0][0] == "/consult/lawDecree" and calls[0][1]["textId"] == "LEGITEXT000048582985"
    assert calls[1] == ("/consult/dossierLegislatif", {"id": "JORFDOLE000047803444"})
    calls.clear()
    assert client.get("/api/v1/legal-fr/text", params={"id": "JORFTEXT000050871742"}).status_code == 200
    assert calls[0] == ("/consult/jorf", {"textCid": "JORFTEXT000050871742"})
    assert client.get("/api/v1/legal-fr/text", params={"id": "LEGIARTI000006419305"}).status_code == 422
    assert client.get("/api/v1/legal-fr/text", params={"id": "LEGITEXT000006072050"}).status_code == 422  # code du travail


def test_existing_measures_are_not_application_decrees():
    table = ("<table><tr><td>Article 75, VII</td><td></td><td>Objet</td>"
             "<td><a href=\"https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000000585123\">Mesure déjà appliquée par un texte "
             "règlementaire : Arrêté du 7 septembre 2001</a></td><td></td></tr>"
             "<tr><td>Article 115</td><td></td><td>Objet</td><td><a href=\"https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000050700000\">"
             "Décret n° 2025-300 du 1er avril 2025</a></td><td></td></tr></table>")
    law = {**LAW, "title": "LOI n° 2025-127 du 14 février 2025 de finances pour 2025", "dateParution": 1739577600000,
           "prepWork": "", "sections": [{"title": "Code de commerce", "articles": [{"num": "1", "content": "x", "lstLienModification": [
               {"textTitle": "Code de commerce. - art. L225-38", "linkType": "MODIFIE", "articleNum": "L225-38"}]}]}]}
    dossier = {"dossierLegislatif": {"dossiers": [{"libelleTexte": "Echéancier", "contenuDossier": table}]}}
    sheet = text_sheet(law, dossier)
    assert sheet["schedule"][0]["existing"] is True and sheet["schedule"][1]["existing"] is False
    assert [e["detail"] for e in sheet["chronology"] if e["kind"] == "application"] == ["Décret n° 2025-300 du 1er avril 2025"]
    assert sheet["effects"][0]["code"] == "Code de commerce" and sheet["effects"][0]["code_key"] == "commerce"
