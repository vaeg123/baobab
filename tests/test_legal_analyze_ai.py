"""L'analyse juridique : appel IA asynchrone et fiche reconnue même entourée de ```."""

import sys
import types

from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.api.routes import legal

client = TestClient(app)


class _Block:
    def __init__(self, type_, text=""):
        self.type = type_
        self.text = text


def _install_fake_anthropic(monkeypatch, captured, text, stop_reason="end_turn"):
    class _Messages:
        async def create(self, **kwargs):
            captured.update(kwargs)
            return types.SimpleNamespace(
                stop_reason=stop_reason,
                content=[_Block("thinking"), _Block("text", text)],
            )

    class _FakeAsyncAnthropic:
        def __init__(self, api_key=None):
            self.beta = types.SimpleNamespace(messages=_Messages())

    fake_module = types.SimpleNamespace(AsyncAnthropic=_FakeAsyncAnthropic)
    monkeypatch.setitem(sys.modules, "anthropic", fake_module)


def _bypass_guards(monkeypatch):
    async def _no_limit(**kwargs):
        return None

    async def _quota(token):
        return {"used": 1, "limit": None}

    async def _search(req):
        return {"results": []}

    monkeypatch.setattr(legal, "enforce_rate_limit", _no_limit)
    monkeypatch.setattr(
        "baobab.api.routes.accounts.check_and_increment_analyses_quota", _quota
    )
    monkeypatch.setattr(legal, "_search_corpus_impl", _search)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")


def test_analyze_parses_fenced_json_and_uses_async_client(monkeypatch):
    captured = {}
    _bypass_guards(monkeypatch)
    _install_fake_anthropic(
        monkeypatch, captured, '```json\n{"type": "analyse", "titre": "AGO de la SARL"}\n```'
    )

    response = client.post(
        "/api/v1/legal/analyze",
        json={"question": "Délai de l'AGO dans une SARL OHADA ?"},
        headers={"X-User-Token": "usr_test"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["fiche"]["titre"] == "AGO de la SARL"
    assert body["fiche"]["trajectoire"]["date_analyse"]
    assert captured["model"] == legal.ANALYSIS_MODEL
    assert captured["fallbacks"] == "default"
    assert "thinking" not in captured


def test_analyze_reports_refusal_without_fiche(monkeypatch):
    captured = {}
    _bypass_guards(monkeypatch)
    _install_fake_anthropic(monkeypatch, captured, "", stop_reason="refusal")

    response = client.post(
        "/api/v1/legal/analyze",
        json={"question": "Question"},
        headers={"X-User-Token": "usr_test"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["fiche"] is None
    assert body["analysis"].startswith("Erreur IA")


def test_french_question_is_answered_from_official_sources(monkeypatch):
    captured = {}
    _bypass_guards(monkeypatch)
    _install_fake_anthropic(monkeypatch, captured, '{"type": "analyse", "titre": "Licenciement"}')

    official = [{
        "source": "legifrance", "ref": "Code du travail, art. L1232-1", "code": "Code du travail",
        "num": "L1232-1", "status": "en vigueur", "valid_from": "2008-06-27", "valid_until": None,
        "text": "Il est justifié par une cause réelle et sérieuse.",
        "url": "https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000019071126",
        "legifrance_id": "LEGIARTI000019071126",
    }]

    async def fake_gather(question, *, api_key, model, facts_date_input=None):
        return {"sources": official, "facts": None}

    async def no_ohada(conn, question, limit=6):
        raise AssertionError("pas de recherche OHADA pour une question de droit français")

    async def no_corpus(req):
        raise AssertionError("pas de recherche dans le corpus africain pour une question de droit français")

    monkeypatch.setattr("baobab.api.routes.legal_fr.gather_french_sources", fake_gather)
    monkeypatch.setattr(legal, "_search_ohada_provisions", no_ohada)
    monkeypatch.setattr(legal, "_search_corpus_impl", no_corpus)

    response = client.post(
        "/api/v1/legal/analyze",
        json={"question": "Licenciement pour insuffisance professionnelle : quelles conditions ?",
              "country_code": "FR"},
        headers={"X-User-Token": "token"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["french_law"] is True
    assert body["official_sources"][0]["num"] == "L1232-1"
    prompt = captured["messages"][0]["content"]
    assert "Code du travail, art. L1232-1" in prompt and "DROIT FRANÇAIS" in prompt
    assert "Code du travail, art. L1232-1" in body["fiche"]["trajectoire"]["sources_disponibles"]


def test_french_analysis_reasons_at_the_facts_date(monkeypatch):
    captured, seen = {}, {}
    _bypass_guards(monkeypatch)
    _install_fake_anthropic(monkeypatch, captured, '{"type": "analyse", "titre": "Indemnité"}')
    base = {"source": "legifrance", "ref": "Code du travail, art. L1234-9", "code": "Code du travail", "num": "L1234-9",
            "url": "https://www.legifrance.gouv.fr/codes/article_lc/x", "as_of": "2015-03-03"}
    official = [
        {**base, "status": "modifié", "valid_from": "2008-06-27", "valid_until": "2017-09-24", "role": "applicable",
         "text": "une année d'ancienneté", "legifrance_id": "LEGIARTI000019071188"},
        {**base, "status": "en vigueur", "valid_from": "2017-09-24", "valid_until": None, "role": "current",
         "text": "huit mois d'ancienneté", "legifrance_id": "LEGIARTI000035644154"},
    ]

    async def fake_gather(question, *, api_key, model, facts_date_input=None):
        seen["facts_date_input"] = facts_date_input
        return {"sources": official, "facts": {"date": "2015-03-03", "precision": "jour", "origin": "saisie"}}

    monkeypatch.setattr("baobab.api.routes.legal_fr.gather_french_sources", fake_gather)
    response = client.post(
        "/api/v1/legal/analyze",
        json={"question": "Indemnité de licenciement d'un salarié licencié en mars 2015 ?", "country_code": "FR",
              "facts_date": "2015-03-03"},
        headers={"X-User-Token": "token"},
    )
    assert response.status_code == 200
    assert seen["facts_date_input"] == "2015-03-03"
    assert response.json()["facts_date"] == {"date": "2015-03-03", "precision": "jour", "origin": "saisie"}
    prompt = captured["messages"][0]["content"]
    assert "DATE DES FAITS : 2015-03-03, saisie par l'utilisateur" in prompt
    assert "VERSION APPLICABLE AUX FAITS du 2015-03-03" in prompt and "une année d'ancienneté" in prompt
    assert "VERSION EN VIGUEUR AUJOURD'HUI" in prompt


def test_french_analysis_flags_citations_missing_from_sources(monkeypatch):
    captured = {}
    _bypass_guards(monkeypatch)
    _install_fake_anthropic(
        monkeypatch, captured,
        '{"type": "analyse", "titre": "Appel", "principe": "Trois mois (CPC, art. 908) ; voir aussi l\'art. 910-3."}',
    )
    official = [{"source": "legifrance", "ref": "Code de procédure civile, art. 908", "code": "Code de procédure civile",
                 "num": "908", "status": "en vigueur", "valid_from": "2024-09-01", "valid_until": None,
                 "text": "A peine de caducité…", "url": "https://www.legifrance.gouv.fr/codes/article_lc/x",
                 "legifrance_id": "LEGIARTI000048869023"}]

    async def fake_gather(question, *, api_key, model, facts_date_input=None):
        return {"sources": official, "facts": None}

    monkeypatch.setattr("baobab.api.routes.legal_fr.gather_french_sources", fake_gather)
    response = client.post(
        "/api/v1/legal/analyze",
        json={"question": "Délai pour conclure en appel ?", "country_code": "FR"},
        headers={"X-User-Token": "token"},
    )
    assert response.status_code == 200
    assert response.json()["unverified_citations"] == ["art. 910-3"]
    prompt = captured["messages"][0]["content"]
    assert "revirement" in prompt
    # champ « vigilance » rappelé juste avant le format attendu (2026-12-15)
    assert prompt.index("OBLIGATOIRE : le JSON comporte en plus le champ « vigilance »") < prompt.index("Retourne le JSON complété :")
    assert "LONGUEUR : fiche de 6 000 à 9 000 caractères" in prompt  # fiche resserrée (lot C)


def _install_fake_streaming_anthropic(monkeypatch, captured, chunks, fallback_after=None):
    """Flux d'événements de l'API : texte par morceaux, bloc de repli éventuel, fin de message."""
    ns = types.SimpleNamespace

    class _Messages:
        async def create(self, **kwargs):
            captured.update(kwargs)

            async def events():
                for i, chunk in enumerate(chunks):
                    if fallback_after is not None and i == fallback_after:
                        yield ns(type="content_block_start", content_block=ns(type="fallback"))
                    yield ns(type="content_block_delta", delta=ns(type="text_delta", text=chunk))
                yield ns(type="message_delta", delta=ns(stop_reason="end_turn"), usage=ns(output_tokens=42))

            return events()

    class _FakeAsyncAnthropic:
        def __init__(self, api_key=None):
            self.beta = types.SimpleNamespace(messages=_Messages())

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AsyncAnthropic=_FakeAsyncAnthropic))


def _stream_events(question):
    import json as _json

    response = client.post(
        "/api/v1/legal/analyze/stream", json={"question": question}, headers={"X-User-Token": "usr_test"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    return [_json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_streamed_analysis_sends_steps_text_then_the_same_result(monkeypatch):
    captured = {}
    _bypass_guards(monkeypatch)
    _install_fake_streaming_anthropic(monkeypatch, captured, ['{"type": "analyse", ', '"titre": "AGO de la SARL"}'])
    events = _stream_events("Délai de l'AGO dans une SARL OHADA ?")
    kinds = [e["event"] for e in events]
    assert kinds[:2] == ["etape", "etape"] and kinds[-1] == "resultat"
    assert events[1]["etape"] == "redaction"
    assert "".join(e["t"] for e in events if e["event"] == "texte") == '{"type": "analyse", "titre": "AGO de la SARL"}'
    result = events[-1]["data"]
    assert result["fiche"]["titre"] == "AGO de la SARL"
    assert result["timings"]["output_tokens"] == 42 and result["timings"]["total_ms"] >= 0
    assert captured["stream"] is True


def test_streamed_analysis_keeps_only_the_fallback_model_text(monkeypatch):
    _bypass_guards(monkeypatch)
    _install_fake_streaming_anthropic(
        monkeypatch, {}, ['{"type": "analyse", "titre": "Début abandonné', '{"type": "analyse", "titre": "Repli"}'],
        fallback_after=1,
    )
    events = _stream_events("Délai de l'AGO dans une SARL OHADA ?")
    assert "reprise" in [e["event"] for e in events]
    assert events[-1]["data"]["fiche"]["titre"] == "Repli"


def test_streamed_analysis_reports_errors_as_an_event(monkeypatch):
    _bypass_guards(monkeypatch)

    async def _broken(req):
        raise RuntimeError("base indisponible")

    monkeypatch.setattr(legal, "_search_corpus_impl", _broken)
    events = _stream_events("Délai de l'AGO dans une SARL OHADA ?")
    assert events[-1]["event"] == "erreur"


def test_french_question_mentioning_africa_still_searches_the_african_corpus(monkeypatch):
    captured, searched = {}, []
    _bypass_guards(monkeypatch)
    _install_fake_anthropic(monkeypatch, captured, '{"type": "analyse", "titre": "Bail"}')

    async def fake_gather(question, *, api_key, model, facts_date_input=None):
        return {"sources": [], "facts": None}

    async def corpus(req):
        searched.append(req.query)
        return {"results": []}

    monkeypatch.setattr("baobab.api.routes.legal_fr.gather_french_sources", fake_gather)
    monkeypatch.setattr(legal, "_search_corpus_impl", corpus)
    response = client.post(
        "/api/v1/legal/analyze",
        json={"question": "Bail commercial en France et en Côte d'Ivoire (OHADA) : quelles différences ?",
              "country_code": "FR"},
        headers={"X-User-Token": "token"},
    )
    assert response.status_code == 200
    assert len(searched) == 1

