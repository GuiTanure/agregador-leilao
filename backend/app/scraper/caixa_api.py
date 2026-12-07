"""Client and source-field mapping for the Imóveis Leilão Brasil public API."""
from typing import Any

import httpx


API_URL = "https://www.imoveisleilaobrasil.com.br/api/imoveis"


def map_listing(item: dict[str, Any]) -> dict[str, Any]:
    """Map only documented API fields; keep the exact response in raw_data."""
    return {
        "source": "Imóveis Leilão Brasil / Caixa",
        "caixa_id": item.get("id"),
        "property_type": item.get("tipo"),
        "uf": item.get("uf"),
        "city": item.get("cidade"),
        "neighborhood": item.get("bairro"),
        "address": item.get("endereco"),
        "description": item.get("descricao"),
        "private_area": item.get("areaPrivativa"),
        "total_area": item.get("areaTotal"),
        "land_area": item.get("areaTerreno"),
        "bedrooms": item.get("quartos"),
        "parking_spaces": item.get("vagas"),
        "latitude": item.get("latitude", item.get("lat")),
        "longitude": item.get("longitude", item.get("lon", item.get("lng"))),
        "appraisal_value": item.get("avaliacao"),
        "minimum_sale_value": item.get("preco"),
        "discount_percentage": item.get("desconto"),
        "sale_date": next((item[key] for key in ("sale_date", "auction_date", "auctionDate", "dataLeilao", "data_leilao") if item.get(key)), None),
        "modality": item.get("modalidade"),
        "modality_slug": item.get("modalidadeSlug"),
        "source_url": item.get("linkOficial") or item.get("url"),
        "raw_data": item,
    }


async def fetch_listings(page: int = 1, limit: int = 100, filters: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    params = {"pagina": page, "limite": limit, **(filters or {})}
    async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={
        "User-Agent": "agregador-leilao/1.0 (Caixa property history monitor)",
    }) as client:
        response = await client.get(API_URL, params=params)
        response.raise_for_status()
        payload = response.json()
    return [map_listing(item) for item in payload.get("resultados", [])], payload
