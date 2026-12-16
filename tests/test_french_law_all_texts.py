"""Droit français, lot A de T-007 (2026-12-15) : tous les codes, textes non codifiés,
jurisprudence élargie, consignes et contrôle des citations."""

import asyncio

from baobab.api.routes import legal_fr
from baobab.core.french_law import (
    FRENCH_CODES,
    FRENCH_PROMPT_RULES,
    _code_from_text,
    article_source,
    context_block,
    extract_article_refs,
    normalize_article_num,
    normalize_suggested_refs,
    pick_text_result,
    text_short_title,
    unverified_citations,
)

BADINTER_ART_3 = {
    "article": {
        "id": "LEGIARTI000006839422",
        "num": "3",
        "etat": "VIGUEUR",
        "texte": "Les victimes, hormis les conducteurs de véhicules terrestres à moteur, sont indemnisées…",
        "dateDebut": 489369600000,
        "dateFin": 32472144000000,
        "textTitles": [{"titre": "LOI n° 85-677 du 5 juillet 1985"}],
        "articleVersions": [{"id": "LEGIARTI000006839422", "etat": "VIGUEUR",
                             "dateDebut": 489369600000, "dateFin": 32472144000000}],
    }
}

CPP_ART_8 = {
    "article": {
        "id": "LEGIARTI000033963740",
        "num": "8",
        "etat": "VIGUEUR",
        "texte": "L'action publique des délits se prescrit par six années révolues à compter du jour où l'infraction a été commise.",
        "dateDebut": 1488326400000,
        "dateFin": 32472144000000,
    }
}


def _no_local(monkeypatch):
    async def no_local(code, num):
        return []
    monkeypatch.setattr(legal_fr, "_local_versions", no_local)


# ─── Codes ────────────────────────────────────────────────────────────────────

def test_all_codes_have_a_legifrance_identifier_and_a_title():
    assert len(FRENCH_CODES) >= 50
    assert len({c["id"] for c in FRENCH_CODES.values()}) == len(FRENCH_CODES)
    assert all(c["id"].startswith("LEGITEXT") and c["titre"] for c in FRENCH_CODES.values())


def test_code_names_and_abbreviations_are_recognised():
    assert _code_from_text("du code de procédure pénale") == "procedure_penale"
    assert _code_from_text("du code pénal") == "penal"
    assert _code_from_text("du code de procédure civile") == "procedure_civile"
    assert _code_from_text("du Code civil") == "civil"
    assert _code_from_text("de l'urbanisme, code de l’urbanisme") == "urbanisme"
    assert _code_from_text("du CGI") == "impots" and _code_from_text("du CPP") == "procedure_penale"
    assert _code_from_text("du code forestier") == "forestier"
    assert _code_from_text("de la loi") is None


def test_article_numbers_are_normalised():
    assert normalize_article_num("L. 1234-9") == "L1234-9"
    assert normalize_article_num("150-0 a") == "150-0 A"
    assert normalize_article_num("9-1") == "9-1"
    assert normalize_article_num("R. 15-33-29") == "R15-33-29"
    assert normalize_article_num("1 bis") == "1 bis"
    assert normalize_article_num("n'importe quoi") == ""


def test_question_references_to_codes_and_uncodified_texts():
    refs = extract_article_refs(
        "Article 8 du code de procédure pénale, art. 150-0 A du CGI, article 3 de la loi n° 85-677 "
        "du 5 juillet 1985 et article 9 de l'ordonnance n° 2016-131."
    )
    assert {"code": "procedure_penale", "num": "8"} in refs
    assert {"code": "impots", "num": "150-0 A"} in refs
    assert {"nature": "loi", "numero": "85-677", "num": "3"} in refs
    assert {"nature": "ordonnance", "numero": "2016-131", "num": "9"} in refs


def test_suggested_references_accept_uncodified_texts():
    refs = normalize_suggested_refs([
        {"code": "procedure_penale", "num": "9-1"},
        {"nature": "loi", "numero": "85-677", "num": "3"},
        {"nature": "Décret", "numero": "2023-1391", "num": "2"},
        {"code": "inconnu", "num": "1"},
        {"nature": "loi", "numero": "du 5 juillet", "num": "3"},
    ])
    assert refs == [
        {"code": "procedure_penale", "num": "9-1"},
        {"nature": "loi", "numero": "85-677", "num": "3"},
        {"nature": "decret", "numero": "2023-1391", "num": "2"},
    ]


def test_uncodified_text_title_and_search_result():
    assert text_short_title("LOI n° 85-677 du 5 juillet 1985 tendant à l'amélioration") == "Loi n° 85-677 du 5 juillet 1985"
    results = [
        {"id": "LEGITEXT000036828111", "title": "LOI n° 2018-287 du 20 avril 2018 ratifiant l'ordonnance n° 2016-131"},
        {"id": "LEGITEXT000032006567", "title": "Ordonnance n° 2016-131 du 10 février 2016 portant réforme"},
    ]
    assert pick_text_result(results, "ordonnance", "2016-131")["id"] == "LEGITEXT000032006567"
    assert pick_text_result(results, "loi", "2016-131") is None


def test_uncodified_article_source():
    source = article_source(None, BADINTER_ART_3, "LOI n° 85-677 du 5 juillet 1985 tendant à")
    assert source["ref"] == "Loi n° 85-677 du 5 juillet 1985, art. 3"
    assert source["url"].endswith("/loda/article_lc/LEGIARTI000006839422")
    assert source["status"] == "en vigueur"
    assert "Loi n° 85-677 du 5 juillet 1985, art. 3 — en vigueur" in context_block(source)


# ─── Récupération ─────────────────────────────────────────────────────────────

def test_fetch_article_of_an_uncodified_law(monkeypatch):
    legal_fr._TEXT_IDS.clear()
    calls = []

    async def fake_post(base, path, body):
        calls.append(path)
        if path == "/search":
            assert body["fond"] == "LODA_DATE" and body["recherche"]["champs"][0]["criteres"][0]["valeur"] == "85-677"
            return {"results": [{"titles": [{"id": "LEGITEXT000006068902_06-07-1985",
                                              "title": "Loi n° 85-677 du 5 juillet 1985 tendant à l'amélioration"}]}]}
        assert body == {"id": "LEGITEXT000006068902", "num": "3"}
        return BADINTER_ART_3

    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    [source] = asyncio.run(legal_fr._fetch_article({"nature": "loi", "numero": "85-677", "num": "3"}))
    assert source["ref"] == "Loi n° 85-677 du 5 juillet 1985, art. 3"
    # le texte est mémorisé : un second appel ne refait pas la recherche
    asyncio.run(legal_fr._fetch_article({"nature": "loi", "numero": "85-677", "num": "3"}))
    assert calls.count("/search") == 1


def test_fetch_code_article_falls_back_on_search(monkeypatch):
    _no_local(monkeypatch)
    calls = []

    async def fake_post(base, path, body):
        calls.append(path)
        if path == "/consult/getArticleWithIdAndNum":
            return {"article": None}
        if path == "/search":
            champ = body["recherche"]["champs"][0]
            assert champ["typeChamp"] == "NUM_ARTICLE" and champ["criteres"][0]["valeur"] == "8"
            assert {"facette": "NOM_CODE", "valeurs": ["Code de procédure pénale"]} in body["recherche"]["filtres"]
            return {"results": [{"sections": [{"extracts": [
                {"id": "LEGIARTI000000000001", "num": "8-1"},
                {"id": "LEGIARTI000033963740", "num": "8"},
            ]}]}]}
        assert path == "/consult/getArticle" and body == {"id": "LEGIARTI000033963740"}
        return CPP_ART_8

    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    [source] = asyncio.run(legal_fr._fetch_article({"code": "procedure_penale", "num": "8"}))
    assert source["ref"] == "Code de procédure pénale, art. 8" and "six années" in source["text"]
    assert calls == ["/consult/getArticleWithIdAndNum", "/search", "/consult/getArticle"]


def _judilibre(id_, chamber="soc", publication=(), summary="Le délai butoir de l'action en garantie des vices cachés court de la vente."):
    # un numéro de pourvoi par décision : le même numéro désigne le même arrêt (dédoublonnage)
    number = f"21-15.{sum(map(ord, id_)) % 1000:03d}"
    return {"id": id_, "jurisdiction": "cc", "chamber": chamber, "number": number,
            "decision_date": "2023-07-21", "solution": "rejet", "publication": list(publication),
            "summary": f"{summary} ({id_})"}


def test_case_law_favours_solemn_and_published_decisions(monkeypatch):
    seen = []

    async def fake_get(base, path, params):
        seen.append(params)
        if params["chamber"] == ["mi", "pl"]:
            return {"results": [_judilibre("mixte", "mi", "b")]}
        if params.get("publication") == ["b"]:
            return {"results": [_judilibre("bulletin", "civ1", "b"), _judilibre("mixte", "mi", "b")]}
        if params.get("jurisdiction") == "ca":
            return {"results": [{**_judilibre("appel"), "jurisdiction": "ca", "location": "ca_paris"}]}
        return {"results": [_judilibre("proche", "civ1"), _judilibre("bulletin", "civ1", "b")]}

    async def fake_post(base, path, body):
        if path == "/search":
            assert body["fond"] == "CETAT"
            return {"results": [{"titles": [{"id": "CETATEXT000050812345", "title": "Conseil d'État, 18/12/2024, 473640"}]}]}
        assert path == "/consult/juri" and body == {"textId": "CETATEXT000050812345"}
        return {"text": {"id": "CETATEXT000050812345", "titre": "Conseil d'État, 5ème - 6ème chambres réunies, 18/12/2024, 473640",
                         "juridiction": "Conseil d'État", "texte": "Considérant que la mise en demeure…",
                         "solution": "Rejet", "dateTexte": 1734480000000}}

    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    monkeypatch.setattr(legal_fr, "_piste_post", fake_post)
    decisions = asyncio.run(legal_fr._gather_decisions("vice caché délai butoir", "civ1", ["ce", "ca"]))
    assert [d["id"] for d in decisions] == ["mixte", "bulletin", "proche", "CETATEXT000050812345", "appel"]
    solemn = next(p for p in seen if p["chamber"] == ["mi", "pl"])
    assert solemn["operator"] == "and" and solemn["jurisdiction"] == "cc"
    assert decisions[0]["ref"].startswith("Cass. ch. mixte")
    ce = decisions[3]
    assert ce["source"] == "legifrance_juri" and ce["ref"].startswith("Conseil d'État") and "mise en demeure" in ce["text"]
    assert "Conseil d'État" in context_block(ce)


def test_case_law_survives_a_failing_search(monkeypatch):
    async def fake_get(base, path, params):
        if params.get("publication"):
            raise legal_fr.HTTPException(400, "paramètre refusé")
        return {"results": [_judilibre("proche")]}

    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    assert [d["id"] for d in asyncio.run(legal_fr._gather_decisions("mots", None, []))] == ["proche"]


# ─── Consignes et contrôle des citations ──────────────────────────────────────

def test_prompt_rules_cover_reversals_and_distinct_regimes():
    assert "revirement" in FRENCH_PROMPT_RULES and "situations nées avant lui" in FRENCH_PROMPT_RULES
    assert "régimes distincts" in FRENCH_PROMPT_RULES and "à vérifier" in FRENCH_PROMPT_RULES


def test_unverified_citations_flag_only_what_no_source_supports():
    sources = [
        {"source": "legifrance", "ref": "Code de procédure civile, art. 908", "num": "908",
         "text": "… notifiées dans les conditions de l'article 911 …"},
        {"source": "judilibre", "ref": "Cass. 2e civ., 2017-06-01, n° 16-18.212", "text": "…"},
    ]
    answer = {
        "principe": "Délai de trois mois (CPC, art. 908) ; notification selon l'article 911.",
        "jurisprudence": ["Cass. 2e civ., 1er juin 2017, n° 16-18.212", "Cass. 2e civ., n° 21-12.345"],
        "limites": "Voir aussi l'art. 910-3, l'art. L. 221-24 et CE, 18 déc. 2024, n° 473640 ; CA Paris, n° 18/19578.",
    }
    assert unverified_citations(answer, sources) == [
        "art. 910-3", "art. L221-24", "n° 21-12.345", "n° 18/19578", "CE n° 473640"]
    assert unverified_citations("Selon l'article 908.", sources) == []


def test_broad_searches_keep_only_decisions_on_the_question(monkeypatch):
    off_topic = "Le licenciement d'une salariée pour port du voile dans une crèche est justifié."

    async def fake_get(base, path, params):
        if params["chamber"] == ["mi", "pl"]:
            return {"results": [_judilibre("baby-loup", "pl", "b", off_topic), _judilibre("mixte", "mi", "b")]}
        if params.get("publication") == ["b"]:
            return {"results": [_judilibre("hors-sujet", "soc", "b", off_topic)]}
        # la recherche la plus proche est gardée telle quelle
        return {"results": [_judilibre("proche", "civ1", summary="Autre formulation sans les mots.")]}

    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    decisions = asyncio.run(legal_fr._gather_decisions("vice caché délai butoir", "civ1", []))
    assert [d["id"] for d in decisions] == ["mixte", "proche"]


# ─── Arrêts de principe désignés par leur numéro ──────────────────────────────

def test_landmark_numbers_are_normalised():
    assert legal_fr.normalize_landmarks(["00-45.387", "n° 00-45.387", "Cass. soc., 10 juillet 2002, n° 99-43.334", "x", "12"]) == [
        "00-45.387", "99-43.334"]
    assert legal_fr.normalize_landmarks(None) == []


def test_landmark_decisions_are_verified_on_judilibre_and_come_first(monkeypatch):
    queries = []

    async def fake_get(base, path, params):
        queries.append(params["query"])
        if params["query"] == '"00-45.387"':
            return {"results": [
                {**_judilibre("rectif", "soc", (), "Rectification d'erreur matérielle de la clause de non-concurrence."),
                 "number": "00-45.387", "decision_date": "2002-10-01"},
                {**_judilibre("principe", "soc", ("b",), "Une clause de non-concurrence n'est licite que si elle comporte une contrepartie financière."),
                 "number": "00-45.387", "decision_date": "2002-07-10"},
                {**_judilibre("autre-numero", "soc", ("b",)), "number": "00-45.388"},
            ]}
        if params["query"] == '"99-99.999"':  # numéro inventé : Judilibre ne le connaît pas
            return {"results": []}
        return {"results": [_judilibre("proche", "soc", summary="Clause de non-concurrence et contrepartie financière.")]}

    monkeypatch.setattr(legal_fr, "_piste_get", fake_get)
    decisions = asyncio.run(legal_fr._gather_decisions(
        "clause non-concurrence contrepartie financière", "soc", [], ["00-45.387", "99-99.999"]))
    assert [d["id"] for d in decisions] == ["principe", "proche"]
    assert decisions[0]["landmark"] is True and "arrêt de principe" in context_block(decisions[0])
    assert '"99-99.999"' in queries


def test_gather_passes_suggested_landmarks(monkeypatch):
    seen = {}

    async def fake_suggest(question, api_key, model):
        return {"articles": [], "jurisprudence": "non-concurrence", "chambre": "soc",
                "arrets_de_principe": ["00-45.387"]}

    async def fake_gather(keywords, chamber, courts, landmarks=None, durations=None):
        seen["landmarks"] = landmarks
        return []

    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_ID", "id")
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(legal_fr, "_suggest_french_refs", fake_suggest)
    monkeypatch.setattr(legal_fr, "_gather_decisions", fake_gather)
    asyncio.run(legal_fr.gather_french_sources("Clause de non-concurrence ?", api_key="k", model="m"))
    assert seen["landmarks"] == ["00-45.387"]


def test_gather_logs_duration_of_each_source_read(monkeypatch, caplog):
    """Le journal « sources » donne la durée de chaque lecture, la plus longue d'abord."""
    import logging

    async def fake_suggest(question, api_key, model):
        return {"articles": [{"code": "civil", "num": "1641"}], "jurisprudence": "vice caché"}

    async def fake_fetch(ref, as_of=None):
        await asyncio.sleep(0.05)
        return []

    async def fake_search(*args, **kwargs):
        return []

    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_ID", "id")
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(legal_fr, "_suggest_french_refs", fake_suggest)
    monkeypatch.setattr(legal_fr, "_fetch_article", fake_fetch)
    monkeypatch.setattr(legal_fr, "_search_decisions", fake_search)
    monkeypatch.setattr(legal_fr, "_local_decision_search", fake_search)

    async def fake_count(keywords, chamber, durations):
        return []

    monkeypatch.setattr(legal_fr, "_local_match_count", fake_count)
    with caplog.at_level(logging.INFO, logger=legal_fr._LOG.name):
        asyncio.run(legal_fr.gather_french_sources("Vice caché ?", api_key="k", model="m"))
    logged = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("sources "))
    durations = __import__("json").loads(logged[len("sources "):])["durees_ms"]
    assert list(durations)[0] == "Code civil, art. 1641"
    assert {"judilibre bulletin", "judilibre proches", "index local"} <= set(durations)

