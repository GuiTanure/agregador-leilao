"""Incremental ETL for Belo Horizonte's public ITBI dataset on CKAN."""
import asyncio
import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import logging
import re
import unicodedata
from typing import Any

import httpx
from pymongo import UpdateOne

logger = logging.getLogger(__name__)

CKAN_ACTIONS = "https://ckan.pbh.gov.br/api/3/action/"
DATASET_ID = "itbi-relatorios"
HISTORY_RESOURCE_ID = "7f8955aa-0b30-4157-bbc2-7dd444941728"
PAGE_SIZE = 5000
BATCH_SIZE = 500
IMPORT_YEARS = 5
_import_lock = asyncio.Lock()

_ALIASES = {
    "address": ("Endereco Completo", "Endereco"),
    "neighborhood": ("Bairro",),
    "transaction_date": ("Data Quitacao", "Data Quitacao Transacao", "Data de Quitacao", "Data Quitacao do ITBI"),
    "declared_value": ("Valor Declarado",),
    "tax_base_value": ("Valor Base Calculo", "Valor Base de Calculo"),
    "built_area_acquired": ("Area Construida Adquirida",),
    "acquired_units_area": ("Area Adquirida (Unidades Somadas)", "Area Adquirida Unidades Somadas"),
    "land_area": ("Area Terreno Total", "Area Total do Terreno", "Area Terreno"),
    "construction_year": ("Ano de Construcao (Unidade)", "Ano de Construcao Unidade", "Ano Construcao"),
    "finish_standard": ("Padrao Acabamento (Unidade)", "Padrao de Acabamento", "Padrao Acabamento"),
    "construction_type": ("Tipo Construtivo Preponderante", "Tipo Construtivo"),
    "occupancy_type": ("Descricao Tipo Ocupacao (Unidade)", "Descricao Tipo de Ocupacao", "Tipo Ocupacao"),
    "acquired_ideal_fraction": ("Fracao Ideal Adquirida", "Fracao Ideal"),
    "usage_zone": ("Zona Uso ITBI", "Zona Uso"),
    "latitude": ("Latitude", "Lat"),
    "longitude": ("Longitude", "Lon", "Lng"),
}


def normalize_label(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.upper().strip()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^A-Z0-9 ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def normalize_address(value: Any) -> str | None:
    text = normalize_text(value)
    if not text:
        return None
    substitutions = ((r"^AVE\b", "AVENIDA"), (r"^AV\b", "AVENIDA"), (r"^R\b", "RUA"),
                     (r"^TRAV\b", "TRAVESSA"), (r"^AL\b", "ALAMEDA"))
    for pattern, replacement in substitutions:
        text = re.sub(pattern, replacement, text)
    return text


def parse_decimal(value: Any):
    if value is None or value == "":
        return None
    text = str(value).strip().replace("R$", "").replace("\xa0", "").replace(" ", "")
    if not text or text in {"-", "--"}:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
        text = text.replace(".", "")
    try:
        from decimal import Decimal, InvalidOperation
        number = Decimal(text)
        if not number.is_finite():
            return None
        return -number if negative else number
    except (InvalidOperation, ValueError):
        return None


def _mongo_safe(value: Any):
    from bson.decimal128 import Decimal128
    from decimal import Decimal

    if isinstance(value, Decimal):
        return Decimal128(value)
    if isinstance(value, dict):
        return {key: _mongo_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mongo_safe(item) for item in value]
    return value


def parse_transaction_date(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y%m%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return None


def property_category(value: Any) -> str | None:
    text = normalize_text(value)
    if not text:
        return None
    compact = normalize_label(text)
    if compact in {"ap", "apartamento", "apartamentos", "apartamentoresidencial"} or "apartamento" in compact:
        return "apartamento"
    if compact in {"ca", "casa", "casas", "residenciaunifamiliar"} or compact.startswith("casa"):
        return "casa"
    if compact in {"sl", "sala", "salacomercial"} or "sala" in compact:
        return "sala_comercial"
    if compact in {"lj", "loja"} or "loja" in compact:
        return "loja"
    if compact in {"te", "terreno", "lote"} or "terreno" in compact:
        return "terreno"
    if compact in {"ga", "galpao", "galpaoindustrial"} or "galpao" in compact:
        return "galpao"
    return None


def _field_map(row: dict[str, Any]) -> dict[str, Any]:
    by_label = {normalize_label(key): value for key, value in row.items()}
    result = {}
    for field, aliases in _ALIASES.items():
        result[field] = next((by_label[normalize_label(alias)] for alias in aliases
                              if normalize_label(alias) in by_label), None)
    return result


def resource_reference_month(resource: dict[str, Any]) -> str | None:
    url = (resource.get("url") or "").rsplit("/", 1)[-1]
    match = re.search(r"(?<!\d)(\d{6})(?=\.csv$)", url, re.IGNORECASE)
    if not match:
        match = re.search(r"_(\d{6})(?:_|\.csv$)", url, re.IGNORECASE)
    if not match:
        return None
    token = match.group(1)
    year, month = int(token[:4]), int(token[4:])
    return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None


def normalize_transaction(row: dict[str, Any], resource: dict[str, Any]) -> dict[str, Any]:
    fields = _field_map(row)
    address = str(fields["address"] or "").strip() or None
    neighborhood = str(fields["neighborhood"] or "").strip() or None
    category = property_category(fields["construction_type"])
    built_area = parse_decimal(fields["built_area_acquired"])
    units_area = parse_decimal(fields["acquired_units_area"])
    fraction = parse_decimal(fields["acquired_ideal_fraction"])

    # "Área Construída Adquirida" may be only a partial interest. Prefer the
    # summed unit area; otherwise trust built area only where an almost-whole
    # acquired ideal fraction confirms that it is not a partial share.
    comparison_area = None
    area_basis = None
    area_exclusion_reason = None
    if units_area is not None and units_area.is_finite() and units_area > 0:
        comparison_area, area_basis = units_area, "acquired_units_area"
    elif built_area is not None and built_area.is_finite() and built_area > 0 and fraction is not None and fraction.is_finite() and fraction >= 0.95:
        comparison_area, area_basis = built_area, "built_area_whole_share"
    elif built_area is not None:
        area_exclusion_reason = "built_area_integral_area_not_confirmed_by_fraction_or_units_area"
    else:
        area_exclusion_reason = "no_usable_unit_area"

    source_row_id = row.get("_id")
    if source_row_id is not None:
        fingerprint_source = f"{resource.get('id', '')}|{source_row_id}"
    else:
        fingerprint_source = f"{resource.get('id', '')}|{json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)}"
    fingerprint = sha256(fingerprint_source.encode("utf-8")).hexdigest()
    return {
        "_id": fingerprint,
        "fingerprint": fingerprint,
        "source": "PBH ITBI Relatórios",
        "source_resource_id": resource.get("id"),
        "reference_month": resource_reference_month(resource) or resource.get("reference_month"),
        "transaction_date": parse_transaction_date(fields["transaction_date"]),
        "address": address,
        "normalized_address": normalize_address(address),
        "neighborhood": neighborhood,
        "normalized_neighborhood": normalize_text(neighborhood),
        "declared_value": parse_decimal(fields["declared_value"]),
        "tax_base_value": parse_decimal(fields["tax_base_value"]),
        "built_area_acquired": built_area,
        "acquired_units_area": units_area,
        "land_area": parse_decimal(fields["land_area"]),
        "comparison_area": comparison_area,
        "area_basis": area_basis,
        "area_exclusion_reason": area_exclusion_reason,
        "construction_year": str(fields["construction_year"]).strip() if fields["construction_year"] else None,
        "finish_standard": str(fields["finish_standard"]).strip() if fields["finish_standard"] else None,
        "construction_type": str(fields["construction_type"]).strip() if fields["construction_type"] else None,
        "property_category": category,
        "occupancy_type": str(fields["occupancy_type"]).strip() if fields["occupancy_type"] else None,
        "acquired_ideal_fraction": fraction,
        "usage_zone": str(fields["usage_zone"]).strip() if fields["usage_zone"] else None,
        "latitude": parse_decimal(fields["latitude"]),
        "longitude": parse_decimal(fields["longitude"]),
        "raw_data": row,
    }


def _is_history_resource(resource: dict[str, Any]) -> bool:
    if resource.get("id") == HISTORY_RESOURCE_ID:
        return True
    name = normalize_label(resource.get("name"))
    return "2008" in name and "2024" in name and resource_reference_month(resource) is None


def select_resources(resources: list[dict[str, Any]], cutoff: date) -> list[dict[str, Any]]:
    selected = []
    for resource in resources:
        if str(resource.get("format", "")).upper() != "CSV":
            continue
        month = resource_reference_month(resource)
        if month:
            month_start = date.fromisoformat(f"{month}-01")
            next_month = date(month_start.year + (month_start.month == 12), month_start.month % 12 + 1, 1)
            if next_month <= cutoff:
                continue
            resource["reference_month"] = month
            selected.append(resource)
        elif _is_history_resource(resource):
            history_end = date(2024, 5, 31)
            if history_end >= cutoff:
                resource["reference_month"] = "2008-01_a_2024-05_consolidado"
                selected.append(resource)
    return sorted(selected, key=lambda item: item.get("reference_month", ""))


class ITBIImporter:
    def __init__(self, transactions, imports, client: httpx.AsyncClient | None = None):
        self.transactions = transactions
        self.imports = imports
        self.client = client

    async def ensure_indexes(self):
        await self.transactions.create_index("fingerprint", unique=True)
        await self.transactions.create_index([("normalized_neighborhood", 1), ("transaction_date", -1)])
        await self.transactions.create_index([("property_category", 1), ("transaction_date", -1)])
        await self.transactions.create_index([("usage_zone", 1), ("transaction_date", -1)])
        await self.imports.create_index([("status", 1), ("last_attempt_at", -1)])

    async def _get_json(self, client: httpx.AsyncClient, url: str) -> dict[str, Any]:
        delay = 1.0
        for attempt in range(6):
            try:
                response = await client.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
                if response.status_code in {409, 429, 500, 502, 503, 504} and attempt < 5:
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
                    continue
                response.raise_for_status()
                payload = response.json()
                if not payload.get("success"):
                    raise RuntimeError(payload.get("error", "CKAN request failed"))
                return payload["result"]
            except (httpx.HTTPError, ValueError):
                if attempt == 5:
                    raise
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        raise RuntimeError("CKAN request failed after retries")

    async def _get_csv(self, client: httpx.AsyncClient, url: str) -> bytes:
        delay = 1.0
        for attempt in range(6):
            try:
                response = await client.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"})
                if response.status_code in {409, 429, 500, 502, 503, 504} and attempt < 5:
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
                    continue
                response.raise_for_status()
                return response.content
            except httpx.HTTPError:
                if attempt == 5:
                    raise
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        raise RuntimeError("ITBI CSV download failed after retries")

    async def discover_resources(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        payload = await self._get_json(client, f"{CKAN_ACTIONS}package_show?id={DATASET_ID}")
        cutoff = (date.today() - timedelta(days=365 * IMPORT_YEARS)).replace(day=1)
        return select_resources(payload.get("resources", []), cutoff)

    async def _resource_rows(self, client: httpx.AsyncClient, resource: dict[str, Any]):
        resource_id = resource["id"]
        if resource.get("datastore_active"):
            offset = 0
            while True:
                url = httpx.URL(f"{CKAN_ACTIONS}datastore_search").copy_merge_params({
                    "resource_id": resource_id, "limit": PAGE_SIZE, "offset": offset,
                })
                result = await self._get_json(client, str(url))
                rows = result.get("records", [])
                if not rows:
                    break
                for row in rows:
                    yield row
                offset += len(rows)
                if offset >= result.get("total", 0):
                    break
                await asyncio.sleep(0.5)
            return

        content = await self._get_csv(client, resource["url"])
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")), delimiter=";")
        for row in reader:
            yield row

    async def _save_batch(self, batch: list[dict[str, Any]]) -> tuple[int, int]:
        if not batch:
            return 0, 0
        operations = []
        imported_at = datetime.now(timezone.utc)
        for transaction in batch:
            document = _mongo_safe({**transaction, "imported_at": imported_at})
            fingerprint = document["fingerprint"]
            operations.append(UpdateOne(
                {"fingerprint": fingerprint},
                {"$set": {key: value for key, value in document.items() if key not in {"_id", "imported_at"}},
                 "$setOnInsert": {"_id": fingerprint, "imported_at": imported_at}},
                upsert=True,
            ))
        result = await self.transactions.bulk_write(operations, ordered=False)
        return result.upserted_count, result.matched_count

    async def _import_resource(
        self, client: httpx.AsyncClient, resource: dict[str, Any], cutoff: date, progress=None
    ) -> dict[str, Any]:
        resource_id = resource["id"]
        last_modified = resource.get("last_modified") or resource.get("metadata_modified")
        previous = await self.imports.find_one({"_id": resource_id})
        if previous and previous.get("status") == "completed" and previous.get("source_last_modified") == last_modified:
            return {"resource_id": resource_id, "status": "skipped", "new": 0, "duplicates": 0}

        started = datetime.now(timezone.utc)
        await self.imports.update_one({"_id": resource_id}, {"$set": {
            "source": "PBH CKAN", "source_resource_id": resource_id,
            "resource_name": resource.get("name"), "reference_month": resource.get("reference_month"),
            "source_last_modified": last_modified, "status": "running", "started_at": started,
            "last_attempt_at": started, "error": None, "records_seen": 0,
            "new_records": 0, "duplicates": 0,
        }, "$setOnInsert": {"created_at": started}}, upsert=True)

        seen = new_count = duplicates = 0
        batch = []
        try:
            async for raw in self._resource_rows(client, resource):
                seen += 1
                if progress and seen % PAGE_SIZE == 0:
                    await progress(
                        f"Importando {resource.get('name', resource_id)}: "
                        f"{seen:,} linhas verificadas; {new_count:,} registros novos persistidos"
                    )
                normalized = normalize_transaction(raw, resource)
                transaction_date = normalized["transaction_date"]
                if transaction_date is not None and transaction_date.date() < cutoff:
                    continue
                batch.append(normalized)
                if len(batch) >= BATCH_SIZE:
                    inserted, matched = await self._save_batch(batch)
                    new_count += inserted
                    duplicates += matched
                    batch.clear()
                    await self.imports.update_one({"_id": resource_id}, {"$set": {
                        "records_seen": seen, "new_records": new_count, "duplicates": duplicates,
                        "updated_at": datetime.now(timezone.utc),
                    }})
            inserted, matched = await self._save_batch(batch)
            new_count += inserted
            duplicates += matched
            finished = datetime.now(timezone.utc)
            await self.imports.update_one({"_id": resource_id}, {"$set": {
                "status": "completed", "records_seen": seen, "new_records": new_count,
                "duplicates": duplicates, "imported_at": finished, "updated_at": finished,
                "error": None,
            }})
            return {"resource_id": resource_id, "status": "completed", "new": new_count, "duplicates": duplicates}
        except Exception as error:
            await self.imports.update_one({"_id": resource_id}, {"$set": {
                "status": "failed", "records_seen": seen, "new_records": new_count,
                "duplicates": duplicates, "error": str(error)[:1000],
                "updated_at": datetime.now(timezone.utc),
            }})
            raise

    async def import_required(self, progress=None) -> dict[str, Any]:
        async with _import_lock:
            cutoff = date.today() - timedelta(days=365 * IMPORT_YEARS)
            owns_client = self.client is None
            client = self.client or httpx.AsyncClient(timeout=httpx.Timeout(90, connect=20), follow_redirects=True)
            try:
                await self.ensure_indexes()
                resources = await self.discover_resources(client)
                if progress:
                    await progress("Importando recursos publicados pela PBH")
                results = []
                for index, resource in enumerate(resources, start=1):
                    if progress:
                        await progress(f"Importando recurso {index}/{len(resources)}: {resource.get('name', resource['id'])}")
                    results.append(await self._import_resource(client, resource, cutoff, progress=progress))
                latest_import = await self.imports.find_one(
                    {"status": "completed"}, sort=[("imported_at", -1)]
                )
                return {
                    "completed_at": (latest_import or {}).get("imported_at"),
                    "resources_selected": len(resources),
                    "resources_new_or_updated": sum(result["status"] == "completed" for result in results),
                    "resources_skipped": sum(result["status"] == "skipped" for result in results),
                    "new_records": sum(result["new"] for result in results),
                    "duplicates": sum(result["duplicates"] for result in results),
                    "resources": results,
                }
            finally:
                if owns_client:
                    await client.aclose()

    async def status(self) -> dict[str, Any]:
        cursor = self.imports.find({}).sort("last_attempt_at", -1).limit(50)
        resources = [doc async for doc in cursor]
        total = await self.transactions.count_documents({})
        return {"running": _import_lock.locked(), "transaction_count": total, "resources": resources}
