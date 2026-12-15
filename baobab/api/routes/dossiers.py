"""Historique des analyses, dossiers clients et échéances d'un cabinet (lot D3-D4).

Chaque requête porte la session de l'espace (X-User-Token) ; les données d'un autre espace sont
traitées comme inexistantes (404).
"""

from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from baobab.core.dossiers import MAX_DATA_BYTES, all_deadlines, get_store

router = APIRouter(tags=["dossiers"])


async def _workspace_id(token: str | None) -> str:
    from baobab.api.routes.accounts import _find_workspace_by_token

    workspace = await _find_workspace_by_token(token) if token else None
    if not workspace:
        raise HTTPException(401, "Session utilisateur invalide ou expirée.")
    return workspace["workspace_id"]


class SaveResult(BaseModel):
    kind: Literal["analyse", "qualification"]
    data: dict
    dossier_id: str | None = None


class FileResult(BaseModel):
    dossier_id: str | None = None


class DossierIn(BaseModel):
    nom: str = Field(min_length=1, max_length=200)
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=20000)


class DossierPatch(BaseModel):
    nom: str | None = Field(default=None, min_length=1, max_length=200)
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=20000)


@router.post("/legal/history")
async def save_result(req: SaveResult, x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    if len(json.dumps(req.data, ensure_ascii=False, default=str).encode()) > MAX_DATA_BYTES:
        raise HTTPException(413, "Résultat trop volumineux pour être enregistré.")
    try:
        return await get_store().save_result(ws, req.kind, req.data, req.dossier_id)
    except LookupError:
        raise HTTPException(404, "Dossier introuvable.")


@router.get("/legal/history")
async def list_results(q: str = Query("", max_length=100), dossier_id: str | None = None,
                       x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    return {"results": await get_store().list_results(ws, q, dossier_id)}


@router.get("/legal/history/{result_id}")
async def get_result(result_id: str, x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    row = await get_store().get_result(ws, result_id)
    if not row:
        raise HTTPException(404, "Analyse introuvable.")
    return row


@router.patch("/legal/history/{result_id}")
async def file_result(result_id: str, req: FileResult, x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    if not await get_store().file_result(ws, result_id, req.dossier_id):
        raise HTTPException(404, "Analyse ou dossier introuvable.")
    return {"ok": True}


@router.delete("/legal/history/{result_id}")
async def delete_result(result_id: str, x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    if not await get_store().delete_result(ws, result_id):
        raise HTTPException(404, "Analyse introuvable.")
    return {"ok": True}


@router.get("/legal/dossiers")
async def list_dossiers(x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    return {"dossiers": await get_store().list_dossiers(ws)}


@router.post("/legal/dossiers")
async def create_dossier(req: DossierIn, x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    return await get_store().create_dossier(ws, req.nom.strip(), (req.reference or "").strip() or None,
                                            (req.notes or "").strip() or None)


@router.patch("/legal/dossiers/{dossier_id}")
async def update_dossier(dossier_id: str, req: DossierPatch, x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    fields = req.model_dump(exclude_unset=True)
    row = await get_store().update_dossier(ws, dossier_id, fields)
    if not row:
        raise HTTPException(404, "Dossier introuvable.")
    return row


@router.delete("/legal/dossiers/{dossier_id}")
async def delete_dossier(dossier_id: str, x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    removed = await get_store().delete_dossier(ws, dossier_id)
    if removed is None:
        raise HTTPException(404, "Dossier introuvable.")
    return {"ok": True, "analyses_supprimees": removed}


@router.get("/legal/echeances")
async def deadlines(x_user_token: str = Header(...)):
    ws = await _workspace_id(x_user_token)
    return {"echeances": await all_deadlines(get_store(), ws)}
