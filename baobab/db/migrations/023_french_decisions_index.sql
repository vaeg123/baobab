-- Index de jurisprudence française (fonds CASS et CONSTIT de la DILA, Licence Ouverte 2.0).
-- Une ligne par décision : référence, titrage et sommaire, sans le texte intégral (lu sur
-- Judilibre ou Légifrance à la demande). Sert à retrouver les arrêts de principe sans appel
-- aux API PISTE, et à chercher par mots dans les sommaires.

CREATE TABLE IF NOT EXISTS legal_fr_decisions (
    decision_id     VARCHAR(24) PRIMARY KEY,
    jurisdiction    VARCHAR(10) NOT NULL,
    chamber         VARCHAR(10),
    numbers         TEXT[] NOT NULL DEFAULT '{}',
    decision_date   DATE NOT NULL,
    title           TEXT,
    solution        TEXT,
    bulletin        TEXT,
    titrage         TEXT,
    sommaire        TEXT,
    cited           JSONB NOT NULL DEFAULT '[]'::jsonb,
    ecli            VARCHAR(80),
    source_archive  VARCHAR(120) NOT NULL,
    imported_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT legal_fr_decisions_id_check CHECK (decision_id ~ '^(JURITEXT|CONSTEXT)[0-9]{12}$')
);

CREATE INDEX IF NOT EXISTS idx_legal_fr_decisions_numbers
    ON legal_fr_decisions USING GIN (numbers);
CREATE INDEX IF NOT EXISTS idx_legal_fr_decisions_date
    ON legal_fr_decisions (jurisdiction, decision_date DESC);
-- Recherche plein texte (index d'expression, comme pour les articles) : les requêtes
-- doivent reprendre exactement l'expression french_decision_tsv(...).
CREATE OR REPLACE FUNCTION french_decision_tsv(titrage TEXT, sommaire TEXT)
RETURNS TSVECTOR LANGUAGE SQL IMMUTABLE PARALLEL SAFE AS $$
    SELECT setweight(to_tsvector('french'::regconfig, COALESCE(titrage, '')), 'A')
        || setweight(to_tsvector('french'::regconfig, COALESCE(sommaire, '')), 'B')
$$;
CREATE INDEX IF NOT EXISTS idx_legal_fr_decisions_search
    ON legal_fr_decisions USING GIN (french_decision_tsv(titrage, sommaire));
