"""Droit français : détection, articles cités, sources Légifrance / Judilibre."""

import asyncio

from baobab.api.routes import legal_fr
from baobab.core.french_law import (
    article_source,
    context_block,
    decision_source,
    extract_article_refs,
    is_french_question,
    normalize_suggested_refs,
)

LEGIFRANCE_ARTICLE = {
    "article": {
        "id": "LEGIARTI000019071126",
        "num": "L1232-1",
        "etat": "VIGUEUR",
        "texte": "Tout licenciement pour motif personnel est motivé dans les conditions définies par le présent chapitre . Il est justifié par une cause réelle et sérieuse.",
        "dateDebut": 1214524800000,
        "dateFin": 32472144000000,
    }
}

JUDILIBRE_ITEM = {
    "id": "6079b0429ba5988459c4f38b",
    "jurisdiction": "cc",
    "chamber": "soc",
    "number": "07-40.162",
    "ecli": "ECLI:FR:CCASS:2008:SO00528",
    "decision_date": "2008-03-11",
    "solution": "rejet",
    "publication": ["b"],
    "summary": "Doit être approuvée une cour d'appel qui décide…",
}


def test_detects_french_questions_without_capturing_ohada_ones():
    assert is_french_question("Quel préavis pour un licenciement selon le code du travail ?")
    assert is_french_question("Que prévoit l'article L. 1237-19 ?")
    assert is_french_question("Question quelconque", country_code="FR")
    assert not is_french_question("Délai de l'AGO annuelle d'une SARL OHADA ?")


def test_extracts_cited_articles_and_infers_the_code():
    refs = extract_article_refs(
        "Articulation de l'article L. 1232-1, de L225-38 et de l'article 1240 du code civil"
    )
    assert {"code": "travail", "num": "L1232-1"} in refs
    assert {"code": "commerce", "num": "L225-38"} in refs
    assert {"code": "civil", "num": "1240"} in refs


def test_explicit_code_name_wins_over_inference():
    assert extract_article_refs("article L. 110-1 du code du travail") == [
        {"code": "travail", "num": "L110-1"}
    ]


def test_suggested_refs_are_validated():
    refs = normalize_suggested_refs([
        {"code": "travail", "num": "L. 1232-1"},
        {"code": "inconnu", "num": "L1"},
        {"code": "commerce", "num": "n'importe quoi"},
        "texte",
    ])
    assert refs == [{"code": "travail", "num": "L1232-1"}]


def test_article_source_keeps_official_reference_and_dates():
    source = article_source("travail", LEGIFRANCE_ARTICLE)
    assert source["ref"] == "Code du travail, art. L1232-1"
    assert source["status"] == "en vigueur"
    assert source["valid_from"] == "2008-06-27"
    assert source["valid_until"] is None
    assert source["url"].endswith("LEGIARTI000019071126")
    assert "cause réelle et sérieuse" in context_block(source)


def test_decision_source_builds_citation():
    source = decision_source(JUDILIBRE_ITEM)
    assert source["ref"] == "Cass. soc., 2008-03-11, n° 07-40.162"
    assert source["published"] is True
    assert source["url"] == "https://www.courdecassation.fr/decision/6079b0429ba5988459c4f38b"


def test_gather_verifies_every_article_on_legifrance(monkeypatch):
    calls = []

    async def fake_suggest(question, api_key, model):
        return {
            "articles": [{"code": "travail", "num": "L1232-1"}, {"code": "travail", "num": "L9999-9"}],
            "jurisprudence": "licenciement cause réelle",
            "chambre": "soc",
        }

    async def fake_post(base, path, body):
        calls.append(body["num"])
        if body["num"] == "L9999-9":  # article inventé : Légifrance ne le connaît pas
            raise legal_fr.HTTPException(404, "introuvable")
        return LEGIFRANCE_ARTICLE

    async def fake_get(base, path, params):
        assert params["chamber"] == "soc" and params["query"] == "licenciement cause réelle"
        return {"results": [JUDILIBRE_ITEM]}

    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_ID", "id")
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(legal_fr, "_suggest_french_refs", fake_suggest)
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)

    async def no_local(code, num):
        return []
    monkeypatch.setattr(legal_fr, "_local_versions", no_local)

    gathered = asyncio.run(legal_fr.gather_french_sources(
        "Licenciement : faut-il une cause réelle et sérieuse ?", api_key="k", model="m"
    ))
    sources = gathered["sources"]
    assert gathered["facts"] is None
    assert sorted(calls) == ["L1232-1", "L9999-9"]
    assert [s["source"] for s in sources] == ["legifrance", "judilibre"]
    assert sources[0]["num"] == "L1232-1"


def test_gather_returns_nothing_without_piste_credentials(monkeypatch):
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_ID", "")
    assert asyncio.run(legal_fr.gather_french_sources("code du travail", api_key="k", model="m")) == {"sources": [], "facts": None}



# ─── T-005 : droit applicable à la date des faits ─────────────────────────────

from datetime import date as _date

from baobab.core.french_law import context_block, facts_date, french_prompt_rules, version_id_at

ROWS_L1234_9 = [  # base locale (DILA) : deux versions de L1234-9
    {"legiarti_id": "LEGIARTI000035644154", "num": "L1234-9", "status": "VIGUEUR", "valid_from": _date(2017, 9, 24),
     "valid_until": None, "content": "… huit mois d'ancienneté ininterrompus …", "section_path": None, "nota": None, "modified_by": None},
    {"legiarti_id": "LEGIARTI000019071188", "num": "L1234-9", "status": "MODIFIE", "valid_from": _date(2008, 6, 27),
     "valid_until": _date(2017, 9, 24), "content": "… une année d'ancienneté ininterrompue …", "section_path": None, "nota": None, "modified_by": None},
]


def _gather(monkeypatch, suggestion, rows=ROWS_L1234_9, facts_input=None):
    async def fake_suggest(question, api_key, model):
        return suggestion
    async def fake_get(base, path, params):
        return {"results": []}
    async def local(code, num):
        return rows
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_ID", "id")
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(legal_fr, "_suggest_french_refs", fake_suggest)
    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    monkeypatch.setattr(legal_fr, "_local_versions", local)
    return asyncio.run(legal_fr.gather_french_sources("Indemnité de licenciement ?", api_key="k", model="m",
                                                      facts_date_input=facts_input))


def test_facts_date_from_question_gives_applicable_and_current_versions(monkeypatch):
    g = _gather(monkeypatch, {"articles": [{"code": "travail", "num": "L1234-9"}], "date_faits": "2015-03-03",
                              "precision_date": "jour"})
    assert g["facts"] == {"date": "2015-03-03", "precision": "jour", "origin": "question"}
    roles = [(s["role"], s["legifrance_id"]) for s in g["sources"]]
    assert roles == [("applicable", "LEGIARTI000019071188"), ("current", "LEGIARTI000035644154")]
    block = context_block(g["sources"][0])
    assert "VERSION APPLICABLE AUX FAITS du 2015-03-03 — version du 2008-06-27 au 2017-09-24" in block
    assert "une année d'ancienneté" in block
    assert "VERSION EN VIGUEUR AUJOURD'HUI" in context_block(g["sources"][1])


def test_typed_facts_date_wins_and_unchanged_article_is_sent_once(monkeypatch):
    g = _gather(monkeypatch, {"articles": [{"code": "travail", "num": "L1234-9"}], "date_faits": "2015-03-03"},
                facts_input="2020-01-15")
    assert g["facts"] == {"date": "2020-01-15", "precision": "jour", "origin": "saisie"}
    assert [(s["role"], s.get("unchanged_since_facts")) for s in g["sources"]] == [("applicable", True)]


def test_article_that_did_not_exist_at_the_facts_date(monkeypatch):
    g = _gather(monkeypatch, {"articles": [{"code": "travail", "num": "L1234-9"}]}, facts_input="2001-05-01")
    assert len(g["sources"]) == 1 and g["sources"][0]["role"] == "current"
    assert g["sources"][0]["not_in_force_at_facts"] is True


def test_facts_date_validation_and_prompt_rules():
    assert facts_date("2015-03-01", "mois") == {"date": "2015-03-01", "precision": "mois"}
    assert facts_date("2999-01-01") is None and facts_date("0201-02-24") is None and facts_date("hier") is None
    rules = french_prompt_rules({"date": "2015-03-01", "precision": "mois", "origin": "question"})
    assert "DATE DES FAITS : 2015-03-01 (connue au mois près), déduite de la question" in rules
    assert "VERSION APPLICABLE AUX FAITS" in rules
    assert "DATE DES FAITS" not in french_prompt_rules(None)


def test_legifrance_version_at_a_date():
    article = {"articleVersions": [
        {"id": "LEGIARTI000035644154", "dateDebut": 1506211200000, "dateFin": 32472144000000},
        {"id": "LEGIARTI000019071188", "dateDebut": 1214524800000, "dateFin": 1506211200000}]}
    assert version_id_at(article, "2015-03-03") == "LEGIARTI000019071188"
    assert version_id_at(article, "2020-01-01") == "LEGIARTI000035644154"
    assert version_id_at(article, "2001-01-01") is None


def test_legifrance_fallback_reads_the_old_version(monkeypatch):
    current = {"article": {"id": "LEGIARTI000035644154", "num": "L1234-9", "etat": "VIGUEUR", "texte": "huit mois",
                           "dateDebut": 1506211200000, "dateFin": 32472144000000,
                           "articleVersions": [{"id": "LEGIARTI000035644154", "dateDebut": 1506211200000, "dateFin": 32472144000000},
                                               {"id": "LEGIARTI000019071188", "dateDebut": 1214524800000, "dateFin": 1506211200000}]}}
    old = {"article": {"id": "LEGIARTI000019071188", "num": "L1234-9", "etat": "MODIFIE", "texte": "une année",
                       "dateDebut": 1214524800000, "dateFin": 1506211200000}}
    calls = []
    async def fake_post(base, path, body):
        calls.append(path)
        return old if path == "/consult/getArticle" else current
    async def no_local(code, num):
        return []
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    monkeypatch.setattr(legal_fr, "_local_versions", no_local)
    sources = asyncio.run(legal_fr._fetch_article({"code": "travail", "num": "L1234-9"}, "2015-03-03"))
    assert [(s["role"], s["text"]) for s in sources] == [("applicable", "une année"), ("current", "huit mois")]
    assert calls == ["/consult/getArticleWithIdAndNum", "/consult/getArticle"]
