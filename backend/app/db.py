import os
from pathlib import Path

from motor.motor_asyncio import AsyncIOMotorClient

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
except ImportError:
    # Environment variables can still be supplied directly by the process/container.
    pass

MONGO_DETAILS = os.getenv("MONGO_DETAILS", "mongodb://localhost:27017")
MONGO_DETAILS_CONFIGURED = bool(os.getenv("MONGO_DETAILS"))
DATABASE_NAME = os.getenv("DB_NAME", "real_estate_auctions")
MONGO_CLIENT_CONFIG_ERROR = None
try:
    client = AsyncIOMotorClient(MONGO_DETAILS, serverSelectionTimeoutMS=5000)
except Exception as error:
    # Keep imports (and the API's startup diagnostics) available for malformed URIs.
    MONGO_CLIENT_CONFIG_ERROR = error
    client = AsyncIOMotorClient("mongodb://localhost:27017", serverSelectionTimeoutMS=5000)
database = client[DATABASE_NAME]
properties_collection = database.get_collection('properties')
auction_events_collection = database.get_collection('auction_events')
price_history_collection = database.get_collection('price_history')
raw_listings_collection = database.get_collection('raw_listings')
market_transactions_collection = database.get_collection('market_transactions')
market_data_imports_collection = database.get_collection('market_data_imports')
market_analyses_collection = database.get_collection('market_analyses')
market_geocodes_collection = database.get_collection('market_geocodes')


async def initialize_mongodb() -> None:
    """Verify MongoDB connectivity and create the collections through their indexes."""
    from app.services.property_service import PropertyService

    if MONGO_CLIENT_CONFIG_ERROR is not None:
        raise RuntimeError("MONGO_DETAILS is not a valid MongoDB connection URI") from MONGO_CLIENT_CONFIG_ERROR
    await client.admin.command("ping")
    service = PropertyService(
        properties_collection,
        auction_events_collection,
        price_history_collection,
        raw_listings_collection,
    )
    await service.ensure_indexes()
    from app.services.itbi_importer import ITBIImporter
    await ITBIImporter(market_transactions_collection, market_data_imports_collection).ensure_indexes()
    await market_analyses_collection.create_index([("property_id", 1), ("created_at", -1)])
    await market_analyses_collection.create_index([("status", 1), ("created_at", -1)])
    await market_geocodes_collection.create_index("status")
    await market_geocodes_collection.create_index("expires_at", expireAfterSeconds=0)
