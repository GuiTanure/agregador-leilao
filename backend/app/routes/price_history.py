from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import re
from urllib.parse import parse_qs, urlparse

import httpx
from bson.decimal128 import Decimal128
from fastapi import APIRouter, HTTPException, Query

from app.db import auction_events_collection, price_history_collection
from app.services.caixa_detail import CAIXA_DETAIL_PATH, CAIXA_HOST, scrape_sfi_detail

router = APIRouter(prefix="/api", tags=["price-history"])


def json_money(value):
    if isinstance(value, Decimal128):
        return str(value.to_decimal())
    if isinstance(value, Decimal):
        return str(value)
    return value


def json_date(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _round_history(event: dict, auction_round: dict, event_id: str, appraisal=None, discount=None, source=None, observed_at=None):
    number = auction_round.get("round")
    return {
        "auction_event_id": f"{event_id}-round-{number}",
        "modality": f"{event.get('modality') or 'Leilão SFI'} - {number}º Leilão",
        "sale_date": auction_round.get("sale_date"),
        "sale_time": auction_round.get("sale_time"),
        "minimum_sale_value": json_money(auction_round.get("minimum_sale_value")),
        "appraisal_value": json_money(event.get("appraisal_value") or appraisal),
        "discount_percentage": json_money(event.get("discount_percentage") or discount),
        "observed_at": json_date(event.get("updated_at") or observed_at),
        "source": event.get("source") or source,
    }


@router.get("/imovel/{property_id}/historico")
async def get_property_price_history(
    property_id: str,
    url: str | None = Query(None),
    modalidade: str | None = Query(None),
):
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

    scraped = False
    scrape_attempted = False
    has_both_sfi_dates = any(
        {round_item.get("round") for round_item in event.get("auction_rounds", []) if round_item.get("sale_date")} >= {1, 2}
        for event in events.values()
        if "sfi" in str(event.get("modality") or "").casefold()
    )
    if "sfi" in (modalidade or "").casefold() and url and not has_both_sfi_dates:
        parsed = urlparse(url)
        url_property_id = parse_qs(parsed.query).get("hdnimovel", [""])[0]
        if (parsed.scheme != "https" or parsed.netloc != CAIXA_HOST
                or parsed.path.lower() != CAIXA_DETAIL_PATH
                or re.sub(r"\D", "", url_property_id) != normalized_id):
            raise HTTPException(status_code=400, detail="O link oficial da Caixa não corresponde ao imóvel.")
        scrape_attempted = True
        try:
            details = await scrape_sfi_detail(url)
        except httpx.HTTPError:
            details = None
        if details:
            event = next((
                candidate for candidate in events.values()
                if "sfi" in str(candidate.get("modality") or "").casefold()
            ), None)
            event_id = event["_id"] if event else hashlib.sha256(
                f"{normalized_id}|leilao-sfi|{url}".encode("utf-8")
            ).hexdigest()
            now = datetime.now(timezone.utc)
            values = {
                "property_id": normalized_id,
                "modality": "Leilão SFI",
                "source": "Caixa detail page",
                "source_url": url,
                "auction_rounds": details["rounds"],
                "last_seen_at": now,
                "updated_at": now,
            }
            if details.get("appraisal_value") is not None:
                values["appraisal_value"] = details["appraisal_value"]
            try:
                await auction_events_collection.update_one(
                    {"_id": event_id},
                    {"$set": values, "$setOnInsert": {
                        "_id": event_id, "first_seen_at": now, "created_at": now,
                    }},
                    upsert=True,
                )
            except Exception as error:
                raise HTTPException(status_code=503, detail="Não foi possível salvar as datas do leilão no MongoDB.") from error
            events[event_id] = {"_id": event_id, **values}
            scraped = True

    history = []
    for record in records:
        event = events.get(record.get("auction_event_id"), {})
        if event.get("auction_rounds"):
            history.extend(_round_history(
                event, auction_round, event["_id"], record.get("appraisal_value"),
                record.get("discount_percentage"), record.get("source"), record.get("observed_at"),
            ) for auction_round in event["auction_rounds"])
            continue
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
        if event.get("auction_rounds"):
            history.extend(_round_history(
                event, auction_round, event_id, observed_at=event.get("last_seen_at"),
            ) for auction_round in event["auction_rounds"])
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
    history.sort(key=lambda item: item.get("sale_date") or item.get("observed_at") or "", reverse=True)
    return {
        "property_id": normalized_id, "history": history,
        "scraped": scraped, "scrape_attempted": scrape_attempted,
    }
