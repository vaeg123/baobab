"""Index local de jurisprudence (fonds CASS et CONSTIT de la DILA, 2026-12-15) : arrêts de
principe retrouvés sans appel à PISTE, dédoublonnage avec Judilibre, extraction des archives."""

import asyncio
import gzip
import io
import json
import sys
import tarfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from baobab.api.main import app
from baobab.api.routes import legal_fr
from baobab.core.french_law import local_decision_source

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import extract_dila_juri  # noqa: E402

ROW = {"decision_id": "JURITEXT000007040303", "jurisdiction": "cc", "chamber": "civ1", "numbers": ["96-14.258"],
       "decision_date": date(1999, 3, 9), "solution": "Rejet", "bulletin": "Bulletin 1999 I N° 83 p. 55",
       "titrage": "AVOCAT - Discipline - Amnistie", "sommaire": "Il appartient au juge de rechercher…", "ecli": None}


def test_local_decision_reads_like_a_judilibre_source():
    s = local_decision_source(ROW)
    assert s["ref"] == "Cass. 1re civ., 1999-03-09, n° 96-14.258"
    assert s["solution"] == "rejet" and s["published"] is True and s["source"] == "dila"
    assert s["text"].startswith("AVOCAT - Discipline") and "rechercher" in s["text"]
    assert s["url"] == "https://www.legifrance.gouv.fr/juri/id/JURITEXT000007040303"
    constit = local_decision_source({**ROW, "decision_id": "CONSTEXT000054998632", "jurisdiction": "constit",
                                     "chamber": None, "numbers": ["2026-341"], "decision_date": "2026-10-15"})
    assert constit["ref"] == "Cons. const., 2026-10-15, n° 2026-341" and constit["url"].endswith("cons/id/CONSTEXT000054998632")


def test_landmark_comes_from_the_local_index_without_piste(monkeypatch):
    async def local(number, jurisdiction="cc"):
        return [local_decision_source(ROW)] if number == "96-14.258" else []

    async def no_piste(*args, **kwargs):
        raise AssertionError("PISTE ne doit pas être appelé")

    monkeypatch.setattr(legal_fr, "_local_decision_by_number", local)
    monkeypatch.setattr(legal_fr, "_piste_get", no_piste)
    [found] = asyncio.run(legal_fr._landmark_decision("96-14.258"))
    assert found["landmark"] is True and found["id"] == "JURITEXT000007040303"


def test_landmark_falls_back_on_judilibre_when_unknown_locally(monkeypatch):
    async def local(number, jurisdiction="cc"):
        return None  # table absente

    async def judilibre(base, path, params=None):
        return {"results": [{"id": "j1", "jurisdiction": "cc", "chamber": "soc", "number": "99-43.334",
                             "decision_date": "2002-07-10", "publication": ["b"], "summary": "Clause de non-concurrence"}]}

    monkeypatch.setattr(legal_fr, "_local_decision_by_number", local)
    monkeypatch.setattr(legal_fr, "_piste_get", judilibre)
    [found] = asyncio.run(legal_fr._landmark_decision("99-43.334"))
    assert found["id"] == "j1"


def test_same_decision_from_judilibre_and_index_is_kept_once(monkeypatch):
    async def judilibre(base, path, params=None):
        return {"results": [{"id": "j1", "jurisdiction": "cc", "chamber": "civ1", "number": "96-14.258",
                             "decision_date": "1999-03-09", "publication": ["b"], "summary": "avocat amnistie probité"}]}

    async def local_search(keywords, chamber=None, limit=4, jurisdiction="cc"):
        return [local_decision_source(ROW),
                local_decision_source({**ROW, "decision_id": "JURITEXT000007040999", "numbers": ["97-10.001"],
                                       "titrage": "AVOCAT - amnistie - probité"})]

    monkeypatch.setattr(legal_fr, "_piste_get", judilibre)
    monkeypatch.setattr(legal_fr, "_local_decision_search", local_search)
    decisions = asyncio.run(legal_fr._gather_decisions("avocat amnistie probité", "civ1", []))
    ids = [d["id"] for d in decisions]
    assert ids.count("j1") == 1 and "JURITEXT000007040303" not in ids and "JURITEXT000007040999" in ids


def test_resolve_a_pourvoi_falls_back_on_the_local_index(monkeypatch):
    async def allow(token, service):
        return {}

    async def judilibre_down(base, path, params=None):
        raise legal_fr.HTTPException(429, "PISTE → 429")

    async def local(number, jurisdiction="cc"):
        return [local_decision_source(ROW)]

    monkeypatch.setattr(legal_fr, "require_workspace_service", allow)
    monkeypatch.setattr(legal_fr, "_piste_get", judilibre_down)
    monkeypatch.setattr(legal_fr, "_local_decision_by_number", local)
    body = TestClient(app).get("/api/v1/legal-fr/resolve", params={"q": "96-14.258"}).json()
    assert body["source"] == "dila" and body["results"][0]["kind"] == "jurisprudence"
    assert body["results"][0]["title"] == "Cass. 1re civ., 1999-03-09, n° 96-14.258"


CASS_XML = """<?xml version="1.0" encoding="UTF-8"?><TEXTE_JURI_JUDI><META><META_COMMUN><ID>JURITEXT000007040303</ID></META_COMMUN>
<META_SPEC><META_JURI><TITRE>Cour de Cassation, Chambre civile 1, du 9 mars 1999, 96-14.258, Publié au bulletin</TITRE>
<DATE_DEC>1999-03-09</DATE_DEC><SOLUTION>Rejet.</SOLUTION></META_JURI><META_JURI_JUDI><NUMEROS_AFFAIRES>
<NUMERO_AFFAIRE>96-14258</NUMERO_AFFAIRE></NUMEROS_AFFAIRES><PUBLI_BULL publie="{pub}">Bulletin 1999 I N° 83 p. 55</PUBLI_BULL>
<FORMATION>CHAMBRE_CIVILE_1</FORMATION></META_JURI_JUDI></META_SPEC></META><TEXTE><BLOC_TEXTUEL><CONTENU>Attendu…</CONTENU></BLOC_TEXTUEL>
<SOMMAIRE><SCT ID="8A" TYPE="PRINCIPAL">AVOCAT - Discipline</SCT><SCT ID="8A" TYPE="REFERENCE">AMNISTIE</SCT><ANA ID="8A">Il appartient au juge…</ANA></SOMMAIRE></TEXTE>
<LIENS><LIEN sens="source" typelien="CITATION">Loi 95-884 1995-08-03 art. 14</LIEN><LIEN sens="source" typelien="CITATION">1° :</LIEN></LIENS></TEXTE_JURI_JUDI>"""


def test_extraction_keeps_published_decisions_with_their_summary(tmp_path):
    archive = tmp_path / "Freemium_cass_global_test.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, pub in [("JURITEXT000007040303", "oui"), ("JURITEXT000007040304", "non")]:
            data = CASS_XML.format(pub=pub).replace("JURITEXT000007040303", name).encode("utf-8")
            info = tarfile.TarInfo(f"cass/global/JURI/TEXT/00/{name}.xml")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    output = tmp_path / "out.jsonl.gz"
    assert extract_dila_juri.extract(archive, output) == {"lus": 2, "retenus": 1}
    [row] = [json.loads(line) for line in gzip.open(output, "rt", encoding="utf-8")]
    assert row["numbers"] == ["96-14.258"] and row["chamber"] == "civ1" and row["solution"] == "Rejet"
    assert row["titrage"] == "AVOCAT - Discipline" and row["sommaire"] == "Il appartient au juge…"
    assert row["cited"] == ["Loi 95-884 1995-08-03 art. 14"]


def test_local_index_needs_three_keywords_even_with_a_long_list():
    roots = legal_fr._keyword_roots("garage voiture occasion vice caché joint culasse compteur kilométrage conformité")
    assert len(roots) == 10
    relevant = {"text": "VENTE - Garantie - Vices cachés - Véhicule d'occasion", "ref": ""}  # vice, cache, occasi
    off_topic = {"text": "ACCIDENT DE LA CIRCULATION - Véhicule à moteur - Garde - Transfert", "ref": ""}
    assert not legal_fr._on_topic(relevant, roots)            # règle stricte : 5 mots-clés exigés
    assert legal_fr._on_topic(relevant, roots, loose=True)    # index local : 3 suffisent
    assert not legal_fr._on_topic(off_topic, roots, loose=True)
