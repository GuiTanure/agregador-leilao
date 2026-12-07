"""Independent worker for MongoDB-persisted market-analysis jobs."""
import asyncio
import logging
import os
import socket
from uuid import uuid4

from app import db
from app.services.market_analysis_jobs import claim_analysis_job, run_analysis_job

logger = logging.getLogger(__name__)


async def run_worker():
    await db.initialize_mongodb()
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:8]}"
    logger.info("Market-analysis worker started: %s", worker_id)
    try:
        while True:
            job = await claim_analysis_job(worker_id)
            if job is None:
                await asyncio.sleep(1)
                continue
            logger.info("Processing analysis job %s", job["_id"])
            try:
                await run_analysis_job(job)
            except Exception:
                logger.exception("Unexpected failure while processing analysis job %s", job["_id"])
                await asyncio.sleep(1)
    finally:
        db.client.close()


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Market-analysis worker stopped")


if __name__ == "__main__":
    main()
