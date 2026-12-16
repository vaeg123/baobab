"""
Routes API corpus juridique — recherche fulltext + sémantique + analyse.

POST /api/v1/legal/search   — recherche dans le corpus (fulltext + vecteur)
GET  /api/v1/legal/corpus   — liste paginée du corpus
GET  /api/v1/legal/corpus/{id} — détail d'un document
POST /api/v1/legal/analyze  — analyse d'une question juridique (IA)
"""

import json
import logging
import os
import time
import re as _re_cls
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from baobab.rate_limit import client_ip, enforce_rate_limit
from baobab.core.analysis_json import parse_analysis_json
from baobab.core.text_search import (
    accent_regex,
    keywords as _search_keywords,
    query_terms as _query_terms,
    stems as _search_stems,
)
from baobab.core.temporal import TEMPORAL_PROMPT_CONTRACT, normalize_temporal_fiche
from baobab.core.africa import OHADA_COUNTRY_CODES, africa_country_payload

router = APIRouter(tags=["legal"])
_LOG = logging.getLogger("baobab.legal")


# ─── Query classifier ─────────────────────────────────────────────────────────

def _classify_query(question: str) -> str:
    """Returns: 'arret' | 'loi' | 'question' | 'analyse'"""
    q = question.lower()
    # Court decision signals
    if any(_re_cls.search(p, q) for p in [
        r'\b(ccja|crca|tca|cour suprême|tribunal)\b',
        r'\b(décision|arrêt|jugement|délibération)\b.*n[°o]',
        r'\bn[°o]\s*[\d]{2,}[\s/]\d{4}',
    ]):
        return 'arret'
    # Statute/text signals
    if any(_re_cls.search(p, q) for p in [
        r'\b(art\.?|article)\s+\d+',
        r'\b(acte uniforme|code cima|code ohada|loi\s+n[°o]|décret|ordonnance|circulaire|instruction)\b',
        r'\b(audcg|auscgie|ausc|aucap|syscohada|cima)\b',
    ]):
        return 'loi'
    # Practical question signals
    if any(w in q for w in [
        'comment ', 'quelles sont les étapes', 'quels sont les délais', 'que faire',
        'combien de temps', 'comment créer', 'comment déclarer', 'comment obtenir',
        'quelle est la procédure', 'quelles formalités', 'comment calculer',
        'est-ce que je peux', 'puis-je ', 'quels documents', 'quelles conditions',
    ]):
        return 'question'
    return 'analyse'


def _json_field(value, fallback):
    """Normalise les champs JSONB, asyncpg pouvant les retourner sous forme de texte."""
    if value is None:
        return fallback
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return fallback
    return value


# ─── Prompt builders ──────────────────────────────────────────────────────────

ANALYSIS_MODEL = "claude-sonnet-5-5"


VIGILANCE_REMINDER = (
    "OBLIGATOIRE : le JSON comporte en plus le champ « vigilance » décrit dans les règles "
    "(délais avec durée en nombres et point de départ, préalables, compétence, preuve).\n\n"
)

# Fiche resserrée (lot C, 2026-12-15) : la rédaction prenait 30 à 60 s pour 12 000 à 22 000 caractères,
# en répétant les mêmes points d'une rubrique à l'autre.
CONCISION_RULES = (
    "LONGUEUR : fiche de 6 000 à 9 000 caractères au total, chaque idée exprimée une seule fois. "
    "Principe : 2 phrases au plus. Développement : l'essentiel, dans l'ordre conditions, délais, "
    "stratégie, sans recopier les textes. Positions : 2 au plus, 4 phrases chacune. Jurisprudence : "
    "une phrase d'apport par décision. Conclusion : 3 phrases au plus, sans redire le principe.\n\n"
)


def _build_prompt(question: str, query_type: str, context: str, n_docs: int,
                  extra_rules: str = "") -> str:
    base = (
        "Tu es BAOBAB, assistant juridique multi-juridictionnel spécialisé en droit français, "
        "européen, africain et international.\n"
        "RÈGLE ABSOLUE : réponds UNIQUEMENT à partir des documents du corpus fournis.\n"
        "Ne présente jamais une source étrangère ou internationale comme directement applicable "
        "sans expliquer son autorité dans la juridiction demandée.\n"
        + TEMPORAL_PROMPT_CONTRACT
        + extra_rules
        + "FORMAT : retourne UNIQUEMENT un objet JSON valide, sans markdown, sans ``` ni texte autour.\n\n"
    )

    if query_type == 'arret':
        schema = '''{
  "type": "arret",
  "identite": {
    "numero": "Référence de la décision ou Analyse #001",
    "date": "date en français",
    "juridiction": "CCJA / CRCA / TCA / BAOBAB Analyse",
    "formation": "Chambre ou formation concernée",
    "numero_recueil": "Corpus BAOBAB · N documents analysés",
    "domaine": "Domaine juridique précis"
  },
  "solidite": { "score": 4, "label": "ex: Jurisprudence établie — 3 citations recensées" },
  "principe": "Principe juridique central en 1-2 phrases.",
  "schema": {
    "question": "Question juridique reformulée",
    "reponse": "Réponse directe en 1 ligne",
    "consequence": "Conséquence pratique principale"
  },
  "passe": [{ "date": "1992", "texte": "Événement législatif ou procédural historique" }],
  "present": {
    "faits": "Faits et contexte en 3-5 phrases.",
    "pretentions": [
      { "partie": "Demandeur", "arg": "Argument" },
      { "partie": "Défendeur", "arg": "Argument" }
    ],
    "moyens": ["Moyen 1", "Moyen 2"],
    "question_droit": "Question de droit précise.",
    "raisonnement": "Analyse rigoureuse en markdown — **gras** pour termes clés, tirets pour listes.",
    "visa": ["Art. 312 Code CIMA"],
    "dispositif": "Conclusion en paragraphes ou liste à tirets."
  },
  "futur": {
    "citations": 0, "decisions": 0,
    "statut": "consacre", "statut_label": "Consacré en droit applicable",
    "usages": [{ "annee": "2025", "texte": "Application pratique recommandée" }]
  },
  "juges": []
}'''
        return (
            base
            + "TYPE : Analyse d'un arrêt ou décision juridique.\n\n"
            + f"SCHÉMA JSON :\n{schema}\n\n"
            + f"QUESTION : {question}\n\n"
            + f"CORPUS ({n_docs} document(s)) :\n{context}\n\n"
            + "Retourne le JSON complété :"
        )

    elif query_type == 'loi':
        schema = '''{
  "type": "loi",
  "reference": "Art. 260 Code CIMA — Délais sinistres",
  "titre": "Titre court du texte ou article",
  "domaine": "Droit des assurances · CIMA",
  "texte_article": "Reproduction fidèle ou paraphrase du texte si disponible.",
  "explication": "Explication juridique claire du texte en 3-5 phrases.",
  "historique": [
    { "annee": "1992", "texte": "Adoption ou modification historique" }
  ],
  "applicabilite": ["Côte d\'Ivoire", "Sénégal"],
  "points_attention": ["Point important 1", "Point important 2"],
  "sanctions": "Sanctions applicables si l\'article prévoit des sanctions, sinon null.",
  "jurisprudence_associee": ["Décision CRCA 2023/045 — résumé bref"],
  "textes_lies": ["Art. 261 Code CIMA", "Art. 312 Code CIMA"]
}'''
        return (
            base
            + "TYPE : Analyse d'un texte de loi, article ou acte uniforme.\n\n"
            + f"SCHÉMA JSON :\n{schema}\n\n"
            + f"QUESTION : {question}\n\n"
            + f"CORPUS ({n_docs} document(s)) :\n{context}\n\n"
            + "Retourne le JSON complété :"
        )

    elif query_type == 'question':
        schema = '''{
  "type": "question",
  "titre": "Titre de la question reformulée de façon précise",
  "domaine": "Droit des sociétés · OHADA · Côte d\'Ivoire",
  "reponse_directe": "Réponse directe en 1-2 phrases percutantes.",
  "etapes": [
    { "numero": 1, "titre": "Titre de l\'étape", "detail": "Explication de l\'étape avec les exigences légales." }
  ],
  "points_cles": [
    "Point juridique important 1",
    "Point juridique important 2"
  ],
  "textes_applicables": ["Art. 5 AUSC", "Art. 27 AUDCG"],
  "delais": "Délais légaux applicables si pertinents, sinon null.",
  "cout_indicatif": "Coût indicatif si connu, sinon null.",
  "organisme_competent": "CEPICI, tribunal, RCCM, etc. selon le cas.",
  "avertissement": "Limite du corpus : ce que le corpus ne couvre pas et ce qu\'il faut vérifier.",
  "corps": "Développement complet en markdown : paragraphes avec **gras** pour les obligations, tirets pour les listes. Doit être exhaustif."
}'''
        return (
            base
            + "TYPE : Question juridique pratique ou procédurale.\n"
            + "IMPORTANT : réponds de façon structurée, directe et pratique, puis relie obligatoirement "
            + "la réponse à son origine, au droit applicable à la date d'analyse et aux seules évolutions sourcées.\n\n"
            + f"SCHÉMA JSON :\n{schema}\n\n"
            + f"QUESTION : {question}\n\n"
            + f"CORPUS ({n_docs} document(s)) :\n{context}\n\n"
            + "Retourne le JSON complété :"
        )

    else:  # analyse
        schema = '''{
  "type": "analyse",
  "titre": "Titre de l\'analyse doctrinale",
  "domaine": "Droit des sociétés · OHADA",
  "principe": "Principe juridique central en 1-2 phrases.",
  "introduction": "Mise en contexte de la question en 3-4 phrases.",
  "developpement": "Analyse approfondie en markdown. **Gras** pour concepts clés. Tirets pour listes. Sauts de ligne entre paragraphes.",
  "positions": [
    { "titre": "Position A", "argument": "Développement de l\'argument" },
    { "titre": "Position B", "argument": "Développement de l\'argument contraire" }
  ],
  "jurisprudence": [
    { "ref": "CCJA n°045/2019", "apport": "Ce que cet arrêt apporte à la question" }
  ],
  "textes_applicables": ["Art. 5 AUSC"],
  "conclusion": "Synthèse et prise de position doctrinale motivée.",
  "limites": "Limites de l\'analyse au regard du corpus disponible."
}'''
        return (
            base
            + "TYPE : Analyse doctrinale ou question abstraite de droit.\n\n"
            + f"SCHÉMA JSON :\n{schema}\n\n"
            + f"QUESTION : {question}\n\n"
            + f"CORPUS ({n_docs} document(s)) :\n{context}\n\n"
            + "Retourne le JSON complété :"
        )

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://baobab:baobab@localhost:5432/baobab")

try:
    import asyncpg
    HAS_ASYNCPG = True
except ImportError:
    HAS_ASYNCPG = False


async def _require_active_workspace(x_user_token: str | None) -> dict:
    """
    Exige un token de workspace valide et actif (compte non suspendu).

    Avant correctif, tout le corpus juridique (le produit payant de
    BAOBAB) était lisible anonymement via /legal/search, /legal/corpus
    et /legal/corpus/{id} — le système de quota par plan n'était en fait
    appliqué qu'à /legal/analyze, et seulement quand le client daignait
    envoyer son token (cf. audit sécurité). Toute lecture du corpus
    nécessite désormais un compte, même gratuit.
    """
    from baobab.api.routes.accounts import require_workspace_service

    return await require_workspace_service(x_user_token, "legal_search")


# ─── Modèles ──────────────────────────────────────────────────────────────────

class SearchRequest(BaseModel):
    query: str
    corpus: str = "all"
    type: str | None = None        # decision_crca | arret_ccja | acte_uniforme | loi
    pays: str | None = None
    country_code: str | None = None
    jurisdiction_code: str | None = None
    language_code: str | None = None
    legal_status: str | None = None
    as_of: str | None = None
    domaine: str | None = None
    limit: int = 20
    offset: int = 0
    mode: Literal["fulltext", "semantic", "hybrid"] = "fulltext"


class AnalyzeRequest(BaseModel):
    question: str
    corpus: str = "all"
    country_code: str | None = None
    jurisdiction_code: str | None = None
    as_of: str | None = None
    facts_date: str | None = None  # date des faits (AAAA-MM-JJ) : droit français applicable à cette date
    from_qualification: bool = False  # analyse des pistes retenues après « Qualifier les faits »
    context_docs: int = 5          # nombre de docs à récupérer pour le contexte


class DocResult(BaseModel):
    id: str
    ref: str
    titre: str
    type: str
    corpus: str
    juridiction: str | None
    date_decision: str | None
    pays: str | None
    domaine: str | None
    resume: str | None
    sanction: str | None
    source_url: str | None
    country_code: str | None = None
    jurisdiction_code: str | None = None
    language_code: str | None = None
    legal_status: str | None = None
    official_citation: str | None = None
    source_code: str | None = None
    score: float | None = None


# ─── Helper DB ────────────────────────────────────────────────────────────────

async def _conn():
    if not HAS_ASYNCPG:
        raise HTTPException(503, "asyncpg non disponible")
    from baobab import db_pool

    return await db_pool.connect(DATABASE_URL)


def _row_to_doc(row, score: float | None = None) -> dict:
    return {
        "id": str(row["id"]),
        "ref": row["ref"] or "",
        "titre": row["titre"] or "",
        "type": row["type"],
        "corpus": row["corpus"],
        "juridiction": row["juridiction"],
        "date_decision": str(row["date_decision"]) if row["date_decision"] else None,
        "pays": row["pays"],
        "domaine": row["domaine"],
        "resume": (row["resume"] or "")[:500],
        "sanction": row["sanction"],
        "source_url": row["source_url"],
        "country_code": row["country_code"],
        "jurisdiction_code": row["jurisdiction_code"],
        "language_code": row["language_code"],
        "legal_status": row["legal_status"],
        "official_citation": row["official_citation"],
        "source_code": row["source_code"],
        "score": score,
    }


# ─── Endpoints ────────────────────────────────────────────────────────────────

@router.post("/legal/search")
async def search_corpus(req: SearchRequest, x_user_token: str | None = Header(default=None)):
    """Recherche fulltext dans le corpus juridique BAOBAB. Nécessite un compte actif."""
    await _require_active_workspace(x_user_token)
    return await _search_corpus_impl(req)


async def _search_corpus_impl(req: SearchRequest) -> dict:
    conn = await _conn()
    try:
        conditions = ["1=1"]
        params: list = []
        p = 1

        if req.corpus != "all":
            conditions.append(f"corpus = ${p}")
            params.append(req.corpus)
            p += 1
        if req.type:
            conditions.append(f"type = ${p}")
            params.append(req.type)
            p += 1
        if req.pays:
            conditions.append(f"pays ILIKE ${p}")
            params.append(f"%{req.pays}%")
            p += 1
        if req.country_code:
            conditions.append(f"country_code = ${p}")
            params.append(req.country_code.upper())
            p += 1
        if req.jurisdiction_code:
            conditions.append(f"jurisdiction_code = ${p}")
            params.append(req.jurisdiction_code.upper())
            p += 1
        if req.language_code:
            conditions.append(f"language_code = ${p}")
            params.append(req.language_code.lower())
            p += 1
        if req.legal_status:
            conditions.append(f"legal_status = ${p}")
            params.append(req.legal_status.upper())
            p += 1
        if req.as_of:
            conditions.append(f"(effective_from IS NULL OR effective_from <= ${p}::date)")
            params.append(req.as_of)
            p += 1
            conditions.append(f"(effective_to IS NULL OR effective_to >= ${p}::date)")
            params.append(req.as_of)
            p += 1
        if req.domaine:
            conditions.append(f"domaine ILIKE ${p}")
            params.append(f"%{req.domaine}%")
            p += 1

        where = " AND ".join(conditions)

        rows = []
        total = 0
        document_text = (
            "to_tsvector('french', coalesce(titre,'') || ' ' || coalesce(resume,'') "
            "|| ' ' || coalesce(texte_integral,''))"
        )
        columns = (
            "id, ref, type, corpus, juridiction, titre, date_decision, pays, domaine, resume, "
            "sanction, source_url, country_code, jurisdiction_code, language_code, legal_status, "
            "official_citation, source_code"
        )

        if req.mode == "fulltext" or req.mode == "hybrid":
            # 1) tous les mots (précis) ; 2) à défaut, au moins un mot significatif,
            # les documents qui en contiennent le plus étant classés en tête.
            or_terms = " | ".join(_query_terms(req.query, limit=10))
            attempts = [("plainto_tsquery", req.query)]
            if or_terms:
                attempts.append(("to_tsquery", or_terms))
            for tsquery_function, query_value in attempts:
                tsquery = f"{tsquery_function}('french', ${p})"
                fts_cond = f"{document_text} @@ {tsquery}"
                sql = f"""
                    SELECT {columns}, ts_rank({document_text}, {tsquery}) AS rank
                    FROM legal_corpus
                    WHERE {where} AND {fts_cond}
                    ORDER BY rank DESC
                    LIMIT ${p + 1} OFFSET ${p + 2}
                """
                rows = await conn.fetch(sql, *params, query_value, req.limit, req.offset)
                if rows:
                    total = await conn.fetchval(
                        f"SELECT COUNT(*) FROM legal_corpus WHERE {where} AND {fts_cond}",
                        *params, query_value,
                    )
                    break

        # Repli par mots-clés (sans les mots vides) si la recherche plein texte ne trouve rien
        if not rows:
            words = _search_keywords(req.query, limit=6) or [req.query.strip()]
            like_parts = []
            score_parts = []
            ilike_params = list(params)
            ip = p
            for kw in words:
                like_parts.append(
                    f"(titre ILIKE ${ip} OR resume ILIKE ${ip} OR texte_integral ILIKE ${ip})"
                )
                # Score : titre/résumé = 3 points, texte intégral = 1 point
                score_parts.append(
                    f"(CASE WHEN titre ILIKE ${ip} OR resume ILIKE ${ip} THEN 3 ELSE 0 END)"
                    f" + (CASE WHEN texte_integral ILIKE ${ip} THEN 1 ELSE 0 END)"
                )
                ilike_params.append(f"%{kw}%")
                ip += 1
            like_cond = " OR ".join(like_parts)
            relevance = " + ".join(score_parts) if score_parts else "1"
            sql = f"""
                SELECT {columns}, ({relevance})::float AS rank
                FROM legal_corpus
                WHERE {where} AND ({like_cond})
                ORDER BY rank DESC, date_decision DESC NULLS LAST
                LIMIT ${ip} OFFSET ${ip+1}
            """
            rows = await conn.fetch(sql, *ilike_params, req.limit, req.offset)
            total = await conn.fetchval(
                f"SELECT COUNT(*) FROM legal_corpus WHERE {where} AND ({like_cond})",
                *ilike_params,
            )

        results = [_row_to_doc(r, float(r["rank"])) for r in rows]

        return {
            "query": req.query,
            "total": total,
            "limit": req.limit,
            "offset": req.offset,
            "results": results,
        }

    finally:
        await conn.close()


@router.get("/legal/corpus")
async def list_corpus(
    corpus: str | None = Query(None),
    type: str | None = Query(None),
    pays: str | None = Query(None),
    country_code: str | None = Query(None),
    jurisdiction_code: str | None = Query(None),
    language_code: str | None = Query(None),
    legal_status: str | None = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    x_user_token: str | None = Header(default=None),
):
    """Liste paginée du corpus juridique. Nécessite un compte actif."""
    await _require_active_workspace(x_user_token)
    conn = await _conn()
    try:
        conditions = ["1=1"]
        params: list = []
        p = 1

        if corpus:
            conditions.append(f"corpus = ${p}")
            params.append(corpus)
            p += 1
        if type:
            conditions.append(f"type = ${p}")
            params.append(type)
            p += 1
        if pays:
            conditions.append(f"pays ILIKE ${p}")
            params.append(f"%{pays}%")
            p += 1
        if country_code:
            conditions.append(f"country_code = ${p}")
            params.append(country_code.upper())
            p += 1
        if jurisdiction_code:
            conditions.append(f"jurisdiction_code = ${p}")
            params.append(jurisdiction_code.upper())
            p += 1
        if language_code:
            conditions.append(f"language_code = ${p}")
            params.append(language_code.lower())
            p += 1
        if legal_status:
            conditions.append(f"legal_status = ${p}")
            params.append(legal_status.upper())
            p += 1

        where = " AND ".join(conditions)

        sql = f"""
            SELECT id, ref, type, corpus, juridiction, titre, date_decision,
                   pays, domaine, resume, sanction, source_url, country_code,
                   jurisdiction_code, language_code, legal_status, official_citation, source_code
            FROM legal_corpus
            WHERE {where}
            ORDER BY date_decision DESC NULLS LAST
            LIMIT ${p} OFFSET ${p+1}
        """
        params += [limit, offset]
        rows = await conn.fetch(sql, *params)

        total = await conn.fetchval(f"SELECT COUNT(*) FROM legal_corpus WHERE {where}", *params[:-2])

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "results": [_row_to_doc(r) for r in rows],
        }
    finally:
        await conn.close()


@router.get("/legal/corpus/{doc_id}")
async def get_document(doc_id: str, x_user_token: str | None = Header(default=None)):
    """Détail complet d'un document du corpus. Nécessite un compte actif."""
    await _require_active_workspace(x_user_token)
    conn = await _conn()
    try:
        row = await conn.fetchrow(
            """SELECT c.*,
                      b.facts AS brief_facts,b.procedure_history AS brief_procedure_history,
                      b.claims AS brief_claims,b.legal_question AS brief_legal_question,
                      b.applied_rules AS brief_applied_rules,b.holding AS brief_holding,
                      b.exact_disposition AS brief_exact_disposition,b.significance AS brief_significance,
                      b.precedent_status AS brief_precedent_status,b.past_context AS brief_past_context,
                      b.present_effect AS brief_present_effect,b.future_assessment AS brief_future_assessment,
                      b.future_evidence AS brief_future_evidence,b.professional_actions AS brief_professional_actions,
                      b.limitations AS brief_limitations,b.evidence_refs AS brief_evidence_refs,
                      b.extraction_method AS brief_extraction_method,b.editorial_status AS brief_editorial_status,
                      b.validation_score AS brief_validation_score,
                      b.automated_validation AS brief_automated_validation,
                      b.document_verified_at AS brief_document_verified_at,
                      b.reviewed_by AS brief_reviewed_by,b.reviewed_at AS brief_reviewed_at
               FROM legal_corpus c
               LEFT JOIN legal_documents d ON d.legacy_corpus_id=c.id
               LEFT JOIN legal_case_briefs b ON b.document_id=d.document_id
               WHERE c.id = $1""",
            doc_id,
        )
        if not row:
            raise HTTPException(404, f"Document {doc_id} introuvable")
        brief = None
        if row["brief_editorial_status"]:
            brief = {
                "faits": row["brief_facts"],
                "procedure": row["brief_procedure_history"],
                "pretentions": _json_field(row["brief_claims"], []),
                "question_droit": row["brief_legal_question"],
                "regles_appliquees": _json_field(row["brief_applied_rules"], []),
                "solution": row["brief_holding"],
                "dispositif": row["brief_exact_disposition"],
                "portee": row["brief_significance"],
                "statut_jurisprudentiel": row["brief_precedent_status"],
                "passe": _json_field(row["brief_past_context"], []),
                "present": row["brief_present_effect"],
                "futur": row["brief_future_assessment"],
                "preuves_futur": _json_field(row["brief_future_evidence"], []),
                "actions": _json_field(row["brief_professional_actions"], []),
                "limites": row["brief_limitations"],
                "preuves": _json_field(row["brief_evidence_refs"], []),
                "methode_extraction": row["brief_extraction_method"],
                "statut_editorial": row["brief_editorial_status"],
                "score_documentaire": row["brief_validation_score"],
                "controles_documentaires": _json_field(row["brief_automated_validation"], {}),
                "controle_documentaire_le": str(row["brief_document_verified_at"]) if row["brief_document_verified_at"] else None,
                "valide_par": row["brief_reviewed_by"],
                "valide_le": str(row["brief_reviewed_at"]) if row["brief_reviewed_at"] else None,
            }
        return {
            "id": str(row["id"]),
            "ref": row["ref"],
            "type": row["type"],
            "corpus": row["corpus"],
            "juridiction": row["juridiction"],
            "titre": row["titre"],
            "date_decision": str(row["date_decision"]) if row["date_decision"] else None,
            "parties": json.loads(row["parties"] or "{}"),
            "pays": row["pays"],
            "domaine": row["domaine"],
            "resume": row["resume"],
            "texte_integral": row["texte_integral"],
            "mots_cles": list(row["mots_cles"] or []),
            "source_url": row["source_url"],
            "country_code": row["country_code"],
            "jurisdiction_code": row["jurisdiction_code"],
            "language_code": row["language_code"],
            "legal_status": row["legal_status"],
            "source_code": row["source_code"],
            "official_identifier": row["official_identifier"],
            "official_citation": row["official_citation"],
            "publication_date": str(row["publication_date"]) if row["publication_date"] else None,
            "effective_from": str(row["effective_from"]) if row["effective_from"] else None,
            "effective_to": str(row["effective_to"]) if row["effective_to"] else None,
            "source_license": row["source_license"],
            "content_checksum": row["content_checksum"],
            "source_pdf_url": row["source_pdf_url"],
            "sanction": row["sanction"],
            "articles_cites": list(row["articles_cites"] or []),
            "metadata": json.loads(row["metadata"] or "{}"),
            "fiche_jurisprudentielle": brief,
            "created_at": str(row["created_at"]),
        }
    finally:
        await conn.close()


@router.get("/legal/corpus/{doc_id}/renditions")
async def list_document_renditions(doc_id: str, x_user_token: str | None = Header(default=None)):
    """Liste les copies internes disponibles, sans exposer leur URI de stockage."""
    await _require_active_workspace(x_user_token)
    conn = await _conn()
    try:
        rows = await conn.fetch(
            """SELECT r.rendition_id,r.rendition_type,r.page_number,r.mime_type,r.sha256,
                      r.byte_size,r.extraction_method,r.ocr_language,r.ocr_confidence,
                      r.review_status,r.created_at
               FROM legal_document_renditions r
               JOIN legal_documents d ON d.document_id=r.document_id
               WHERE d.legacy_corpus_id=$1::uuid
               ORDER BY CASE r.rendition_type WHEN 'ORIGINAL' THEN 0
                    WHEN 'SEARCHABLE_PDF' THEN 1 WHEN 'PAGE_IMAGE' THEN 2 ELSE 3 END,
                    r.page_number NULLS FIRST""",
            doc_id,
        )
        return {"results": [dict(row) for row in rows], "total": len(rows)}
    finally:
        await conn.close()


@router.get("/legal/corpus/{doc_id}/renditions/{rendition_id}/content")
async def get_document_rendition_content(
    doc_id: str, rendition_id: str, x_user_token: str | None = Header(default=None),
):
    """Diffuse une copie interne après vérification du compte et de l'appartenance au document."""
    await _require_active_workspace(x_user_token)
    conn = await _conn()
    try:
        row = await conn.fetchrow(
            """SELECT r.mime_type,r.rendition_type,r.sha256,b.content
               FROM legal_document_renditions r
               JOIN legal_document_rendition_blobs b ON b.rendition_id=r.rendition_id
               JOIN legal_documents d ON d.document_id=r.document_id
               WHERE d.legacy_corpus_id=$1::uuid AND r.rendition_id=$2::uuid""",
            doc_id, rendition_id,
        )
        if not row:
            raise HTTPException(404, "Copie documentaire introuvable")
        disposition = "inline" if row["mime_type"].startswith(("application/pdf", "image/")) else "attachment"
        return Response(
            content=bytes(row["content"]), media_type=row["mime_type"],
            headers={
                "Content-Disposition": f'{disposition}; filename="baobab-{row["rendition_type"].lower()}"',
                "X-Content-SHA256": row["sha256"],
                "Cache-Control": "private, max-age=300",
                "X-Content-Type-Options": "nosniff",
            },
        )
    finally:
        await conn.close()


async def _search_ohada_provisions(conn, question: str, limit: int = 6) -> list[dict]:
    """Articles des Actes uniformes OHADA les plus proches de la question.

    Recherche tolérante aux accents et aux sauts de ligne de la numérisation :
    chaque racine de mot présente dans l'article rapporte un point.
    """
    word_stems = _search_stems(question)
    if not word_stems:
        return []
    params: list = []
    score_parts = []
    for index, stem in enumerate(word_stems, start=1):
        score_parts.append(f"(CASE WHEN p.content ~* ${index} THEN 1 ELSE 0 END)")
        params.append(accent_regex(stem))
    min_score = 2 if len(word_stems) >= 2 else 1
    sql = f"""
        SELECT * FROM (
            SELECT p.provision_id, p.provision_number, p.content, c.id AS document_id,
                   c.ref AS document_ref, c.titre AS document_title, c.source_url,
                   ({" + ".join(score_parts)}) AS score
            FROM legal_provisions p JOIN legal_corpus c ON c.id = p.document_id
            WHERE c.corpus = 'ohada' AND c.type = 'acte_uniforme'
        ) scored
        WHERE score >= {min_score}
        ORDER BY score DESC, length(content) ASC
        LIMIT {int(limit)}
    """
    rows = await conn.fetch(sql, *params)
    return [
        {
            "provision_id": str(row["provision_id"]),
            "provision_number": row["provision_number"],
            "content": " ".join((row["content"] or "").split()),
            "document_id": str(row["document_id"]),
            "document_ref": row["document_ref"],
            "document_title": row["document_title"],
            "source_url": row["source_url"],
            "score": int(row["score"]),
        }
        for row in rows
    ]


@router.post("/legal/analyze")
async def analyze_question(
    req: AnalyzeRequest,
    http_request: Request,
    x_user_token: str = Header(...),
):
    """
    Analyse une question juridique :
    1. Recherche les documents pertinents dans le corpus
    2. Appelle Claude pour une réponse fondée sur la juridiction et la date demandées

    Le token utilisateur est OBLIGATOIRE et le quota est TOUJOURS vérifié
    et incrémenté avant tout appel IA. Avant correctif, ce contrôle était
    ignoré lorsque le client omettait simplement l'en-tête X-User-Token,
    ce qui permettait un accès anonyme et illimité à un appel Claude
    payant (cf. audit sécurité — vulnérabilité de logique métier,
    équivalent du contournement de paywall décrit au ch. 18 du livre).
    """
    # IP throttling en complément du quota par compte : ralentit aussi un
    # abus distribué sur plusieurs comptes gratuits créés en masse.
    checks_started = time.monotonic()
    await enforce_rate_limit(
        key=f"legal-analyze:{client_ip(http_request)}", limit=30, window_seconds=3600
    )
    limit_ms = round((time.monotonic() - checks_started) * 1000)

    from baobab.api.routes.accounts import analysis_quota

    quota_info = await analysis_quota(x_user_token, req.from_qualification)
    checks = {"limite_ms": limit_ms, "quota_ms": round((time.monotonic() - checks_started) * 1000) - limit_ms}

    async for event in _analysis_events(req, quota_info, stream=False, checks=checks):
        if event["event"] == "resultat":
            return event["data"]


@router.post("/legal/analyze/stream")
async def analyze_question_stream(
    req: AnalyzeRequest,
    http_request: Request,
    x_user_token: str = Header(...),
):
    """Même analyse que /legal/analyze, envoyée au fur et à mesure (une ligne JSON par événement) :
    l'avocat voit les sources puis la rédaction sans attendre la fin."""
    checks_started = time.monotonic()
    await enforce_rate_limit(
        key=f"legal-analyze:{client_ip(http_request)}", limit=30, window_seconds=3600
    )
    limit_ms = round((time.monotonic() - checks_started) * 1000)
    from baobab.api.routes.accounts import analysis_quota

    quota_info = await analysis_quota(x_user_token, req.from_qualification)
    checks = {"limite_ms": limit_ms, "quota_ms": round((time.monotonic() - checks_started) * 1000) - limit_ms}

    async def lines():
        try:
            async for event in _analysis_events(req, quota_info, stream=True, checks=checks):
                yield json.dumps(event, ensure_ascii=False, default=str) + "\n"
        except HTTPException as exc:
            yield json.dumps({"event": "erreur", "status": exc.status_code, "detail": exc.detail}, ensure_ascii=False) + "\n"
        except Exception as exc:  # le flux est commencé : l'erreur passe par un événement
            _LOG.exception("analyse en flux interrompue")
            yield json.dumps({"event": "erreur", "status": 500, "detail": exc.__class__.__name__}) + "\n"

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class ExportRequest(BaseModel):
    kind: Literal["analyse", "qualification"]
    data: dict


@router.post("/legal/export/docx")
async def export_docx(req: ExportRequest, x_user_token: str = Header(...)):
    """Analyse ou qualification affichée, rendue en document Word ; rien n'est enregistré."""
    from baobab.api.routes.accounts import _find_workspace_by_token
    from baobab.core.docx_export import analysis_docx, filename, qualification_docx

    if not await _find_workspace_by_token(x_user_token):
        raise HTTPException(401, "Session utilisateur invalide ou expirée.")
    content, title = (analysis_docx if req.kind == "analyse" else qualification_docx)(req.data)
    return Response(
        content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename(title)}"', "Cache-Control": "no-store"},
    )


async def _analysis_events(req: AnalyzeRequest, quota_info: dict, stream: bool, checks: dict | None = None):
    """Étapes de l'analyse sous forme d'événements : étape en cours, sources, texte rédigé
    (en flux seulement) puis résultat complet, identique à la réponse de /legal/analyze."""
    # Étape 1 : récupérer le contexte documentaire
    started = time.monotonic()
    first_text_ms = None
    yield {"event": "etape", "etape": "recherche"}
    import re as _re
    from baobab.core.french_law import context_block, french_prompt_rules, is_french_question, unverified_citations

    french = req.corpus in ("all", "fr") and is_french_question(
        req.question, req.country_code, req.jurisdiction_code
    )
    mentions_africa = bool(_re.search(
        r"ohada|cima|ccja|uemoa|cemac|cedeao|afrique|africain|c[ôo]te d['’]ivoire|cameroun|s[ée]n[ée]gal",
        req.question, _re.I,
    ))
    search_req = SearchRequest(
        query=req.question,
        corpus=req.corpus,
        country_code=req.country_code,
        jurisdiction_code=req.jurisdiction_code,
        as_of=req.as_of,
        limit=max(req.context_docs, 8),
        mode="fulltext",
    )

    try:
        # Question de droit français sans lien avec l'Afrique : le corpus africain ne répond pas,
        # ses résultats étaient écartés ; la recherche n'est plus lancée.
        docs = [] if french and not mentions_africa else (await _search_corpus_impl(search_req)).get("results", [])
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, f"Erreur base de données : {exc}") from exc

    # Récupère le texte intégral pour chaque document trouvé
    import html as _html

    def _clean_text(raw: str) -> str:
        """Supprime les balises HTML et décode les entités."""
        if not raw:
            return ""
        # Décode entités HTML (&nbsp; &#039; etc.)
        text = _html.unescape(raw)
        # Supprime les balises HTML
        text = _re.sub(r"<[^>]+>", " ", text)
        # Normalise les espaces
        text = _re.sub(r"\s{3,}", "\n", text)
        text = _re.sub(r" {2,}", " ", text)
        return text.strip()

    doc_ids = [d["id"] for d in docs if d.get("id")]
    full_texts: dict[str, str] = {}
    if doc_ids:
        try:
            conn2 = await _conn()
            try:
                rows = await conn2.fetch(
                    "SELECT id, texte_integral FROM legal_corpus WHERE id = ANY($1::uuid[])",
                    [__import__("uuid").UUID(i) for i in doc_ids],
                )
                for r in rows:
                    full_texts[str(r["id"])] = _clean_text(r["texte_integral"] or "")
            finally:
                await conn2.close()
        except Exception:
            pass  # on continue sans les textes intégraux si erreur

    # Droit français : textes officiels Légifrance et décisions Judilibre
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    official_sources: list[dict] = []
    facts: dict | None = None
    if french:
        from baobab.api.routes.legal_fr import gather_french_sources

        gathered = await gather_french_sources(
            req.question, api_key=api_key or None, model=ANALYSIS_MODEL, facts_date_input=req.facts_date
        )
        official_sources, facts = gathered["sources"], gathered["facts"]
        if not mentions_africa:
            docs = []  # le corpus africain ne répond pas à une question de droit français

    # Articles OHADA pertinents : l'article exact plutôt que le début d'un Acte entier
    articles: list[dict] = []
    if req.corpus in ("all", "ohada") and (not french or mentions_africa):
        try:
            conn3 = await _conn()
            try:
                articles = await _search_ohada_provisions(conn3, req.question)
            finally:
                await conn3.close()
        except Exception:
            articles = []  # l'analyse continue avec les documents trouvés

    context_parts = [context_block(source) for source in official_sources] + [
        f"--- [{a['document_ref']} — Article {a['provision_number']}] ---\n{a['content'][:1500]}"
        for a in articles
    ]
    for d in docs:
        ref = d["ref"] or d["titre"] or "Document"
        resume = (d["resume"] or "").strip()
        full = full_texts.get(d["id"], "")
        # Tronque le texte intégral à 1500 chars par doc pour libérer des tokens de sortie
        body = full[:1500] if full else resume
        snippet = f"--- [{ref}] ---\n{body}"
        context_parts.append(snippet)
    context = "\n\n".join(context_parts) if context_parts else "Aucun document trouvé dans le corpus."

    # Étape 2 : appel Claude (optionnel — dégradé si clé absente)
    analysis = None
    ai_available = bool(api_key)
    sources_ms = round((time.monotonic() - started) * 1000)
    output_tokens = None
    yield {
        "event": "etape", "etape": "redaction", "official_sources": official_sources,
        "facts_date": facts, "n_docs": len(docs) + len(articles), "ai_available": ai_available,
    }

    query_type = _classify_query(req.question)

    if ai_available:
        try:
            import anthropic
            client = anthropic.AsyncAnthropic(api_key=api_key)
            prompt = _build_prompt(
                req.question, query_type, context, len(docs) + len(articles) + len(official_sources),
                extra_rules=french_prompt_rules(facts) if official_sources else "",
            )
            if official_sources:
                # rappelée au plus près du format : sans cela le modèle omet souvent ce champ
                prompt = prompt.replace(
                    "Retourne le JSON complété :", CONCISION_RULES + VIGILANCE_REMINDER + "Retourne le JSON complété :"
                )
            # Appel asynchrone : ne bloque plus le serveur pendant la génération.
            # Repli automatique côté API si le modèle décline la demande.
            params = dict(
                model=ANALYSIS_MODEL,
                max_tokens=16000,
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                messages=[{"role": "user", "content": prompt}],
            )
            if stream:
                # Texte envoyé au fur et à mesure ; un modèle de repli reprend la rédaction depuis le début.
                parts: list[str] = []
                stop_reason = None
                events = await client.beta.messages.create(**params, stream=True)
                async for event in events:
                    if event.type == "content_block_delta" and getattr(event.delta, "type", "") == "text_delta":
                        parts.append(event.delta.text)
                        if first_text_ms is None:
                            first_text_ms = round((time.monotonic() - started) * 1000)
                        yield {"event": "texte", "t": event.delta.text}
                    elif event.type == "content_block_start" and getattr(event.content_block, "type", "") == "fallback":
                        parts = []
                        yield {"event": "reprise"}
                    elif event.type == "message_delta":
                        stop_reason = getattr(event.delta, "stop_reason", None) or stop_reason
                        output_tokens = getattr(getattr(event, "usage", None), "output_tokens", None)
                analysis = (
                    "Erreur IA : la demande n'a pas pu être traitée." if stop_reason == "refusal" else "".join(parts)
                )
            else:
                message = await client.beta.messages.create(**params)
                output_tokens = getattr(getattr(message, "usage", None), "output_tokens", None)
                if message.stop_reason == "refusal":
                    analysis = "Erreur IA : la demande n'a pas pu être traitée."
                else:
                    # seul le texte du dernier modèle (après un éventuel bloc de repli) compte
                    blocks = list(message.content)
                    cut = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)
                    analysis = "".join(block.text for block in blocks[cut + 1:] if block.type == "text")
        except Exception as exc:
            analysis = f"Erreur IA : {exc.__class__.__name__}"

    fiche = None
    if analysis and not analysis.startswith("Erreur IA"):
        fiche = parse_analysis_json(analysis)

    if fiche is not None:
        fiche = normalize_temporal_fiche(
            fiche,
            as_of=req.as_of,
            source_documents=[{"ref": source["ref"]} for source in official_sources] + [
                {"ref": f"{a['document_ref']}, art. {a['provision_number']}"} for a in articles
            ] + docs,
        )

    if isinstance(fiche, dict) and official_sources:
        from baobab.core.french_law import normalize_vigilance

        fiche["vigilance"] = normalize_vigilance(fiche.get("vigilance"))

    timings = {
        "sources_ms": sources_ms,
        "redaction_ms": round((time.monotonic() - started) * 1000) - sources_ms,
        "total_ms": round((time.monotonic() - started) * 1000),
        "caracteres": len(analysis or ""),
        "output_tokens": output_tokens,
        "premier_texte_ms": first_text_ms,
        **(checks or {}),
    }
    _LOG.info("analyse %s", json.dumps({"francais": french, "flux": stream, **timings}))
    yield {"event": "resultat", "data": {
        "question": req.question,
        "corpus": req.corpus,
        "response_type": query_type,
        "context_docs": docs,
        "context_articles": articles,
        "official_sources": official_sources,
        "french_law": french,
        "facts_date": facts,
        # Droit français : citations de la réponse absentes des sources officielles transmises.
        "unverified_citations": unverified_citations(fiche or analysis, official_sources) if official_sources and (fiche or analysis) else [],
        "analysis": analysis,
        "fiche": fiche,
        "ai_available": ai_available,
        "quota": quota_info,
        "timings": timings,
    }}


@router.get("/legal/africa/coverage")
async def africa_coverage():
    """Couverture réelle par État africain, sans confondre national et régional."""
    conn = await _conn()
    try:
        country_rows = await conn.fetch(
            """SELECT country_code,count(*) AS total,
                      count(*) FILTER (WHERE lower(type) ~ '(loi|code|decret|décret|arrete|arrêté|ordonnance|reglement|règlement)') AS legislation,
                      count(*) FILTER (WHERE lower(type) ~ '(arret|arrêt|decision|décision|jugement|jurisprudence)') AS case_law,
                      count(*) FILTER (WHERE source_code IS NOT NULL) AS sourced,
                      max(updated_at) AS last_update
               FROM legal_corpus WHERE country_code IS NOT NULL
               GROUP BY country_code"""
        )
        actual = {row["country_code"]: dict(row) for row in country_rows}
        ohada = await conn.fetchrow(
            """SELECT count(*) AS total,
                      count(*) FILTER (WHERE lower(type) ~ '(acte|traite|traité|reglement|règlement|loi|code)') AS legislation,
                      count(*) FILTER (WHERE lower(type) ~ '(arret|arrêt|avis|ordonnance|decision|décision)') AS case_law,
                      count(*) FILTER (WHERE coalesce(texte_integral,'')<>'') AS full_text,
                      max(updated_at) AS last_update
               FROM legal_corpus WHERE lower(corpus)='ohada'"""
        )
        countries = []
        for country in africa_country_payload():
            row = actual.get(country["code"], {})
            national_total = int(row.get("total") or 0)
            regional_total = int(ohada["total"] or 0) if country["ohada_member"] else 0
            countries.append({
                **country,
                "national": {
                    "total": national_total,
                    "legislation": int(row.get("legislation") or 0),
                    "case_law": int(row.get("case_law") or 0),
                    "sourced": int(row.get("sourced") or 0),
                    "last_update": str(row.get("last_update")) if row.get("last_update") else None,
                },
                "regional": {"ohada_documents": regional_total},
                "integration_status": "NATIONAL_ACTIVE" if national_total else (
                    "OHADA_ONLY" if regional_total else "PLANNED"
                ),
            })
        return {
            "countries": countries,
            "total_countries": len(countries),
            "ohada": dict(ohada),
            "methodology": "Les volumes nationaux proviennent des documents explicitement rattachés au code du pays. Le corpus OHADA est affiché séparément pour ses 17 États membres.",
        }
    finally:
        await conn.close()


@router.get("/legal/ohada/coverage")
async def ohada_coverage():
    """Mesure exploitable de l'implémentation OHADA par grande matière."""
    conn = await _conn()
    try:
        rows = await conn.fetch(
            """WITH classified AS (
                 SELECT CASE
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(sûret|surete|caution|hypoth|nantiss|gage)' THEN 'Sûretés'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(recouvr|saisie|exécution|execution|injonction)' THEN 'Recouvrement et voies d’exécution'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(sociét|societ|gie|gouvernance)' THEN 'Sociétés commerciales et GIE'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(collective|faillite|liquidation|redressement|concordat)' THEN 'Procédures collectives'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(arbitr|médiation|mediation)' THEN 'Arbitrage et médiation'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(comptab|syscohada)' THEN 'Droit comptable'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(transport)' THEN 'Transport routier'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(coopér|cooper)' THEN 'Sociétés coopératives'
                   WHEN lower(coalesce(domaine,'')||' '||coalesce(titre,'')) ~ '(commercial|commerçant|commercant|bail|fonds de commerce)' THEN 'Droit commercial général'
                   ELSE 'Autres matières OHADA' END AS matter,
                   type,texte_integral,source_code,updated_at
                 FROM legal_corpus WHERE lower(corpus)='ohada'
               )
               SELECT matter,count(*) AS documents,
                      count(*) FILTER (WHERE lower(type) ~ '(arret|arrêt|avis|ordonnance|decision|décision)') AS decisions,
                      count(*) FILTER (WHERE coalesce(texte_integral,'')<>'') AS full_text,
                      count(*) FILTER (WHERE source_code IS NOT NULL) AS sourced,
                      max(updated_at) AS last_update
               FROM classified GROUP BY matter ORDER BY documents DESC"""
        )
        return {
            "members": sorted(OHADA_COUNTRY_CODES),
            "member_count": len(OHADA_COUNTRY_CODES),
            "matters": [dict(row) for row in rows],
            "methodology": "Classement documentaire automatique à contrôler éditorialement. Les chiffres décrivent le corpus présent, pas l’exhaustivité du droit OHADA.",
        }
    finally:
        await conn.close()


@router.get("/legal/ohada/codes")
async def ohada_codes():
    """Actes uniformes découpés en articles, avec niveau de complétude explicite."""
    conn = await _conn()
    try:
        rows = await conn.fetch(
            """SELECT c.id,c.ref,c.titre,c.domaine,c.publication_date,c.source_url,
                      count(p.provision_id) AS articles,
                      count(p.provision_id) FILTER (WHERE p.verification_status='AUTOMATED_PARTIAL_SOURCE') AS partial_articles,
                      max(p.created_at) AS indexed_at
               FROM legal_corpus c
               LEFT JOIN legal_provisions p ON p.document_id=c.id
               WHERE c.corpus='ohada' AND c.type='acte_uniforme'
               GROUP BY c.id HAVING count(p.provision_id)>0
               ORDER BY c.publication_date DESC NULLS LAST,c.ref"""
        )
        return {
            "results": [dict(row) for row in rows], "total": len(rows),
            "coverage_complete": False,
            "notice": "Découpage automatisé de textes OHADA identifiés. Certains Actes uniformes restent partiels. Chaque article doit être comparé avec sa publication officielle avant tout usage professionnel.",
        }
    finally:
        await conn.close()


@router.get("/legal/ohada/articles/search")
async def search_ohada_articles(query: str, limit: int = 100):
    """Recherche un article dans tous les Actes OHADA matérialisés."""
    query = query.strip()
    if len(query) < 2:
        raise HTTPException(422, "Saisissez au moins 2 caractères")
    limit = max(1, min(limit, 200))
    conn = await _conn()
    try:
        rows = await conn.fetch(
            """SELECT p.provision_id,p.provision_number,p.heading,p.content,p.valid_from,p.valid_until,
                      p.verification_status,p.content_checksum,c.id AS document_id,c.ref AS document_ref,
                      c.titre AS document_title,c.source_url,c.publication_date,
                      (SELECT count(*) FROM legal_document_relations r
                       WHERE r.target_document_id=c.id
                         AND r.relation_type='EXPLICITLY_CITES_PROVISION'
                         AND r.provision_ref='Article '||p.provision_number) AS citation_count
               FROM legal_provisions p JOIN legal_corpus c ON c.id=p.document_id
               WHERE c.corpus='ohada' AND c.type='acte_uniforme'
                 AND (p.provision_number ILIKE $1 OR p.content ~* $4 OR c.ref ILIKE $2 OR c.titre ILIKE $2)
               ORDER BY CASE WHEN p.provision_number ILIKE $1 THEN 0 ELSE 1 END,
                        c.ref,CASE WHEN p.provision_number ~ '^[0-9]+$' THEN p.provision_number::int ELSE 999999 END,
                        p.provision_number LIMIT $3""",
            query,
            f"%{query}%",
            limit,
            accent_regex(query),
        )
        return {
            "query": query,
            "results": [dict(row) for row in rows],
            "total": len(rows),
            "limit": limit,
            "coverage_complete": False,
            "notice": "La recherche porte sur les articles actuellement indexés. Certains n'ont pas encore fait l'objet d'une validation éditoriale.",
        }
    finally:
        await conn.close()


@router.get("/legal/ohada/codes/{document_id}/articles")
async def ohada_code_articles(document_id: str, query: str | None = None, limit: int = 200):
    limit = max(1, min(limit, 500))
    query = query.strip() or None if query is not None else None
    conn = await _conn()
    try:
        document = await conn.fetchrow(
            """SELECT id,ref,titre,domaine,publication_date,source_url
               FROM legal_corpus WHERE id=$1::uuid AND corpus='ohada' AND type='acte_uniforme'""",
            document_id,
        )
        if not document:
            raise HTTPException(404, "Acte uniforme introuvable")
        rows = await conn.fetch(
            """SELECT provision_id,provision_number,heading,content,valid_from,valid_until,status,
                      verification_status,content_checksum,source_url,
                      (SELECT count(*) FROM legal_document_relations r
                       WHERE r.target_document_id=legal_provisions.document_id
                         AND r.relation_type='EXPLICITLY_CITES_PROVISION'
                         AND r.provision_ref='Article '||legal_provisions.provision_number) AS citation_count
               FROM legal_provisions WHERE document_id=$1::uuid
                 AND ($2::text IS NULL OR provision_number ILIKE $2 OR content ~* $3)
               ORDER BY CASE WHEN provision_number ~ '^[0-9]+$' THEN provision_number::int ELSE 999999 END,
                        provision_number LIMIT $4""",
            document_id, query, accent_regex(query) if query else None, limit,
        )
        return {"document": dict(document), "results": [dict(row) for row in rows], "total": len(rows)}
    finally:
        await conn.close()


@router.get("/legal/ohada/codes/{document_id}/articles/{provision_number}/decisions")
async def ohada_article_decisions(document_id: str, provision_number: str, limit: int = 50):
    """Décisions qui citent explicitement un article, avec la preuve textuelle du lien."""
    limit = max(1, min(limit, 100))
    conn = await _conn()
    try:
        provision = await conn.fetchrow(
            """SELECT p.provision_id,p.provision_number,p.valid_from,p.valid_until,p.verification_status,
                      c.ref AS document_ref,c.titre AS document_title,c.publication_date
               FROM legal_provisions p JOIN legal_corpus c ON c.id=p.document_id
               WHERE p.document_id=$1::uuid AND p.provision_number=$2
                 AND c.corpus='ohada' AND c.type='acte_uniforme'""",
            document_id,
            provision_number,
        )
        if not provision:
            raise HTTPException(404, "Article OHADA introuvable")
        relation_ref = f"Article {provision_number}"
        total = await conn.fetchval(
            """SELECT count(*) FROM legal_document_relations
               WHERE target_document_id=$1::uuid AND relation_type='EXPLICITLY_CITES_PROVISION'
                 AND provision_ref=$2""",
            document_id,
            relation_ref,
        )
        rows = await conn.fetch(
            """SELECT d.id,d.ref,d.titre,d.type,d.juridiction,d.pays,d.date_decision,
                      d.resume,d.source_url,d.source_pdf_url,d.articles_cites,
                      r.confidence_score,r.evidence
               FROM legal_document_relations r
               JOIN legal_corpus d ON d.id=r.source_document_id
               WHERE r.target_document_id=$1::uuid
                 AND r.relation_type='EXPLICITLY_CITES_PROVISION' AND r.provision_ref=$2
               ORDER BY d.date_decision DESC NULLS LAST,d.ref LIMIT $3""",
            document_id,
            relation_ref,
            limit,
        )
        decisions = []
        for row in rows:
            decision = dict(row)
            decision["evidence"] = _json_field(decision.get("evidence"), {})
            decisions.append(decision)
        return {
            "article": dict(provision),
            "results": decisions,
            "total": int(total or 0),
            "methodology": "Citation textuelle explicite détectée automatiquement ; le lien reste à valider éditorialement.",
        }
    finally:
        await conn.close()


@router.get("/legal/stats")
async def corpus_stats():
    """Statistiques du corpus juridique."""
    conn = await _conn()
    try:
        by_type = await conn.fetch(
            "SELECT type, corpus, COUNT(*) as n FROM legal_corpus GROUP BY type, corpus ORDER BY n DESC"
        )
        by_pays = await conn.fetch(
            "SELECT pays, COUNT(*) as n FROM legal_corpus WHERE pays != '' GROUP BY pays ORDER BY n DESC LIMIT 20"
        )
        total = await conn.fetchval("SELECT COUNT(*) FROM legal_corpus")
        return {
            "total": total,
            "by_type": [{"type": r["type"], "corpus": r["corpus"], "count": r["n"]} for r in by_type],
            "by_pays": [{"pays": r["pays"], "count": r["n"]} for r in by_pays],
        }
    finally:
        await conn.close()
