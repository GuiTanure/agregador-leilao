import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from app.routes import external_properties, properties, scraper, price_history, market_analysis


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    import app.db as db_module

    try:
        await db_module.initialize_mongodb()
        logger.info("MongoDB ready: database=%s; collections and indexes ensured", db_module.DATABASE_NAME)
    except Exception as error:
        if db_module.MONGO_DETAILS_CONFIGURED:
            raise RuntimeError(
                "MongoDB initialization failed. Check MONGO_DETAILS, DB_NAME, Atlas Network Access, and database-user permissions."
            ) from error
        logger.warning(
            "MongoDB is not configured/reachable (%s); API started without database initialization.",
            type(error).__name__,
        )
    yield
    db_module.client.close()


app = FastAPI(lifespan=lifespan)

app.include_router(properties.router)
app.include_router(scraper.router)
app.include_router(external_properties.router)
app.include_router(price_history.router)
app.include_router(market_analysis.router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
