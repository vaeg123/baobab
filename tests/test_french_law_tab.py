"""Rubrique « Droit français » : recherche unifiée, fiche article, versions."""

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.api.routes import legal_fr
from baobab.core.french_law import (
    article_modifications,
    article_versions,
    citing_query,
    legifrance_results,
    legifrance_search_body,
    legifrance_url,
)

ARTICLE = {
    "article": {
        "id": "LEGIARTI000035644154",
        "num": "L1234-9",
        "etat": "VIGUEUR",
        "texte": "Le salarié titulaire d'un contrat de travail à durée indéterminée, licencié alors qu'il compte 8 mois d'ancienneté ininterrompus…",
        "dateDebut": 1506211200000,
        "dateFin": 32472144000000,
        "fullSectionsTitre": "Partie législative &gt; Livre II &gt; Titre III",
        "articleVersions": [
            {"id": "LEGIARTI000006901122", "etat": "MODIFIE", "dateDebut": 1209600000000, "dateFin": 1214524800000, "version": "1.0"},
            {"id": "LEGIARTI000035644154", "etat": "VIGUEUR", "dateDebut": 1506211200000, "dateFin": 32472144000000, "version": "3.0"},
            {"id": "LEGIARTI000019071120", "etat": "MODIFIE", "dateDebut": 1214524800000, "dateFin": 1506211200000, "version": "2.0"},
        ],
        "lienModifications": [{
            "textCid": "JORFTEXT000035607388",
            "textTitle": "Ordonnance n°2017-1387 du 22 septembre 2017 - art. 39",
            "linkType": "MODIFIE", "datePubliTexte": "2017-09-23",
        }],
    }
}

SEARCH_PAYLOAD = {
    "totalResultNumber": 42,
    "results": [{
        "titles": [{"id": "LEGITEXT000006072050", "cid": "LEGITEXT000006072050", "title": "Code du travail"}],
        "sections": [{
            "title": "Section 2 : Licenciement pour motif personnel",
            "extracts": [{"id": "LEGIARTI000035644154", "num": "L1234-9", "legalStatus": "VIGUEUR",
                          "values": ["<mark>indemnité</mark> de licenciement"]}],
        }],
    }, {
        "titles": [{"id": "JORFTEXT000035607388", "title": "Ordonnance n° 2017-1387"}],
        "nature": "ORDONNANCE",
        "date": "2017-09-22",
        "text": "relative à la prévisibilité et la sécurisation des relations de travail",
    }],
}

DECISION = {"id": "abc123", "jurisdiction": "cc", "chamber": "soc", "number": "19-10.101",
            "decision_date": "2021-02-03", "solution": "cassation", "publication": ["b"], "summary": "Indemnité…"}


def test_search_body_targets_the_code_in_force():
    body = legifrance_search_body("indemnité", "code_travail", 0, 10, "UN_DES_MOTS", 1_765_000_000_000)
    assert body["fond"] == "CODE_DATE"
    filtres = body["recherche"]["filtres"]
    assert {"facette": "NOM_CODE", "valeurs": ["Code du travail"]} in filtres
    assert {"facette": "DATE_VERSION", "singleDate": 1_765_000_000_000} in filtres
    assert body["recherche"]["pageNumber"] == 1
    assert body["recherche"]["typePagination"] == "ARTICLE"
    assert legifrance_search_body("x", "jorf", 2, 10, "UN_DES_MOTS", 0)["fond"] == "JORF"


def test_search_results_name_articles_and_texts():
    results = legifrance_results(SEARCH_PAYLOAD)
    assert results[0]["title"] == "Code du travail, art. L1234-9"
    assert results[0]["code"] == "travail" and results[0]["num"] == "L1234-9"
    assert results[0]["text"] == "indemnité de licenciement"
    assert results[0]["url"] == "https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000035644154"
    assert results[1]["kind"] == "texte" and results[1]["title"] == "Ordonnance n° 2017-1387"
    assert results[1]["url"] == "https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000035607388"


def test_versions_are_sorted_newest_first():
    versions = article_versions(ARTICLE["article"])
    assert [v["version"] for v in versions] == ["3.0", "2.0", "1.0"]
    assert versions[0]["status"] == "en vigueur" and versions[0]["valid_until"] is None
    assert versions[1] == {"id": "LEGIARTI000019071120", "status": "modifié", "valid_from": "2008-06-27",
                           "valid_until": "2017-09-24", "version": "2.0",
                           "url": "https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000019071120"}
    assert article_modifications(ARTICLE["article"])[0]["url"].endswith("JORFTEXT000035607388")


def test_citing_query_uses_court_wording():
    assert citing_query("travail", "L1234-9") == "article L. 1234-9 du code du travail"
    assert citing_query("commerce", "R225-1") == "article R. 225-1 du code de commerce"
    assert legifrance_url("XYZ") is None


@pytest.fixture
def client(monkeypatch):
    async def allow(token, service):
        return {}
    async def no_local(code, num):
        return []
    monkeypatch.setattr(legal_fr, "require_workspace_service", allow)
    monkeypatch.setattr(legal_fr, "_local_versions", no_local)
    return TestClient(app)


def test_unified_search_judilibre(client, monkeypatch):
    seen = {}
    async def fake_get(base, path, params=None):
        seen.update(params)
        return {"total": 1, "results": [DECISION]}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.post("/api/v1/legal-fr/search", json={"query": "indemnité", "source": "judilibre", "scope": "soc"})
    assert r.status_code == 200
    d = r.json()
    assert d["results"][0]["title"] == "Cass. soc., 2021-02-03, n° 19-10.101"
    assert d["results"][0]["published"] is True
    assert seen["chamber"] == "soc" and seen["sort"] == "scorepub"


def test_unified_search_legifrance_falls_back_to_any_word(client, monkeypatch):
    criteria = []
    async def fake_post(base, path, body):
        criteria.append(body["recherche"]["champs"][0]["criteres"][0]["typeRecherche"])
        return SEARCH_PAYLOAD if len(criteria) == 2 else {"results": []}
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    r = client.post("/api/v1/legal-fr/search", json={"query": "indemnité licenciement", "source": "legifrance", "scope": "code_travail"})
    assert r.status_code == 200
    assert criteria == ["EXACTE", "TOUS_LES_MOTS_DANS_UN_CHAMP"]
    assert r.json()["total"] is None  # Légifrance compte les codes, pas les articles
    assert r.json()["results"][0]["status"] == "en vigueur"


def test_article_sheet_combines_versions_and_citing_decisions(client, monkeypatch):
    async def fake_post(base, path, body):
        assert body == {"id": "LEGITEXT000006072050", "num": "L1234-9"}
        return ARTICLE
    async def fake_get(base, path, params=None):
        assert params["query"] == "article L. 1234-9 du code du travail" and params["operator"] == "exact"
        return {"total": 57, "results": [DECISION]}
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.get("/api/v1/legal-fr/article", params={"code": "travail", "num": "L. 1234-9"})
    assert r.status_code == 200
    d = r.json()
    assert d["ref"] == "Code du travail, art. L1234-9" and d["status"] == "en vigueur"
    assert len(d["versions"]) == 3 and d["decisions_total"] == 57
    assert d["section"] == "Partie législative > Livre II > Titre III"


def test_article_sheet_rejects_bad_input(client):
    assert client.get("/api/v1/legal-fr/article", params={"code": "inconnu", "num": "L1"}).status_code == 422
    assert client.get("/api/v1/legal-fr/article", params={"code": "travail", "num": "abc"}).status_code == 422
    assert client.get("/api/v1/legal-fr/article-version", params={"id": "../x"}).status_code == 422


def test_jorf_results_are_one_per_text_without_internal_status():
    payload = {"totalResultNumber": 584, "results": [{
        "titles": [{"id": "JORFTEXT000047294700", "title": "Accord relatif au télétravail"}],
        "sections": [{"title": "Annexe", "extracts": [
            {"id": "JORFARTI000047294788", "legalStatus": "INITIALE", "values": ["jours de télétravail"]},
            {"id": "JORFARTI000047294789", "legalStatus": "INITIALE", "values": ["lieux d'exercice"]},
        ]}],
    }]}
    results = legifrance_results(payload)
    assert len(results) == 1
    assert results[0]["kind"] == "texte" and results[0]["status"] is None
    assert results[0]["url"] == "https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000047294700"
    assert "jours de télétravail" in results[0]["text"]


# ─── Base locale (fonds LEGI de la DILA) ──────────────────────────────────────
from datetime import date  # noqa: E402

from baobab.core.french_law import local_article_sheet, pick_version  # noqa: E402

LOCAL_ROWS = [
    {"legiarti_id": "LEGIARTI000035644154", "num": "L1234-9", "status": "VIGUEUR",
     "valid_from": date(2017, 9, 24), "valid_until": None, "section_path": "Partie législative > Livre II",
     "content": "… 8 mois d'ancienneté …", "nota": None,
     "modified_by": '[{"type": "modifie", "text_id": "JORFTEXT000035607388", "title": "Ordonnance n°2017-1387 du 22 septembre 2017 - art. 39", "date": "2017-09-22"}]'},
    {"legiarti_id": "LEGIARTI000019071120", "num": "L1234-9", "status": "MODIFIE",
     "valid_from": date(2008, 6, 27), "valid_until": date(2017, 9, 24), "section_path": "Partie législative > Livre II",
     "content": "… une année d'ancienneté …", "nota": None, "modified_by": []},
]


def test_pick_version_by_date():
    assert pick_version(LOCAL_ROWS)["legiarti_id"] == "LEGIARTI000035644154"
    assert pick_version(LOCAL_ROWS, date(2015, 1, 1))["legiarti_id"] == "LEGIARTI000019071120"
    assert pick_version(LOCAL_ROWS, date(2017, 9, 24))["legiarti_id"] == "LEGIARTI000035644154"
    assert pick_version(LOCAL_ROWS, date(2000, 1, 1)) is None


def test_local_sheet_at_a_date():
    sheet = local_article_sheet("travail", LOCAL_ROWS, date(2015, 1, 1))
    assert sheet["text"] == "… une année d'ancienneté …" and sheet["status"] == "modifié"
    assert sheet["as_of"] == "2015-01-01" and sheet["origin"] == "dila"
    assert [v["valid_from"] for v in sheet["versions"]] == ["2017-09-24", "2008-06-27"]
    assert sheet["modifications"][0]["url"].endswith("JORFTEXT000035607388")


def test_article_route_prefers_local_base(client, monkeypatch):
    async def local(code, num):
        return LOCAL_ROWS
    async def no_piste_post(*args, **kwargs):
        raise AssertionError("Légifrance ne doit pas être appelé")
    async def fake_get(base, path, params=None):
        return {"total": 57, "results": [DECISION]}
    monkeypatch.setattr(legal_fr, "_local_versions", local)
    monkeypatch.setattr(legal_fr, "_piste_post", no_piste_post)
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.get("/api/v1/legal-fr/article", params={"code": "travail", "num": "L1234-9", "date": "2015-01-01"})
    assert r.status_code == 200
    assert r.json()["text"] == "… une année d'ancienneté …" and r.json()["decisions_total"] == 57
    assert client.get("/api/v1/legal-fr/article", params={"code": "travail", "num": "L1234-9", "date": "2000-01-01"}).status_code == 404
    assert client.get("/api/v1/legal-fr/article", params={"code": "travail", "num": "L1234-9", "date": "hier"}).status_code == 422


def test_analysis_uses_local_article_without_piste(monkeypatch):
    import asyncio
    async def local(code, num):
        return LOCAL_ROWS
    async def no_piste_post(*args, **kwargs):
        raise AssertionError("Légifrance ne doit pas être appelé")
    monkeypatch.setattr(legal_fr, "_local_versions", local)
    monkeypatch.setattr(legal_fr, "_piste_post", no_piste_post)
    [source] = asyncio.run(legal_fr._fetch_article({"code": "travail", "num": "L1234-9"}))
    assert source["ref"] == "Code du travail, art. L1234-9" and source["status"] == "en vigueur"
    assert source["legifrance_id"] == "LEGIARTI000035644154"


# ─── Toutes juridictions (2026-12-12) ─────────────────────────────────────────

CA_DECISION = {"id": "ca1", "jurisdiction": "ca", "location": "ca_paris", "chamber": "c06",
               "number": "21/01234", "decision_date": "2024-05-02", "solution": "infirmation"}


def test_decision_source_names_the_court_of_appeal():
    from baobab.core.french_law import decision_source, location_label
    d = decision_source(CA_DECISION, {"ca_paris": "Cour d'appel de Paris"})
    assert d["ref"] == "CA Paris, 2024-05-02, n° 21/01234"
    assert d["jurisdiction"] == "ca" and d["location"] == "ca_paris"
    # Sans liste des sièges, le code reste lisible.
    assert decision_source(CA_DECISION)["ref"] == "CA Paris, 2024-05-02, n° 21/01234"
    assert location_label("tj75056", {"tj75056": "Tribunal judiciaire de Paris"}) == "Paris"
    assert location_label("tj75056") == "tj75056"


def test_judilibre_search_defaults_to_cour_de_cassation(client, monkeypatch):
    seen = {}
    async def fake_get(base, path, params=None):
        seen.update(params)
        return {"total": 1, "results": [DECISION]}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.post("/api/v1/legal-fr/search", json={"query": "bail", "source": "judilibre"})
    assert r.status_code == 200
    assert seen["jurisdiction"] == ["cc"] and seen["location"] is None


def test_judilibre_search_all_jurisdictions_with_period_and_date_sort(client, monkeypatch):
    seen = {}
    async def fake_get(base, path, params=None):
        seen.update(params)
        return {"total": 2, "results": [DECISION, CA_DECISION]}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.post("/api/v1/legal-fr/search", json={
        "query": "bail commercial", "source": "judilibre", "jurisdiction": "all", "scope": "soc",
        "date_start": "2023-01-01", "date_end": "2024-12-31", "sort": "date"})
    assert r.status_code == 200
    assert seen["jurisdiction"] == ["cc", "ca", "tj", "tcom", "cph"]
    assert seen["chamber"] is None  # la chambre ne vaut que pour la seule Cour de cassation
    assert seen["sort"] == "date" and seen["date_start"] == "2023-01-01"
    assert [x["jurisdiction"] for x in r.json()["results"]] == ["cc", "ca"]


def test_judilibre_search_one_court_of_appeal(client, monkeypatch):
    seen = {}
    async def fake_get(base, path, params=None):
        seen.update(params)
        return {"total": 1, "results": [CA_DECISION]}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.post("/api/v1/legal-fr/search", json={"query": "bail", "source": "judilibre",
                                                      "jurisdiction": "ca", "location": "ca_paris"})
    assert r.status_code == 200
    assert seen["jurisdiction"] == ["ca"] and seen["location"] == "ca_paris"


def test_judilibre_search_rejects_bad_filters(client):
    bad_date = client.post("/api/v1/legal-fr/search", json={"query": "bail", "source": "judilibre", "date_start": "2023"})
    bad_place = client.post("/api/v1/legal-fr/search", json={"query": "bail", "source": "judilibre",
                                                             "jurisdiction": "ca", "location": "../x"})
    assert bad_date.status_code == 422 and bad_place.status_code == 422


def test_case_law_scopes_query_the_right_legifrance_funds():
    for scope, fond in {"cetat": "CETAT", "constit": "CONSTIT", "juri": "JURI", "jufi": "JUFI", "cnil": "CNIL"}.items():
        body = legifrance_search_body("responsabilité", scope, 0, 10, "TOUS_LES_MOTS_DANS_UN_CHAMP", 0)
        assert body["fond"] == fond and body["recherche"]["filtres"] == []
    payload = {"results": [{"titles": [{"id": "CETATEXT000046312345",
                                        "title": "Conseil d'État, 5ème chambre, 12/12/2024, 476543"}],
                            "date": 1733961600000, "text": "responsabilité de l'État"}]}
    result = legifrance_results(payload)[0]
    assert result["kind"] == "jurisprudence" and result["date"] == "2024-12-12"
    assert result["url"] == "https://www.legifrance.gouv.fr/ceta/id/CETATEXT000046312345"


def test_jurisdictions_catalogue_reads_judilibre_and_lists_other_orders(client, monkeypatch):
    legal_fr._JURISDICTIONS_CACHE.update(at=0.0, data=None)
    calls = []
    async def fake_get(base, path, params=None):
        calls.append((path, params.get("id"), params.get("context_value")))
        if path == "/stats":
            # Judilibre déclare une décision du « 0201-02-24 » : date aberrante, écartée
            n, start = {"cc": (7, "0201-02-24"), "ca": (3, "1997-01-02")}[params["jurisdiction"]]
            return {"results": {"total_decisions": n, "min_decision_date": start, "max_decision_date": "2026-12-10"}}
        if params.get("id") == "jurisdiction":
            return {"id": "jurisdiction", "result": {"cc": "Cour de cassation", "ca": "Cour d'appel"}}
        if params.get("id") == "location" and params.get("context_value") == "ca":
            return {"id": "location", "result": {"ca_rennes": "Cour d'appel de Rennes", "ca_paris": "Cour d'appel de Paris"}}
        return {"id": params.get("id"), "result": {}}
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    r = client.get("/api/v1/legal-fr/jurisdictions")
    assert r.status_code == 200
    d = r.json()
    assert d["judilibre"]["jurisdictions"] == [{"key": "cc", "label": "Cour de cassation", "count": 7},
                                               {"key": "ca", "label": "Cour d'appel", "count": 3}]
    assert [p["key"] for p in d["judilibre"]["locations"]["ca"]] == ["ca_paris", "ca_rennes"]
    assert d["judilibre"]["total"] == 10 and d["judilibre"]["min_date"] == "1997-01-02"
    assert {x["fond"] for x in d["legifrance"]} == {"CETAT", "CONSTIT", "JURI", "JUFI", "CNIL"}
    assert d["complete"] is True
    # Deuxième appel : servi par le cache, aucun appel PISTE.
    n = len(calls)
    client.get("/api/v1/legal-fr/jurisdictions")
    assert len(calls) == n
    legal_fr._JURISDICTIONS_CACHE.update(at=0.0, data=None)
