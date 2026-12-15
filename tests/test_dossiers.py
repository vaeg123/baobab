"""Historique des analyses, dossiers clients et échéances (lot D3-D4) : cloisonnement par espace,
limite de l'historique, suppression, échéances recalculées."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.core import dossiers as store_module
from baobab.core.dossiers import MemoryStore, all_deadlines, deadline_state, extract_deadlines

client = TestClient(app)

ANALYSIS = {"question": "Voiture d'occasion, moteur cassé", "fiche": {
    "titre": "Vente d'un véhicule d'occasion",
    "vigilance": {"delais": [
        {"objet": "Garantie de conformité", "duree": "2 ans", "point_de_depart": "2025-01-10", "echeance": "2027-01-10", "etat": "proche"},
        {"objet": "Vices cachés", "duree": "2 ans", "point_de_depart": None, "echeance": None, "etat": "a_calculer"}]}}}
QUALIFICATION = {"facts": "Récit", "qualifications": [
    {"titre": "Vices cachés", "delais": [{"objet": "Action", "echeance": "2026-12-01", "point_de_depart": "2024-12-01"}]}]}


@pytest.fixture
def store(monkeypatch):
    memory = MemoryStore()
    monkeypatch.setattr(store_module, "get_store", lambda: memory)
    monkeypatch.setattr("baobab.api.routes.dossiers.get_store", lambda: memory)

    async def find(token):
        return {"workspace_id": {"tok-a": "ws-a", "tok-b": "ws-b"}[token]} if token in {"tok-a", "tok-b"} else None

    monkeypatch.setattr("baobab.api.routes.accounts._find_workspace_by_token", find)
    return memory


def H(token="tok-a"):
    return {"X-User-Token": token}


def test_deadlines_keep_only_dated_items():
    assert [d["objet"] for d in extract_deadlines("analyse", ANALYSIS)] == ["Garantie de conformité"]
    assert extract_deadlines("qualification", QUALIFICATION)[0]["piste"] == "Vices cachés"
    assert deadline_state("2027-01-10", date(2026, 12, 15)) == {"etat": "proche", "jours_restants": 26}
    assert deadline_state("2026-12-01", date(2026, 12, 15))["etat"] == "expire"
    assert deadline_state("2027-06-01", date(2026, 12, 15))["etat"] == "en_cours"


def test_history_dossiers_and_deadlines_round_trip(store):
    saved = client.post("/api/v1/legal/history", json={"kind": "analyse", "data": ANALYSIS}, headers=H()).json()
    assert saved["titre"] == "Vente d'un véhicule d'occasion" and saved["nb_echeances"] == 1
    listed = client.get("/api/v1/legal/history", headers=H()).json()["results"]
    assert [r["result_id"] for r in listed] == [saved["result_id"]]
    assert client.get("/api/v1/legal/history?q=OCCASION", headers=H()).json()["results"]
    assert not client.get("/api/v1/legal/history?q=bail", headers=H()).json()["results"]
    full = client.get(f"/api/v1/legal/history/{saved['result_id']}", headers=H()).json()
    assert full["data"]["fiche"]["titre"] == "Vente d'un véhicule d'occasion"

    dossier = client.post("/api/v1/legal/dossiers", json={"nom": "Dupont c/ Garage", "reference": "2026-041"}, headers=H()).json()
    assert client.patch(f"/api/v1/legal/history/{saved['result_id']}", json={"dossier_id": dossier["dossier_id"]}, headers=H()).status_code == 200
    q = client.post("/api/v1/legal/history", json={"kind": "qualification", "data": QUALIFICATION,
                                                   "dossier_id": dossier["dossier_id"]}, headers=H()).json()
    assert q["titre"] == "Qualification : Vices cachés"
    dossiers = client.get("/api/v1/legal/dossiers", headers=H()).json()["dossiers"]
    assert dossiers[0]["nb_resultats"] == 2
    in_dossier = client.get(f"/api/v1/legal/history?dossier_id={dossier['dossier_id']}", headers=H()).json()["results"]
    assert len(in_dossier) == 2

    deadlines = client.get("/api/v1/legal/echeances", headers=H()).json()["echeances"]
    assert [d["echeance"] for d in deadlines] == ["2026-12-01", "2027-01-10"]  # triées par date
    assert deadlines[0]["dossier"] == "Dupont c/ Garage" and deadlines[0]["etat"] in {"expire", "proche", "en_cours"}

    patched = client.patch(f"/api/v1/legal/dossiers/{dossier['dossier_id']}", json={"notes": "Expertise le 3 février"}, headers=H()).json()
    assert patched["notes"] == "Expertise le 3 février" and patched["nom"] == "Dupont c/ Garage"
    removed = client.delete(f"/api/v1/legal/dossiers/{dossier['dossier_id']}", headers=H()).json()
    assert removed["analyses_supprimees"] == 2
    assert client.get("/api/v1/legal/history", headers=H()).json()["results"] == []


def test_other_workspaces_see_nothing(store):
    saved = client.post("/api/v1/legal/history", json={"kind": "analyse", "data": ANALYSIS}, headers=H("tok-a")).json()
    dossier = client.post("/api/v1/legal/dossiers", json={"nom": "Secret"}, headers=H("tok-a")).json()
    assert client.get("/api/v1/legal/history", headers=H("tok-b")).json()["results"] == []
    assert client.get("/api/v1/legal/dossiers", headers=H("tok-b")).json()["dossiers"] == []
    assert client.get(f"/api/v1/legal/history/{saved['result_id']}", headers=H("tok-b")).status_code == 404
    assert client.delete(f"/api/v1/legal/history/{saved['result_id']}", headers=H("tok-b")).status_code == 404
    assert client.patch(f"/api/v1/legal/history/{saved['result_id']}", json={"dossier_id": None}, headers=H("tok-b")).status_code == 404
    assert client.delete(f"/api/v1/legal/dossiers/{dossier['dossier_id']}", headers=H("tok-b")).status_code == 404
    # ranger dans le dossier d'un autre espace est refusé
    other = client.post("/api/v1/legal/history", json={"kind": "analyse", "data": ANALYSIS}, headers=H("tok-b")).json()
    assert client.patch(f"/api/v1/legal/history/{other['result_id']}", json={"dossier_id": dossier["dossier_id"]}, headers=H("tok-b")).status_code == 404
    assert client.get("/api/v1/legal/history", headers={"X-User-Token": "inconnu"}).status_code == 401


def test_history_keeps_the_50_latest_unfiled(store, monkeypatch):
    monkeypatch.setattr(store_module, "HISTORY_LIMIT", 3)
    dossier = client.post("/api/v1/legal/dossiers", json={"nom": "Gardé"}, headers=H()).json()
    client.post("/api/v1/legal/history", json={"kind": "analyse", "data": ANALYSIS, "dossier_id": dossier["dossier_id"]}, headers=H())
    for i in range(5):
        client.post("/api/v1/legal/history", json={"kind": "analyse", "data": {**ANALYSIS, "question": f"Q{i}", "fiche": {"titre": f"T{i}"}}}, headers=H())
    titles = [r["titre"] for r in client.get("/api/v1/legal/history", headers=H()).json()["results"]]
    assert titles[:3] == ["T4", "T3", "T2"] and "Vente d'un véhicule d'occasion" in titles  # le résultat rangé reste
    assert "T0" not in titles


def test_oversized_result_is_refused(store, monkeypatch):
    monkeypatch.setattr("baobab.api.routes.dossiers.MAX_DATA_BYTES", 100)
    r = client.post("/api/v1/legal/history", json={"kind": "analyse", "data": ANALYSIS}, headers=H())
    assert r.status_code == 413


def test_all_deadlines_recomputes_state():
    import asyncio

    memory = MemoryStore()

    async def run():
        d = await memory.create_dossier("ws", "Dossier", None, None)
        await memory.save_result("ws", "analyse", ANALYSIS, d["dossier_id"])
        return await all_deadlines(memory, "ws", today=date(2027, 2, 1))

    assert asyncio.run(run())[0]["etat"] == "expire"
