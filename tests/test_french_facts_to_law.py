"""Des faits au droit (2026-12-15) : qualification des faits, délais calculés par Baobab,
vérification des fondements, quota (une seule unité), points de vigilance."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
import asyncio

from baobab.api.routes import accounts, legal_fr
from baobab.core.french_law import add_duration, compute_deadline, normalize_qualification, normalize_vigilance

TODAY = date(2026, 12, 15)


def test_durations_follow_calendar_months():
    assert add_duration(date(2024, 1, 31), months=1) == date(2024, 2, 29)
    assert add_duration(date(2024, 2, 29), years=1) == date(2025, 2, 28)
    assert add_duration(date(2020, 5, 2), years=5) == date(2025, 5, 2)
    assert add_duration(date(2026, 12, 1), days=15) == date(2026, 12, 16)


def test_deadlines_are_computed_by_baobab_not_by_the_model():
    near = compute_deadline({"objet": "Action en garantie des vices cachés", "annees": 2,
                             "point_de_depart": "2025-01-10", "fondement": "C. civ., art. 1648"}, TODAY)
    assert near["echeance"] == "2027-01-10" and near["etat"] == "proche" and near["jours_restants"] == 26
    expired = compute_deadline({"objet": "Contestation", "mois": 12, "point_de_depart": "2024-06-01"}, TODAY)
    assert expired["etat"] == "expire" and expired["duree"] == "12 mois"
    open_ = compute_deadline({"objet": "Prescription", "annees": 5, "point_de_depart": "2025-03-01"}, TODAY)
    assert open_["etat"] == "en_cours"
    unknown = compute_deadline({"objet": "Prescription", "annees": 5, "point_de_depart": None}, TODAY)
    assert unknown["etat"] == "a_calculer" and unknown["echeance"] is None
    junk = compute_deadline({"objet": "x", "annees": "beaucoup", "point_de_depart": "2025-01-01"}, TODAY)
    assert junk["etat"] == "a_calculer"


RAW = {
    "faits_retenus": [{"fait": "Chute dans un supermarché sur une flaque", "date": "2026-03-02"}, {"fait": ""}],
    "date_faits": "2026-03-02", "precision_date": "jour",
    "qualifications": [
        {"titre": "Responsabilité du fait des choses", "solidite": "forte", "pourquoi": "Sol glissant",
         "fondements": [{"code": "civil", "num": "1242"}, {"code": "inconnu", "num": "1"}],
         "arrets_de_principe": ["Cass. 2e civ., n° 99-99.999", "n° 00-11.111"],
         "conditions": [{"condition": "Rôle actif de la chose", "etat": "douteux", "faits": "flaque", "preuves": "photos"},
                        {"condition": "Dommage", "etat": "inventé"}],
         "delais": [{"objet": "Prescription", "annees": 5, "point_de_depart": "2026-03-02", "fondement": "C. civ., art. 2226"}],
         "juridiction": "Tribunal judiciaire", "prealables": ["Tentative de règlement amiable"]},
        {"titre": "Obligation de sécurité du commerçant", "solidite": "???",
         "fondements": [{"nature": "loi", "numero": "85-677", "num": "3"}]},
        {"titre": ""},
    ],
    "questions": [{"question": "Y avait-il un panneau ?", "choix": []}],
    "vigilance": ["Conserver les vidéos du magasin"],
}


def test_qualification_is_bounded_and_deadlines_recomputed():
    result = normalize_qualification(RAW, TODAY)
    assert [q["titre"] for q in result["qualifications"]] == ["Responsabilité du fait des choses", "Obligation de sécurité du commerçant"]
    first, second = result["qualifications"]
    assert first["fondements_proposes"] == [{"code": "civil", "num": "1242"}]
    assert first["arrets_proposes"] == ["99-99.999", "00-11.111"]
    assert [c["etat"] for c in first["conditions"]] == ["douteux", "a_prouver"]
    assert first["delais"][0]["echeance"] == "2031-03-02"
    assert second["solidite"] == "moyenne"
    assert second["fondements_proposes"] == [{"nature": "loi", "numero": "85-677", "num": "3"}]
    assert result["questions"][0]["choix"] == ["Oui", "Non", "Je ne sais pas"]
    assert result["faits_retenus"] == [{"fait": "Chute dans un supermarché sur une flaque", "date": "2026-03-02"}]
    assert result["date_faits"]["date"] == "2026-03-02"


def test_vigilance_section_is_normalized():
    v = normalize_vigilance({"delais": [{"objet": "Appel", "mois": 1, "point_de_depart": "2026-12-01"}],
                             "prealables": ["Mise en demeure", ""], "competence": "Conseil de prud'hommes", "preuve": []}, TODAY)
    assert v["delais"][0]["echeance"] == "2027-01-01" and v["prealables"] == ["Mise en demeure"]
    assert normalize_vigilance({"delais": [], "prealables": []}) is None
    assert normalize_vigilance("rien") is None


@pytest.fixture
def qualify_env(monkeypatch):
    calls = {"quota": 0, "refund": 0, "credit": 0, "fetched": [], "landmarks": []}

    async def no_limit(**kwargs):
        return None

    async def quota(token):
        calls["quota"] += 1
        return {"used": 1, "limit": 10, "remaining": 9}

    async def refund(token):
        calls["refund"] += 1

    async def credit(token):
        calls["credit"] += 1

    async def fetch(ref, as_of=None):
        calls["fetched"].append((ref, as_of))
        if ref.get("nature") == "loi":
            raise legal_fr.HTTPException(429, "PISTE POST → 429")
        if ref.get("code") == "civil":
            return [{"ref": "Code civil, art. 1242", "url": "https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI1", "text": "On est responsable…"}]
        return []

    async def landmark(number, raise_errors=False):
        calls["landmarks"].append(number)
        return [{"ref": f"Cass. 2e civ., 2001-01-01, n° {number}", "id": "j1", "solution": "cassation"}] if number == "00-11.111" else []

    monkeypatch.setattr(legal_fr, "enforce_rate_limit", no_limit)
    monkeypatch.setattr(accounts, "check_and_increment_analyses_quota", quota)
    monkeypatch.setattr(accounts, "refund_analysis_quota", refund)
    monkeypatch.setattr(accounts, "grant_qualification_credit", credit)
    monkeypatch.setattr(legal_fr, "_fetch_article", fetch)
    monkeypatch.setattr(legal_fr, "_landmark_decision", landmark)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    return calls


def test_qualify_verifies_every_basis_and_grants_the_follow_up_analysis(qualify_env, monkeypatch):
    async def model(facts, api_key, model):
        assert "Date des faits indiquée par l'avocat : 2026-03-02" in facts
        return json.loads(json.dumps(RAW))

    monkeypatch.setattr(legal_fr, "_qualify_with_model", model)
    r = TestClient(app).post("/api/v1/legal-fr/qualify", headers={"X-User-Token": "usr_test"},
                             json={"facts": "Ma cliente a glissé sur une flaque dans un supermarché.", "facts_date": "2026-03-02"})
    assert r.status_code == 200, r.text
    body = r.json()
    first, second = body["qualifications"]
    assert first["fondements"][0]["verified"] is True and first["fondements"][0]["label"] == "Code civil, art. 1242"
    assert [a["verified"] for a in first["arrets"]] == [False, True]
    assert first["arrets"][0]["label"] == "Cass., pourvoi n° 99-99.999"
    assert second["fondements"][0] == {"label": "Loi n° 85-677, art. 3", "verified": False, "status": "non_controle",
                                        "url": None, "extrait": None, "code": None, "num": "3"}
    assert [a["status"] for a in first["arrets"]] == ["introuvable", "verifie"]
    assert all(as_of == "2026-03-02" for _, as_of in qualify_env["fetched"])
    assert body["date_faits"]["origin"] == "saisie"
    assert qualify_env == {**qualify_env, "quota": 1, "refund": 0, "credit": 1}


def test_qualify_failure_refunds_the_quota(qualify_env, monkeypatch):
    async def model(facts, api_key, model):
        return {"qualifications": []}

    monkeypatch.setattr(legal_fr, "_qualify_with_model", model)
    r = TestClient(app).post("/api/v1/legal-fr/qualify", headers={"X-User-Token": "usr_test"},
                             json={"facts": "Ma cliente a glissé sur une flaque dans un supermarché."})
    assert r.status_code == 502
    assert qualify_env["quota"] == 1 and qualify_env["refund"] == 1 and qualify_env["credit"] == 0


def test_qualify_rejects_too_short_facts(qualify_env):
    r = TestClient(app).post("/api/v1/legal-fr/qualify", headers={"X-User-Token": "usr_test"}, json={"facts": "vol"})
    assert r.status_code == 422 and qualify_env["quota"] == 0


def test_follow_up_analysis_uses_the_qualification_credit_once(monkeypatch):
    store = {"workspace_id": "w1", "plan": "basic", "analyses_today": 3, "analyses_reset_date": None}
    saved = []
    charged = []

    async def workspace(token, service):
        return store

    async def save(ws):
        saved.append(dict(ws))

    async def charge(token):
        charged.append(token)
        return {"used": 4}

    monkeypatch.setattr(accounts, "require_workspace_service", workspace)
    monkeypatch.setattr(accounts, "_save_workspace", save)
    monkeypatch.setattr(accounts, "check_and_increment_analyses_quota", charge)
    import asyncio

    asyncio.run(accounts.grant_qualification_credit("t"))
    assert store["qualification_credit_until"]
    first = asyncio.run(accounts.analysis_quota("t", from_qualification=True))
    assert first["from_qualification"] is True and first["used"] == 3 and not charged
    second = asyncio.run(accounts.analysis_quota("t", from_qualification=True))
    assert second == {"used": 4} and charged == ["t"]
    asyncio.run(accounts.analysis_quota("t"))
    assert charged == ["t", "t"]


def test_piste_retries_after_rate_limit(monkeypatch):
    import asyncio

    import httpx

    answers = [429, 429, 200]
    sleeps = []

    async def token():
        return "t"

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def request(self, method, url, **kwargs):
            code = answers.pop(0)
            return httpx.Response(code, json={"ok": True} if code == 200 else None,
                                  headers={"Retry-After": "1"} if code == 429 else {})

    monkeypatch.setattr(legal_fr, "_get_token", token)
    monkeypatch.setattr(legal_fr.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(legal_fr.asyncio, "sleep", fake_sleep)
    assert asyncio.run(legal_fr._piste_post("https://x", "/consult/getArticle", {"id": "a"})) == {"ok": True}
    assert sleeps == [1.0, 1.5] and answers == []


def _fake_suggest_client(monkeypatch, behaviours, calls):
    """Faux client : chaque appel consomme le comportement suivant (texte, "refusal" ou exception)."""
    import sys
    import types

    class _Messages:
        async def create(self, **kwargs):
            calls.append(kwargs)
            behaviour = behaviours.pop(0)
            if isinstance(behaviour, Exception):
                raise behaviour
            stop = "refusal" if behaviour == "refusal" else "end_turn"
            text = "" if behaviour == "refusal" else behaviour
            return types.SimpleNamespace(stop_reason=stop, content=[types.SimpleNamespace(type="text", text=text)])

    class _Client:
        def __init__(self, api_key=None):
            self.beta = types.SimpleNamespace(messages=_Messages())

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AsyncAnthropic=_Client))


def test_reference_choice_uses_the_analysis_model_by_default(monkeypatch):
    # essai Haiku retiré le 2026-12-15 (article 9-1 du code de procédure pénale manqué)
    assert legal_fr.SUGGEST_MODEL is None
    calls = []
    _fake_suggest_client(monkeypatch, ['{"articles": [{"code": "civil", "num": "1641"}], "jurisprudence": "vices cachés"}'], calls)
    result = asyncio.run(legal_fr._suggest_french_refs("Vices cachés ?", "k", "claude-sonnet-5-5"))
    assert result["articles"][0]["num"] == "1641"
    assert [c["model"] for c in calls] == ["claude-sonnet-5-5"] and calls[0]["fallbacks"] == "default"


def test_reference_choice_uses_the_fast_model_first(monkeypatch):
    monkeypatch.setattr(legal_fr, "SUGGEST_MODEL", "claude-haiku-5-5")
    calls = []
    _fake_suggest_client(monkeypatch, ['{"articles": [{"code": "civil", "num": "1641"}], "jurisprudence": "vices cachés"}'], calls)
    result = asyncio.run(legal_fr._suggest_french_refs("Vices cachés ?", "k", "claude-sonnet-5-5"))
    assert result["articles"][0]["num"] == "1641"
    assert [c["model"] for c in calls] == [legal_fr.SUGGEST_MODEL]
    assert "fallbacks" not in calls[0]  # Haiku n'a pas de repli côté serveur


def test_reference_choice_falls_back_to_the_analysis_model(monkeypatch):
    monkeypatch.setattr(legal_fr, "SUGGEST_MODEL", "claude-haiku-5-5")
    good = '{"articles": [{"code": "civil", "num": "1641"}], "jurisprudence": "vices cachés"}'
    for first in ("refusal", RuntimeError("panne"), "réponse sans JSON"):
        calls = []
        _fake_suggest_client(monkeypatch, [first, good], calls)
        result = asyncio.run(legal_fr._suggest_french_refs("Vices cachés ?", "k", "claude-sonnet-5-5"))
        assert result["jurisprudence"] == "vices cachés"
        assert [c["model"] for c in calls] == [legal_fr.SUGGEST_MODEL, "claude-sonnet-5-5"]
        assert calls[1]["fallbacks"] == "default"


def test_source_reading_is_bounded_in_time(monkeypatch):
    """Un article lent (Légifrance ralenti) est omis au bout du délai ; les autres sources restent."""
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_ID", "id")
    monkeypatch.setattr(legal_fr, "PISTE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(legal_fr, "SOURCES_BUDGET_SECONDS", 0.2)

    async def suggest(question, api_key, model):
        return {"articles": [{"code": "civil", "num": "1641"}, {"code": "civil", "num": "1648"}], "jurisprudence": "vices"}

    async def fetch(ref, as_of=None):
        if ref["num"] == "1648":
            await asyncio.sleep(5)
        return [{"source": "legifrance", "ref": f"Code civil, art. {ref['num']}"}]

    async def decisions(*args):
        return [{"source": "judilibre", "ref": "Cass. 1re civ."}]

    monkeypatch.setattr(legal_fr, "_suggest_french_refs", suggest)
    monkeypatch.setattr(legal_fr, "_fetch_article", fetch)
    monkeypatch.setattr(legal_fr, "_gather_decisions", decisions)
    result = asyncio.run(legal_fr.gather_french_sources("Vices cachés ?", api_key="k", model="m"))
    assert [s["ref"] for s in result["sources"]] == ["Code civil, art. 1641", "Cass. 1re civ."]
