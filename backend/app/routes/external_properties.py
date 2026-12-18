import asyncio
import logging
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.services.caixa_csv_catalog import csv_cities, csv_file_status, csv_neighborhoods, csv_states, search_csv_properties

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
SAO_PAULO = timezone(timedelta(hours=-3), name="America/Sao_Paulo")


def _plain_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _slug(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _plain_text(value)).strip("-")


def _auction_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            try:
                return datetime.strptime(value, "%d/%m/%Y").date()
            except ValueError:
                return None
    return None


async def _attach_saved_auction_dates(properties: list[dict]) -> None:
    property_ids = {
        re.sub(r"\D", "", str(item.get("id") or item.get("property_id") or ""))
        for item in properties
    }
    property_ids.discard("")
    if not property_ids:
        return
    try:
        import app.db as db_module

        cursor = db_module.auction_events_collection.find(
            {"property_id": {"$in": list(property_ids)}},
            {"property_id": 1, "modality": 1, "sale_date": 1, "auction_rounds": 1},
        )
        events_by_property: dict[str, list[dict]] = {}
        async for event in cursor:
            events_by_property.setdefault(str(event.get("property_id") or ""), []).append(event)

        today = datetime.now(SAO_PAULO).date()
        for item in properties:
            property_id = re.sub(r"\D", "", str(item.get("id") or item.get("property_id") or ""))
            requested_modality = _plain_text(item.get("modalidade"))
            candidates = events_by_property.get(property_id, [])
            if requested_modality:
                candidates = [event for event in candidates if (
                    _plain_text(event.get("modality")) == requested_modality
                    or ("sfi" in requested_modality and "sfi" in _plain_text(event.get("modality")))
                )]

            dates = []
            for event in candidates:
                for auction_round in event.get("auction_rounds") or []:
                    parsed = _auction_date(auction_round.get("sale_date"))
                    if parsed:
                        dates.append((parsed, auction_round.get("round"), auction_round.get("sale_time")))
                if not event.get("auction_rounds"):
                    parsed = _auction_date(event.get("sale_date"))
                    if parsed:
                        dates.append((parsed, None, None))

            upcoming = sorted((entry for entry in dates if entry[0] >= today), key=lambda entry: (entry[0], entry[1] or 0))
            if upcoming:
                parsed, round_number, sale_time = upcoming[0]
                item["nextAuctionDate"] = parsed.isoformat()
                item["nextAuctionRound"] = round_number
                item["nextAuctionTime"] = sale_time
    except Exception as error:
        logger.warning("Could not attach saved auction dates to listings (%s): %s", type(error).__name__, error)


def _sort_properties(properties: list[dict], order: str) -> None:
    if order == "preco-menor":
        def price_key(item):
            try:
                return float(item.get("preco"))
            except (TypeError, ValueError):
                return float("inf")

        properties.sort(key=price_key)
    elif order == "preco-maior":
        def reverse_price_key(item):
            try:
                return float(item.get("preco"))
            except (TypeError, ValueError):
                return float("-inf")

        properties.sort(key=reverse_price_key, reverse=True)
    elif order == "desconto":
        properties.sort(key=lambda item: float(item.get("desconto") or 0), reverse=True)
    elif order == "data-leilao":
        properties.sort(key=lambda item: (
            item.get("nextAuctionDate") is not None,
            item.get("nextAuctionDate") or "",
        ))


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
    bairro: str | None = None,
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
            "uf": uf, "cidade": cidade, "bairro": bairro, "tipo": tipo, "modalidade": modalidade,
            "precoMin": precoMin, "precoMax": precoMax, "quartos": quartos,
            "vagas": vagas, "descontoMin": descontoMin, "financiamento": financiamento,
            "ordem": ordem, "pagina": pagina, "limite": limite,
        }.items() if value is not None and value != ""
    }

    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            global_sort = ordem in {"preco-menor", "preco-maior", "desconto", "data-leilao"} or bool(bairro)
            if fonte == "csv":
                data = search_csv_properties(
                    uf=uf, cidade=cidade, tipo=tipo, modalidade=modalidade,
                    preco_min=precoMin, preco_max=precoMax, quartos=quartos,
                    vagas=vagas, desconto_min=descontoMin, financiamento=financiamento,
                    ordem=None if global_sort else ordem,
                    pagina=1 if global_sort else pagina,
                    limite=1000000 if global_sort else limite,
                )
                enriched = data.get("resultados", [])
                for item in enriched:
                    candidates = image_candidates(str(item.get("id") or ""))
                    item["imageUrl"] = candidates[0] if candidates else None
                    item["imageUrls"] = candidates
            else:
                if global_sort:
                    enriched = []
                    remote_page = 1
                    remote_page_size = 50
                    remote_total = None
                    while remote_total is None or len(enriched) < remote_total:
                        remote_params = {
                            key: value for key, value in params.items()
                            if key not in {"pagina", "limite", "ordem", "bairro"}
                        }
                        remote_params.update({"pagina": remote_page, "limite": remote_page_size})
                        response = await client.get(f"{PUBLIC_API}/imoveis", params=remote_params)
                        response.raise_for_status()
                        page_data = response.json()
                        page_results = page_data.get("resultados", [])
                        if remote_total is None:
                            remote_total = int(page_data.get("total") or len(page_results))
                        if not page_results:
                            break
                        enriched.extend(page_results)
                        remote_page += 1
                    data = {"total": remote_total or len(enriched), "pagina": pagina, "limite": limite}
                else:
                    response = await client.get(f"{PUBLIC_API}/imoveis", params=params)
                    response.raise_for_status()
                    data = response.json()
                    enriched = data.get("resultados", [])

            if bairro:
                neighborhood_filter = _slug(bairro)
                enriched = [item for item in enriched if _slug(item.get("bairro")) == neighborhood_filter]
                data["total"] = len(enriched)

            await _attach_saved_auction_dates(enriched)
            if global_sort:
                _sort_properties(enriched, ordem)
                total = int(data.get("total") or len(enriched))
                start = (pagina - 1) * limite
                enriched = enriched[start:start + limite]
                data.update({"total": total, "pagina": pagina, "limite": limite})
            else:
                data.setdefault("total", len(enriched))
                data.setdefault("pagina", pagina)
                data.setdefault("limite", limite)
            if fonte == "api":
                enriched = await asyncio.gather(*(find_image_url(client, item) for item in enriched))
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


@router.get("/bairros")
async def get_public_neighborhoods(
    uf: str = Query(..., min_length=2, max_length=2),
    cidade: str = Query(..., min_length=1),
    fonte: str = Query("api"),
):
    if fonte.lower() == "csv":
        return csv_neighborhoods(uf, cidade)
    neighborhoods: dict[str, dict] = {}
    async with httpx.AsyncClient(timeout=20) as client:
        page = 1
        total = None
        while total is None or (page - 1) * 50 < total:
            response = await client.get(f"{PUBLIC_API}/imoveis", params={
                "uf": uf.upper(), "cidade": cidade, "pagina": page, "limite": 50,
            })
            response.raise_for_status()
            payload = response.json()
            properties = payload.get("resultados", [])
            total = int(payload.get("total") or len(properties)) if total is None else total
            for item in properties:
                name = str(item.get("bairro") or "").strip()
                slug = _slug(name)
                if name and slug:
                    neighborhood = neighborhoods.setdefault(slug, {"slug": slug, "nome": name, "total": 0})
                    neighborhood["total"] += 1
            if not properties:
                break
            page += 1
    values = sorted(neighborhoods.values(), key=lambda item: _plain_text(item["nome"]))
    return {"uf": uf.upper(), "cidade": cidade, "total": len(values), "bairros": values}
