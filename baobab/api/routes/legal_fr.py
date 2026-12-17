"""
Connecteur PISTE — Droit français dans BAOBAB.

Routes :
  GET  /api/v1/legal-fr/status
  POST /api/v1/legal-fr/judilibre/search
  GET  /api/v1/legal-fr/judilibre/decision?id=...
  GET  /api/v1/legal-fr/judilibre/taxonomy
  POST /api/v1/legal-fr/legifrance/search
  POST /api/v1/legal-fr/legifrance/consult/{resource}

Sécurité : les credentials PISTE restent côté serveur.
"""

import asyncio
import json
import logging
import datetime
from collections import OrderedDict
import os
import re
import time
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel

from baobab.api.routes.accounts import require_workspace_service
from baobab.core.analysis_json import parse_analysis_json
from baobab.rate_limit import client_ip, enforce_rate_limit
from baobab.core.french_law import (
    FRENCH_CODES,
    JUDILIBRE_CHAMBERS,
    JUDILIBRE_JURISDICTIONS,
    JUDILIBRE_LOCATION_CONTEXTS,
    LEGIFRANCE_CASE_LAW_SCOPES,
    LEGIFRANCE_SCOPES,
    facts_date,
    plausible_date,
    version_id_at,
    article_modifications,
    article_source,
    article_versions,
    citing_query,
    decision_source,
    extract_article_refs,
    legifrance_results,
    legifrance_search_body,
    normalize_suggested_refs,
    normalize_article_num,
    parse_reference,
    QUALIFY_PROMPT,
    normalize_qualification,
    local_decision_source,
    pick_text_result,
)
from baobab.core.french_decisions import cites, followup_queries, same_case, judilibre_sheet, legifrance_decision_sheet
from baobab.core.french_texts import text_id as _text_id
from baobab.core.french_texts import text_sheet
from baobab.core.french_law import _clean as _clean_text
from baobab.core.french_law import _fold as _fold_text
from baobab.core.french_law import local_article_sheet, local_article_source, pick_version

_LOG = logging.getLogger("baobab.legal_fr")
router = APIRouter(tags=["droit-français"])

# Segment de ressource Légifrance : alphanumérique, tirets, underscores et
# slashes uniquement. Bloque en particulier ".." et les caractères qui
# permettraient de sortir du chemin `/consult/` prévu par l'API PISTE
# (cf. audit sécurité — chemin non validé transmis à une API tierce).
_RESOURCE_PATTERN = re.compile(r"^[A-Za-z0-9_\-/]{1,200}$")


def _validate_resource(resource: str) -> str:
    if not _RESOURCE_PATTERN.match(resource) or ".." in resource:
        raise HTTPException(422, "Paramètre 'resource' invalide.")
    return resource

# ── Config PISTE ──────────────────────────────────────────────────────────────
def _env(name: str, default: str = "") -> str:
    # Les valeurs collées dans Vercel portent parfois un espace ou un retour à
    # la ligne en trop : PISTE répond alors « invalid_client ».
    return (os.environ.get(name) or default).strip()


PISTE_TOKEN_URL    = _env("PISTE_TOKEN_URL", "https://sandbox-oauth.piste.gouv.fr/api/oauth/token")
PISTE_CLIENT_ID    = _env("PISTE_CLIENT_ID")
PISTE_CLIENT_SECRET= _env("PISTE_CLIENT_SECRET")
PISTE_SCOPE        = _env("PISTE_SCOPE", "openid")

JUDILIBRE_BASE = _env("JUDILIBRE_API_BASE_URL", "https://sandbox-api.piste.gouv.fr/cassation/judilibre/v1.0").rstrip("/")
LEGIFRANCE_BASE= _env("LEGIFRANCE_API_BASE_URL", "https://sandbox-api.piste.gouv.fr/dila/legifrance/lf-engine-app").rstrip("/")

# ── Cache token en mémoire ────────────────────────────────────────────────────
_token_cache: dict[str, Any] = {"access_token": None, "expires_at": 0}


async def _get_token() -> str:
    if _token_cache["access_token"] and _token_cache["expires_at"] > time.time() + 60:
        return _token_cache["access_token"]

    if not PISTE_CLIENT_ID or not PISTE_CLIENT_SECRET:
        raise HTTPException(503, "PISTE non configuré (PISTE_CLIENT_ID / PISTE_CLIENT_SECRET manquants)")

    token_data: dict[str, str] = {
        "grant_type": "client_credentials",
        "client_id": PISTE_CLIENT_ID,
        "client_secret": PISTE_CLIENT_SECRET,
    }
    if PISTE_SCOPE:
        token_data["scope"] = PISTE_SCOPE

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(PISTE_TOKEN_URL, data=token_data)
    except httpx.RequestError as exc:
        raise HTTPException(503, f"Impossible de joindre PISTE OAuth ({PISTE_TOKEN_URL}): {exc}")

    if r.status_code != 200:
        raise HTTPException(502, f"Erreur token PISTE {r.status_code}: {r.text[:300]}")

    payload = r.json()
    _token_cache["access_token"] = payload["access_token"]
    _token_cache["expires_at"] = time.time() + payload.get("expires_in", 300)
    return _token_cache["access_token"]


# PISTE limite le débit (429) : au plus 4 appels simultanés par instance, et jusqu'à
# 3 nouvelles tentatives espacées sur un 429 (choix du 2026-12-15, après la qualification
# des faits qui vérifiait une dizaine de références en même temps).
_PISTE_SLOTS = asyncio.Semaphore(4)
_PISTE_RETRY_DELAYS = (0.6, 1.5, 3.0)


async def _piste_send(method: str, base: str, path: str, **kwargs) -> Any:
    token = await _get_token()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    for attempt in range(len(_PISTE_RETRY_DELAYS) + 1):
        try:
            async with _PISTE_SLOTS:
                async with httpx.AsyncClient(timeout=20) as client:
                    r = await client.request(method, f"{base}{path}", headers=headers, **kwargs)
        except httpx.RequestError as exc:
            raise HTTPException(503, f"Erreur réseau PISTE {method} {path}: {exc}")
        if r.status_code == 429 and attempt < len(_PISTE_RETRY_DELAYS):
            try:
                wait = min(float(r.headers.get("Retry-After") or 0), 4.0)
            except ValueError:
                wait = 0.0
            await asyncio.sleep(max(wait, _PISTE_RETRY_DELAYS[attempt]))
            continue
        if r.status_code != 200:
            raise HTTPException(r.status_code, f"PISTE {method} {path} → {r.status_code}: {r.text[:300]}")
        return r.json()


async def _piste_get(base: str, path: str, params: dict | None = None) -> Any:
    # Une liste devient un paramètre répété (jurisdiction=cc&jurisdiction=ca).
    return await _piste_send("GET", base, path,
                             params={k: v for k, v in (params or {}).items() if v is not None and v != []})


async def _piste_post(base: str, path: str, body: dict) -> Any:
    return await _piste_send("POST", base, path, json=body)


# ── DTOs ──────────────────────────────────────────────────────────────────────
class SearchRequest(BaseModel):
    query: str
    page: int = 0
    page_size: int = 10
    type: str | None = None         # ex: "arret", "loi", "CODE"
    date_start: str | None = None   # YYYY-MM-DD
    date_end: str | None = None


# ── Routes ───────────────────────────────────────────────────────────────────

@router.get("/legal-fr/status")
async def status():
    """Statut de la connexion PISTE — tente réellement d'obtenir un token."""
    configured = bool(PISTE_CLIENT_ID and PISTE_CLIENT_SECRET)
    token_ok = False
    token_error = None

    if configured:
        try:
            await _get_token()
            token_ok = True
        except HTTPException as exc:
            token_error = exc.detail
        except Exception as exc:
            token_error = str(exc)

    return {
        "configured": configured,
        "token_ok": token_ok,
        "token_error": token_error,
        "env": "sandbox" if "sandbox" in JUDILIBRE_BASE else "production",
        "judilibre_base": JUDILIBRE_BASE,
        "legifrance_base": LEGIFRANCE_BASE,
    }


# ─── Judilibre ───────────────────────────────────────────────────────────────
#
# Tous les endpoints ci-dessous consomment le quota de l'API PISTE, partagé
# par l'ensemble des utilisateurs de BAOBAB via un unique compte OAuth
# client_credentials. Un accès anonyme et non limité permettait à
# n'importe qui d'épuiser ce quota partagé (déni de service applicatif
# pour les clients légitimes — cf. audit sécurité, ch. 14/32 du livre).
# Chaque appel exige donc désormais un compte BAOBAB actif.

@router.post("/legal-fr/judilibre/search")
async def judilibre_search(req: SearchRequest, x_user_token: str | None = Header(default=None)):
    """Recherche dans Judilibre (décisions Cour de Cassation + juridictions)."""
    await require_workspace_service(x_user_token, "legal_fr")
    return await _piste_get(JUDILIBRE_BASE, "/search", {
        "query": req.query,
        "page": req.page,
        "page_size": req.page_size,
        "type": req.type,
        "date_start": req.date_start,
        "date_end": req.date_end,
    })


@router.get("/legal-fr/judilibre/decision")
async def judilibre_decision(id: str = Query(...), x_user_token: str | None = Header(default=None)):
    """Texte intégral d'une décision Judilibre."""
    await require_workspace_service(x_user_token, "legal_fr")
    return await _piste_get(JUDILIBRE_BASE, "/decision", {"id": id})


@router.get("/legal-fr/judilibre/taxonomy")
async def judilibre_taxonomy(x_user_token: str | None = Header(default=None)):
    """Taxonomie Judilibre (juridictions, types, chambres…)."""
    await require_workspace_service(x_user_token, "legal_fr")
    return await _piste_get(JUDILIBRE_BASE, "/taxonomy")


@router.get("/legal-fr/judilibre/stats")
async def judilibre_stats(x_user_token: str | None = Header(default=None)):
    """Statistiques du corpus Judilibre."""
    await require_workspace_service(x_user_token, "legal_fr")
    return await _piste_get(JUDILIBRE_BASE, "/stats")


# ─── Légifrance ──────────────────────────────────────────────────────────────

@router.post("/legal-fr/legifrance/search")
async def legifrance_search(req: SearchRequest, x_user_token: str | None = Header(default=None)):
    """Recherche dans Légifrance (codes, lois, règlements, jurisprudence)."""
    await require_workspace_service(x_user_token, "legal_fr")
    filtres = []
    if req.type:
        filtres.append({"facette": "NATURE", "valeurs": [req.type]})
    if req.date_start:
        filtres.append({"facette": "DATE_SIGNATURE", "valeurs": [f"{req.date_start}:"]})

    return await _piste_post(LEGIFRANCE_BASE, "/search", {
        "recherche": {
            "champs": [{
                "typeChamp": "ALL",
                "criteres": [{"typeRecherche": "UN_DES_MOTS", "valeur": req.query, "operateur": "ET"}],
                "operateur": "ET",
            }],
            "filtres": filtres,
            "operateur": "ET",
            "pageNumber": req.page + 1,
            "pageSize": req.page_size,
            "sort": "PERTINENCE",
        }
    })


@router.post("/legal-fr/legifrance/consult/{resource}")
async def legifrance_consult(
    resource: str,
    body: dict,
    x_user_token: str | None = Header(default=None),
):
    """Consultation d'un texte Légifrance (loi, code, article…)."""
    await require_workspace_service(x_user_token, "legal_fr")
    resource = _validate_resource(resource)
    return await _piste_post(LEGIFRANCE_BASE, f"/consult/{resource}", body)


# ─── Sources officielles pour l'analyse juridique ─────────────────────────────

_SUGGEST_PROMPT = """Tu aides un avocat français. Pour la question ci-dessous, indique les textes
les plus utiles pour y répondre (au plus 10, les plus directement applicables d'abord), des
mots-clés pour chercher la jurisprudence et les juridictions utiles.
Articles de codes : {{"code": "<clé>", "num": "<numéro>"}} ; clés possibles : {codes}.
Articles de lois, ordonnances ou décrets non codifiés (loi du 5 juillet 1985, loi du 6 juillet 1989,
dispositions transitoires d'une ordonnance…) : {{"nature": "loi|ordonnance|decret", "numero": "85-677", "num": "3"}}.
Pense aux textes de procédure (délais, prescription), aux dispositions transitoires et aux réformes
récentes qui créent des régimes distincts.
Réponds UNIQUEMENT par un objet JSON, sans texte autour :
{{"articles": [{{"code": "travail", "num": "L1232-1"}}, {{"nature": "loi", "numero": "85-677", "num": "3"}}],
  "jurisprudence": "mots clés", "chambre": "soc", "juridictions": ["ce"], "arrets_de_principe": ["00-45.387"],
  "date_faits": "2015-03-03", "precision_date": "jour"}}
« jurisprudence » : 3 à 6 mots-clés précis, sans mots vides (ils doivent tous figurer dans les décisions).
« chambre » vaut soc, comm, civ1, civ2, civ3, cr ou null.
« arrets_de_principe » : numéros de pourvoi (forme 00-45.387) d'au plus 3 arrêts de principe de la Cour
de cassation qui commandent la réponse (revirement, arrêt fondateur, chambre mixte), seulement si tu es
sûr du numéro ; ils seront vérifiés sur Judilibre et écartés s'ils n'existent pas ; sinon [].
« juridictions » : liste parmi "ce" (Conseil d'État, droit public), "constit" (Conseil constitutionnel,
QPC) et "ca" (cours d'appel, appréciation des faits), seulement si elles sont utiles ; sinon [].
« date_faits » : date (AAAA-MM-JJ) des faits juridiquement déterminants (licenciement, signature,
dommage…) seulement si la question la donne ; si seul le mois est connu, prends le 1er du mois
(« precision_date » : "mois") ; si seule l'année, le 1er janvier ("annee") ; sinon null.

Question : {question}"""

_CODES_FOR_PROMPT = ", ".join(f"{key} ({code['titre']})" for key, code in FRENCH_CODES.items())


# Choix des textes par un modèle rapide : essayé le 2026-12-15 avec claude-haiku-5-5, retiré le même jour
# (abus de biens sociaux : article 9-1 du code de procédure pénale manqué, prescription mal appliquée).
# None : le modèle de l'analyse choisit seul les textes.
SUGGEST_MODEL: str | None = None


async def _suggest_french_refs(question: str, api_key: str, model: str) -> dict:
    """Articles et mots-clés proposés par le modèle ; chaque article est ensuite
    vérifié sur Légifrance, aucun n'est transmis à l'analyse sans son texte officiel."""
    import anthropic

    client = anthropic.AsyncAnthropic(api_key=api_key)
    content = _SUGGEST_PROMPT.format(codes=_CODES_FOR_PROMPT, question=question)
    try:
        if not SUGGEST_MODEL:
            raise LookupError("aucun modèle rapide")
        message = await client.beta.messages.create(
            model=SUGGEST_MODEL,
            max_tokens=2000,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": content}],
        )
        if message.stop_reason != "refusal":
            text = "".join(block.text for block in message.content if block.type == "text")
            suggested = parse_analysis_json(text) or {}
            if suggested.get("articles") or suggested.get("jurisprudence"):
                return suggested
    except LookupError:
        pass
    except Exception as exc:
        _LOG.warning("Choix des textes par %s indisponible : %s", SUGGEST_MODEL, exc.__class__.__name__)
    message = await client.beta.messages.create(
        model=model,
        max_tokens=2000,
        output_config={"effort": "low"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": content}],
    )
    text = "".join(block.text for block in message.content if block.type == "text")
    return parse_analysis_json(text) or {}


async def _local_versions(code: str, num: str) -> list[dict]:
    """Versions d'un article dans la base locale (fonds LEGI de la DILA) ; [] si absente.
    Une erreur de la base est réessayée une fois, puis écrite dans le journal avant de se
    rabattre sur Légifrance (elle était ignorée sans trace : J-023)."""
    from baobab.api.routes.legal import _conn

    for attempt in (1, 2):
        try:
            conn = await _conn()
            try:
                rows = await conn.fetch(
                    """SELECT legiarti_id, num, status, valid_from, valid_until, section_path, content, nota, modified_by
                       FROM legal_fr_articles WHERE code_key = $1 AND num = $2
                       ORDER BY valid_from DESC NULLS LAST""",
                    code, num,
                )
                return [dict(row) for row in rows]
            finally:
                await conn.close()
        except Exception as exc:  # table absente, base injoignable… : Légifrance en secours
            _LOG.warning("Base locale des articles : %s art. %s, essai %d : %s: %s",
                         code, num, attempt, exc.__class__.__name__, str(exc)[:200])
    return []


_TEXT_IDS: dict[tuple[str, str], tuple[str, str] | None] = {}


async def _text_identity(nature: str, numero: str) -> tuple[str, str] | None:
    """Identifiant Légifrance (LEGITEXT) et intitulé d'une loi, ordonnance ou d'un décret
    non codifié, retrouvés par son numéro (« 85-677 ») ; mémorisés pour l'instance."""
    key = (nature, numero)
    if key not in _TEXT_IDS:
        as_of_ms = int(time.time() // 86400 * 86400 * 1000)
        payload = await _piste_post(LEGIFRANCE_BASE, "/search",
                                    legifrance_search_body(numero, "lois", 0, 10, "TOUS_LES_MOTS_DANS_UN_CHAMP", as_of_ms))
        found = pick_text_result(legifrance_results(payload), nature, numero)
        _TEXT_IDS[key] = (found["id"], found["title"]) if found else None
    return _TEXT_IDS[key]


async def _code_article_by_search(code_key: str, num: str) -> dict:
    """Repli quand « getArticleWithIdAndNum » ne trouve pas l'article (articles sans lettre du
    code de procédure pénale ou du code des douanes) : recherche par numéro d'article dans le code."""
    as_of_ms = int(time.time() // 86400 * 86400 * 1000)
    body = {
        "fond": "CODE_DATE",
        "recherche": {
            "champs": [{"typeChamp": "NUM_ARTICLE",
                        "criteres": [{"typeRecherche": "EXACTE", "valeur": num, "operateur": "ET"}],
                        "operateur": "ET"}],
            "filtres": [{"facette": "NOM_CODE", "valeurs": [FRENCH_CODES[code_key]["titre"]]},
                        {"facette": "DATE_VERSION", "singleDate": as_of_ms}],
            "pageNumber": 1, "pageSize": 5, "operateur": "ET",
            "sort": "PERTINENCE", "typePagination": "ARTICLE",
        },
    }
    payload = await _piste_post(LEGIFRANCE_BASE, "/search", body)
    for item in (payload or {}).get("results") or []:
        for section in item.get("sections") or []:
            for extract in section.get("extracts") or []:
                if extract.get("id") and normalize_article_num(extract.get("num")) == num:
                    return await _piste_post(LEGIFRANCE_BASE, "/consult/getArticle", {"id": extract["id"]})
    return {}


async def _fetch_article(ref: dict, as_of: str | None = None) -> list[dict]:
    """Article en vigueur d'un code ou d'un texte non codifié ; avec une date des faits, la version
    applicable à cette date, suivie de la version actuelle quand elle diffère.
    Base locale d'abord (codes importés), Légifrance sinon."""
    code_key = ref.get("code")
    title = None
    if code_key:
        rows = await _local_versions(code_key, ref["num"])
        if rows:
            current = local_article_source(code_key, pick_version(rows))
            if not as_of:
                return [current]
            applicable_row = pick_version(rows, datetime.date.fromisoformat(as_of))
            return _dated_sources(ref, as_of,
                                  local_article_source(code_key, applicable_row) if applicable_row else None, current)
        text_id = FRENCH_CODES[code_key]["id"]
    else:
        identity = await _text_identity(ref["nature"], ref["numero"])
        if not identity:
            return []
        text_id, title = identity
    payload = await _piste_post(LEGIFRANCE_BASE, "/consult/getArticleWithIdAndNum", {"id": text_id, "num": ref["num"]})
    if code_key and not (payload or {}).get("article"):
        payload = await _code_article_by_search(code_key, ref["num"])
    current = article_source(code_key, payload, title)
    if not current:
        return []
    if not as_of:
        return [current]
    version_id = version_id_at((payload or {}).get("article") or {}, as_of)
    applicable = None
    if version_id == current["legifrance_id"]:
        applicable = current
    elif version_id:
        applicable = article_source(code_key, await _piste_post(LEGIFRANCE_BASE, "/consult/getArticle", {"id": version_id}), title)
    return _dated_sources(ref, as_of, applicable, current)


def _dated_sources(ref: dict, as_of: str, applicable: dict | None, current: dict) -> list[dict]:
    if not applicable:
        # l'article n'existait pas à la date des faits : la version actuelle est fournie comme telle
        return [{**current, "role": "current", "as_of": as_of, "not_in_force_at_facts": True}]
    applicable = {**applicable, "role": "applicable", "as_of": as_of}
    if applicable["legifrance_id"] == current["legifrance_id"]:
        return [{**applicable, "unchanged_since_facts": True}]
    return [applicable, {**current, "role": "current", "as_of": as_of}]


async def _search_decisions(query: str, chamber, limit: int = 4, **extra) -> list[dict]:
    """Décisions Judilibre (Cour de cassation par défaut) pour l'analyse ; [] en cas d'échec."""
    params = {
        "query": query,
        "jurisdiction": "cc",
        "chamber": chamber,
        "sort": "scorepub",
        "order": "desc",
        "page_size": limit,
        **extra,
    }
    try:
        payload = await _piste_get(JUDILIBRE_BASE, "/search", params)
    except HTTPException:
        return []
    decisions = [decision_source(item) for item in payload.get("results") or []]
    return [d for d in decisions if d and d["text"]]


async def _legifrance_decisions(query: str, scope: str, limit: int) -> list[dict]:
    """Décisions du Conseil d'État ou du Conseil constitutionnel (fonds Légifrance) pour l'analyse :
    recherche par mots-clés puis lecture de chaque décision (sommaire, sinon début du texte)."""
    as_of_ms = int(time.time() // 86400 * 86400 * 1000)
    try:
        payload = await _piste_post(LEGIFRANCE_BASE, "/search",
                                    legifrance_search_body(query, scope, 0, limit, "TOUS_LES_MOTS_DANS_UN_CHAMP", as_of_ms))
    except HTTPException:
        return []
    found = [r for r in legifrance_results(payload) if r.get("id")][:limit]

    async def read(result: dict) -> dict | None:
        resource = "juri"
        try:
            sheet = legifrance_decision_sheet(await _piste_post(LEGIFRANCE_BASE, f"/consult/{resource}", {"textId": result["id"]}))
        except HTTPException:
            sheet = None
        summary = " ".join(s["summary"] for s in (sheet or {}).get("summaries") or [] if s.get("summary"))
        body = ((sheet or {}).get("sections") or [{}])[0].get("text") or ""
        text = summary or body or result.get("text") or ""
        if not text:
            return None
        return {
            "source": "legifrance_juri",
            "id": result["id"],
            "ref": (sheet or {}).get("ref") or result.get("title"),
            "date": (sheet or {}).get("date") or result.get("date"),
            "solution": (sheet or {}).get("solution"),
            "ecli": (sheet or {}).get("ecli"),
            "published": bool((sheet or {}).get("publication")),
            "jurisdiction": scope,
            "text": _clean_text(text)[:2000],
            "url": result.get("url"),
        }

    read_all = await asyncio.gather(*[read(r) for r in found], return_exceptions=True)
    return [d for d in read_all if isinstance(d, dict)]


_STOPWORDS = {"dans", "pour", "avec", "sans", "sont", "leur", "cette", "entre", "apres", "avant",
              "selon", "quel", "quelle", "quels", "quelles", "droit", "article", "code"}


def _keyword_roots(keywords: str) -> list[str]:
    """Racines des mots-clés significatifs (6 premières lettres, sans accents)."""
    words = re.findall(r"[a-z]{4,}", _fold_text(keywords))
    return list(dict.fromkeys(w[:6] for w in words if w not in _STOPWORDS))


def _on_topic(decision: dict, roots: list[str], loose: bool = False) -> bool:
    """Une décision repêchée par une recherche large (formation solennelle, Bulletin, cour d'appel)
    n'est gardée que si son résumé contient la plupart des mots-clés de la question.
    loose : sommaire court de l'index local, déjà classé par nombre de mots communs ; 3 mots-clés
    suffisent quelle que soit la longueur de la liste."""
    if not roots:
        return True
    text = _fold_text(f"{decision.get('text', '')} {decision.get('ref', '')}")
    found = sum(1 for root in roots if root in text)
    needed = max(2, (len(roots) + 1) // 2)
    if loose:
        needed = min(needed, 3)
    return found >= needed if len(roots) > 1 else found == 1


_POURVOI = re.compile(r"\d{2}-\d{2}\.\d{3}")


def normalize_landmarks(items, limit: int = 3) -> list[str]:
    """Numéros de pourvoi d'arrêts de principe proposés par le modèle (« 00-45.387 »)."""
    numbers: list[str] = []
    for item in items if isinstance(items, list) else []:
        match = _POURVOI.search(str(item or ""))
        if match and match.group(0) not in numbers:
            numbers.append(match.group(0))
    return numbers[:limit]


async def _local_decisions(sql: str, *args) -> list[dict] | None:
    """Décisions de l'index local (fonds CASS et CONSTIT de la DILA) ; None si la base ou
    la table est indisponible (la recherche passe alors par les API PISTE)."""
    try:
        from baobab.api.routes.legal import _conn
        conn = await _conn()
    except Exception:
        return None
    try:
        rows = await conn.fetch(sql, *args)
        return [d for d in (local_decision_source(dict(row)) for row in rows) if d]
    except Exception as exc:  # table pas encore créée, ou requête refusée : visible dans les journaux
        _LOG.warning("Index local de jurisprudence indisponible : %s: %s", exc.__class__.__name__, str(exc)[:200])
        return None
    finally:
        await conn.close()


async def _local_decision_by_number(number: str, jurisdiction: str = "cc") -> list[dict] | None:
    return await _local_decisions(
        "SELECT * FROM legal_fr_decisions WHERE numbers @> ARRAY[$1::text] AND jurisdiction = $2 ORDER BY decision_date LIMIT 5",
        number, jurisdiction)


async def _local_decision_search(keywords: str, chamber: str | list | None = None, limit: int = 4,
                                 jurisdiction: str = "cc") -> list[dict] | None:
    """Arrêts publiés au Bulletin (ou décisions du Conseil constitutionnel) dont le titrage et le
    sommaire contiennent les mots-clés (les plus nombreux d'abord), puis les plus récents.
    Les résultats hors sujet sont écartés ensuite par le filtre de pertinence de l'analyse."""
    chambers = [chamber] if isinstance(chamber, str) else list(chamber or [])
    return await _local_decisions(
        """SELECT * FROM (
               SELECT d.*, ts_rank(french_decision_tsv(d.titrage, d.sommaire), q) AS rank
               -- l'un des mots-clés suffit ; le classement favorise les sommaires qui en contiennent le plus
               FROM legal_fr_decisions d,
                    to_tsquery('simple', replace(plainto_tsquery('french', $1)::text, ' & ', ' | ')) AS q
               WHERE french_decision_tsv(d.titrage, d.sommaire) @@ q AND d.jurisdiction = $2
                 AND (cardinality($3::text[]) = 0 OR d.chamber = ANY($3::text[]))
           ) found
           -- à pertinence voisine, la jurisprudence récente d'abord (+5 % par année après 1990)
           ORDER BY found.rank * (1 + GREATEST(0, EXTRACT(YEAR FROM found.decision_date) - 1990) / 20.0) DESC,
                    found.decision_date DESC
           LIMIT $4""",
        keywords[:300], jurisdiction, chambers, limit)


async def _landmark_decision(number: str, raise_errors: bool = False) -> list[dict]:
    """Arrêt de la Cour de cassation retrouvé par son numéro de pourvoi : index local des arrêts
    publiés au Bulletin d'abord (titrage et sommaire officiels, sans appel à PISTE), Judilibre sinon.
    Un numéro inconnu ne donne rien : aucune décision n'est inventée."""
    local = await _local_decision_by_number(number)
    if local:
        return [{**local[0], "landmark": True}]
    try:
        payload = await _piste_get(JUDILIBRE_BASE, "/search", {
            "query": f'"{number}"', "jurisdiction": "cc", "sort": "date", "order": "asc", "page_size": 10,
        })
    except HTTPException:
        if raise_errors:
            raise
        return []
    matches = [item for item in payload.get("results") or []
               if number == item.get("number") or number in (item.get("numbers") or [])]
    # l'arrêt lui-même plutôt qu'une rectification ou un arrêt de renvoi : publié d'abord, puis le plus ancien
    matches.sort(key=lambda item: (not set(item.get("publication") or []) & {"b", "r", "l"}, item.get("decision_date") or ""))
    for item in matches:
        decision = decision_source(item)
        if decision and decision["text"]:
            return [{**decision, "landmark": True}]
    return []


async def _constit_decisions(keywords: str) -> list[dict]:
    """Conseil constitutionnel : index local d'abord, Légifrance sinon."""
    local = await _local_decision_search(keywords, None, 2, jurisdiction="constit")
    if local:
        return local
    return await _legifrance_decisions(keywords, "constit", 1)


async def _timed(label: str, awaitable, sink: dict | None):
    """Attend `awaitable` et note sa durée (ms) dans `sink[label]` : journal des lectures de sources."""
    started = time.monotonic()
    try:
        return await awaitable
    finally:
        if sink is not None:
            sink[label] = round((time.monotonic() - started) * 1000)


async def _gather_decisions(keywords: str, chamber: str | None, courts: list[str],
                            landmarks: list[str] | None = None, durations: dict | None = None) -> list[dict]:
    """Jurisprudence pour l'analyse, en parallèle : arrêts de principe désignés par leur numéro et
    vérifiés sur Judilibre, formations solennelles de la Cour de cassation (chambre mixte, assemblée
    plénière), arrêts publiés au Bulletin, arrêts les plus proches de la question, puis, si utiles,
    Conseil d'État, Conseil constitutionnel et cours d'appel."""
    # (recherche, nombre gardé, recherche large dont les résultats doivent porter sur la question)
    def t(label, awaitable):
        return _timed(label, awaitable, durations)

    plan: list[tuple] = [(t(f"principe {n}", _landmark_decision(n)), 1, False) for n in landmarks or []]
    plan += [
        (t("judilibre formations solennelles", _search_decisions(keywords, ["mi", "pl"], 4, operator="and")), 2, True),
        (t("judilibre bulletin", _search_decisions(keywords, chamber, 5, operator="and", publication=["b"])), 3, True),
        (t("judilibre proches", _search_decisions(keywords, chamber, 5)), 4, False),
    ]
    if "ce" in courts:
        plan.append((t("conseil d'etat", _legifrance_decisions(keywords, "cetat", 2)), 2, False))
    if "constit" in courts:
        plan.append((t("conseil constitutionnel", _constit_decisions(keywords)), 1, False))
    # index local des arrêts publiés au Bulletin : sans appel aux API PISTE
    plan.append((t("index local", _local_decision_search(keywords, chamber, 6)), 2, "loose"))
    if "ca" in courts:
        plan.append((t("cours d'appel", _search_decisions(keywords, None, 4, operator="and", jurisdiction="ca")), 2, True))
    groups = await asyncio.gather(*[search for search, _, _ in plan], return_exceptions=True)
    roots = _keyword_roots(keywords)
    decisions: list[dict] = []
    seen: set[str] = set()
    for (_, cap, broad), group in zip(plan, groups):
        kept = 0
        for decision in group if isinstance(group, list) else []:
            # même arrêt venu de Judilibre et de l'index local : identifiants différents, même numéro
            numbers = set(re.findall(r"\d{2}-\d{2}\.\d{3}", decision.get("ref") or ""))
            if decision["id"] in seen or numbers & seen or (broad and not _on_topic(decision, roots, loose=broad == "loose")):
                continue
            if kept >= cap:
                break
            seen.add(decision["id"])
            seen.update(numbers)
            decisions.append(decision)
            kept += 1
    return decisions[:12]


SOURCES_BUDGET_SECONDS = 12


async def gather_french_sources(question: str, *, api_key: str | None, model: str,
                                facts_date_input: str | None = None) -> dict:
    """Articles Légifrance et décisions Judilibre pertinents pour la question, lus à la date
    des faits : date saisie par l'utilisateur, sinon déduite de la question par le modèle.

    Retourne {"sources": [...], "facts": {"date", "precision", "origin"} ou None}.
    Ne lève jamais d'exception : une source indisponible est simplement omise.
    """
    facts = facts_date(facts_date_input)
    if facts:
        facts["origin"] = "saisie"
    if not (PISTE_CLIENT_ID and PISTE_CLIENT_SECRET):
        return {"sources": [], "facts": facts}

    started = time.monotonic()
    refs = extract_article_refs(question)
    keywords = question
    chamber = None
    courts: list[str] = []
    landmarks: list[str] = []
    if api_key:
        try:
            suggestion = await _suggest_french_refs(question, api_key, model)
            if not facts:
                facts = facts_date(suggestion.get("date_faits"), suggestion.get("precision_date"))
                if facts:
                    facts["origin"] = "question"
            refs += [r for r in normalize_suggested_refs(suggestion.get("articles")) if r not in refs]
            keywords = str(suggestion.get("jurisprudence") or question)[:200]
            chamber = suggestion.get("chambre") if suggestion.get("chambre") in {
                "soc", "comm", "civ1", "civ2", "civ3", "cr"
            } else None
            courts = [c for c in suggestion.get("juridictions") or [] if c in {"ce", "constit", "ca"}]
            landmarks = normalize_landmarks(suggestion.get("arrets_de_principe"))
        except Exception:
            pass
    refs = refs[:10]
    chosen_ms = round((time.monotonic() - started) * 1000)

    # Lecture des sources bornée dans le temps : un service PISTE ralenti (I-002) ne retarde plus
    # l'analyse ; ce qui n'est pas arrivé à temps est omis et signalé dans le journal.
    as_of = facts["date"] if facts else None
    durations: dict[str, int] = {}
    labels = [_ref_label(r) if (r.get("code") in FRENCH_CODES or r.get("nature")) else str(r) for r in refs]
    tasks = [asyncio.ensure_future(_timed(label, _fetch_article(ref, as_of), durations))
             for label, ref in zip(labels, refs)]
    tasks.append(asyncio.ensure_future(_gather_decisions(keywords, chamber, courts, landmarks, durations)))
    _, late = await asyncio.wait(tasks, timeout=SOURCES_BUDGET_SECONDS)
    for task in late:
        task.cancel()

    def done(task):
        return task.result() if task.done() and not task.cancelled() and task.exception() is None else None

    articles = [source for task in tasks[:-1] if isinstance(done(task), list) for source in done(task)]
    decisions = done(tasks[-1]) if isinstance(done(tasks[-1]), list) else []
    _LOG.info("sources %s", json.dumps({
        "choix_ms": chosen_ms, "lecture_ms": round((time.monotonic() - started) * 1000) - chosen_ms,
        "textes_proposes": labels,
        "hors_delai": [labels[i] if i < len(refs) else "jurisprudence"
                       for i, t in enumerate(tasks) if t in late],
        # durée de chaque lecture, la plus longue d'abord (une lecture hors délai n'y figure pas)
        "durees_ms": dict(sorted(durations.items(), key=lambda kv: -kv[1])),
    }, ensure_ascii=False))
    return {"sources": articles + decisions, "facts": facts}


# ─── Des faits au droit : qualification des faits ─────────────────────────────

class QualifyRequest(BaseModel):
    facts: str
    facts_date: str | None = None


async def _qualify_with_model(facts: str, api_key: str, model: str) -> dict:
    import anthropic

    client = anthropic.AsyncAnthropic(api_key=api_key)
    message = await client.beta.messages.create(
        model=model,
        max_tokens=8000,
        output_config={"effort": "low"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": QUALIFY_PROMPT.format(
            today=datetime.date.today().isoformat(), codes=_CODES_FOR_PROMPT, facts=facts)}],
    )
    if message.stop_reason == "refusal":
        return {}
    return parse_analysis_json("".join(b.text for b in message.content if b.type == "text")) or {}


def _ref_key(ref: dict) -> tuple:
    return (ref.get("code"), ref.get("nature"), ref.get("numero"), ref.get("num"))


def _ref_label(ref: dict) -> str:
    if ref.get("code"):
        return f"{FRENCH_CODES[ref['code']]['titre']}, art. {ref['num']}"
    nature = {"loi": "Loi", "ordonnance": "Ordonnance", "decret": "Décret"}.get(ref.get("nature"), "Texte")
    return f"{nature} n° {ref.get('numero')}" + (f", art. {ref['num']}" if ref.get("num") else "")


VERIFY_CONCURRENCY = 4
VERIFY_MAX_ARTICLES = 20
VERIFY_MAX_DECISIONS = 6


async def verify_qualification(result: dict, as_of: str | None) -> dict:
    """Chaque fondement proposé est cherché sur Légifrance (version applicable aux faits) et
    chaque arrêt de principe sur Judilibre ; ce qui n'y est pas est marqué « à vérifier »."""
    refs = {}
    numbers = set()
    for q in result["qualifications"]:
        for ref in q["fondements_proposes"]:
            refs.setdefault(_ref_key(ref), ref)
        numbers.update(q["arrets_proposes"])
    # Au plus 20 articles et 6 arrêts contrôlés ; au-delà, statut « hors_limite » (non vérifié).
    # La limite de 10 laissait des fondements courants « non contrôlés » (J-023) ; le débit de
    # PISTE est protégé par les 4 vérifications simultanées ci-dessous.
    keys, numbers = list(refs)[:VERIFY_MAX_ARTICLES], sorted(numbers)[:VERIFY_MAX_DECISIONS]
    # Au plus 4 vérifications à la fois : une rafale de 14 demandes simultanées saturait la base
    # et Légifrance, et des articles présents en base restaient « non contrôlés » (J-023).
    slots = asyncio.Semaphore(VERIFY_CONCURRENCY)

    async def limited(awaitable):
        async with slots:
            return await awaitable

    found = await asyncio.gather(
        *[limited(_fetch_article(refs[k], as_of)) for k in keys],
        *[limited(_landmark_decision(n, raise_errors=True)) for n in numbers],
        return_exceptions=True,
    )

    def outcome(r):
        # source trouvée ; False : introuvable ; None : vérification impossible (service indisponible)
        if isinstance(r, BaseException):
            return None
        return r[0] if r else False

    articles = {k: outcome(r) for k, r in zip(keys, found[:len(keys)])}
    decisions = {n: outcome(r) for n, r in zip(numbers, found[len(keys):])}

    def status(source, checked=True):
        if not checked:
            return "hors_limite"
        return "verifie" if source else "introuvable" if source is False else "non_controle"
    for q in result["qualifications"]:
        q["fondements"] = []
        for ref in q.pop("fondements_proposes"):
            source = articles.get(_ref_key(ref))
            q["fondements"].append({
                "label": source["ref"] if source else _ref_label(ref),
                "verified": bool(source),
                "status": status(source, _ref_key(ref) in articles),
                "url": source.get("url") if source else None,
                "extrait": (source.get("text") or "")[:400] if source else None,
                "code": ref.get("code"), "num": ref.get("num"),
            })
        q["arrets"] = []
        for number in q.pop("arrets_proposes"):
            source = decisions.get(number)
            q["arrets"].append({
                "label": source["ref"] if source else f"Cass., pourvoi n° {number}",
                "verified": bool(source),
                "status": status(source, number in decisions),
                "id": source.get("id") if source else None,
                "solution": source.get("solution") if source else None,
            })
    return result


@router.post("/legal-fr/qualify")
async def qualify_facts(req: QualifyRequest, http_request: Request, x_user_token: str | None = Header(default=None)):
    """Des faits au droit : qualifications possibles, conditions, délais calculés, juridiction,
    questions sur les faits manquants. Compte une analyse ; l'analyse des pistes retenues dans
    l'heure qui suit ne décompte pas d'unité supplémentaire."""
    from baobab.api.routes.accounts import (
        check_and_increment_analyses_quota, grant_qualification_credit, refund_analysis_quota,
    )
    from baobab.api.routes.legal import ANALYSIS_MODEL

    facts = (req.facts or "").strip()
    if len(facts) < 20:
        raise HTTPException(422, "Racontez les faits en quelques phrases.")
    if len(facts) > 6000:
        raise HTTPException(422, "Récit trop long (6 000 caractères au plus).")
    entered = facts_date(req.facts_date)
    if req.facts_date and not entered:
        raise HTTPException(422, "Date des faits invalide (AAAA-MM-JJ).")
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise HTTPException(503, "Service d'analyse indisponible.")
    await enforce_rate_limit(key=f"legal-analyze:{client_ip(http_request)}", limit=30, window_seconds=3600)
    quota = await check_and_increment_analyses_quota(x_user_token)
    try:
        raw = await _qualify_with_model(facts + (f"\nDate des faits indiquée par l'avocat : {entered['date']}" if entered else ""),
                                        api_key, ANALYSIS_MODEL)
    except Exception:
        raw = {}
    result = normalize_qualification(raw)
    if not result["qualifications"]:
        await refund_analysis_quota(x_user_token)
        raise HTTPException(502, "La qualification n'a pas pu être établie ; réessayez ou reformulez les faits.")
    if entered:
        result["date_faits"] = {**entered, "origin": "saisie"}
    elif result["date_faits"]:
        result["date_faits"]["origin"] = "question"
    as_of = result["date_faits"]["date"] if result["date_faits"] else None
    result = await verify_qualification(result, as_of)
    await grant_qualification_credit(x_user_token)
    return {**result, "quota": quota}


# ─── Rubrique « Droit français » : recherche unifiée et fiche article ─────────

class UnifiedSearchRequest(BaseModel):
    query: str
    source: str = "judilibre"          # judilibre | legifrance
    scope: str | None = None           # périmètre Légifrance ou chambre Judilibre
    page: int = 0
    page_size: int = 10
    # Judilibre : juridiction (cc, ca, tj, tcom ou « all »), siège, période, tri.
    jurisdiction: str | None = None
    location: str | None = None
    date_start: str | None = None
    date_end: str | None = None
    sort: str | None = None            # pertinence (défaut) | date


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOCATION_CODE = re.compile(r"^[a-z0-9_]{2,40}$", re.I)

# Juridictions, sièges et volumes de Judilibre : lus en direct, gardés 24 h.
_JURISDICTIONS_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_JURISDICTIONS_TTL = 24 * 3600


def _taxonomy_pairs(payload: Any) -> list[dict[str, str]]:
    """Réponse /taxonomy → [{key, label}] (dictionnaire ou liste selon l'entrée)."""
    result = (payload or {}).get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict):
        return [{"key": str(k), "label": str(v)} for k, v in result.items() if k and v]
    if isinstance(result, list):
        pairs = []
        for entry in result:
            if isinstance(entry, dict) and entry.get("key"):
                pairs.append({"key": str(entry["key"]), "label": str(entry.get("value") or entry["key"])})
            elif isinstance(entry, str):
                pairs.append({"key": entry, "label": entry})
        return pairs
    return []


async def _judilibre_catalogue() -> dict[str, Any]:
    """Juridictions de Judilibre, leurs sièges et le nombre de décisions de chacune."""
    cached = _JURISDICTIONS_CACHE["data"]
    if cached and time.time() - _JURISDICTIONS_CACHE["at"] < _JURISDICTIONS_TTL:
        return cached

    async def safe(path: str, params: dict) -> Any:
        try:
            return await _piste_get(JUDILIBRE_BASE, path, params)
        except Exception:
            return None

    jurisdictions, chambers, *locations = await asyncio.gather(
        safe("/taxonomy", {"id": "jurisdiction"}),
        safe("/taxonomy", {"id": "chamber", "context_value": "cc"}),
        *[safe("/taxonomy", {"id": "location", "context_value": ctx}) for ctx in JUDILIBRE_LOCATION_CONTEXTS],
    )
    pairs = _taxonomy_pairs(jurisdictions) or [{"key": k, "label": v} for k, v in JUDILIBRE_JURISDICTIONS.items()]
    # /stats ne compte que la Cour de cassation sans filtre : un appel par juridiction.
    stats = await asyncio.gather(*[safe("/stats", {"jurisdiction": p["key"]}) for p in pairs])
    counted = [((s or {}).get("results") or {}) for s in stats]
    starts = [d for d in (plausible_date(r.get("min_decision_date")) for r in counted) if d]
    ends = [d for d in (plausible_date(r.get("max_decision_date")) for r in counted) if d]
    totals = [r.get("total_decisions") for r in counted if r.get("total_decisions") is not None]
    data = {
        "judilibre": {
            "jurisdictions": [{**p, "count": r.get("total_decisions")} for p, r in zip(pairs, counted)],
            "locations": {ctx: sorted(_taxonomy_pairs(loc), key=lambda p: p["label"])
                          for ctx, loc in zip(JUDILIBRE_LOCATION_CONTEXTS, locations)},
            "chambers": _taxonomy_pairs(chambers),
            "total": sum(totals) if totals else None,
            "min_date": min(starts) if starts else None,
            "max_date": max(ends) if ends else None,
        },
        "legifrance": [{"key": key, "label": LEGIFRANCE_SCOPES[key]["label"], "fond": LEGIFRANCE_SCOPES[key]["fond"]}
                       for key in LEGIFRANCE_CASE_LAW_SCOPES],
        "complete": jurisdictions is not None and all(s is not None for s in stats),
    }
    if data["complete"]:  # ne garder en mémoire qu'une liste complète
        _JURISDICTIONS_CACHE.update(at=time.time(), data=data)
    return data


def _location_names(catalogue: dict[str, Any] | None) -> dict[str, str]:
    names: dict[str, str] = {}
    for pairs in ((catalogue or {}).get("judilibre") or {}).get("locations", {}).values():
        names.update({p["key"]: p["label"] for p in pairs})
    return names


@router.get("/legal-fr/jurisdictions")
async def french_jurisdictions(x_user_token: str | None = Header(default=None)):
    """Juridictions interrogeables : judiciaires (Judilibre, avec sièges et volumes)
    et autres ordres publiés sur Légifrance (administratif, constitutionnel…)."""
    await require_workspace_service(x_user_token, "legal_fr")
    return await _judilibre_catalogue()


@router.post("/legal-fr/search")
async def unified_search(req: UnifiedSearchRequest, x_user_token: str | None = Header(default=None)):
    """Recherche Judilibre ou Légifrance, résultats mis en forme pour l'affichage."""
    await require_workspace_service(x_user_token, "legal_fr")
    query = req.query.strip()
    if len(query) < 2:
        raise HTTPException(422, "Saisissez au moins 2 caractères.")
    page_size = max(1, min(req.page_size, 20))
    page = max(0, req.page)

    if req.source == "judilibre":
        # Sans juridiction, Judilibre ne renvoie que la Cour de cassation.
        if req.jurisdiction == "all":
            jurisdictions = list(JUDILIBRE_JURISDICTIONS)
        elif req.jurisdiction and re.fullmatch(r"[a-z]{2,6}", req.jurisdiction):
            jurisdictions = [req.jurisdiction]
        else:
            jurisdictions = ["cc"]
        for value in (req.date_start, req.date_end):
            if value and not _ISO_DATE.match(value):
                raise HTTPException(422, "Date invalide (AAAA-MM-JJ).")
        if req.location and not _LOCATION_CODE.match(req.location):
            raise HTTPException(422, "Siège de juridiction invalide.")
        by_date = req.sort == "date"
        # Pertinence : les décisions sont lues par blocs d'environ 30 (pages Judilibre), puis
        # reclassées dans le bloc en avantageant les plus récentes (J-023) ; la page demandée est
        # découpée dans le bloc, sans doublon d'une page à l'autre.
        per_block = 1 if by_date else max(1, RERANK_WINDOW // page_size)
        block_size, offset = page_size * per_block, (page % per_block) * page_size
        params = {
            "query": query,
            "page": page // per_block,
            "page_size": block_size,
            "sort": "date" if by_date else "scorepub",
            "order": "desc",
            "jurisdiction": jurisdictions,
            "chamber": req.scope if jurisdictions == ["cc"] and req.scope in JUDILIBRE_CHAMBERS else None,
            "location": req.location if len(jurisdictions) == 1 and jurisdictions[0] != "cc" else None,
            "date_start": req.date_start,
            "date_end": req.date_end,
        }
        # Plusieurs mots sans guillemets : toutes les décisions doivent les contenir tous ;
        # à défaut de résultat, l'un des mots (signalé à l'avocat par « widened »).
        widened = False
        if len(query.split()) > 1 and '"' not in query:
            payload = await _piste_get(JUDILIBRE_BASE, "/search", {**params, "operator": "and"})
            if not payload.get("results") and params["page"] == 0:
                payload = await _piste_get(JUDILIBRE_BASE, "/search", params)
                widened = bool(payload.get("results"))
        else:
            payload = await _piste_get(JUDILIBRE_BASE, "/search", params)
        names = _location_names(_JURISDICTIONS_CACHE["data"])
        results = [d for d in (decision_source(item, names) for item in payload.get("results") or []) if d]
        if not by_date:
            results = rerank_recent(results)
        results = results[offset:offset + page_size]
        for result in results:
            result.update(kind="decision", title=result["ref"])
        return {"source": "judilibre", "jurisdiction": jurisdictions, "widened": widened,
                "total": payload.get("total") or len(results), "page": page, "results": results}

    scope = req.scope if req.scope in LEGIFRANCE_SCOPES else "codes"
    as_of_ms = int(time.time() // 86400 * 86400 * 1000)
    payload: dict = {}
    # Tous les mots d'abord (précis) ; à défaut, l'un des mots.
    # Expression exacte d'abord, puis tous les mots, puis l'un des mots.
    criteria = ("EXACTE", "TOUS_LES_MOTS_DANS_UN_CHAMP", "UN_DES_MOTS") if " " in query else ("TOUS_LES_MOTS_DANS_UN_CHAMP",)
    results: list[dict] = []
    first_payload: dict = {}
    for criterion in criteria:
        payload = await _piste_post(
            LEGIFRANCE_BASE, "/search",
            legifrance_search_body(query, scope, page, page_size, criterion, as_of_ms),
        )
        found = legifrance_results(payload)
        if not found:
            if results:  # complément sans résultat : l'expression exacte suffit
                break
            continue
        if results:
            # Complément d'une expression exacte trop rare : tous les mots, sans doublon (J-023).
            seen = {r.get("id") or r.get("ref") for r in results}
            results += [r for r in found if (r.get("id") or r.get("ref")) not in seen][:page_size - len(results)]
            break
        results, first_payload = found, payload
        # Expression exacte donnant moins d'une page (« garantie des vices cachés » : 5 articles,
        # sans le Code civil) : compléter, en première page, avec les articles contenant tous les mots.
        if not (criterion == "EXACTE" and page == 0 and len(found) < page_size):
            break
    # Pour les codes, Légifrance compte les codes trouvés et non les articles.
    total = None if LEGIFRANCE_SCOPES[scope]["fond"] == "CODE_DATE" else first_payload.get("totalResultNumber")
    return {"source": "legifrance", "scope": scope, "total": total, "page": page, "results": results}


RERANK_WINDOW = 30


def rerank_recent(decisions: list[dict]) -> list[dict]:
    """Ordre de pertinence de Judilibre corrigé en faveur des décisions récentes : rang inversé
    × (1 + 5 % par année après 1990), comme l'index local des arrêts. Les décisions anciennes
    restent dans la liste, plus bas."""
    count = len(decisions)

    def weight(item):
        position, decision = item
        year = int((decision.get("date") or "0")[:4] or 0)
        return (count - position) / count * (1 + max(0, year - 1990) / 20)

    return [d for _, d in sorted(enumerate(decisions), key=weight, reverse=True)]


async def _citing_decisions(code: str, num: str) -> tuple[list[dict], int | None]:
    try:
        citing = await _piste_get(JUDILIBRE_BASE, "/search", {
            "query": citing_query(code, num), "operator": "exact",
            "sort": "scorepub", "order": "desc", "page_size": 8,
        })
    except HTTPException:
        return [], None
    decisions = [d for d in (decision_source(i) for i in citing.get("results") or []) if d]
    return decisions, citing.get("total") or len(decisions)


@router.get("/legal-fr/resolve")
async def resolve_reference(q: str = Query(...), x_user_token: str | None = Header(default=None)):
    """Référence précise tapée dans la recherche (article, loi, pourvoi, numéro d'affaire,
    décision du Conseil d'État) : ce qu'il faut ouvrir directement ; {"kind": null} sinon."""
    await require_workspace_service(x_user_token, "legal_fr")
    ref = parse_reference(q)
    if not ref:
        return {"kind": None}
    if ref["kind"] == "article":
        return ref
    if ref["kind"] == "text":
        identity = await _text_identity(ref["nature"], ref["numero"])
        if not identity:
            return {"kind": None}
        return {"kind": "text", "id": identity[0], "title": identity[1], "num": ref.get("num")}
    if ref["kind"] in {"pourvoi", "rg"}:
        number = ref["number"]
        jurisdictions = ["cc"] if ref["kind"] == "pourvoi" else [j for j in JUDILIBRE_JURISDICTIONS if j != "cc"]
        try:
            payload = await _piste_get(JUDILIBRE_BASE, "/search", {
                "query": f'"{number}"', "jurisdiction": jurisdictions, "sort": "date", "order": "asc", "page_size": 20,
            })
        except HTTPException:
            payload = {}
        names = _location_names(_JURISDICTIONS_CACHE["data"])
        exact = [item for item in payload.get("results") or []
                 if number == item.get("number") or number in (item.get("numbers") or [])]
        results = [d for d in (decision_source(item, names) for item in exact) if d]
        for result in results:
            result.update(kind="decision", title=result["ref"])
        if not results and ref["kind"] == "pourvoi":
            # arrêt publié au Bulletin connu de l'index local (lecture sur Légifrance)
            local = await _local_decision_by_number(number) or []
            for result in local:
                result.update(kind="jurisprudence", title=result["ref"])
            return {"kind": "decisions", "source": "dila", "number": number, "results": local}
        return {"kind": "decisions", "source": "judilibre", "number": number, "results": results}
    # Conseil d'État : numéro de requête
    as_of_ms = int(time.time() // 86400 * 86400 * 1000)
    payload = await _piste_post(LEGIFRANCE_BASE, "/search",
                                legifrance_search_body(ref["number"], "cetat", 0, 10, "TOUS_LES_MOTS_DANS_UN_CHAMP", as_of_ms))
    results = [r for r in legifrance_results(payload) if ref["number"] in (r.get("title") or "")]
    return {"kind": "decisions", "source": "legifrance", "number": ref["number"], "results": results}


@router.get("/legal-fr/article")
async def french_article(
    code: str = Query(...),
    num: str = Query(...),
    date: str | None = Query(default=None),
    x_user_token: str | None = Header(default=None),
):
    """Fiche d'un article de code : texte en vigueur, versions, textes modificateurs,
    décisions de la Cour de cassation qui le citent."""
    await require_workspace_service(x_user_token, "legal_fr")
    if code not in FRENCH_CODES:
        raise HTTPException(422, "Code inconnu.")
    num = normalize_article_num(num)
    if not num:
        raise HTTPException(422, "Numéro d'article invalide.")
    as_of = None
    if date:
        try:
            as_of = datetime.date.fromisoformat(date)
        except ValueError:
            raise HTTPException(422, "Date invalide (AAAA-MM-JJ).")

    # Base locale d'abord (rapide, historique complet, version à une date).
    rows = await _local_versions(code, num)
    if rows:
        sheet = local_article_sheet(code, rows, as_of)
        if not sheet:
            raise HTTPException(404, "Aucune version de cet article n'était en vigueur à cette date.")
        sheet["decisions"], sheet["decisions_total"] = await _citing_decisions(code, num)
        return sheet
    payload = await _piste_post(
        LEGIFRANCE_BASE, "/consult/getArticleWithIdAndNum", {"id": FRENCH_CODES[code]["id"], "num": num}
    )
    if not (payload or {}).get("article"):
        payload = await _code_article_by_search(code, num)
    if as_of and article_source(code, payload):
        # version à une date lue dans l'historique Légifrance de l'article
        version_id = version_id_at(payload.get("article") or {}, as_of.isoformat())
        if not version_id:
            raise HTTPException(404, "Aucune version de cet article n'était en vigueur à cette date.")
        if version_id != payload["article"].get("id"):
            payload = await _piste_post(LEGIFRANCE_BASE, "/consult/getArticle", {"id": version_id})
    source = article_source(code, payload)
    if not source:
        raise HTTPException(404, "Article introuvable sur Légifrance.")
    article = payload.get("article") or {}

    decisions, citing_total = await _citing_decisions(code, num)

    return {
        **source,
        "section": _clean_text(article.get("fullSectionsTitre") or article.get("sectionParentTitre")),
        "versions": article_versions(article),
        "modifications": article_modifications(article),
        "decisions": decisions,
        "decisions_total": citing_total,
    }


# ─── Cache des documents ouverts dans les liseuses ───────────────────────────
# Mémoire du serveur seulement (choix du 2026-12-12) : rien n'est écrit en base ;
# une instance Vercel rouvre en un instant un document déjà lu dans les 24 h.

_DOC_CACHE_TTL = 24 * 3600
_DOC_CACHE_MAX = 120
_DOC_CACHE: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()


def _doc_cache_get(key: tuple) -> dict | None:
    hit = _DOC_CACHE.get(key)
    if not hit or time.time() - hit[0] > _DOC_CACHE_TTL:
        _DOC_CACHE.pop(key, None)
        return None
    _DOC_CACHE.move_to_end(key)
    return hit[1]


def _doc_cache_put(key: tuple, sheet: dict) -> dict:
    _DOC_CACHE[key] = (time.time(), sheet)
    _DOC_CACHE.move_to_end(key)
    while len(_DOC_CACHE) > _DOC_CACHE_MAX:
        _DOC_CACHE.popitem(last=False)
    return sheet


# ─── Liseuse des décisions : texte, chronologie de l'affaire, suites ─────────

_JUDILIBRE_ID = re.compile(r"^[0-9a-f]{24}$")
_LEGIFRANCE_DECISION_ID = re.compile(r"^(JURITEXT|CETATEXT|CONSTEXT|JUFITEXT|CNILTEXT)\d{12}$")


async def _followups(sheet: dict) -> list[dict]:
    """Décisions postérieures qui citent celle-ci (pourvoi, appel, renvoi), retrouvées par
    recherche exacte : à vérifier par l'avocat, signalées comme telles."""
    queries = followup_queries(sheet)
    if not queries:
        return []

    async def run(q: dict) -> list[dict]:
        try:
            payload = await _piste_get(JUDILIBRE_BASE, "/search", {
                # expression entre guillemets : seule forme précise (l'opérateur « exact »
                # de Judilibre ne l'est pas, constaté le 2026-12-12)
                "query": f'"{q["query"]}"', "jurisdiction": q["jurisdiction"],
                "sort": "date", "order": "asc", "page_size": 20,
                "date_start": q.get("date_start"),
            })
        except Exception:
            return []
        names = _location_names(_JURISDICTIONS_CACHE["data"])
        found = []
        for item in payload.get("results") or []:
            d = decision_source(item, names)
            if not d or item.get("id") == sheet.get("id") or not cites(item, q):
                continue
            found.append({"date": d["date"], "court": d["ref"], "chamber": None, "number": None,
                          "solution": d.get("solution"), "role": q["role"], "id": item.get("id"),
                          "ongoing": False, "by_citation": True})
        return found

    seen: set[str] = set()
    events: list[dict] = []
    for batch in await asyncio.gather(*[run(q) for q in queries]):
        for event in batch:
            if event["id"] not in seen:
                seen.add(event["id"])
                events.append(event)

    if sheet.get("jurisdiction") != "cc" and events:
        # Date et ville ne suffisent pas (une grande cour rend des dizaines de décisions par
        # jour) : ouvrir chaque candidate et vérifier qu'elle vise le même numéro d'affaire.
        async def confirm(event: dict) -> bool:
            try:
                return same_case(await _piste_get(JUDILIBRE_BASE, "/decision", {"id": event["id"]}), sheet)
            except Exception:
                return False
        events = events[:20]
        verdicts = await asyncio.gather(*[confirm(e) for e in events])
        events = [e for e, ok in zip(events, verdicts) if ok]
    for event in events:
        event["verified"] = True
    return sorted(events, key=lambda e: e.get("date") or "")


@router.get("/legal-fr/decision")
async def french_decision(
    id: str = Query(...),
    source: str = Query("judilibre"),
    x_user_token: str | None = Header(default=None),
):
    """Fiche de lecture d'une décision : texte découpé, chronologie de l'affaire,
    visas, sommaires, documents associés et suites retrouvées par citation."""
    await require_workspace_service(x_user_token, "legal_fr")
    cached = _doc_cache_get(("decision", source, id))
    if cached:
        return cached
    if source == "legifrance":
        if not _LEGIFRANCE_DECISION_ID.match(id):
            raise HTTPException(422, "Identifiant Légifrance invalide.")
        resource = "cnil" if id.startswith("CNIL") else "juri"
        sheet = legifrance_decision_sheet(await _piste_post(LEGIFRANCE_BASE, f"/consult/{resource}", {"textId": id}))
        if not sheet:
            raise HTTPException(404, "Décision introuvable sur Légifrance.")
        sheet["followups"] = []
        return _doc_cache_put(("decision", source, id), sheet)
    if not _JUDILIBRE_ID.match(id):
        raise HTTPException(422, "Identifiant Judilibre invalide.")
    decision = await _piste_get(JUDILIBRE_BASE, "/decision", {"id": id})
    if not isinstance(decision, dict) or not decision.get("id"):
        raise HTTPException(404, "Décision introuvable sur Judilibre.")
    catalogue = _JURISDICTIONS_CACHE["data"]
    if not catalogue and decision.get("jurisdiction") != "cc":
        try:
            catalogue = await _judilibre_catalogue()
        except Exception:
            catalogue = None
    sheet = judilibre_sheet(decision, _location_names(catalogue))
    sheet["followups"] = await _followups(sheet)
    return _doc_cache_put(("decision", source, id), sheet)


# ─── Liseuse des lois et décrets : texte, chronologie, application ──────────

@router.get("/legal-fr/text")
async def french_text(
    id: str = Query(...),
    x_user_token: str | None = Header(default=None),
):
    """Fiche de lecture d'une loi, d'une ordonnance ou d'un décret : texte par articles,
    chronologie (travaux parlementaires, Conseil constitutionnel, promulgation, publication,
    entrées en vigueur différées, décrets d'application, modifications, abrogation),
    dispositions de codes modifiées, échéancier et exposé des motifs."""
    await require_workspace_service(x_user_token, "legal_fr")
    clean = _text_id(id)
    if not clean or len(id) > 40:
        raise HTTPException(422, "Identifiant de texte invalide.")
    today = datetime.date.today().isoformat()
    cached = _doc_cache_get(("text", clean, today))
    if cached:
        return cached
    if clean.startswith("LEGITEXT"):
        if clean in {c["id"] for c in FRENCH_CODES.values()}:
            raise HTTPException(422, "Un code s'ouvre article par article (fiche de l'article).")
        law = await _piste_post(LEGIFRANCE_BASE, "/consult/lawDecree", {"textId": clean, "date": today})
    else:
        law = await _piste_post(LEGIFRANCE_BASE, "/consult/jorf", {"textCid": clean})
    if not isinstance(law, dict) or not (law.get("cid") or law.get("id")):
        raise HTTPException(404, "Texte introuvable sur Légifrance.")
    if (law.get("nature") or "").upper() == "CODE":
        raise HTTPException(422, "Un code s'ouvre article par article (fiche de l'article).")
    dossier = None
    dossier_id = next((d.get("id") for d in law.get("dossiersLegislatifs") or [] if isinstance(d, dict) and d.get("id")), None)
    if dossier_id:
        try:
            dossier = await _piste_post(LEGIFRANCE_BASE, "/consult/dossierLegislatif", {"id": dossier_id})
        except Exception:
            dossier = None
    sheet = text_sheet(law, dossier, today=today)
    if not sheet:
        raise HTTPException(404, "Texte introuvable sur Légifrance.")
    return _doc_cache_put(("text", clean, today), sheet)


@router.get("/legal-fr/article-version")
async def french_article_version(id: str = Query(...), x_user_token: str | None = Header(default=None)):
    """Texte d'une version précise d'un article (identifiant LEGIARTI)."""
    await require_workspace_service(x_user_token, "legal_fr")
    if not re.fullmatch(r"LEGIARTI\d{12}", id):
        raise HTTPException(422, "Identifiant de version invalide.")
    payload = await _piste_post(LEGIFRANCE_BASE, "/consult/getArticle", {"id": id})
    article = payload.get("article") or {}
    from baobab.core.french_law import _clean, _iso_from_ms
    return {
        "id": id,
        "num": article.get("num"),
        "status": article.get("etat"),
        "valid_from": _iso_from_ms(article.get("dateDebut")),
        "valid_until": _iso_from_ms(article.get("dateFin")),
        "text": _clean(article.get("texte") or article.get("texteHtml")),
    }
