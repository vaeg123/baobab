"""Recherche juridique sur une vraie base PostgreSQL (jetable).

Ces tests ne tournent que si BAOBAB_TEST_DATABASE_URL désigne une base de
test vide : ils y créent puis suppriment leurs propres tables. Ils reproduisent
le défaut constaté en production : Actes OHADA numérisés sans accents, un mot
par ligne, introuvables avec une recherche accentuée.
"""

import os
import uuid

import pytest

from baobab.api.routes import legal

TEST_DB = os.getenv("BAOBAB_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DB, reason="BAOBAB_TEST_DATABASE_URL non défini")

AUSCGIE = uuid.UUID("11111111-1111-1111-1111-111111111111")
ARRET = uuid.UUID("22222222-2222-2222-2222-222222222222")
CIMA = uuid.UUID("33333333-3333-3333-3333-333333333333")

SCHEMA = """
DROP TABLE IF EXISTS legal_document_relations, legal_provisions, legal_corpus;
CREATE TABLE legal_corpus (
    id uuid PRIMARY KEY, ref text, type text, corpus text, juridiction text, titre text,
    date_decision date, pays text, domaine text, resume text, sanction text, source_url text,
    country_code text, jurisdiction_code text, language_code text, legal_status text,
    official_citation text, source_code text, texte_integral text,
    effective_from date, effective_to date, publication_date date
);
CREATE TABLE legal_provisions (
    provision_id uuid PRIMARY KEY, document_id uuid, provision_number text, heading text,
    content text, valid_from date, valid_until date, status text, verification_status text,
    content_checksum text, source_url text
);
CREATE TABLE legal_document_relations (
    target_document_id uuid, relation_type text, provision_ref text
);
"""


@pytest.fixture
async def db(monkeypatch):
    import asyncpg

    monkeypatch.setattr(legal, "DATABASE_URL", TEST_DB)
    conn = await asyncpg.connect(TEST_DB)
    await conn.execute(SCHEMA)
    await conn.executemany(
        "INSERT INTO legal_corpus (id, ref, type, corpus, titre, resume, texte_integral) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7)",
        [
            (AUSCGIE, "AUSCGIE-2014", "acte_uniforme", "ohada",
             "Acte uniforme relatif au droit des sociétés commerciales et du GIE", "",
             "ACTE UNIFORME\nrelatif au droit des societes commerciales"),
            (ARRET, "Arrêt N°059/2022", "arret_ccja", "ohada",
             "Arrêt CCJA — SARL, qualité d'associé", "Litige entre associés d'une SARL.",
             "La Cour statue sur la qualité d'associé dans une société à responsabilité limitée."),
            (CIMA, "Code-CIMA-Sinistres", "code", "cima", "Code CIMA — sinistres",
             "Déclaration de sinistre.", "L'assuré doit déclarer le sinistre dans les cinq jours."),
        ],
    )
    await conn.executemany(
        "INSERT INTO legal_provisions (provision_id, document_id, provision_number, content) "
        "VALUES ($1, $2, $3, $4)",
        [
            (uuid.uuid4(), AUSCGIE, "348",
             "L' assemblee\ngenerale\nordinaire\nannuelle\nse reunit\ndans les six (6) mois\n"
             "de la cloture\nde\nl'exercice. Le gerant\nconvoque les associes."),
            (uuid.uuid4(), AUSCGIE, "354",
             "L' assemblee generale ordinaire se prononce sur les conventions."),
            (uuid.uuid4(), AUSCGIE, "12", "La societe est immatriculee au registre du commerce."),
        ],
    )
    yield conn
    await conn.execute("DROP TABLE IF EXISTS legal_document_relations, legal_provisions, legal_corpus")
    await conn.close()


async def test_provision_search_finds_unaccented_article_from_accented_question(db):
    articles = await legal._search_ohada_provisions(
        db,
        "Dans une SARL de droit OHADA, quel est le délai pour tenir l'assemblée générale "
        "ordinaire annuelle et que risque le gérant s'il ne la convoque pas ?",
    )
    assert articles, "aucun article trouvé"
    assert articles[0]["document_ref"] == "AUSCGIE-2014"
    assert articles[0]["provision_number"] == "348"
    assert "six (6) mois" in articles[0]["content"]
    assert "\n" not in articles[0]["content"]
    assert all(a["provision_number"] != "12" for a in articles)


async def test_ohada_article_search_is_accent_and_newline_insensitive(db):
    result = await legal.search_ohada_articles("assemblée générale ordinaire annuelle")
    assert [r["provision_number"] for r in result["results"]] == ["348"]

    in_code = await legal.ohada_code_articles(str(AUSCGIE), query="gérant")
    assert [r["provision_number"] for r in in_code["results"]] == ["348"]


async def test_corpus_search_total_counts_matches_not_whole_corpus(db):
    result = await legal._search_corpus_impl(
        legal.SearchRequest(query="déclarer le sinistre", limit=10)
    )
    assert result["total"] == 1
    assert result["results"][0]["ref"] == "Code-CIMA-Sinistres"


async def test_corpus_search_long_question_ignores_stopwords(db):
    result = await legal._search_corpus_impl(
        legal.SearchRequest(
            query="Dans une SARL, quelle est la qualité d'associé selon la jurisprudence ?",
            limit=10,
        )
    )
    refs = [r["ref"] for r in result["results"]]
    assert refs and refs[0] == "Arrêt N°059/2022"
    assert "Code-CIMA-Sinistres" not in refs
    assert result["total"] == len(refs)
