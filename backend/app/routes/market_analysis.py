import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from decimal import Decimal

from bson.decimal128 import Decimal128
from fastapi import APIRouter, BackgroundTasks, Body, HTTPException, Query, status
from pydantic import BaseModel, Field

from app import db
from app.services.itbi_importer import ITBIImporter
from app.services.property_service import decimal128

router = APIRouter(prefix="/api", tags=["market-analysis"])
_analysis_start_lock = asyncio.Lock()
_manual_import_lock = asyncio.Lock()
_manual_import_scheduled = False


def _now():
    return datetime.now(timezone.utc)


def _importer():
    return ITBIImporter(db.market_transactions_collection, db.market_data_imports_collection)


class PropertyFinancialDataInput(BaseModel):
    property_registration_number: str = Field(min_length=1, max_length=100)
    iptu: Decimal = Field(ge=0, max_digits=14, decimal_places=2)


def _property_id(property_id: str) -> str:
    normalized = "".join(character for character in property_id if character.isdigit())
    if not normalized:
        raise HTTPException(status_code=400, detail="NÃºmero do imÃ³vel invÃ¡lido.")
    return normalized


def _property_filter(property_id: str) -> dict:
    return {"$or": [{"_id": property_id}, {"property_id": property_id}]}


@router.put("/imovel/{property_id}/registro")
async def register_property_for_analysis(property_id: str, property_data: dict = Body(...)):
    normalized_id = _property_id(property_id)

    def value(*keys):
        return next((property_data[key] for key in keys if property_data.get(key) is not None), None)

    from app.services.property_service import PropertyService

    importer = PropertyService(
        db.properties_collection, db.auction_events_collection,
        db.price_history_collection, db.raw_listings_collection,
    )
    return await importer.ingest({
        "id": normalized_id,
        "source": "Caixa public listing",
        "source_listing_id": normalized_id,
        "modality": value("modalidade", "modality"),
        "sale_date": value("nextAuctionDate", "auction_date", "sale_date"),
        "source_url": value("linkOficial", "url", "detail_url"),
        "minimum_sale_value": value("preco", "minimum_sale_value", "sale_price"),
        "appraisal_value": value("avaliacao", "evaluation_price", "appraisal_value"),
        "property_type": value("tipo", "property_type", "propertyType"),
        "city": value("cidade", "city"),
        "uf": value("uf", "state"),
        "neighborhood": value("bairro", "neighborhood"),
        "address": value("endereco", "address"),
        "private_area": value("areaPrivativa", "area", "private_area"),
        "total_area": value("areaTotal", "total_area"),
        "bedrooms": value("quartos", "bedrooms"),
        "parking_spaces": value("vagas", "parking_spaces"),
        "description": value("descricao", "description"),
        "images": value("imageUrls", "images"),
    })


@router.get("/imovel/{property_id}/dados-financeiros")
async def get_property_financial_data(property_id: str):
    normalized_id = _property_id(property_id)
    property_doc = await db.properties_collection.find_one(
        _property_filter(normalized_id), {
            "property_registration_number": 1, "inscricao_imobiliaria": 1,
            "indice_cadastral": 1, "iptu": 1, "iptu_value": 1, "annual_iptu": 1,
        }
    )
    if property_doc is None:
        raise HTTPException(status_code=404, detail="ImÃ³vel nÃ£o encontrado no MongoDB.")
    registration_number = (property_doc.get("property_registration_number")
                           or property_doc.get("inscricao_imobiliaria")
                           or property_doc.get("indice_cadastral"))
    iptu = property_doc.get("iptu")
    if iptu is None:
        iptu = property_doc.get("iptu_value", property_doc.get("annual_iptu"))
    if isinstance(iptu, Decimal128):
        iptu = str(iptu.to_decimal())
    elif iptu is not None:
        iptu = str(iptu)
    return {"property_registration_number": registration_number, "iptu": iptu}


@router.put("/imovel/{property_id}/dados-financeiros")
async def save_property_financial_data(property_id: str, payload: PropertyFinancialDataInput):
    normalized_id = _property_id(property_id)
    registration_number = payload.property_registration_number.strip()
    if not registration_number:
        raise HTTPException(status_code=422, detail="Informe a inscriÃ§Ã£o imobiliÃ¡ria ou Ã­ndice cadastral.")
    result = await db.properties_collection.update_one(
        _property_filter(normalized_id),
        {"$set": {
            "property_registration_number": registration_number,
            "iptu": Decimal128(payload.iptu),
            "financial_data_updated_at": _now(),
        }},
    )
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="ImÃ³vel nÃ£o encontrado no MongoDB.")
    return {"property_registration_number": registration_number, "iptu": str(payload.iptu)}



@router.post("/imovel/{property_id}/analise", status_code=status.HTTP_202_ACCEPTED)
async def start_property_analysis(property_id: str, force_refresh: bool = Query(False)):
    normalized_id = "".join(character for character in property_id if character.isdigit())
    if not normalized_id:
        raise HTTPException(status_code=400, detail="Número do imóvel inválido.")
    property_doc = await db.properties_collection.find_one({"_id": normalized_id})
    if property_doc is None:
        raise HTTPException(status_code=404, detail="Imóvel ainda não está salvo no MongoDB. Carregue a listagem e tente novamente.")

    async with _analysis_start_lock:
        # A normal open should keep showing the saved estimate even if a
        # background refresh is queued or stuck. Only ITBI details bypass cache.
        if not force_refresh:
            cached = None
            cached_id = property_doc.get("market_analysis_id")
            if cached_id:
                cached = await db.market_analyses_collection.find_one({
                    "_id": cached_id, "property_id": normalized_id,
                    "status": "completed", "result": {"$exists": True},
                })
            if cached:
                cached_result = cached.get("result") or {}
                weighted_value = (cached_result.get("estimated_value") or {}).get("weighted")
                await db.properties_collection.update_one({"_id": normalized_id}, {"$set": {
                    "market_estimated_value": decimal128(weighted_value),
                    "market_analysis_id": cached["_id"],
                    "market_analysis_updated_at": cached.get("completed_at") or _now(),
                }})
                return {
                    "analysis_id": cached["_id"], "status": "completed",
                    "progress": "Análise carregada do MongoDB", "result": cached_result,
                    "cached": True,
                }
            stored_value = property_doc.get("market_estimated_value")
            if isinstance(stored_value, Decimal128):
                stored_value = str(stored_value.to_decimal())
            elif stored_value is not None:
                stored_value = str(stored_value)
            if stored_value is not None:
                return {
                    "analysis_id": property_doc.get("market_analysis_id"),
                    "status": "completed", "progress": "Estimativa carregada do imóvel no MongoDB",
                    "cached": True, "estimate_only": True,
                    "result": {
                        "estimated_value": {"weighted": stored_value},
                        "primary_geographic_group": "cached_property_value",
                    },
                }

        existing = await db.market_analyses_collection.find_one({
            "property_id": normalized_id,
            "status": {"$in": ["queued", "running"]},
        }, sort=[("created_at", -1)])
        if existing and existing.get("status") == "running":
            stale_before = _now() - timedelta(minutes=10)
            # Retire abandoned work so a refresh can enqueue a fresh job.
            # The timestamp condition prevents racing a worker that reclaimed it.
            retired = await db.market_analyses_collection.update_one({
                "_id": existing["_id"], "status": "running",
                "updated_at": {"$lt": stale_before},
            }, {"$set": {
                "status": "failed", "progress": "Trabalho anterior interrompido; iniciando novamente",
                "error": "O processamento anterior ficou sem atualizações por mais de 10 minutos.",
                "completed_at": _now(), "updated_at": _now(),
            }})
            if retired.modified_count:
                existing = None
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
