-- Index de jurisprudence française : texte indexé enregistré dans une colonne.
-- Mesuré en production (2026-12-16) : la recherche par mots de l'analyse trouvait ~8 000 arrêts
-- en 4,9 s, la base recalculant french_decision_tsv(titrage, sommaire) pour chacun. La colonne
-- calculée en garde le résultat ; elle est mise à jour automatiquement à chaque import.
-- Résultats et classement inchangés (même expression). Aucune donnée existante n'est modifiée ;
-- l'index d'expression de la migration 023 est conservé.

ALTER TABLE legal_fr_decisions
    ADD COLUMN IF NOT EXISTS search_tsv TSVECTOR
    GENERATED ALWAYS AS (french_decision_tsv(titrage, sommaire)) STORED;

CREATE INDEX IF NOT EXISTS idx_legal_fr_decisions_search_tsv
    ON legal_fr_decisions USING GIN (search_tsv);

ANALYZE legal_fr_decisions;
