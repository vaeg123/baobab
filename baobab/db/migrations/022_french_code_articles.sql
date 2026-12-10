-- Articles des codes français (fonds LEGI de la DILA, Licence Ouverte 2.0).
-- Une ligne par version d'article (identifiant LEGIARTI) : l'historique complet
-- permet de retrouver le texte applicable à une date donnée.
-- Table distincte de legal_provisions pour ne pas alourdir les recherches OHADA.

CREATE TABLE IF NOT EXISTS legal_fr_articles (
    legiarti_id      VARCHAR(20) PRIMARY KEY,
    code_key         VARCHAR(40) NOT NULL,
    legitext_id      VARCHAR(20) NOT NULL,
    num              VARCHAR(40),
    status           VARCHAR(20) NOT NULL,
    valid_from       DATE,
    valid_until      DATE,
    section_path     TEXT,
    content          TEXT NOT NULL,
    nota             TEXT,
    modified_by      JSONB NOT NULL DEFAULT '[]'::jsonb,
    content_sha256   CHAR(64) NOT NULL,
    source_archive   VARCHAR(120) NOT NULL,
    imported_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT legal_fr_articles_id_check CHECK (legiarti_id ~ '^LEGIARTI[0-9]{12}$'),
    CONSTRAINT legal_fr_articles_text_check CHECK (legitext_id ~ '^LEGITEXT[0-9]{12}$'),
    CONSTRAINT legal_fr_articles_sha_check CHECK (content_sha256 ~ '^[a-f0-9]{64}$')
);

CREATE INDEX IF NOT EXISTS idx_legal_fr_articles_lookup
    ON legal_fr_articles (code_key, num, valid_from DESC);
CREATE INDEX IF NOT EXISTS idx_legal_fr_articles_in_force
    ON legal_fr_articles (code_key, num) WHERE status = 'VIGUEUR';
-- Recherche plein texte sur les seuls articles en vigueur (index d'expression :
-- pas de colonne précalculée, environ 70 Mo économisés). Les requêtes doivent
-- reprendre exactement l'expression french_article_tsv(...) ci-dessous.
CREATE OR REPLACE FUNCTION french_article_tsv(section_path TEXT, content TEXT)
RETURNS TSVECTOR LANGUAGE SQL IMMUTABLE PARALLEL SAFE AS $$
    SELECT setweight(to_tsvector('french'::regconfig, COALESCE(section_path, '')), 'B')
        || setweight(to_tsvector('french'::regconfig, COALESCE(content, '')), 'C')
$$;

CREATE INDEX IF NOT EXISTS idx_legal_fr_articles_search
    ON legal_fr_articles USING GIN (french_article_tsv(section_path, content))
    WHERE status = 'VIGUEUR';
