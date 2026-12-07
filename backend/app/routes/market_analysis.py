import asyncio
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, status

from app import db
from app.services.itbi_importer import ITBIImporter

router = APIRouter(prefix="/api", tags=["market-analysis"])
_analysis_start_lock = asyncio.Lock()
_manual_import_lock = asyncio.Lock()
_manual_import_scheduled = False


def _now():
    return datetime.now(timezone.utc)


def _importer():
    return ITBIImporter(db.market_transactions_collection, db.market_data_imports_collection)



@router.post("/imovel/{property_id}/analise", status_code=status.HTTP_202_ACCEPTED)
async def start_property_analysis(property_id: str):
    normalized_id = "".join(character for character in property_id if character.isdigit())
    if not normalized_id:
        raise HTTPException(status_code=400, detail="Número do imóvel inválido.")
    if await db.properties_collection.find_one({"_id": normalized_id}) is None:
        raise HTTPException(status_code=404, detail="Imóvel ainda não está salvo no MongoDB. Carregue a listagem e tente novamente.")

    async with _analysis_start_lock:
        existing = await db.market_analyses_collection.find_one({
            "property_id": normalized_id,
            "status": {"$in": ["queued", "running"]},
        }, sort=[("created_at", -1)])
        if existing:
            return {"analysis_id": existing["_id"], "status": existing["status"], "progress": existing.get("progress"), "reused": True}

        analysis_id = str(uuid4())
        now = _now()
        await db.market_analyses_collection.insert_one({
            "_id": analysis_id, "property_id": normalized_id, "status": "queued",
            "progress": "Na fila", "created_at": now, "updated_at": now,
        })
    return {"analysis_id": analysis_id, "status": "queued", "progress": "Na fila", "reused": False}


@router.get("/analises/{analysis_id}")
async def get_analysis(analysis_id: str):
    analysis = await db.market_analyses_collection.find_one({"_id": analysis_id})
    if not analysis:
        raise HTTPException(status_code=404, detail="Análise não encontrada.")
    analysis.pop("_id", None)
    return analysis


@router.get("/analises/{analysis_id}/comparaveis")
async def get_analysis_comparables(analysis_id: str):
    analysis = await db.market_analyses_collection.find_one({"_id": analysis_id}, {"result.comparables": 1, "result.criteria": 1, "status": 1})
    if not analysis:
        raise HTTPException(status_code=404, detail="Análise não encontrada.")
    result = analysis.get("result") or {}
    return {"analysis_id": analysis_id, "status": analysis.get("status"), "criteria": result.get("criteria"), "comparables": result.get("comparables", [])}


async def _run_manual_import():
    global _manual_import_scheduled
    try:
        await _importer().import_required()
    finally:
        _manual_import_scheduled = False


@router.post("/itbi/import", status_code=status.HTTP_202_ACCEPTED)
async def start_itbi_import(background_tasks: BackgroundTasks):
    global _manual_import_scheduled
    async with _manual_import_lock:
        if _manual_import_scheduled:
            return {"status": "running", "message": "A atualização do ITBI já está em andamento."}
        running = await db.market_data_imports_collection.find_one({"status": "running"})
        if running:
            return {"status": "running", "message": "A atualização do ITBI já está em andamento."}
        _manual_import_scheduled = True
        background_tasks.add_task(_run_manual_import)
    return {"status": "queued", "message": "Atualização incremental do ITBI iniciada."}


@router.get("/itbi/import/status")
async def get_itbi_import_status():
    return await _importer().status()
