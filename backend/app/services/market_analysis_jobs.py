"""Mongo-backed market-analysis job execution shared by the API worker."""
from datetime import datetime, timedelta, timezone
import logging

from app import db
from app.services.itbi_importer import ITBIImporter
from app.services.market_valuation import MarketValuationService
from app.services.property_service import decimal128

logger = logging.getLogger(__name__)


def _now():
    return datetime.now(timezone.utc)


def _importer():
    return ITBIImporter(db.market_transactions_collection, db.market_data_imports_collection)


def _valuation():
    return MarketValuationService(
        db.market_transactions_collection, db.properties_collection, db.auction_events_collection,
        db.market_geocodes_collection,
    )


async def claim_analysis_job(worker_id: str):
    """Atomically claim queued work or reclaim a job abandoned by a dead worker."""
    from pymongo import ReturnDocument

    now = _now()
    stale_before = now - timedelta(minutes=10)
    return await db.market_analyses_collection.find_one_and_update(
        {"$or": [
            {"status": "queued"},
            {"status": "running", "updated_at": {"$lt": stale_before}},
        ]},
        {"$set": {
            "status": "running", "worker_id": worker_id,
            "started_at": now, "updated_at": now,
            "progress": "Preparando consulta ao ITBI", "error": None,
        }},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER,
    )


async def run_analysis_job(job: dict):
    analyses = db.market_analyses_collection
    analysis_id = job["_id"]

    async def update_progress(message: str):
        await analyses.update_one({"_id": analysis_id, "status": "running"}, {"$set": {
            "progress": message, "updated_at": _now(),
        }})

    try:
        valuation = _valuation()
        valuation.progress = update_progress
        subject = await valuation.get_subject(job["property_id"])
        if subject is None:
            raise ValueError("Imóvel não encontrado no MongoDB. Carregue a listagem da Caixa antes de iniciar a análise.")
        importer_summary = await _importer().import_required(progress=update_progress)
        await update_progress("Selecionando transações comparáveis e calculando estimativas")
        result = await valuation.analyze(subject, importer_summary)
        weighted_value = (result.get("estimated_value") or {}).get("weighted")
        await db.properties_collection.update_one({"_id": job["property_id"]}, {"$set": {
            "market_estimated_value": decimal128(weighted_value),
            "market_analysis_id": analysis_id,
            "market_analysis_updated_at": _now(),
        }})
        await analyses.update_one({"_id": analysis_id, "status": "running"}, {"$set": {
            "status": "completed", "progress": "Análise concluída", "result": result,
            "completed_at": _now(), "updated_at": _now(), "error": None,
        }})
    except Exception as error:
        logger.exception("Market analysis job %s failed", analysis_id)
        await analyses.update_one({"_id": analysis_id, "status": "running"}, {"$set": {
            "status": "failed", "progress": "A análise falhou", "error": str(error)[:1500],
            "completed_at": _now(), "updated_at": _now(),
        }})
