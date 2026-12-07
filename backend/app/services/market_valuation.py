"""Location-first comparable selection and transparent market valuation."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import statistics
from typing import Any

import httpx
from bson.decimal128 import Decimal128

from app.services.geocoding import (
    MAX_LOOKUPS_PER_ANALYSIS, distance_km, resolve_coordinates,
)
from app.services.itbi_importer import normalize_address, normalize_text, parse_decimal, property_category

MIN_COMPARABLES = 5
MAX_CANDIDATES = 4000
MAX_COMPARABLES_PER_GROUP = 20
AREA_BANDS = (Decimal("0.20"), Decimal("0.30"), Decimal("0.40"))
SIMILARITY_WEIGHTS = {
    "location": Decimal("0.40"), "area": Decimal("0.25"),
    "recency": Decimal("0.20"), "construction": Decimal("0.15"),
}
NEARBY_MAX_KM = 3.0
REGION_MAX_KM = 5.0
MAX_BUILDING_SHARE = Decimal("0.25")
REGIONAL_MAPPING_PATH = Path(__file__).resolve().parents[1] / "data" / "bairros_por_regional.json"


def _load_regional_neighborhoods():
    with REGIONAL_MAPPING_PATH.open(encoding="utf-8") as regional_file:
        mapping = json.load(regional_file)
    lookup = {}
    for regional_name, territories in mapping.get("regionais", {}).items():
        for territory_code, neighborhoods in territories.items():
            normalized = tuple(filter(None, (normalize_text(name) for name in neighborhoods)))
            territory = {
                "regional": regional_name,
                "code": territory_code,
                "neighborhoods": normalized,
            }
            for neighborhood in normalized:
                lookup.setdefault(neighborhood, territory)
    return lookup


REGIONAL_NEIGHBORHOODS = _load_regional_neighborhoods()


def regional_for_neighborhood(neighborhood: str | None):
    normalized = normalize_text(neighborhood)
    territory = REGIONAL_NEIGHBORHOODS.get(normalized)
    if territory:
        return territory
    # Unknown names must not broaden the search to unrelated parts of BH.
    return {"regional": None, "code": None, "neighborhoods": (normalized,) if normalized else ()}


def number(value: Any) -> Decimal | None:
    if isinstance(value, Decimal128):
        return value.to_decimal()
    return parse_decimal(value)


def percentile(values: list[Decimal], fraction: float) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    position = Decimal(str(fraction)) * (len(ordered) - 1)
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (Decimal(1) - weight) + ordered[upper] * weight


def _json_decimal(value):
    return str(value) if value is not None else None


def _area_score(subject_area: Decimal | None, comparable_area: Decimal | None) -> Decimal | None:
    if not subject_area or not comparable_area or subject_area <= 0 or comparable_area <= 0:
        return None
    tolerance = Decimal("0.40")
    score = Decimal(1) - abs(comparable_area - subject_area) / (subject_area * tolerance)
    return max(Decimal(0), min(Decimal(1), score))


def _candidate_reasons(row: dict[str, Any], target_category: str | None, area_low: Decimal | None, area_high: Decimal | None):
    value, area = number(row.get("declared_value")), number(row.get("comparison_area"))
    if value is None or value <= 0:
        return "invalid_declared_value"
    if not row.get("property_category") or target_category is None:
        return "unknown_property_type"
    if row.get("property_category") != target_category:
        return "different_property_type"
    if area is None or area <= 0:
        return row.get("area_exclusion_reason") or "invalid_or_partial_area"
    if area_low is not None and area_high is not None and not area_low <= area <= area_high:
        return "outside_area_tolerance"
    return None


def _recency_score(transaction_date: datetime | None, now: datetime) -> Decimal | None:
    if not isinstance(transaction_date, datetime):
        return None
    age_days = max((now - transaction_date).days, 0)
    half_life_days = 365 * 2
    return Decimal(str(math.exp(-math.log(2) * age_days / half_life_days)))


def _construction_score(subject: dict, row: dict) -> tuple[Decimal | None, list[str]]:
    available = []
    scores = []
    for field in ("finish_standard", "construction_type", "occupancy_type"):
        subject_value, comparable_value = subject.get(field), row.get(field)
        if subject_value not in (None, "") and comparable_value not in (None, ""):
            available.append(field)
            scores.append(Decimal(1) if normalize_text(subject_value) == normalize_text(comparable_value) else Decimal(0))

    subject_year, comparable_year = subject.get("construction_year"), row.get("construction_year")
    if subject_year not in (None, "") and comparable_year not in (None, ""):
        try:
            difference = abs(int(subject_year) - int(comparable_year))
            available.append("construction_year")
            scores.append(max(Decimal(0), Decimal(1) - Decimal(difference) / Decimal(40)))
        except (TypeError, ValueError):
            pass
    if not scores:
        return None, []
    return sum(scores, Decimal(0)) / len(scores), available


def _building_key(address: str | None, fingerprint: str | None) -> str:
    normalized = normalize_address(address)
    if not normalized:
        return f"unknown:{fingerprint or 'transaction'}"
    # Remove apartment/unit identifiers but retain street and street number.
    normalized = re.split(r"\b(?:AP|APT|APTO|APARTAMENTO|UNIDADE|BL|BLOCO|CONJ|SALA|CASA)\b", normalized)[0].strip()
    return normalized or f"unknown:{fingerprint or 'transaction'}"


def _similarity(subject: dict, row: dict, geo_tier: str, distance: float | None, now: datetime):
    if geo_tier == "same_neighborhood":
        location = Decimal(1)
    elif distance is not None:
        location = max(Decimal(0), Decimal(str(1 - distance / REGION_MAX_KM)))
    elif row.get("usage_zone") and row.get("usage_zone") == subject.get("usage_zone"):
        # Zone is weak supporting evidence only; it is not enough for primary geographic selection.
        location = Decimal("0.15")
    else:
        location = None

    area = _area_score(number(subject.get("private_area")), number(row.get("comparison_area")))
    recent = _recency_score(row.get("transaction_date"), now)
    construction, construction_fields = _construction_score(subject, row)
    component_scores = {
        "location": location, "area": area, "recency": recent,
        "construction": construction,
    }
    available_weight = sum((SIMILARITY_WEIGHTS[name] for name, score in component_scores.items() if score is not None), Decimal(0))
    if not available_weight:
        similarity = Decimal(0)
        effective_weights = {}
    else:
        effective_weights = {
            name: SIMILARITY_WEIGHTS[name] / available_weight
            for name, score in component_scores.items() if score is not None
        }
        similarity = sum((component_scores[name] * weight for name, weight in effective_weights.items()), Decimal(0))
    return similarity, component_scores, effective_weights, construction_fields


def _prepare_comparable(subject: dict, row: dict, geo_tier: str, distance: float | None, now: datetime):
    value = number(row.get("declared_value"))
    area = number(row.get("comparison_area"))
    if value is None or area is None or area <= 0:
        return None
    score, components, effective_weights, construction_fields = _similarity(subject, row, geo_tier, distance, now)
    transaction_date = row.get("transaction_date")
    return {
        "fingerprint": row.get("fingerprint"), "address": row.get("address"),
        "building_id": _building_key(row.get("address"), row.get("fingerprint")),
        "neighborhood": row.get("neighborhood"), "same_neighborhood": geo_tier == "same_neighborhood",
        "geographic_tier": geo_tier, "distance_km": round(distance, 3) if distance is not None else None,
        "transaction_date": transaction_date.date().isoformat() if isinstance(transaction_date, datetime) else None,
        "reference_month": row.get("reference_month"), "area_sqm": _json_decimal(area),
        "area_basis": row.get("area_basis"),
        "acquired_ideal_fraction": _json_decimal(number(row.get("acquired_ideal_fraction"))),
        "declared_value": _json_decimal(value), "tax_base_value": _json_decimal(number(row.get("tax_base_value"))),
        "price_per_sqm": _json_decimal(value / area),
        "construction_year": row.get("construction_year"), "finish_standard": row.get("finish_standard"),
        "construction_type": row.get("construction_type"), "occupancy_type": row.get("occupancy_type"),
        "usage_zone": row.get("usage_zone"),
        "similarity_score": _json_decimal(score * 100),
        "similarity_components": {name: _json_decimal(value) for name, value in components.items()},
        "effective_similarity_weights": {name: _json_decimal(value) for name, value in effective_weights.items()},
        "construction_fields_compared": construction_fields,
    }


def _cap_building_weights(comparables: list[dict]) -> list[dict]:
    if not comparables:
        return []
    groups = {}
    for item in comparables:
        groups.setdefault(item["building_id"], []).append(item)
    building_scores = {
        key: (sum((number(item.get("similarity_score")) or Decimal(0) for item in items), Decimal(0))
              / Decimal(len(items))) * Decimal(str(math.sqrt(len(items))))
        for key, items in groups.items()
    }
    total_score = sum(building_scores.values(), Decimal(0))
    if total_score <= 0:
        building_totals = {key: Decimal(1) / len(groups) for key in groups}
    else:
        base = {key: score / total_score for key, score in building_scores.items()}
        # With fewer than four buildings a 25% cap cannot sum to 100%. Use
        # sqrt(n) cluster weighting instead of forcing every building to equal share.
        cap = MAX_BUILDING_SHARE if len(groups) >= 4 else Decimal(1)
        active = set(groups)
        building_totals = {}
        remaining = Decimal(1)
        while active:
            active_total = sum((base[key] for key in active), Decimal(0))
            capped = {key for key in active if remaining * base[key] / active_total > cap}
            if not capped:
                for key in active:
                    building_totals[key] = remaining * base[key] / active_total
                break
            for key in capped:
                building_totals[key] = cap
                remaining -= cap
                active.remove(key)

    weighted = []
    for building_id, items in groups.items():
        scores = [number(item.get("similarity_score")) or Decimal(0) for item in items]
        score_sum = sum(scores, Decimal(0))
        for item, score in zip(items, scores):
            within_building = score / score_sum if score_sum else Decimal(1) / len(items)
            normalized = building_totals[building_id] * within_building
            weighted.append({**item, "normalized_weight": _json_decimal(normalized),
                             "building_weight_cap": _json_decimal(building_totals[building_id])})
    return weighted


def _limit_similar_by_building(comparables: list[dict], limit: int = MAX_COMPARABLES_PER_GROUP):
    """Keep the most similar records while round-robining buildings first."""
    groups = {}
    for item in comparables:
        groups.setdefault(item["building_id"], []).append(item)
    for items in groups.values():
        items.sort(key=lambda item: number(item.get("similarity_score")) or Decimal(0), reverse=True)
    building_order = sorted(
        groups,
        key=lambda building: number(groups[building][0].get("similarity_score")) or Decimal(0),
        reverse=True,
    )
    selected = []
    while len(selected) < limit:
        added = False
        for building in building_order:
            if groups[building]:
                selected.append(groups[building].pop(0))
                added = True
                if len(selected) >= limit:
                    break
        if not added:
            break
    return selected


def _without_outliers(comparables: list[dict]) -> tuple[list[dict], list[dict]]:
    if len(comparables) < 4:
        return comparables, []
    values = sorted(number(item.get("price_per_sqm")) for item in comparables)
    if any(value is None for value in values):
        return comparables, []
    q1, q3 = percentile(values, 0.25), percentile(values, 0.75)
    iqr = q3 - q1
    lower, upper = q1 - Decimal("1.5") * iqr, q3 + Decimal("1.5") * iqr
    kept, removed = [], []
    for item in comparables:
        price = number(item.get("price_per_sqm"))
        if price < lower or price > upper:
            removed.append({**item, "exclusion_reason": "outside_1.5_iqr_price_per_sqm"})
        else:
            kept.append(item)
    return kept, removed


def _stats(comparables: list[dict], area: Decimal | None, period_years: int, quality: dict):
    prices = [number(item.get("price_per_sqm")) for item in comparables]
    prices = [price for price in prices if price is not None]
    declared_values = [number(item.get("declared_value")) for item in comparables]
    declared_values = [value for value in declared_values if value is not None]
    mean = sum(prices, Decimal(0)) / len(prices) if prices else None
    mean_declared = sum(declared_values, Decimal(0)) / len(declared_values) if declared_values else None
    median = percentile(prices, 0.5)
    deviation = Decimal(str(statistics.stdev(float(price) for price in prices))) if len(prices) > 1 else Decimal(0) if prices else None
    weighted = sum((number(item.get("price_per_sqm")) or Decimal(0)) * (number(item.get("normalized_weight")) or Decimal(0)) for item in comparables) if comparables else None
    weighted_declared = sum((number(item.get("declared_value")) or Decimal(0)) * (number(item.get("normalized_weight")) or Decimal(0)) for item in comparables) if comparables else None
    p10, p90 = percentile(prices, 0.1), percentile(prices, 0.9)
    distances = [item["distance_km"] for item in comparables if item.get("distance_km") is not None]
    distinct_buildings = len({item["building_id"] for item in comparables})
    weighted_estimate = weighted * area if weighted is not None and area and prices else None
    return {
        "count": len(comparables), "distinct_buildings": distinct_buildings,
        "mean_price_per_sqm": _json_decimal(mean), "median_price_per_sqm": _json_decimal(median),
        "weighted_price_per_sqm": _json_decimal(weighted),
        "mean_comparable_declared_value": _json_decimal(mean_declared),
        "weighted_comparable_declared_value": _json_decimal(weighted_declared),
        "min_price_per_sqm": _json_decimal(min(prices) if prices else None),
        "max_price_per_sqm": _json_decimal(max(prices) if prices else None),
        "standard_deviation_price_per_sqm": _json_decimal(deviation),
        "mean_estimated_value": _json_decimal(mean * area if mean is not None and area else None),
        "median_estimated_value": _json_decimal(median * area if median is not None and area else None),
        "weighted_estimated_value": _json_decimal(weighted_estimate),
        "estimated_value_range": {"low": _json_decimal(p10 * area if p10 is not None and area else None),
                                  "high": _json_decimal(p90 * area if p90 is not None and area else None),
                                  "method": "10th–90th percentile of nominal declared ITBI prices per m²"},
        "average_distance_km": round(sum(distances) / len(distances), 3) if distances else None,
        "transaction_period_years": period_years,
        "quality": quality,
    }


def _comparable_stats(transactions: list[dict], subject_area: Decimal | None):
    """Backward-compatible simple statistics helper used by existing callers/tests."""
    eligible = [item for item in transactions if number(item.get("price_per_sqm")) is not None]
    weight = Decimal(1) / len(eligible) if eligible else Decimal(0)
    weighted = [{**item, "normalized_weight": str(weight),
                 "building_id": item.get("building_id") or item.get("fingerprint") or str(index)}
                for index, item in enumerate(eligible)]
    return _stats(weighted, subject_area, 0, {"level": "baixa", "basis": "estatística simples"})


def _quality(comparables: list[dict], tier: str):
    count = len(comparables)
    buildings = len({item["building_id"] for item in comparables})
    required_diversity = min(5, math.ceil(count / 2))
    if count >= 10 and buildings >= required_diversity and tier in {"same_neighborhood", "nearby"}:
        return {"level": "alta", "basis": f"10+ transações, {buildings} edifícios distintos e localização {tier}."}
    if count >= 5 and buildings >= 3 and tier != "city_reference":
        return {"level": "moderada", "basis": f"5+ transações em {buildings} edifícios; houve expansão ou limitações na amostra."}
    return {"level": "baixa", "basis": f"A amostra tem {count} transações válidas em {buildings} edifícios; não sustenta uma estimativa confiável."}


class MarketValuationService:
    def __init__(self, transactions, properties, auction_events, geocodes=None, progress=None):
        self.transactions = transactions
        self.properties = properties
        self.auction_events = auction_events
        self.geocodes = geocodes
        self.progress = progress

    async def get_subject(self, property_id: str) -> dict[str, Any] | None:
        property_doc = await self.properties.find_one({"_id": property_id})
        if not property_doc:
            return None
        event_cursor = self.auction_events.find({"property_id": property_id}).sort("last_seen_at", -1).limit(1)
        events = [event async for event in event_cursor]
        event = events[0] if events else {}
        subject = {
            "property_id": property_id, "city": property_doc.get("city"), "uf": property_doc.get("uf"),
            "neighborhood": property_doc.get("neighborhood"),
            "normalized_neighborhood": normalize_text(property_doc.get("neighborhood")),
            "address": property_doc.get("address"), "property_type": property_doc.get("property_type"),
            "property_category": property_category(property_doc.get("property_type")),
            "private_area": number(property_doc.get("private_area")),
            "bedrooms": property_doc.get("bedrooms"), "parking_spaces": property_doc.get("parking_spaces"),
            "description": property_doc.get("description"),
            "construction_year": property_doc.get("construction_year"),
            "finish_standard": property_doc.get("finish_standard"),
            "construction_type": property_doc.get("construction_type_detail"),
            "occupancy_type": property_doc.get("occupancy_type"),
            "latitude": number(property_doc.get("latitude")), "longitude": number(property_doc.get("longitude")),
            "appraisal_value": number(event.get("appraisal_value")),
            "auction_price": number(event.get("minimum_sale_value")),
            "auction_modality": event.get("modality"), "source_url": event.get("source_url"),
        }
        return subject

    async def _find_rows(self, query: dict, cutoff: datetime):
        query = {**query, "transaction_date": {"$gte": cutoff}}
        cursor = self.transactions.find(query, {"raw_data": 0}).sort("transaction_date", -1).limit(MAX_CANDIDATES)
        rows = [row async for row in cursor]
        neighborhood_query = query.get("normalized_neighborhood")
        allowed_neighborhoods = neighborhood_query.get("$in") if isinstance(neighborhood_query, dict) else None
        if allowed_neighborhoods is not None:
            allowed = set(allowed_neighborhoods)
            rows = [row for row in rows if row.get("normalized_neighborhood") in allowed]
        return rows

    def _valid_candidates(self, rows, subject, tolerance, now, discarded):
        target_area = number(subject.get("private_area"))
        low = target_area * (Decimal(1) - tolerance) if target_area else None
        high = target_area * (Decimal(1) + tolerance) if target_area else None
        valid = []
        for row in rows:
            value, area = number(row.get("declared_value")), number(row.get("comparison_area"))
            reason = None
            if value is None or value <= 0:
                reason = "invalid_declared_value"
            elif row.get("property_category") != subject.get("property_category") or not row.get("property_category"):
                reason = "different_or_unknown_property_type"
            elif area is None or area <= 0:
                reason = row.get("area_exclusion_reason") or "invalid_or_partial_area"
            elif low is not None and high is not None and not low <= area <= high:
                reason = "outside_area_tolerance"
            if reason:
                discarded[reason] += 1
                continue
            valid.append(row)
        return valid

    async def _geocode(self, subject, rows, now):
        subject_point = await resolve_coordinates(
            subject, _building_key(subject.get("address"), subject.get("property_id")), subject.get("neighborhood"),
            subject.get("city"), subject.get("uf"), self.geocodes, self._geocode_client,
        )
        if not subject_point:
            return None, {}, 0

        unique = {}
        for row in sorted(rows, key=lambda item: (
            item.get("normalized_neighborhood") != subject.get("normalized_neighborhood"),
            item.get("usage_zone") != subject.get("usage_zone"),
            abs((number(item.get("comparison_area")) or Decimal(0)) - (number(subject.get("private_area")) or Decimal(0))),
            -item.get("transaction_date", now).timestamp() if isinstance(item.get("transaction_date"), datetime) else 0,
        )):
            if not row.get("address"):
                continue
            key = _building_key(row.get("address"), row.get("fingerprint"))
            if key and key not in unique:
                unique[key] = row
        distances = {}
        lookups = 0
        candidate_lookup_limit = MAX_LOOKUPS_PER_ANALYSIS - 1  # reserve one request for the Caixa subject
        for key, row in list(unique.items())[:candidate_lookup_limit]:
            if self.progress:
                await self.progress(f"Localizando comparáveis: {lookups + 1}/{min(len(unique), candidate_lookup_limit)} endereços")
            point = await resolve_coordinates(
                row, key, row.get("neighborhood"), "Belo Horizonte", "MG",
                self.geocodes, self._geocode_client,
            )
            lookups += 1
            if point:
                distances[key] = distance_km(subject_point, point)
        return subject_point, distances, lookups + 1

    async def analyze(self, subject: dict[str, Any], importer_summary: dict[str, Any] | None = None):
        missing = [key for key in ("city", "uf", "neighborhood", "property_type", "private_area",
                                   "construction_year", "finish_standard", "construction_type", "occupancy_type")
                   if subject.get(key) is None]
        if normalize_text(subject.get("city")) not in {"BELO HORIZONTE", "BELO HORIZONTE MG"} or normalize_text(subject.get("uf")) != "MG":
            return self._insufficient(subject, missing, "A base ITBI consultada cobre somente Belo Horizonte/MG.", importer_summary)
        area = number(subject.get("private_area"))
        if not area or area <= 0 or not subject.get("property_category"):
            return self._insufficient(subject, missing, "Tipo e área privativa válidos são necessários para selecionar comparáveis.", importer_summary)

        now = datetime.now()
        neighborhood = subject.get("normalized_neighborhood")
        territory = regional_for_neighborhood(subject.get("neighborhood"))
        discarded = Counter()
        discarded_examples = []
        group_candidates = {"same_neighborhood": [], "nearby": [], "expanded_region": [], "city_reference": []}
        group_periods = {"same_neighborhood": None, "nearby": None, "expanded_region": None, "city_reference": 5}
        area_tolerance_used = None
        period_used = None
        excluded_outliers = []
        geography_searched = False

        self._geocode_client = None
        try:
            # Exhaust progressively wider area bands in the subject neighborhood first.
            same_rows = []
            for years in (3, 5):
                cutoff = now - timedelta(days=365 * years)
                rows = await self._find_rows({"normalized_neighborhood": neighborhood}, cutoff)
                if not subject.get("usage_zone"):
                    zone_counts = Counter(str(row.get("usage_zone")).strip() for row in rows if row.get("usage_zone"))
                    if zone_counts:
                        subject["usage_zone"] = zone_counts.most_common(1)[0][0]
                candidates = self._valid_candidates(rows, subject, Decimal("10"), now, Counter())
                for tolerance in AREA_BANDS:
                    low, high = area * (1 - tolerance), area * (1 + tolerance)
                    in_band = [row for row in candidates if low <= number(row.get("comparison_area")) <= high]
                    band_comps = [item for row in in_band if (item := _prepare_comparable(subject, row, "same_neighborhood", None, now))]
                    band_comps, outliers = _without_outliers(band_comps)
                    if len(band_comps) >= MIN_COMPARABLES or (years == 5 and tolerance == AREA_BANDS[-1]):
                        same_rows = band_comps
                        area_tolerance_used = int(tolerance * 100)
                        period_used = years
                        group_periods["same_neighborhood"] = years
                        discarded.update({"outside_1.5_iqr_price_per_sqm": len(outliers)})
                        discarded["outside_selected_area_band"] += len(candidates) - len(in_band)
                        excluded_outliers.extend(outliers)
                        break
                if len(same_rows) >= MIN_COMPARABLES or (period_used == 5 and area_tolerance_used == 40):
                    break
            group_candidates["same_neighborhood"] = _cap_building_weights(_limit_similar_by_building(same_rows))

            cutoff_5y = now - timedelta(days=365 * 5)
            city_rows = await self._find_rows({
                "property_category": subject["property_category"],
                "normalized_neighborhood": {"$in": list(territory["neighborhoods"])},
            }, cutoff_5y)
            city_valid = self._valid_candidates(city_rows, subject, Decimal("0.40"), now, discarded)
            area_low, area_high = area * Decimal("0.60"), area * Decimal("1.40")
            city_valid = [row for row in city_valid if area_low <= number(row.get("comparison_area")) <= area_high]
            group_candidates["city_reference"] = _cap_building_weights(_limit_similar_by_building([
                item for row in city_valid
                if row.get("normalized_neighborhood") != neighborhood
                if (item := _prepare_comparable(subject, row, "city_reference", None, now))
            ]))

            should_geocode = self.geocodes is not None
            if should_geocode:
                geography_searched = True
                self._geocode_client = httpx.AsyncClient(timeout=httpx.Timeout(12, connect=5), follow_redirects=True)
                subject_point, distances, geocode_count = await self._geocode(subject, city_valid, now)
            else:
                subject_point, distances, geocode_count = None, {}, 0
            try:
                if subject_point:
                    for item in group_candidates["same_neighborhood"]:
                        item["distance_km"] = distances.get(item["building_id"])
                        item["distance_to_subject_km"] = item["distance_km"]
                    near_rows, region_rows = [], []
                    for row in city_valid:
                        key = _building_key(row.get("address"), row.get("fingerprint"))
                        km = distances.get(key)
                        if km is None or row.get("normalized_neighborhood") == neighborhood:
                            continue
                        if km <= NEARBY_MAX_KM:
                            near_rows.append((row, km))
                        elif km <= REGION_MAX_KM and row.get("usage_zone") and row.get("usage_zone") == subject.get("usage_zone"):
                            region_rows.append((row, km))
                        nearby = [_prepare_comparable(subject, row, "nearby", km, now) for row, km in near_rows]
                        nearby, nearby_outliers = _without_outliers([item for item in nearby if item])
                        recent_cutoff = now - timedelta(days=365 * 3)
                        near_recent = [item for item in nearby if item.get("transaction_date") and datetime.fromisoformat(item["transaction_date"]) >= recent_cutoff]
                        if len(near_recent) >= MIN_COMPARABLES:
                            nearby, group_periods["nearby"] = near_recent, 3
                        else:
                            group_periods["nearby"] = 5
                        group_candidates["nearby"] = _cap_building_weights(_limit_similar_by_building(nearby))
                        excluded_outliers.extend(nearby_outliers)
                        expanded = [_prepare_comparable(subject, row, "expanded_region", km, now) for row, km in region_rows]
                        expanded, region_outliers = _without_outliers([item for item in expanded if item])
                        region_recent = [item for item in expanded if item.get("transaction_date") and datetime.fromisoformat(item["transaction_date"]) >= recent_cutoff]
                        if len(region_recent) >= MIN_COMPARABLES:
                            expanded, group_periods["expanded_region"] = region_recent, 3
                        else:
                            group_periods["expanded_region"] = 5
                        group_candidates["expanded_region"] = _cap_building_weights(_limit_similar_by_building(expanded))
                        excluded_outliers.extend(region_outliers)
                        discarded.update({"outside_1.5_iqr_nearby": len(nearby_outliers), "outside_1.5_iqr_region": len(region_outliers)})
                else:
                    geocode_count = 0
            finally:
                if getattr(self, "_geocode_client", None):
                    await self._geocode_client.aclose()
                    self._geocode_client = None
            if group_periods["nearby"] is None:
                group_periods["nearby"] = group_periods["expanded_region"] = period_used or 5

            primary_tier = None
            for tier in ("same_neighborhood", "nearby", "expanded_region"):
                if group_candidates[tier]:
                    primary_tier = tier
                    break
            selected = group_candidates.get(primary_tier, []) if primary_tier else []
            confidence = _quality(selected, primary_tier or "city_reference")
            primary_period = group_periods.get(primary_tier) or period_used or 5
            primary_area_band = area_tolerance_used or (40 if primary_tier else None)
            primary_stats = _stats(selected, area, primary_period, confidence)
            group_summaries = {}
            for tier, rows in group_candidates.items():
                group_confidence = _quality(rows, tier)
                group_summaries[tier] = _stats(rows, area, group_periods[tier] or period_used or 5, group_confidence)
                if tier in {"nearby", "expanded_region"} and not geography_searched and len(group_candidates["same_neighborhood"]) >= MIN_COMPARABLES:
                    group_summaries[tier]["search_status"] = "not_searched_local_sample_sufficient"
                elif tier in {"nearby", "expanded_region"} and geography_searched and not geocode_count:
                    group_summaries[tier]["search_status"] = "geocoding_unavailable"
                else:
                    group_summaries[tier]["search_status"] = "searched"

            for item in selected:
                weight = number(item.get("normalized_weight")) or Decimal(0)
                item["effective_weight_percent"] = _json_decimal(weight * 100)
                item["distance_to_subject_km"] = item.get("distance_km")
            if primary_tier is None:
                message = "Dados insuficientes para estimar o valor de mercado com confiabilidade. Não foram misturados bairros distantes na estimativa principal."
            else:
                message = None

            discarded_examples = []
            estimate = primary_stats.get("weighted_estimated_value") if primary_tier else None
            return {
                "subject": self._json_subject(subject),
                "available_characteristics": [key for key, value in subject.items() if value is not None],
                "missing_characteristics": missing,
                "criteria": {
                    "property_type": subject.get("property_category"),
                    "neighborhood": subject.get("neighborhood"),
                    "area_sqm": _json_decimal(area), "area_tolerance_percent": primary_area_band,
                    "area_tolerance_bands": [20, 30, 40], "max_comparables_per_group": MAX_COMPARABLES_PER_GROUP,
                    "transaction_period_years": period_used,
                    "geographic_expansion": primary_tier,
                    "location_priority": ["same_neighborhood", "nearby", "expanded_region", "city_reference"],
                    "similarity_weights": {key: _json_decimal(value * 100) for key, value in SIMILARITY_WEIGHTS.items()},
                    "same_neighborhood_comparables": len(group_candidates["same_neighborhood"]),
                    "regional_name": territory["regional"],
                    "regional_code": territory["code"],
                    "regional_neighborhoods": list(territory["neighborhoods"]),
                    "regional_filter_explanation": (
                        f"A busca do ITBI foi restrita aos bairros do grupo {territory['code']} ({territory['regional']})."
                        if territory["code"] else
                        "O bairro não foi encontrado no mapa de regionais; a busca ficou restrita ao próprio bairro."
                    ),
                    "candidates_found": len(city_rows), "valid_comparables_used": len(selected),
                    "discarded_by_reason": dict(discarded), "discarded_examples": discarded_examples,
                    "geocoding": {"provider": "OpenStreetMap Nominatim", "addresses_looked_up": geocode_count,
                                  "cached_coordinates_used": True, "max_lookups_per_analysis": MAX_LOOKUPS_PER_ANALYSIS,
                                  "explanation": "Geocodificação sob demanda, limitada a 1 consulta por segundo e com cache persistido."},
                    "expansion_explanation": "A expansão geográfica ocorre somente entre bairros do mesmo grupo regional do imóvel. Bairros próximos exigem distância calculada por coordenadas (até 3 km); a região ampliada exige até 5 km e zona de uso coincidente. Zoneamento sozinho não torna um bairro próximo.",
                    "building_weight_policy": "O peso bruto do edifício é a similaridade média multiplicada pela raiz quadrada do número de transações; isso reduz o efeito de registros correlacionados sem dar peso igual automático a prédios com quantidades diferentes. Com quatro ou mais edifícios, o peso agregado de cada um é limitado a 25%.",
                    "weighting_formula": "Peso bruto do registro = soma(score do critério × peso do critério disponível); o peso bruto agregado do edifício é ajustado pela raiz quadrada de suas transações; componentes ausentes têm peso redistribuído; pesos finais normalizados somam 1. A estimativa usa preço/m² ponderado × área privativa do imóvel analisado.",
                    "geographic_groups": group_summaries,
                    "message": message,
                    "value_basis": "Valor Declarado nominal do ITBI; Valor Base de Cálculo é separado e não participa do cálculo.",
                    "area_policy": "Usa Área Adquirida (Unidades Somadas); Área Construída Adquirida só com fração ideal >= 0,95.",
                    "excluded_outliers": excluded_outliers,
                },
                "statistics": primary_stats,
                "estimated_value": {
                    "weighted": estimate,
                    "by_mean": primary_stats.get("mean_estimated_value") if primary_tier else None,
                    "by_median": primary_stats.get("median_estimated_value") if primary_tier else None,
                    "range": primary_stats.get("estimated_value_range") if primary_tier else {"low": None, "high": None},
                    "weighted_price_per_sqm": primary_stats.get("weighted_price_per_sqm") if primary_tier else None,
                    "currency_note": "Valores nominais das transações, sem atualização monetária.",
                },
                "confidence": confidence if primary_tier else {"level": "baixa", "basis": message},
                "data_updated_at": (importer_summary or {}).get("completed_at"),
                "primary_geographic_group": primary_tier,
                "comparables": selected,
                "reference_comparables": group_candidates["city_reference"][:100],
                "limitations": self._limitations(subject, selected, primary_tier),
            }
        finally:
            if getattr(self, "_geocode_client", None):
                await self._geocode_client.aclose()
                self._geocode_client = None

    @staticmethod
    def _json_subject(subject):
        return {key: _json_decimal(value) if isinstance(value, Decimal) else value
                for key, value in subject.items() if key != "normalized_neighborhood"}

    @staticmethod
    def _limitations(subject, comparables, primary_tier):
        limitations = [
            "A data do ITBI é a data de quitação e pode ser posterior à negociação.",
            "Valores nominais, sem correção monetária.",
            "Área construída adquirida sem área somada de unidades e sem fração integral confirmada não é usada como área total da unidade.",
            "Coordenadas obtidas por geocodificação podem representar o logradouro, não a porta exata; a distância é aproximada.",
            "Padrão construtivo só é pontuado quando os dados da Caixa e do ITBI estão disponíveis em ambos.",
        ]
        if subject.get("private_area") is None:
            limitations.append("A Caixa não informou área privativa; não é possível estimar valor total.")
        if len(comparables) < MIN_COMPARABLES or primary_tier is None:
            limitations.append("Dados insuficientes para estimar o valor de mercado com confiabilidade.")
        return limitations

    def _insufficient(self, subject, missing, message, importer_summary):
        blank = _stats([], number(subject.get("private_area")), 0, {"level": "baixa", "basis": message})
        return {
            "subject": self._json_subject(subject), "available_characteristics": [key for key, value in subject.items() if value is not None],
            "missing_characteristics": missing,
            "criteria": {"message": message, "candidates_found": 0, "valid_comparables_used": 0, "discarded_by_reason": {}, "geographic_groups": {}},
            "statistics": blank,
            "estimated_value": {"weighted": None, "weighted_price_per_sqm": None, "by_mean": None, "by_median": None, "range": {"low": None, "high": None}},
            "confidence": {"level": "baixa", "basis": message},
            "data_updated_at": (importer_summary or {}).get("completed_at"),
            "primary_geographic_group": None, "comparables": [], "reference_comparables": [],
            "limitations": [message],
        }
