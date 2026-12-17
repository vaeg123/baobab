"""Vérification des fondements de la qualification : base locale réessayée et journalisée,
vérifications limitées à quelques-unes à la fois (J-023)."""

import asyncio
import logging

from baobab.api.routes import legal, legal_fr


class _Conn:
    def __init__(self, rows):
        self.rows = rows

    async def fetch(self, *args):
        return self.rows

    async def close(self):
        pass


def test_local_versions_retries_once_and_logs_the_error(monkeypatch, caplog):
    calls = []

    async def flaky_conn():
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionResetError("coupure")
        return _Conn([{"num": "1240"}])

    monkeypatch.setattr(legal, "_conn", flaky_conn)
    with caplog.at_level(logging.WARNING, logger=legal_fr._LOG.name):
        rows = asyncio.run(legal_fr._local_versions("civil", "1240"))
    assert rows == [{"num": "1240"}] and len(calls) == 2
    assert "ConnectionResetError" in caplog.text and "art. 1240" in caplog.text


def test_local_versions_gives_up_after_two_failures(monkeypatch, caplog):
    async def broken_conn():
        raise OSError("base injoignable")

    monkeypatch.setattr(legal, "_conn", broken_conn)
    with caplog.at_level(logging.WARNING, logger=legal_fr._LOG.name):
        assert asyncio.run(legal_fr._local_versions("civil", "1112-1")) == []
    assert caplog.text.count("base injoignable") == 2


def test_verification_runs_at_most_a_few_checks_at_once(monkeypatch):
    running, peak = [0], [0]

    async def fetch_article(ref, as_of=None):
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        await asyncio.sleep(0.01)
        running[0] -= 1
        return [{"ref": f"Code civil, art. {ref['num']}", "url": None, "text": "texte"}]

    async def landmark(number, raise_errors=False):
        return await fetch_article({"num": number})

    monkeypatch.setattr(legal_fr, "_fetch_article", fetch_article)
    monkeypatch.setattr(legal_fr, "_landmark_decision", landmark)
    result = {"qualifications": [{
        "fondements_proposes": [{"code": "civil", "num": str(1100 + i)} for i in range(10)],
        "arrets_proposes": ["20-10.001", "20-10.002", "20-10.003", "20-10.004"],
    }]}
    checked = asyncio.run(legal_fr.verify_qualification(result, None))
    assert peak[0] <= legal_fr.VERIFY_CONCURRENCY
    assert all(f["status"] == "verifie" for f in checked["qualifications"][0]["fondements"])


def test_bases_beyond_the_limit_are_marked_out_of_limit_not_unavailable(monkeypatch):
    async def fetch_article(ref, as_of=None):
        return [{"ref": f"Code civil, art. {ref['num']}", "url": None, "text": "texte"}]

    monkeypatch.setattr(legal_fr, "_fetch_article", fetch_article)
    total = legal_fr.VERIFY_MAX_ARTICLES + 2
    result = {"qualifications": [{
        "fondements_proposes": [{"code": "civil", "num": str(1100 + i)} for i in range(total)],
        "arrets_proposes": [],
    }]}
    statuses = [f["status"] for f in asyncio.run(legal_fr.verify_qualification(result, None))["qualifications"][0]["fondements"]]
    assert statuses.count("verifie") == legal_fr.VERIFY_MAX_ARTICLES
    assert statuses[-2:] == ["hors_limite", "hors_limite"]



def test_recent_decisions_move_up_within_relevant_ones():
    decisions = [{"id": "a", "date": "1979-05-29"}, {"id": "b", "date": "1997-12-17"},
                 {"id": "c", "date": "1977-12-14"}, {"id": "d", "date": "2022-04-21"}]
    # poids : a 1,0 ; b 0,75 × 1,35 = 1,01 ; c 0,5 ; d 0,25 × 2,6 = 0,65
    assert [d["id"] for d in legal_fr.rerank_recent(decisions)] == ["b", "a", "d", "c"]


def test_judilibre_pages_are_cut_from_a_reranked_block_without_duplicates(monkeypatch):
    from fastapi.testclient import TestClient
    from baobab.api.main import app

    calls = []
    years = [1979, 2022, 1997, 2013, 1977, 2004] * 5  # 30 décisions par ordre de pertinence

    async def piste_get(base, path, params):
        calls.append(params)
        start = params["page"] * params["page_size"]
        return {"total": 30, "results": [
            {"id": f"d{start + i}", "jurisdiction": "cc", "chamber": "soc", "number": f"20-10.{start + i:03d}",
             "decision_date": f"{years[(start + i) % 30]}-01-0{1 + i % 9}", "solution": "rejet"}
            for i in range(params["page_size"])]}

    async def allowed(token, service):
        return {}

    monkeypatch.setattr(legal_fr, "_piste_get", piste_get)
    monkeypatch.setattr(legal_fr, "require_workspace_service", allowed)
    client = TestClient(app)
    pages = [client.post("/api/v1/legal-fr/search", json={"query": "faute", "source": "judilibre",
                                                            "page": n, "page_size": 10}).json() for n in range(3)]
    ids = [r["id"] for p in pages for r in p["results"]]
    assert len(ids) == 30 and len(set(ids)) == 30
    assert {c["page"] for c in calls} == {0} and {c["page_size"] for c in calls} == {30}
    assert pages[0]["results"][0]["date"].startswith("2022")
