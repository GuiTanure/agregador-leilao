"""Persistence rules for Caixa properties, sale events and immutable price observations."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import re
from typing import Any, Dict, List, Optional
from uuid import uuid4

from bson.decimal128 import Decimal128
from pymongo.errors import DuplicateKeyError


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def property_key(data: Dict[str, Any]) -> Optional[str]:
    """Use only the stable Caixa property number; retain leading zeroes."""
    caixa_id = data.get("caixa_id", data.get("id", data.get("caixa_number", data.get("property_id"))))
    normalized = re.sub(r"\D", "", str(caixa_id or ""))
    return normalized or None


def decimal128(value: Any) -> Optional[Decimal128]:
    if value is None or value == "":
        return None
    try:
        # str() avoids importing a binary float approximation into Decimal.
        return Decimal128(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return None


def decimal_value(value: Any) -> Optional[Decimal]:
    if isinstance(value, Decimal128):
        return value.to_decimal()
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


class PropertyService:
    def __init__(self, collection, auction_events=None, price_history=None, raw_listings=None):
        self.collection = collection
        self.auction_events = auction_events
        self.price_history = price_history
        self.raw_listings = raw_listings

    async def ensure_indexes(self) -> None:
        """Create query indexes; optional identifiers use sparse non-unique indexes."""
        await self.collection.create_index("caixa_id")
        await self.collection.create_index([("uf", 1), ("city", 1)])
        await self.auction_events.create_index("property_id")
        await self.auction_events.create_index("modality")
        await self.auction_events.create_index("status")
        await self.auction_events.create_index("source_listing_id", sparse=True)
        await self.price_history.create_index([("property_id", 1), ("observed_at", -1)])
        await self.price_history.create_index([("auction_event_id", 1), ("observed_at", -1)])
        await self.price_history.create_index("auction_event_id", unique=True, sparse=True)
        await self.raw_listings.create_index("source_listing_id", sparse=True)
        await self.raw_listings.create_index("collected_at")
        await self.raw_listings.create_index("processing_status")

    async def ingest(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist an observation. Missing registry identity never creates a guessed property."""
        now = utcnow()
        raw_id = str(uuid4())
        raw = {
            "_id": raw_id,
            "source": data.get("source") or "Caixa",
            "source_listing_id": data.get("source_listing_id"),
            "collected_at": now,
            "raw_data": data.get("raw_data", data),
            "processing_status": "pending",
            "processing_error": None,
        }
        await self.raw_listings.insert_one(raw)
        pid = property_key(data)
        if not pid:
            await self.raw_listings.update_one({"_id": raw_id}, {"$set": {
                "processing_status": "incomplete", "processing_error": "Missing Caixa property id (id/caixa_id)"
            }})
            return {"raw_listing_id": raw_id, "processing_status": "incomplete", "property_id": None, "auction_event_id": None}

        prop = self._property_document(data, pid, now)
        existing = await self.collection.find_one({"_id": pid})
        if existing:
            # Keep differing source observations visible rather than silently replacing them.
            for field, value in prop.items():
                if field not in ("_id", "created_at", "updated_at") and value is not None and existing.get(field) not in (None, value):
                    await self.collection.update_one({"_id": pid}, {"$addToSet": {"data_conflicts": {
                        "field": field, "existing_value": existing[field], "observed_value": value,
                        "source": raw["source"], "observed_at": now,
                    }}})
            # Fill gaps only; a changed value is retained in data_conflicts.
            updates = {k: v for k, v in prop.items() if k not in ("_id", "created_at", "updated_at") and v is not None and existing.get(k) is None}
            updates["updated_at"] = now
            if updates:
                await self.collection.update_one({"_id": pid}, {"$set": updates})
        else:
            await self.collection.insert_one(prop)

        if not (data.get("modality") or data.get("auction_type")):
            await self.raw_listings.update_one({"_id": raw_id}, {"$set": {
                "property_id": pid, "processing_status": "partial",
            "processing_error": "Sale modality is unavailable; event identity cannot be determined safely",
            }})
            return {"raw_listing_id": raw_id, "processing_status": "partial", "property_id": pid, "auction_event_id": None}
        event_id = await self._upsert_event(data, pid, now)
        await self.raw_listings.update_one({"_id": raw_id}, {"$set": {
            "property_id": pid, "auction_event_id": event_id,
            "processing_status": "processed", "processing_error": None,
        }})
        return {"raw_listing_id": raw_id, "processing_status": "processed", "property_id": pid, "auction_event_id": event_id}

    @staticmethod
    def _property_document(data: Dict[str, Any], pid: str, now: datetime) -> Dict[str, Any]:
        fields = ("property_type", "city", "neighborhood", "address", "description", "private_area", "total_area", "land_area", "bedrooms", "parking_spaces", "images", "latitude", "longitude")
        doc = {key: data.get(key) for key in fields if data.get(key) is not None}
        registration_number = data.get("property_registration_number") or data.get("inscricao_imobiliaria") or data.get("indice_cadastral")
        if registration_number:
            doc["property_registration_number"] = str(registration_number).strip()
        iptu = decimal128(data.get("iptu"))
        if iptu is not None:
            doc["iptu"] = iptu
        doc.update({"_id": pid, "caixa_id": str(data.get("caixa_id", data.get("id", pid))), "uf": data.get("uf"), "created_at": now, "updated_at": now})
        return doc

    async def _upsert_event(self, data: Dict[str, Any], pid: str, now: datetime) -> str:
        source_listing_id = data.get("source_listing_id")
        modality = data.get("modality") or data.get("auction_type")
        sale_date = data.get("sale_date", data.get("auction_date"))
        source_url = data.get("source_url") or data.get("detail_url")
        # Only reuse an event when the source listing identifier and modality identify it.
        # Otherwise isolate the observation; uncertain matches are never merged.
        event_id = None
        if source_listing_id and modality:
            identity = f"{pid}|{source_listing_id}|{modality}|{sale_date or ''}|{source_url or ''}"
            event_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            existing = await self.auction_events.find_one({"_id": event_id})
        elif modality:
            # This API has no event id. Its official/ficha URL is the available additional
            # identity signal; price is deliberately excluded so repricing updates the event.
            identity = f"{pid}|{modality}|{data.get('modality_slug') or ''}|{source_url or ''}"
            event_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            existing = await self.auction_events.find_one({"_id": event_id})
        else:
            event_id = str(uuid4())
            existing = None
        appraisal = decimal128(data.get("appraisal_value", data.get("evaluation_price")))
        minimum = decimal128(data.get("minimum_sale_value", data.get("sale_price")))
        discount = None
        appraisal_d, minimum_d = decimal_value(appraisal), decimal_value(minimum)
        if data.get("discount_percentage") is not None:
            discount = decimal128(data["discount_percentage"])
        elif appraisal_d and minimum_d and appraisal_d > 0:
            discount = Decimal128(((appraisal_d - minimum_d) / appraisal_d * Decimal("100")).quantize(Decimal("0.01")))
        if existing:
            update = {"last_seen_at": now, "updated_at": now}
            for key, value in (("status", data.get("status", data.get("auction_status"))), ("sale_date", sale_date), ("source_url", source_url), ("appraisal_value", appraisal), ("minimum_sale_value", minimum), ("discount_percentage", discount)):
                if value is not None:
                    update[key] = value
            await self.auction_events.update_one({"_id": event_id}, {"$set": update})
        else:
            event_document = {
                "_id": event_id, "property_id": pid, "source": data.get("source") or "Caixa",
                "source_listing_id": source_listing_id, "modality": modality,
                "status": data.get("status", data.get("auction_status")), "appraisal_value": appraisal,
                "minimum_sale_value": minimum, "discount_percentage": discount,
                "first_seen_at": now, "last_seen_at": now, "sale_date": sale_date,
                "source_url": source_url, "created_at": now, "updated_at": now,
            }
            try:
                await self.auction_events.insert_one(event_document)
            except DuplicateKeyError:
                # A concurrent scrape already created this deterministically identified event.
                await self.auction_events.update_one({"_id": event_id}, {"$set": {"last_seen_at": now, "updated_at": now}})
        # Keep one history row per auction event (modality). Decimal128 equality
        # compares instances, so compare their Decimal values instead.
        if self.price_history is not None and (appraisal is not None or minimum is not None):
            history = await self.price_history.find_one({"auction_event_id": event_id})
            values_changed = history is None or (
                decimal_value(history.get("appraisal_value")) != decimal_value(appraisal)
                or decimal_value(history.get("minimum_sale_value")) != decimal_value(minimum)
            )
            if values_changed:
                history_id = hashlib.sha256(f"{event_id}|price-history".encode("utf-8")).hexdigest()
                try:
                    await self.price_history.update_one(
                        {"auction_event_id": event_id},
                        {"$set": {
                            "property_id": pid, "auction_event_id": event_id,
                            "appraisal_value": appraisal, "minimum_sale_value": minimum,
                            "discount_percentage": discount, "observed_at": now,
                            "source": data.get("source") or "Caixa",
                        }, "$setOnInsert": {"_id": history_id}},
                        upsert=True,
                    )
                except DuplicateKeyError:
                    # A concurrent collector already inserted the one row for this event.
                    pass
        return event_id

    # Compatibility for legacy callers; incomplete identity is recorded in raw_listings.
    async def upsert_property(self, property_data: Dict[str, Any]) -> None:
        if self.auction_events is None or self.raw_listings is None:
            await self.collection.update_one({"property_id": property_data.get("property_id")}, {"$set": property_data}, upsert=True)
            return
        await self.ingest(property_data)

    async def find_property_by_id(self, property_id: str):
        from app.models.property import Property
        data = await self.collection.find_one({"_id": property_id}) or await self.collection.find_one({"property_id": property_id})
        if data:
            # Legacy API view is kept separate from the permanent registry schema.
            legacy = data if "property_id" in data else {**data, "property_id": data.get("caixa_number", data.get("_id"))}
            return Property(**legacy)
        return None

    async def find_properties(self, filters: Dict[str, Any], skip: int = 0, limit: int = 20) -> List[Any]:
        from app.models.property import Property
        cursor = self.collection.find(filters).skip(skip).limit(limit)
        results = []
        async for doc in cursor:
            try:
                results.append(Property(**doc))
            except Exception:
                continue
        return results

    async def get_stats(self) -> Dict[str, int]:
        total = await self.collection.count_documents({})
        active = await self.collection.count_documents({"auction_date": {"$gte": utcnow()}})
        return {"total": total, "active": active, "finished": total - active}
