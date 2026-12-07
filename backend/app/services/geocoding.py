"""Small, cached, user-triggered geocoding for market comparables."""
import asyncio
from datetime import datetime, timedelta, timezone
import os
import re
import time
from typing import Any

import httpx

from app.services.itbi_importer import normalize_address, normalize_text

NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
USER_AGENT = os.getenv("GEOCODING_USER_AGENT", "agregador-leilao/1.0 (ITBI market analysis)")
MAX_LOOKUPS_PER_ANALYSIS = 30
_request_lock = asyncio.Lock()
_last_request_at = 0.0


def coordinate_pair(source: dict[str, Any] | None):
    source = source or {}
    latitude = source.get("latitude", source.get("lat"))
    longitude = source.get("longitude", source.get("lon", source.get("lng")))
    try:
        if hasattr(latitude, "to_decimal"):
            latitude = latitude.to_decimal()
        if hasattr(longitude, "to_decimal"):
            longitude = longitude.to_decimal()
        latitude, longitude = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    if latitude == 0 and longitude == 0:
        return None
    return latitude, longitude


def geocode_key(address: str | None, neighborhood: str | None, city: str | None, uf: str | None):
    parts = [normalize_address(address), normalize_text(neighborhood), normalize_text(city), normalize_text(uf)]
    key = "|".join(part for part in parts if part)
    return re.sub(r"\s+", " ", key).strip("|") or None


def _distance_km(origin: tuple[float, float], destination: tuple[float, float]) -> float:
    from math import asin, cos, radians, sin, sqrt

    lat1, lon1 = map(radians, origin)
    lat2, lon2 = map(radians, destination)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    value = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return 6371 * 2 * asin(sqrt(value))


async def _request_nominatim(query: str, client: httpx.AsyncClient):
    global _last_request_at
    async with _request_lock:
        wait_seconds = 1.05 - (time.monotonic() - _last_request_at)
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)
        try:
            response = await client.get(NOMINATIM_URL, params={
                "q": query, "format": "jsonv2", "addressdetails": 1,
                "limit": 1, "countrycodes": "br",
            }, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            response.raise_for_status()
            results = response.json()
            if not results:
                return None
            item = results[0]
            coordinates = coordinate_pair({"lat": item.get("lat"), "lon": item.get("lon")})
            if coordinates is None:
                return None
            details = item.get("address", {})
            named_city = normalize_text(details.get("city") or details.get("town") or details.get("municipality") or details.get("county"))
            if named_city and "BELO HORIZONTE" not in named_city:
                return None
            if not (-20.1 <= coordinates[0] <= -19.5 and -44.3 <= coordinates[1] <= -43.6):
                return None
            return {
                "latitude": coordinates[0], "longitude": coordinates[1],
                "display_name": item.get("display_name"),
                "osm_type": item.get("osm_type"), "osm_id": item.get("osm_id"),
                "geocoded_at": datetime.now(timezone.utc), "provider": "OpenStreetMap Nominatim",
            }
        except (httpx.HTTPError, ValueError):
            return None
        finally:
            _last_request_at = time.monotonic()


async def resolve_coordinates(
    source: dict[str, Any] | None, address: str | None, neighborhood: str | None,
    city: str | None, uf: str | None, cache_collection, client: httpx.AsyncClient,
):
    coordinates = coordinate_pair(source)
    if coordinates:
        return {"latitude": coordinates[0], "longitude": coordinates[1], "provider": "source"}

    key = geocode_key(address, neighborhood, city, uf)
    if not key:
        return None
    cached = await cache_collection.find_one({"_id": key})
    if cached:
        expiry = cached.get("expires_at")
        if expiry and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if cached.get("status") == "not_found" and expiry and expiry > datetime.now(timezone.utc):
            return None
        if cached.get("latitude") is not None and cached.get("longitude") is not None:
            return cached

    query = ", ".join(part for part in (address, neighborhood, city, "MG", "Brasil") if part)
    result = await _request_nominatim(query, client)
    if result:
        await cache_collection.update_one({"_id": key}, {"$set": {
            **result, "status": "resolved", "query": query,
        }}, upsert=True)
        return result

    await cache_collection.update_one({"_id": key}, {"$set": {
        "status": "not_found", "query": query,
        "checked_at": datetime.now(timezone.utc),
        "expires_at": datetime.now(timezone.utc) + timedelta(days=30),
    }}, upsert=True)
    return None


def distance_km(origin: dict[str, Any] | None, destination: dict[str, Any] | None):
    a, b = coordinate_pair(origin), coordinate_pair(destination)
    return _distance_km(a, b) if a and b else None
