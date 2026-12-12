"""Liseuse des décisions : zones, chronologie, visas, suites (formes réelles observées le 2026-12-12)."""

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.api.routes import legal_fr
from baobab.core.french_decisions import (
    build_chronology,
    deferred_decision_from_text,
    followup_queries,
    judilibre_sheet,
    legifrance_decision_sheet,
    long_date,
    visa_entries,
)

TEXT = "EN-TETE. " + "Faits et procédure. " * 5 + "Moyen unique. " * 4 + "Réponse de la Cour. " * 6 + "PAR CES MOTIFS, CASSE."
def _zone(fragment):
    start = TEXT.index(fragment)
    return {"start": start, "end": start + len(fragment)}

CASS = {
    "id": "6939a1b2c3d4e5f60718293a",
    "jurisdiction": "cc", "chamber": "civ3", "formation": "fs",
    "number": "22-21.058", "numbers": ["22-21.058"], "decision_date": "2026-12-10",
    "solution": "cassation", "publication": ["b"], "type": "other", "ecli": "ECLI:FR:CCASS:2026:C300001",
    "text": TEXT,
    "zones": {"introduction": [_zone("EN-TETE.")], "expose": [_zone("Faits et procédure. " * 5)],
              "moyens": [_zone("Moyen unique. " * 4)], "motivations": [_zone("Réponse de la Cour. " * 6)],
              "dispositif": [_zone("PAR CES MOTIFS, CASSE.")]},
    "contested": {"date": "2022-07-07", "title": "Cour d'appel d'Aix en Provence\n3A",
                  "jurisdiction": "Cour d'appel d'Aix en Provence", "chamber": "3A",
                  "solution": "Infirme partiellement", "id": "62c7c942cb8dca058e3e7808",
                  "number": "18/19578", "url": "62c7c942cb8dca058e3e7808"},
    "timeline": [
        {"date": "2022-07-07", "title": "Cour d'appel d'Aix en Provence\n3A", "jurisdiction": "Cour d'appel d'Aix en Provence",
         "chamber": "3A", "id": "62c7c942cb8dca058e3e7808", "number": "18/19578"},
        {"date": "2026-12-10", "title": "Cour de cassation\nCIV.3", "jurisdiction": "Cour de cassation",
         "chamber": "CIV.3", "solution": "Cassation partielle", "number": "U2221058"},
    ],
    "visa": [{"title": 'Articles <a href="https://www.legifrance.gouv.fr/x" target="_blank">1646-1</a> et '
                       '<a href="https://www.legifrance.gouv.fr/y" target="_blank">2270</a> du code civil.'}],
    "titlesAndSummaries": [{"titles": ["ARCHITECTE ENTREPRENEUR"], "summary": "Les recours du vendeur…", "secondaryTitles": []}],
    "files": [{"name": "rapport_2221058.pdf", "type": "prep_rapp", "rawUrl": "https://example.org/rapport.pdf", "size": "248 kB"}],
}

CA = {
    "id": "6939a1b2c3d4e5f60718293b", "jurisdiction": "ca", "location": "ca_paris", "chamber": "Pôle 5 - Chambre 7",
    "number": "24/02071", "decision_date": "2026-12-10", "solution": "other",
    "solution_alt": "Infirme partiellement, réforme ou modifie certaines dispositions de la décision déférée",
    "text": "COUR D'APPEL DE PARIS ARRÊT DU 10 DÉCEMBRE 2026 Décision déférée à la Cour : Jugement du 12 janvier 2024 "
            "- Tribunal judiciaire de PARIS - RG n° 21/12345 APPELANTE : Société X …",
}


def test_long_date():
    assert long_date("2026-12-10") == "10 décembre 2026"
    assert long_date("2022-07-01") == "1er juillet 2022"
    assert long_date("n/a") == ""


def test_judilibre_sheet_cour_de_cassation():
    sheet = judilibre_sheet(CASS)
    assert sheet["ref"] == "Cass. 3e civ., 10 décembre 2026, n° 22-21.058"
    assert sheet["solution"] == "Cassation" and sheet["publication"] == ["Publié au Bulletin"]
    assert [s["key"] for s in sheet["sections"]] == ["introduction", "expose", "moyens", "motivations", "dispositif"]
    assert sheet["sections"][-1]["text"] == "PAR CES MOTIFS, CASSE."
    assert sheet["summaries"][0]["titles"] == ["ARCHITECTE ENTREPRENEUR"]
    assert sheet["files"][0]["name"] == "Rapport du conseiller rapporteur"
    chrono = sheet["chronology"]
    # décision attaquée (une seule fois malgré la frise) puis cette décision
    assert [e["role"] for e in chrono] == ["Décision attaquée", "Cette décision"]
    assert chrono[0]["id"] == "62c7c942cb8dca058e3e7808" and chrono[0]["number"] == "18/19578"
    assert chrono[1]["current"] is True


def test_visas_link_to_article_sheets():
    entries = visa_entries(CASS["visa"])
    assert entries[0]["text"].startswith("Articles 1646-1 et 2270 du code civil")
    assert entries[0]["articles"] == [{"num": "1646-1", "code": "civil"}, {"num": "2270", "code": "civil"}]
    assert visa_entries([{"title": "article L. 1234-9 du code du travail"}])[0]["articles"] == [{"num": "L1234-9", "code": "travail"}]


def test_court_of_appeal_reads_the_deferred_decision_in_the_text():
    sheet = judilibre_sheet(CA, {"ca_paris": "Cour d'appel de Paris"})
    assert sheet["ref"] == "CA Paris, 10 décembre 2026, n° 24/02071"
    assert sheet["court"] == "Cour d'appel de Paris"
    assert sheet["solution"].startswith("Infirme partiellement")
    assert sheet["sections"][0]["label"] == "Texte intégral"  # pas de zones : texte entier
    first = sheet["chronology"][0]
    assert first["role"] == "Décision attaquée (d'après le texte)"
    assert first["date"] == "2024-01-12" and first["number"] == "21/12345"
    assert deferred_decision_from_text("aucune mention") is None


def test_chronology_keeps_forward_and_sorts_by_date():
    decision = {**CASS, "contested": None, "timeline": [],
                "forward": {"date": "2028-03-01", "title": "Cour d'appel de Lyon", "jurisdiction": "Cour d'appel de Lyon",
                            "number": "27/00001", "ongoing": True}}
    chrono = build_chronology(decision, {"id": CASS["id"], "date": "2026-12-10", "numbers": ["22-21.058"]})
    assert [e["role"] for e in chrono] == ["Cette décision", "Décision suivante"]
    assert chrono[1]["ongoing"] is True


def test_followup_queries():
    cass = judilibre_sheet(CASS)
    assert followup_queries(cass) == [{"query": "22-21.058", "jurisdiction": ["ca", "cc"],
                                       "role": "Cite ce pourvoi (renvoi, nouveau pourvoi…)"}]
    ca = judilibre_sheet(CA, {"ca_paris": "Cour d'appel de Paris"})
    queries = followup_queries(ca)
    assert queries[0] == {"query": "10 décembre 2026 par la cour d'appel de Paris", "jurisdiction": ["cc"],
                          "role": "Pourvoi en cassation (probable)"}
    tj = judilibre_sheet({**CA, "jurisdiction": "tj", "location": "tj75056"}, {"tj75056": "Tribunal judiciaire de Paris"})
    assert followup_queries(tj)[0]["query"] == "10 décembre 2026 par le tribunal judiciaire de Paris"
    assert followup_queries(tj)[0]["jurisdiction"] == ["ca"]


CETAT = {"text": {
    "id": "CETATEXT000053464527", "titre": "Conseil d'État, 4ème - 1ère chambres réunies, 11/02/2026, 498240",
    "juridiction": "Conseil d'État", "formation": "4ème - 1ère chambres réunies", "num": "498240",
    "dateTexte": 1770768000000, "publicationRecueil": "B", "ecli": "ECLI:FR:CECHR:2026:498240.20260211",
    "texteHtml": "<p>Vu la procédure suivante :</p><p>M. A… a demandé…</p><br/>D E C I D E :",
    "sommaire": [{"id": "9A", "abstrats": None, "resumePrincipal": "60-04-02-02 En application des principes…"}],
    "decisionAttaquee": {"formation": "Cour administrative d'appel de Lyon", "date": 1704844800000},
    "citationJp": "Rappr. CE, 5 mars 2020…",
}}


def test_legifrance_decision_sheet():
    sheet = legifrance_decision_sheet(CETAT)
    assert sheet["ref"].startswith("Conseil d'État, 4ème - 1ère chambres réunies")
    assert sheet["date"] == "2026-02-11" and sheet["court"] == "Conseil d'État"
    assert sheet["publication"] == ["Mentionné dans les tables du recueil Lebon"]
    assert sheet["sections"][0]["text"].startswith("Vu la procédure suivante :\nM. A… a demandé…")
    assert [e["role"] for e in sheet["chronology"]] == ["Décision attaquée", "Cette décision"]
    assert sheet["chronology"][0]["court"] == "Cour administrative d'appel de Lyon"
    assert sheet["url"] == "https://www.legifrance.gouv.fr/ceta/id/CETATEXT000053464527"
    assert sheet["cited_case_law"] == "Rappr. CE, 5 mars 2020…"
    assert legifrance_decision_sheet({"text": {}}) is None


@pytest.fixture
def client(monkeypatch):
    async def allow(token, service):
        return {}
    monkeypatch.setattr(legal_fr, "require_workspace_service", allow)
    legal_fr._JURISDICTIONS_CACHE.update(at=0.0, data={"judilibre": {"locations": {"ca": [{"key": "ca_paris", "label": "Cour d'appel de Paris"}]}}})
    yield TestClient(app)
    legal_fr._JURISDICTIONS_CACHE.update(at=0.0, data=None)


def test_decision_route_judilibre_with_followups(client, monkeypatch):
    calls = []
    async def fake_get(base, path, params=None):
        calls.append((path, params))
        if path == "/decision":
            return CASS
        return {"results": [{"id": "7000a1b2c3d4e5f607182930", "jurisdiction": "ca", "location": "ca_paris",
                             "number": "27/00001", "decision_date": "2028-03-01"},
                            {"id": CASS["id"], "jurisdiction": "cc", "number": "22-21.058", "decision_date": "2026-12-10"}]}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.get("/api/v1/legal-fr/decision", params={"id": CASS["id"]})
    assert r.status_code == 200
    d = r.json()
    assert d["ref"] == "Cass. 3e civ., 10 décembre 2026, n° 22-21.058"
    assert [f["court"] for f in d["followups"]] == ["CA Paris, 2028-03-01, n° 27/00001"]  # sans la décision elle-même
    search = [p for path, p in calls if path == "/search"][0]
    assert search["operator"] == "exact" and search["query"] == "22-21.058" and search["jurisdiction"] == ["ca", "cc"]


def test_decision_route_legifrance_and_validation(client, monkeypatch):
    async def fake_post(base, path, body):
        assert path == "/consult/juri" and body == {"textId": "CETATEXT000053464527"}
        return CETAT
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    r = client.get("/api/v1/legal-fr/decision", params={"id": "CETATEXT000053464527", "source": "legifrance"})
    assert r.status_code == 200 and r.json()["followups"] == []
    assert client.get("/api/v1/legal-fr/decision", params={"id": "../etc"}).status_code == 422
    assert client.get("/api/v1/legal-fr/decision", params={"id": "LEGIARTI000006419305", "source": "legifrance"}).status_code == 422
