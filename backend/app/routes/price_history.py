from datetime import datetime
from decimal import Decimal
import re

from bson.decimal128 import Decimal128
from fastapi import APIRouter, HTTPException

from app.db import auction_events_collection, price_history_collection

router = APIRouter(prefix="/api", tags=["price-history"])


def json_money(value):
    if isinstance(value, Decimal128):
        return str(value.to_decimal())
    if isinstance(value, Decimal):
        return str(value)
    return value


def json_date(value):
    return value.isoformat() if isinstance(value, datetime) else value


@router.get("/imovel/{property_id}/historico")
async def get_property_price_history(property_id: str):
    normalized_id = re.sub(r"\D", "", property_id)
    if not normalized_id:
        raise HTTPException(status_code=400, detail="Número do imóvel inválido.")

    try:
        cursor = price_history_collection.find({"property_id": normalized_id}).sort("observed_at", -1)
        records = [record async for record in cursor]
        event_ids = list({record["auction_event_id"] for record in records if record.get("auction_event_id")})
        event_cursor = auction_events_collection.find({"property_id": normalized_id})
        events = {event["_id"]: event async for event in event_cursor}
        missing_events = [event_id for event_id in event_ids if event_id not in events]
        if missing_events:
            legacy_cursor = auction_events_collection.find({"_id": {"$in": missing_events}})
            events.update({event["_id"]: event async for event in legacy_cursor})
    except Exception as error:
        raise HTTPException(status_code=503, detail="Não foi possível consultar o histórico no MongoDB.") from error

    history = []
    for record in records:
        event = events.get(record.get("auction_event_id"), {})
        history.append({
            "auction_event_id": record.get("auction_event_id"),
            "modality": event.get("modality"),
            "sale_date": json_date(event.get("sale_date")),
            "minimum_sale_value": json_money(record.get("minimum_sale_value")),
            "appraisal_value": json_money(record.get("appraisal_value")),
            "discount_percentage": json_money(record.get("discount_percentage")),
            "observed_at": json_date(record.get("observed_at")),
            "source": record.get("source"),
        })

    recorded_event_ids = {record.get("auction_event_id") for record in records}
    for event_id, event in events.items():
        if event_id in recorded_event_ids:
            continue
        history.append({
            "auction_event_id": event_id,
            "modality": event.get("modality"),
            "sale_date": json_date(event.get("sale_date")),
            "minimum_sale_value": json_money(event.get("minimum_sale_value")),
            "appraisal_value": json_money(event.get("appraisal_value")),
            "discount_percentage": json_money(event.get("discount_percentage")),
            "observed_at": json_date(event.get("last_seen_at")),
            "source": event.get("source"),
        })
    history.sort(key=lambda item: item.get("observed_at") or "", reverse=True)
    return {"property_id": normalized_id, "history": history}
