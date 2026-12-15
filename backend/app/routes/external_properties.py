import asyncio
import logging
import time
from urllib.parse import quote, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.services.caixa_csv_catalog import csv_cities, csv_file_status, csv_states, search_csv_properties

router = APIRouter(prefix="/api", tags=["public-properties"])
logger = logging.getLogger(__name__)

PUBLIC_API = "https://www.imoveisleilaobrasil.com.br/api"
CAIXA_ORIGIN = "https://venda-imoveis.caixa.gov.br"
IMAGE_URL_PATTERNS = ("{origin}/fotos/F{property_id}21.jpg",)
IMAGE_CHECK_TIMEOUT = 8.0
IMAGE_CACHE_TTL = 6 * 60 * 60
_image_validation_cache: dict[str, tuple[float, str | None]] = {}
CAIXA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Referer": f"{CAIXA_ORIGIN}/",
}


def image_candidates(property_id: str) -> list[str]:
    """Build candidate URLs; extend IMAGE_URL_PATTERNS to support more formats."""
    normalized_id = "".join(char for char in str(property_id) if char.isdigit())
    if not normalized_id:
        return []
    return [pattern.format(origin=CAIXA_ORIGIN, property_id=normalized_id) for pattern in IMAGE_URL_PATTERNS]


async def verified_image_url(client: httpx.AsyncClient, image_url: str) -> str | None:
    now = time.monotonic()
    cached = _image_validation_cache.get(image_url)
    if cached and cached[0] > now:
        return cached[1]

    verified_url = None
    try:
        async with client.stream("GET", image_url, headers=CAIXA_HEADERS, timeout=IMAGE_CHECK_TIMEOUT) as response:
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            if response.status_code == 200 and content_type.startswith("image/"):
                verified_url = image_url
    except httpx.HTTPError:
        pass

    _image_validation_cache[image_url] = (now + IMAGE_CACHE_TTL, verified_url)
    return verified_url


async def find_image_url(client: httpx.AsyncClient, property_data: dict) -> dict:
    """Add an image only when its candidate URL passes HTTP and Content-Type checks."""
    property_id = property_data.get("id") or property_data.get("property_id")
    property_data["imageUrl"] = None
    property_data["imageUrls"] = []
    if not property_id:
        return property_data

    for candidate in image_candidates(str(property_id)):
        verified_url = await verified_image_url(client, candidate)
        if verified_url:
            property_data["imageUrl"] = verified_url
            property_data["imageUrls"] = [verified_url]
            property_data["imageProxyUrl"] = f"/api/imagem?url={quote(verified_url, safe='')}"
            property_data["imageProxyUrls"] = [property_data["imageProxyUrl"]]
            break
    return property_data


@router.get("/imoveis")
async def get_public_properties(
    uf: str | None = None,
    cidade: str | None = None,
    tipo: str | None = None,
    modalidade: str | None = None,
    precoMin: float | None = None,
    precoMax: float | None = None,
    quartos: int | None = Query(None, ge=0),
    vagas: int | None = Query(None, ge=0),
    descontoMin: float | None = Query(None, ge=0),
    financiamento: str | None = None,
    ordem: str | None = None,
    pagina: int = Query(1, ge=1),
    limite: int = Query(20, ge=1, le=50),
    fonte: str = Query("api"),
):
    fonte = fonte.lower()
    if fonte not in {"api", "csv"}:
        raise HTTPException(status_code=400, detail="Fonte inválida. Use 'api' ou 'csv'.")

    params = {
        key: value for key, value in {
            "uf": uf, "cidade": cidade, "tipo": tipo, "modalidade": modalidade,
            "precoMin": precoMin, "precoMax": precoMax, "quartos": quartos,
            "vagas": vagas, "descontoMin": descontoMin, "financiamento": financiamento,
            "ordem": ordem, "pagina": pagina, "limite": limite,
        }.items() if value is not None and value != ""
    }

    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            if fonte == "csv":
                data = search_csv_properties(
                    uf=uf, cidade=cidade, tipo=tipo, modalidade=modalidade,
                    preco_min=precoMin, preco_max=precoMax, quartos=quartos,
                    vagas=vagas, desconto_min=descontoMin, financiamento=financiamento,
                    ordem=ordem, pagina=pagina, limite=limite,
                )
            else:
                response = await client.get(f"{PUBLIC_API}/imoveis", params=params)
                response.raise_for_status()
                data = response.json()

            results = data.get("resultados", [])
            if fonte == "csv":
                enriched = []
                for item in results:
                    candidates = image_candidates(str(item.get("id") or ""))
                    item["imageUrl"] = candidates[0] if candidates else None
                    item["imageUrls"] = candidates
                    enriched.append(item)
            else:
                enriched = await asyncio.gather(
                    *(find_image_url(client, item) for item in results)
                )
            data["resultados"] = enriched
            return data
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Não foi possível consultar a API de imóveis.") from error

    except (OSError, ValueError) as error:
        logger.exception("Could not read Caixa CSV")
        raise HTTPException(status_code=500, detail="Não foi possível ler o CSV local da Caixa.") from error


@router.get("/imovel/{property_id}")
async def get_public_property(property_id: str):
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(f"{PUBLIC_API}/imovel/{property_id}")
            response.raise_for_status()
            property_data = response.json()
            return await find_image_url(client, property_data)
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Não foi possível consultar o imóvel.") from error


@router.get("/imagem")
async def proxy_property_image(url: str):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != "venda-imoveis.caixa.gov.br" or not parsed.path.startswith("/fotos/"):
        raise HTTPException(status_code=400, detail="URL de imagem não permitida.")

    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            response = await client.get(url, headers=CAIXA_HEADERS)
            response.raise_for_status()
            media_type = response.headers.get("content-type", "image/jpeg").split(";")[0]
            return Response(content=response.content, media_type=media_type)
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Não foi possível carregar a imagem.") from error


@router.get("/ufs")
async def get_public_states(fonte: str = Query("api")):
    if fonte.lower() == "csv":
        return csv_states()
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(f"{PUBLIC_API}/ufs")
        response.raise_for_status()
        return response.json()


@router.get("/csv/status")
async def get_csv_status():
    return csv_file_status()


@router.get("/cidades/{uf}")
async def get_public_cities(uf: str, fonte: str = Query("api")):
    if fonte.lower() == "csv":
        return csv_cities(uf)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(f"{PUBLIC_API}/cidades/{uf}")
        response.raise_for_status()
        return response.json()
