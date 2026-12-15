from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import re
import unicodedata
from urllib.parse import parse_qs, urlparse

import httpx
from bson.decimal128 import Decimal128
from fastapi import APIRouter, HTTPException, Query

from app.db import auction_events_collection, price_history_collection, properties_collection
from app.services.caixa_detail import CAIXA_DETAIL_PATH, CAIXA_HOST, scrape_caixa_detail

router = APIRouter(prefix="/api", tags=["price-history"])


def json_money(value):
    if isinstance(value, Decimal128):
        return str(value.to_decimal())
    if isinstance(value, Decimal):
        return str(value)
    return value


def json_date(value):
    return value.isoformat() if isinstance(value, datetime) else value


def modality_key(value: str | None) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", normalized.lower()).strip()


def same_modality(left: str | None, right: str | None) -> bool:
    left_key, right_key = modality_key(left), modality_key(right)
    return (
        left_key == right_key
        or left_key.startswith(f"{right_key} ")
        or right_key.startswith(f"{left_key} ")
        or ("sfi" in left_key and "sfi" in right_key)
    )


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
    requested_key = modality_key(modalidade)
    is_sfi = "sfi" in requested_key
    is_open_bid = "licitacao aberta" in requested_key
    matching_events = [event for event in events.values() if same_modality(event.get("modality"), modalidade)]
    if is_sfi:
        complete = any(
            {item.get("round") for item in event.get("auction_rounds", []) if item.get("sale_date") and item.get("minimum_sale_value")} >= {1, 2}
            for event in matching_events
        )
    elif is_open_bid:
        complete = any(event.get("sale_date") and event.get("minimum_sale_value") is not None for event in matching_events)
    else:
        complete = True

    if (is_sfi or is_open_bid) and url and not complete:
        parsed = urlparse(url)
        url_property_id = parse_qs(parsed.query).get("hdnimovel", [""])[0]
        if (parsed.scheme != "https" or parsed.netloc != CAIXA_HOST
                or parsed.path.lower() != CAIXA_DETAIL_PATH
                or re.sub(r"\D", "", url_property_id) != normalized_id):
            raise HTTPException(status_code=400, detail="O link oficial da Caixa não corresponde ao imóvel.")
        scrape_attempted = True
        try:
            details = await scrape_caixa_detail(url, modalidade or "")
        except httpx.HTTPError:
            details = None

        if details:
            scraped_id = details.get("property_id")
            if scraped_id and re.sub(r"\D", "", str(scraped_id)) != normalized_id:
                raise HTTPException(status_code=422, detail="O número extraído da página da Caixa não corresponde ao imóvel.")

            event = next(iter(matching_events), None)
            event_id = event["_id"] if event else hashlib.sha256(
                f"{normalized_id}|{requested_key}|{url}".encode("utf-8")
            ).hexdigest()
            now = datetime.now(timezone.utc)
            values = {
                "property_id": normalized_id,
                "modality": details["modality"],
                "source": "Caixa detail page",
                "source_url": url,
                "last_seen_at": now,
                "updated_at": now,
            }
            if is_sfi:
                values["auction_rounds"] = details["rounds"]
            else:
                values["sale_date"] = details["sale_date"]
                values["sale_time"] = details.get("sale_time")
                if details.get("minimum_sale_value") is not None:
                    values["minimum_sale_value"] = Decimal128(str(details["minimum_sale_value"]))
                if details.get("discount_percentage") is not None:
                    values["discount_percentage"] = Decimal128(str(details["discount_percentage"]))
            if details.get("appraisal_value") is not None:
                values["appraisal_value"] = Decimal128(str(details["appraisal_value"]))

            try:
                await auction_events_collection.update_one(
                    {"_id": event_id},
                    {"$set": values, "$setOnInsert": {
                        "_id": event_id, "first_seen_at": now, "created_at": now,
                    }},
                    upsert=True,
                )

                property_values = {
                    key: details[key] for key in (
                        "property_registration_number", "matricula", "comarca", "oficio",
                        "property_type", "bedrooms", "total_area", "private_area",
                    ) if details.get(key) is not None
                }
                if property_values:
                    if details.get("property_registration_number"):
                        property_values["inscricao_imobiliaria"] = details["property_registration_number"]
                    property_values["updated_at"] = now
                    await properties_collection.update_one(
                        {"_id": normalized_id},
                        {"$set": property_values, "$setOnInsert": {
                            "_id": normalized_id, "caixa_id": normalized_id,
                        }},
                        upsert=True,
                    )

                if is_open_bid and details.get("minimum_sale_value") is not None:
                    history_id = hashlib.sha256(f"{event_id}|price-history".encode("utf-8")).hexdigest()
                    price_values = {
                        "property_id": normalized_id,
                        "auction_event_id": event_id,
                        "minimum_sale_value": Decimal128(str(details["minimum_sale_value"])),
                        "observed_at": now,
                        "source": "Caixa detail page",
                    }
                    if details.get("appraisal_value") is not None:
                        price_values["appraisal_value"] = Decimal128(str(details["appraisal_value"]))
                    if details.get("discount_percentage") is not None:
                        price_values["discount_percentage"] = Decimal128(str(details["discount_percentage"]))
                    await price_history_collection.update_one(
                        {"auction_event_id": event_id},
                        {"$set": price_values, "$setOnInsert": {"_id": history_id}},
                        upsert=True,
                    )
            except Exception as error:
                raise HTTPException(status_code=503, detail="Não foi possível salvar os dados extraídos no MongoDB.") from error

            saved_event = {"_id": event_id, **values}
            events[event_id] = saved_event
            matching_events = [saved_event]
            if is_open_bid and details.get("minimum_sale_value") is not None:
                record = next((row for row in records if row.get("auction_event_id") == event_id), None)
                updated_record = {
                    "_id": record.get("_id") if record else history_id,
                    "property_id": normalized_id,
                    "auction_event_id": event_id,
                    "minimum_sale_value": Decimal128(str(details["minimum_sale_value"])),
                    "appraisal_value": Decimal128(str(details["appraisal_value"])) if details.get("appraisal_value") is not None else None,
                    "discount_percentage": Decimal128(str(details["discount_percentage"])) if details.get("discount_percentage") is not None else None,
                    "observed_at": now,
                    "source": "Caixa detail page",
                }
                if record:
                    records[records.index(record)] = updated_record
                else:
                    records.append(updated_record)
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
            "sale_date": json_date(event.get("sale_date") or record.get("sale_date")),
            "sale_time": event.get("sale_time"),
            "minimum_sale_value": json_money(event.get("minimum_sale_value") or record.get("minimum_sale_value")),
            "appraisal_value": json_money(event.get("appraisal_value") or record.get("appraisal_value")),
            "discount_percentage": json_money(event.get("discount_percentage") or record.get("discount_percentage")),
            "observed_at": json_date(event.get("updated_at") or record.get("observed_at")),
            "source": event.get("source") or record.get("source"),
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
            "sale_time": event.get("sale_time"),
            "minimum_sale_value": json_money(event.get("minimum_sale_value")),
            "appraisal_value": json_money(event.get("appraisal_value")),
            "discount_percentage": json_money(event.get("discount_percentage")),
            "observed_at": json_date(event.get("last_seen_at")),
            "source": event.get("source"),
        })

    history.sort(key=lambda item: item.get("sale_date") or item.get("observed_at") or "", reverse=True)
    return {
        "property_id": normalized_id,
        "history": history,
        "scraped": scraped,
        "scrape_attempted": scrape_attempted,
    }
