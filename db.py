from motor.motor_asyncio import AsyncIOMotorClient
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name("backend") / ".env")

MONGO_DETAILS = os.getenv("MONGO_DETAILS") or os.getenv("MONGO_URL", "mongodb://localhost:27017")
DATABASE_NAME = os.getenv("DB_NAME", "agregador-leilao")
client = AsyncIOMotorClient(MONGO_DETAILS)
database = client[DATABASE_NAME]
properties_collection = database.get_collection('properties')
