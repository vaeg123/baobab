"""Droit français, lot B de T-007 (2026-12-15) : références reconnues dans la recherche,
recherche par tous les mots, libellés en clair."""

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.api.routes import legal_fr
from baobab.core.french_law import decision_source, parse_reference, solution_label


@pytest.fixture
def client(monkeypatch):
    async def allow(token, service):
        return {}

    async def no_local(code, num):
        return []

    monkeypatch.setattr(legal_fr, "require_workspace_service", allow)
    monkeypatch.setattr(legal_fr, "_local_versions", no_local)
    legal_fr._TEXT_IDS.clear()
    return TestClient(app)


@pytest.mark.parametrize("query, expected", [
    ("L1234-9", {"kind": "article", "code": "travail", "num": "L1234-9"}),
    ("article 1240 du code civil", {"kind": "article", "code": "civil", "num": "1240"}),
    ("1240 code civil", {"kind": "article", "code": "civil", "num": "1240"}),
    ("art. 8 CPP", {"kind": "article", "code": "procedure_penale", "num": "8"}),
    ("150-0 A CGI", {"kind": "article", "code": "impots", "num": "150-0 A"}),
    ("loi 2023-1196", {"kind": "text", "nature": "loi", "numero": "2023-1196"}),
    ("Décret n° 2023-1391", {"kind": "text", "nature": "decret", "numero": "2023-1391"}),
    ("article 3 de la loi n° 85-677", {"kind": "text", "nature": "loi", "numero": "85-677", "num": "3"}),
    ("pourvoi n° 22-21.058", {"kind": "pourvoi", "number": "22-21.058"}),
    ("18/19578", {"kind": "rg", "number": "18/19578"}),
    ("CE 473640", {"kind": "ce", "number": "473640"}),
    ("Conseil d’État, n° 473640", {"kind": "ce", "number": "473640"}),
    ("abandon de poste présomption de démission", None),
    ("délai de prescription de l'abus de biens sociaux", None),
])
def test_references_typed_in_the_search(query, expected):
    assert parse_reference(query) == expected


def test_solutions_are_readable():
    assert solution_label("qpcother") == "QPC" and solution_label("irrecevabilite") == "irrecevabilité"
    assert solution_label("other") is None and solution_label(None) is None
    assert solution_label("Rejet") == "rejet" and solution_label("Annule et renvoie") == "Annule et renvoie"
    assert decision_source({"id": "x", "jurisdiction": "cc", "chamber": "ordo", "number": "21-10.000",
                            "decision_date": "2026-02-12", "solution": "other"})["ref"] == "Cass. ordonnance, 2026-02-12, n° 21-10.000"


def test_resolve_a_case_number_keeps_only_exact_matches(client, monkeypatch):
    seen = {}

    async def fake_get(base, path, params=None):
        seen.update(params)
        return {"results": [
            {"id": "aix", "jurisdiction": "ca", "location": "ca_aix_en_provence", "number": "18/19578",
             "decision_date": "2022-07-07", "solution": "other", "summary": "…"},
            {"id": "autre", "jurisdiction": "ca", "location": "ca_aix_en_provence", "number": "23/11193",
             "decision_date": "2024-05-16", "summary": "… cite l'arrêt 18/19578 …"},
        ]}

    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.get("/api/v1/legal-fr/resolve", params={"q": "18/19578"})
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "decisions" and [d["id"] for d in body["results"]] == ["aix"]
    assert seen["query"] == '"18/19578"' and "cc" not in seen["jurisdiction"]
    assert body["results"][0]["solution"] is None


def test_resolve_a_law_returns_its_legifrance_text(client, monkeypatch):
    async def fake_post(base, path, body):
        assert path == "/search" and body["fond"] == "LODA_DATE"
        return {"results": [{"titles": [{"id": "LEGITEXT000048060633", "title": "LOI n° 2023-1196 du 18 décembre 2023 pour le plein emploi"}]}]}

    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    r = client.get("/api/v1/legal-fr/resolve", params={"q": "loi 2023-1196"})
    assert r.json() == {"kind": "text", "id": "LEGITEXT000048060633",
                        "title": "LOI n° 2023-1196 du 18 décembre 2023 pour le plein emploi", "num": None}


def test_resolve_an_article_and_a_free_query(client):
    assert client.get("/api/v1/legal-fr/resolve", params={"q": "art. 8 CPP"}).json() == {
        "kind": "article", "code": "procedure_penale", "num": "8"}
    assert client.get("/api/v1/legal-fr/resolve", params={"q": "bail commercial éviction"}).json() == {"kind": None}


def test_case_law_search_requires_all_words_then_widens(client, monkeypatch):
    calls = []

    async def fake_get(base, path, params=None):
        calls.append(params.get("operator"))
        if params.get("operator") == "and":
            return {"total": 0, "results": []}
        return {"total": 3, "results": [{"id": "d1", "jurisdiction": "cc", "chamber": "soc", "number": "01-40.665",
                                          "decision_date": "2003-04-02", "solution": "rejet", "summary": "…"}]}

    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.post("/api/v1/legal-fr/search", json={"query": "abandon de poste démission", "source": "judilibre"})
    assert calls == ["and", None] and r.json()["widened"] is True

    calls.clear()
    r = client.post("/api/v1/legal-fr/search", json={"query": '"présomption de démission"', "source": "judilibre"})
    assert calls == [None] and r.json()["widened"] is False


def test_article_sheet_falls_back_on_search_and_reads_a_past_version(client, monkeypatch):
    calls = []
    current = {"article": {"id": "LEGIARTI000033963740", "num": "8", "etat": "VIGUEUR", "texte": "six années révolues",
                           "dateDebut": 1488326400000, "dateFin": 32472144000000,
                           "articleVersions": [
                               {"id": "LEGIARTI000033963740", "etat": "VIGUEUR", "dateDebut": 1488326400000, "dateFin": 32472144000000},
                               {"id": "LEGIARTI000006574873", "etat": "MODIFIE", "dateDebut": 1104537600000, "dateFin": 1488326400000},
                           ]}}
    old = {"article": {"id": "LEGIARTI000006574873", "num": "8", "etat": "MODIFIE", "texte": "trois années révolues",
                       "dateDebut": 1104537600000, "dateFin": 1488326400000}}

    async def fake_post(base, path, body):
        calls.append(path)
        if path == "/consult/getArticleWithIdAndNum":
            return {"article": None}
        if path == "/search":
            return {"results": [{"sections": [{"extracts": [{"id": "LEGIARTI000033963740", "num": "8"}]}]}]}
        return current if body["id"] == "LEGIARTI000033963740" else old

    async def no_citing(code, num):
        return [], 0

    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    monkeypatch.setattr(legal_fr, "_citing_decisions", no_citing)
    r = client.get("/api/v1/legal-fr/article", params={"code": "procedure_penale", "num": "8", "date": "2010-06-01"})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "trois années révolues"
    assert calls == ["/consult/getArticleWithIdAndNum", "/search", "/consult/getArticle", "/consult/getArticle"]
