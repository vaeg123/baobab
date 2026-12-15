-- Numéros d'articles longs : les annexes de certains codes (sécurité sociale, consommation,
-- construction) ont pour « numéro » un intitulé (« Annexe à l'article D. 211-2 du code de
-- la consommation »). Allonger un VARCHAR ne réécrit pas la table.
ALTER TABLE legal_fr_articles ALTER COLUMN num TYPE VARCHAR(200);
