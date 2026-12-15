-- Historique des analyses et dossiers clients (lot D3-D4, 2026-12-15).
-- Données d'un cabinet : chaque ligne est rattachée à l'espace (workspace_id) et n'est lue
-- qu'avec la session de cet espace. Les analyses contiennent les faits des clients : la
-- suppression est définitive (pas de corbeille) et la suppression d'un dossier supprime ses
-- analyses. Les analyses non rangées sont limitées aux 50 plus récentes par espace.

CREATE TABLE IF NOT EXISTS legal_dossiers (
    dossier_id    VARCHAR(40) PRIMARY KEY,
    workspace_id  VARCHAR(80) NOT NULL,
    nom           VARCHAR(200) NOT NULL,
    reference     VARCHAR(100),
    notes         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_legal_dossiers_workspace
    ON legal_dossiers (workspace_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS legal_saved_results (
    result_id     VARCHAR(40) PRIMARY KEY,
    workspace_id  VARCHAR(80) NOT NULL,
    dossier_id    VARCHAR(40) REFERENCES legal_dossiers (dossier_id) ON DELETE CASCADE,
    kind          VARCHAR(20) NOT NULL CHECK (kind IN ('analyse', 'qualification')),
    titre         VARCHAR(300) NOT NULL,
    question      TEXT,
    data          JSONB NOT NULL,
    echeances     JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_legal_saved_results_workspace
    ON legal_saved_results (workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_legal_saved_results_dossier
    ON legal_saved_results (dossier_id, created_at DESC);
