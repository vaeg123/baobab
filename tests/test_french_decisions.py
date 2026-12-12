"""Liseuse des décisions : zones, chronologie, visas, suites (formes réelles observées le 2026-12-12)."""

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.api.routes import legal_fr
from baobab.core.french_decisions import (
    build_chronology,
    cites,
    same_case,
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


def test_cites_rejects_same_day_decisions_that_do_not_quote_the_judgment():
    q = {"date_words": "10 décembre 2026", "place": "paris"}
    good = {"highlights": {"text": ["contre l'arrêt rendu le <em>10 décembre 2026</em> par la <em>cour d'appel de Paris</em> (pôle 5)"]}}
    same_day = {"highlights": {"text": ["ARRÊT DE LA COUR DE CASSATION DU <em>10 DÉCEMBRE 2026</em>"],
                               "expose": ["l'arrêt rendu le 3 mars 2024 par la cour d'appel de Lyon"]}}
    assert cites(good, q) is True
    assert cites(same_day, q) is False
    assert cites({"highlights": [{"key": "motivations", "value": ["pourvoi n° <em>22-21.058</em>"]}]}, {"number": "22-21.058"})
    assert cites({}, q) is True  # sans passage : décidé par le contrôle du numéro d'affaire
    assert cites({}, {"number": "22-21.058"}) is False


def test_deferred_decision_with_plural_heading():
    text = ("Décision déférée à la Cour : Décision n° 15 (procédure n° 22-09) rendue par l'Autorité des marchés "
            "financiers du 27 novembre 2023 REQUÉRANTS ET DÉFENDEURS AU RECOURS INCIDENT : M. [S]")
    d = deferred_decision_from_text(text)
    assert d["date"] == "2023-11-27"
    assert d["court"].endswith("Autorité des marchés financiers du 27 novembre 2023")


def test_followup_queries():
    cass = judilibre_sheet(CASS)
    q = followup_queries(cass)[0]
    assert (q["query"], q["jurisdiction"], q["number"], q["date_start"]) == ("22-21.058", ["ca", "cc"], "22-21.058", "2026-12-11")
    ca = judilibre_sheet(CA, {"ca_paris": "Cour d'appel de Paris"})
    queries = followup_queries(ca)
    assert queries[0]["query"] == "Paris, 10 décembre 2026"
    assert queries[1]["query"] == "10 décembre 2026 par la cour d'appel de Paris"
    assert queries[0]["jurisdiction"] == ["cc"] and queries[0]["role"] == "Pourvoi en cassation"
    assert (queries[0]["date_words"], queries[0]["place"], queries[0]["date_start"]) == ("10 décembre 2026", "paris", "2026-12-11")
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
                             "number": "27/00001", "decision_date": "2027-03-01",
                             "highlights": {"text": ["Vu l'arrêt de cassation (pourvoi n° <em>22-21.058</em>)"]}},
                            {"id": "7000a1b2c3d4e5f607182931", "jurisdiction": "cc", "number": "27-10.000",
                             "decision_date": "2028-05-01", "highlights": {"text": ["sans rapport"]}},
                            {"id": CASS["id"], "jurisdiction": "cc", "number": "22-21.058", "decision_date": "2026-12-10",
                             "highlights": {"text": ["n° <em>22-21.058</em>"]}}]}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.get("/api/v1/legal-fr/decision", params={"id": CASS["id"]})
    assert r.status_code == 200
    d = r.json()
    assert d["ref"] == "Cass. 3e civ., 10 décembre 2026, n° 22-21.058"
    # ni la décision elle-même, ni un résultat qui ne cite pas le pourvoi
    assert [f["court"] for f in d["followups"]] == ["CA Paris, 2027-03-01, n° 27/00001"]
    search = [p for path, p in calls if path == "/search"][0]
    assert "operator" not in search and search["query"] == '"22-21.058"' and search["jurisdiction"] == ["ca", "cc"]
    assert search["date_start"] == "2026-12-11"


def test_decision_route_legifrance_and_validation(client, monkeypatch):
    async def fake_post(base, path, body):
        assert path == "/consult/juri" and body == {"textId": "CETATEXT000053464527"}
        return CETAT
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    r = client.get("/api/v1/legal-fr/decision", params={"id": "CETATEXT000053464527", "source": "legifrance"})
    assert r.status_code == 200 and r.json()["followups"] == []
    assert client.get("/api/v1/legal-fr/decision", params={"id": "../etc"}).status_code == 422
    assert client.get("/api/v1/legal-fr/decision", params={"id": "LEGIARTI000006419305", "source": "legifrance"}).status_code == 422


def test_same_case_requires_the_case_number():
    ca = judilibre_sheet(CA, {"ca_paris": "Cour d'appel de Paris"})  # n° 24/02071
    assert same_case({"contested": {"id": CA["id"]}}, ca)
    assert same_case({"contested": {"number": "24/02071", "date": "2026-12-10"}}, ca)
    assert same_case({"text": "Décision déférée à la Cour : arrêt du 10 décembre 2026 - RG n° 24 / 02071 - …"}, ca)
    # autre arrêt de la même cour, le même jour
    assert not same_case({"contested": {"number": "24/02077"}, "text": "arrêt rendu le 10 décembre 2026 par la cour d'appel de Paris (RG 24/020710)"}, ca)
    assert not same_case({}, {**ca, "number": None})


def test_decision_route_confirms_followups_of_a_court_of_appeal(client, monkeypatch):
    async def fake_get(base, path, params=None):
        if path == "/decision" and params["id"] == CA["id"]:
            return CA
        if path == "/decision":
            return {"id": params["id"], "contested": {"number": "24/02071" if params["id"].endswith("1") else "24/09999"}}
        hl = {"text": ["contre l'arrêt rendu le <em>10 décembre 2026</em> par la <em>cour d'appel de Paris</em>"]}
        return {"results": [{"id": "7000a1b2c3d4e5f607182931", "jurisdiction": "cc", "chamber": "soc", "number": "27-10.001",
                             "decision_date": "2027-06-01", "highlights": hl},
                            {"id": "7000a1b2c3d4e5f607182932", "jurisdiction": "cc", "chamber": "civ2", "number": "27-10.002",
                             "decision_date": "2027-06-02", "highlights": hl}]}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    d = client.get("/api/v1/legal-fr/decision", params={"id": CA["id"]}).json()
    assert [f["id"] for f in d["followups"]] == ["7000a1b2c3d4e5f607182931"]
    assert d["followups"][0]["verified"] is True and d["followups"][0]["role"] == "Pourvoi en cassation"


def test_aberrant_dates_are_hidden():
    from baobab.core.french_law import decision_source, plausible_date
    assert plausible_date("0201-02-24") is None and plausible_date("1860-08-01") == "1860-08-01"
    assert plausible_date("2026-12-10") == "2026-12-10" and plausible_date(None) is None
    assert decision_source({"id": "x", "jurisdiction": "cc", "number": "1", "decision_date": "0201-02-24"})["date"] == ""
    assert judilibre_sheet({**CASS, "decision_date": "0201-02-24"})["date"] is None


def test_opened_documents_are_cached_in_memory(client, monkeypatch):
    legal_fr._DOC_CACHE.clear()
    calls = []
    async def fake_get(base, path, params=None):
        calls.append(path)
        return CASS if path == "/decision" else {"results": []}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    first = client.get("/api/v1/legal-fr/decision", params={"id": CASS["id"]}).json()
    n = len(calls)
    again = client.get("/api/v1/legal-fr/decision", params={"id": CASS["id"]}).json()
    assert len(calls) == n and again == first  # rouvert sans appel à Judilibre
    # le contrôle d'accès reste fait à chaque ouverture
    async def deny(token, service):
        raise legal_fr.HTTPException(401, "Connexion requise")
    monkeypatch.setattr(legal_fr, "require_workspace_service", deny)
    assert client.get("/api/v1/legal-fr/decision", params={"id": CASS["id"]}).status_code == 401
    # limite de taille : les plus anciens sortent
    for i in range(legal_fr._DOC_CACHE_MAX + 5):
        legal_fr._doc_cache_put(("t", i), {})
    assert len(legal_fr._DOC_CACHE) == legal_fr._DOC_CACHE_MAX and ("t", 0) not in legal_fr._DOC_CACHE
    legal_fr._DOC_CACHE.clear()
