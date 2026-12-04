from fastapi import APIRouter, HTTPException, Query
from starlette.responses import JSONResponse

from app.scraper.caixa_api import fetch_listings

router = APIRouter(prefix="/scraper", tags=["scraper"])


@router.post("/scrape")
async def run_caixa_scrape(
    page: int = Query(1, ge=1),
    limit: int = Query(100, ge=1, le=100),
    uf: str | None = None,
    city: str | None = Query(None, alias="cidade"),
    property_type: str | None = Query(None, alias="tipo"),
    modality: str | None = Query(None, alias="modalidade"),
):
    """Import one API page into MongoDB; call subsequent pages for a backfill."""
    import app.db as db_module
    from app.services.property_service import PropertyService

    property_service = PropertyService(
        db_module.properties_collection,
        db_module.auction_events_collection,
        db_module.price_history_collection,
        db_module.raw_listings_collection,
    )

    try:
        await property_service.ensure_indexes()
        properties, source_page = await fetch_listings(page=page, limit=limit, filters={
            key: value for key, value in {
                "uf": uf, "cidade": city, "tipo": property_type, "modalidade": modality,
            }.items() if value is not None
        })

        processed = 0
        incomplete = 0
        partial = 0
        for property_data in properties:
            result = await property_service.ingest(property_data)
            processed += result["processing_status"] == "processed"
            incomplete += result["processing_status"] == "incomplete"
            partial += result["processing_status"] == "partial"

        return JSONResponse(content={
            "status": "success",
            "message": "API listings collected and stored in MongoDB.",
            "count": len(properties),
            "processed": processed,
            "incomplete": incomplete,
            "partial": partial,
            "total_available": source_page.get("total"),
            "page": source_page.get("pagina", page),
            "page_size": source_page.get("limite", limit),
            "list_generated_at": source_page.get("listaGeradaEm"),
        })
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
