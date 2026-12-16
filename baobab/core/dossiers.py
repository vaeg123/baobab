"""Historique des analyses et dossiers clients d'un cabinet (lot D3-D4).

Deux magasins de même interface : PostgreSQL (production, migration 025) et mémoire (tests et
développement sans base). Toutes les opérations sont limitées à l'espace (workspace_id) de la
session ; une ligne d'un autre espace est traitée comme inexistante.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import UTC, date, datetime

HISTORY_LIMIT = 50          # analyses non rangées conservées par espace
MAX_DATA_BYTES = 400_000    # taille maximale d'un résultat enregistré
NEAR_DAYS = 60              # échéance « proche » (même seuil que compute_deadline)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(12)}"


def _text(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def result_title(kind: str, data: dict) -> str:
    if kind == "analyse":
        fiche = data.get("fiche") if isinstance(data.get("fiche"), dict) else {}
        return _text(fiche.get("titre") or data.get("question") or "Analyse", 300)
    titles = [q.get("titre") for q in data.get("qualifications") or [] if isinstance(q, dict) and q.get("titre")]
    return _text("Qualification : " + " / ".join(titles) if titles else "Qualification des faits", 300)


def result_question(kind: str, data: dict) -> str:
    return _text(data.get("question") if kind == "analyse" else data.get("facts"), 4000)


def extract_deadlines(kind: str, data: dict) -> list[dict]:
    """Délais calculés par Baobab dans le résultat (ceux qui ont une date d'échéance)."""
    if kind == "analyse":
        fiche = data.get("fiche") if isinstance(data.get("fiche"), dict) else {}
        vigilance = fiche.get("vigilance") if isinstance(fiche.get("vigilance"), dict) else {}
        items = [(d, None) for d in vigilance.get("delais") or []]
    else:
        items = [(d, q.get("titre")) for q in data.get("qualifications") or [] if isinstance(q, dict)
                 for d in q.get("delais") or []]
    out = []
    for item, piste in items:
        if not isinstance(item, dict) or not _is_date(item.get("echeance")):
            continue
        out.append({
            "objet": _text(item.get("objet") or "Délai", 200),
            "echeance": str(item["echeance"])[:10],
            "duree": _text(item.get("duree"), 80) or None,
            "point_de_depart": str(item["point_de_depart"])[:10] if _is_date(item.get("point_de_depart")) else None,
            "fondement": _text(item.get("fondement"), 200) or None,
            "piste": _text(piste, 160) or None,
        })
    return out


def _is_date(value) -> bool:
    try:
        date.fromisoformat(str(value)[:10])
        return bool(value)
    except ValueError:
        return False


def deadline_state(echeance: str, today: date) -> dict:
    """État recalculé au jour de la consultation (celui enregistré vieillit)."""
    days = (date.fromisoformat(echeance) - today).days
    etat = "expire" if days < 0 else "proche" if days <= NEAR_DAYS else "en_cours"
    return {"etat": etat, "jours_restants": days}


def _summary(row: dict) -> dict:
    return {k: row[k] for k in ("result_id", "kind", "titre", "question", "dossier_id", "created_at")} | {
        "question": _text(row.get("question"), 300),
        "nb_echeances": len(row.get("echeances") or []),
    }


def _iso(value) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value)


# ─── Magasin en mémoire (tests, développement) ───────────────────────────────

class MemoryStore:
    def __init__(self) -> None:
        self.dossiers: dict[str, dict] = {}
        self.results: dict[str, dict] = {}
        self._seq = 0  # départage deux enregistrements de la même horloge (résolution grossière sous Windows)

    async def save_result(self, ws: str, kind: str, data: dict, dossier_id: str | None = None) -> dict:
        if dossier_id and not await self.get_dossier(ws, dossier_id):
            raise LookupError("dossier")
        row = {"result_id": new_id("res"), "workspace_id": ws, "dossier_id": dossier_id, "kind": kind,
               "titre": result_title(kind, data), "question": result_question(kind, data), "data": data,
               "echeances": extract_deadlines(kind, data), "created_at": datetime.now(UTC).isoformat()}
        self._seq += 1
        row["_seq"] = self._seq
        self.results[row["result_id"]] = row
        unfiled = sorted((r for r in self.results.values() if r["workspace_id"] == ws and not r["dossier_id"]),
                         key=lambda r: (r["created_at"], r["_seq"]), reverse=True)
        for old in unfiled[HISTORY_LIMIT:]:
            del self.results[old["result_id"]]
        return _summary(row)

    async def list_results(self, ws: str, q: str = "", dossier_id: str | None = None, limit: int = HISTORY_LIMIT) -> list[dict]:
        rows = [r for r in self.results.values() if r["workspace_id"] == ws
                and (dossier_id is None or r["dossier_id"] == dossier_id)
                and (not q or q.lower() in f"{r['titre']} {r['question']}".lower())]
        return [_summary(r) for r in sorted(rows, key=lambda r: (r["created_at"], r["_seq"]), reverse=True)[:limit]]

    async def get_result(self, ws: str, result_id: str) -> dict | None:
        row = self.results.get(result_id)
        return {**_summary(row), "data": row["data"]} if row and row["workspace_id"] == ws else None

    async def delete_result(self, ws: str, result_id: str) -> bool:
        row = self.results.get(result_id)
        if not row or row["workspace_id"] != ws:
            return False
        del self.results[result_id]
        return True

    async def file_result(self, ws: str, result_id: str, dossier_id: str | None) -> bool:
        row = self.results.get(result_id)
        if not row or row["workspace_id"] != ws or (dossier_id and not await self.get_dossier(ws, dossier_id)):
            return False
        row["dossier_id"] = dossier_id
        return True

    async def list_dossiers(self, ws: str) -> list[dict]:
        rows = [d for d in self.dossiers.values() if d["workspace_id"] == ws]
        return [{**_public_dossier(d), "nb_resultats": sum(1 for r in self.results.values() if r["dossier_id"] == d["dossier_id"])}
                for d in sorted(rows, key=lambda d: d["updated_at"], reverse=True)]

    async def get_dossier(self, ws: str, dossier_id: str) -> dict | None:
        d = self.dossiers.get(dossier_id)
        return _public_dossier(d) if d and d["workspace_id"] == ws else None

    async def create_dossier(self, ws: str, nom: str, reference: str | None, notes: str | None) -> dict:
        now = datetime.now(UTC).isoformat()
        d = {"dossier_id": new_id("dos"), "workspace_id": ws, "nom": nom, "reference": reference, "notes": notes,
             "created_at": now, "updated_at": now}
        self.dossiers[d["dossier_id"]] = d
        return _public_dossier(d)

    async def update_dossier(self, ws: str, dossier_id: str, fields: dict) -> dict | None:
        d = self.dossiers.get(dossier_id)
        if not d or d["workspace_id"] != ws:
            return None
        d.update(fields, updated_at=datetime.now(UTC).isoformat())
        return _public_dossier(d)

    async def delete_dossier(self, ws: str, dossier_id: str) -> int | None:
        d = self.dossiers.get(dossier_id)
        if not d or d["workspace_id"] != ws:
            return None
        gone = [k for k, r in self.results.items() if r["dossier_id"] == dossier_id]
        for k in gone:
            del self.results[k]
        del self.dossiers[dossier_id]
        return len(gone)

    async def deadline_rows(self, ws: str) -> list[dict]:
        names = {d["dossier_id"]: d["nom"] for d in self.dossiers.values() if d["workspace_id"] == ws}
        return [{"result_id": r["result_id"], "titre": r["titre"], "dossier_id": r["dossier_id"],
                 "dossier": names.get(r["dossier_id"]), "echeances": r["echeances"]}
                for r in self.results.values() if r["workspace_id"] == ws and r["dossier_id"] and r["echeances"]]


def _public_dossier(d: dict) -> dict:
    return {k: (_iso(d[k]) if k.endswith("_at") else d[k])
            for k in ("dossier_id", "nom", "reference", "notes", "created_at", "updated_at")}


# ─── Magasin PostgreSQL (production) ─────────────────────────────────────────

class PostgresStore:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def _conn(self):
        from baobab import db_pool

        return await db_pool.connect(self.dsn)

    async def save_result(self, ws: str, kind: str, data: dict, dossier_id: str | None = None) -> dict:
        conn = await self._conn()
        try:
            async with conn.transaction():
                if dossier_id and not await conn.fetchval(
                        "SELECT 1 FROM legal_dossiers WHERE dossier_id = $1 AND workspace_id = $2", dossier_id, ws):
                    raise LookupError("dossier")
                row = await conn.fetchrow(
                    """INSERT INTO legal_saved_results (result_id, workspace_id, dossier_id, kind, titre, question, data, echeances)
                       VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb)
                       RETURNING result_id, kind, titre, question, dossier_id, created_at, echeances""",
                    new_id("res"), ws, dossier_id, kind, result_title(kind, data), result_question(kind, data),
                    json.dumps(data, ensure_ascii=False, default=str),
                    json.dumps(extract_deadlines(kind, data), ensure_ascii=False))
                # au-delà des 50 analyses non rangées les plus récentes, les plus anciennes sont supprimées
                await conn.execute(
                    """DELETE FROM legal_saved_results WHERE result_id IN (
                         SELECT result_id FROM legal_saved_results
                         WHERE workspace_id = $1 AND dossier_id IS NULL
                         ORDER BY created_at DESC, result_id DESC OFFSET $2)""", ws, HISTORY_LIMIT)
            return _pg_summary(row)
        finally:
            await conn.close()

    async def list_results(self, ws: str, q: str = "", dossier_id: str | None = None, limit: int = HISTORY_LIMIT) -> list[dict]:
        conn = await self._conn()
        try:
            rows = await conn.fetch(
                """SELECT result_id, kind, titre, question, dossier_id, created_at, echeances
                   FROM legal_saved_results
                   WHERE workspace_id = $1 AND ($2::text IS NULL OR dossier_id = $2)
                     AND ($3 = '' OR (titre || ' ' || coalesce(question, '')) ILIKE '%' || $3 || '%')
                   ORDER BY created_at DESC, result_id DESC LIMIT $4""",
                ws, dossier_id, _like(q), limit)
            return [_pg_summary(r) for r in rows]
        finally:
            await conn.close()

    async def get_result(self, ws: str, result_id: str) -> dict | None:
        conn = await self._conn()
        try:
            row = await conn.fetchrow(
                """SELECT result_id, kind, titre, question, dossier_id, created_at, echeances, data
                   FROM legal_saved_results WHERE result_id = $1 AND workspace_id = $2""", result_id, ws)
            return {**_pg_summary(row), "data": _json(row["data"])} if row else None
        finally:
            await conn.close()

    async def delete_result(self, ws: str, result_id: str) -> bool:
        conn = await self._conn()
        try:
            status = await conn.execute(
                "DELETE FROM legal_saved_results WHERE result_id = $1 AND workspace_id = $2", result_id, ws)
            return status.endswith(" 1")
        finally:
            await conn.close()

    async def file_result(self, ws: str, result_id: str, dossier_id: str | None) -> bool:
        conn = await self._conn()
        try:
            status = await conn.execute(
                """UPDATE legal_saved_results SET dossier_id = $3
                   WHERE result_id = $1 AND workspace_id = $2
                     AND ($3::text IS NULL OR EXISTS (
                         SELECT 1 FROM legal_dossiers WHERE dossier_id = $3 AND workspace_id = $2))""",
                result_id, ws, dossier_id)
            return status.endswith(" 1")
        finally:
            await conn.close()

    async def list_dossiers(self, ws: str) -> list[dict]:
        conn = await self._conn()
        try:
            rows = await conn.fetch(
                """SELECT d.*, (SELECT count(*) FROM legal_saved_results r WHERE r.dossier_id = d.dossier_id) AS nb_resultats
                   FROM legal_dossiers d WHERE d.workspace_id = $1 ORDER BY d.updated_at DESC""", ws)
            return [{**_public_dossier(dict(r)), "nb_resultats": r["nb_resultats"]} for r in rows]
        finally:
            await conn.close()

    async def get_dossier(self, ws: str, dossier_id: str) -> dict | None:
        conn = await self._conn()
        try:
            row = await conn.fetchrow("SELECT * FROM legal_dossiers WHERE dossier_id = $1 AND workspace_id = $2", dossier_id, ws)
            return _public_dossier(dict(row)) if row else None
        finally:
            await conn.close()

    async def create_dossier(self, ws: str, nom: str, reference: str | None, notes: str | None) -> dict:
        conn = await self._conn()
        try:
            row = await conn.fetchrow(
                """INSERT INTO legal_dossiers (dossier_id, workspace_id, nom, reference, notes)
                   VALUES ($1, $2, $3, $4, $5) RETURNING *""", new_id("dos"), ws, nom, reference, notes)
            return _public_dossier(dict(row))
        finally:
            await conn.close()

    async def update_dossier(self, ws: str, dossier_id: str, fields: dict) -> dict | None:
        allowed = {k: v for k, v in fields.items() if k in {"nom", "reference", "notes"}}
        conn = await self._conn()
        try:
            row = await conn.fetchrow(
                """UPDATE legal_dossiers SET
                     nom = CASE WHEN $3 THEN $4 ELSE nom END,
                     reference = CASE WHEN $5 THEN $6 ELSE reference END,
                     notes = CASE WHEN $7 THEN $8 ELSE notes END,
                     updated_at = NOW()
                   WHERE dossier_id = $1 AND workspace_id = $2 RETURNING *""",
                dossier_id, ws, "nom" in allowed, allowed.get("nom"), "reference" in allowed, allowed.get("reference"),
                "notes" in allowed, allowed.get("notes"))
            return _public_dossier(dict(row)) if row else None
        finally:
            await conn.close()

    async def delete_dossier(self, ws: str, dossier_id: str) -> int | None:
        conn = await self._conn()
        try:
            async with conn.transaction():
                count = await conn.fetchval(
                    """SELECT count(*) FROM legal_saved_results r JOIN legal_dossiers d USING (dossier_id)
                       WHERE d.dossier_id = $1 AND d.workspace_id = $2""", dossier_id, ws)
                status = await conn.execute(
                    "DELETE FROM legal_dossiers WHERE dossier_id = $1 AND workspace_id = $2", dossier_id, ws)
            return count if status.endswith(" 1") else None
        finally:
            await conn.close()

    async def deadline_rows(self, ws: str) -> list[dict]:
        conn = await self._conn()
        try:
            rows = await conn.fetch(
                """SELECT r.result_id, r.titre, r.dossier_id, d.nom AS dossier, r.echeances
                   FROM legal_saved_results r JOIN legal_dossiers d USING (dossier_id)
                   WHERE r.workspace_id = $1 AND jsonb_array_length(r.echeances) > 0""", ws)
            return [{**dict(r), "echeances": _json(r["echeances"])} for r in rows]
        finally:
            await conn.close()


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _like(q: str) -> str:
    """Recherche par mots : les caractères spéciaux de ILIKE sont neutralisés."""
    return re.sub(r"([%_\\])", r"\\\1", (q or "").strip())[:100]


def _pg_summary(row) -> dict:
    data = dict(row)
    data["created_at"] = _iso(data["created_at"])
    data["echeances"] = _json(data.get("echeances")) or []
    return _summary(data)


# ─── Échéances de tous les dossiers ──────────────────────────────────────────

async def all_deadlines(store, ws: str, today: date | None = None) -> list[dict]:
    today = today or date.today()
    items = []
    for row in await store.deadline_rows(ws):
        for d in row["echeances"]:
            items.append({**d, **deadline_state(d["echeance"], today), "result_id": row["result_id"],
                          "titre": row["titre"], "dossier_id": row["dossier_id"], "dossier": row["dossier"]})
    return sorted(items, key=lambda d: d["echeance"])


_MEMORY = MemoryStore()


def get_store():
    """PostgreSQL quand la base est configurée, sinon la mémoire (tests et développement)."""
    dsn = os.environ.get("DATABASE_URL")
    return PostgresStore(dsn) if dsn else _MEMORY
