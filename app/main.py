import asyncio
import logging

from app.collectors.source_manager import sync_sources
from app.config import settings
from app.processors.pipeline import collect_and_process
from app.safe_mode import is_worker_safe_mode
from app.scheduler.jobs import build_scheduler, reconcile_interrupted_jobs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

async def main():
    if is_worker_safe_mode():
        logging.warning(
            "Worker safe mode is active (APP_ENV=%s): suppressing sync_sources, "
            "reconcile_interrupted_jobs and collect_and_process at startup.",
            settings.app_env,
        )
    else:
        await sync_sources()
        await reconcile_interrupted_jobs()
        try:
            await collect_and_process()
        except Exception:
            logging.exception("Initial collection failed.")
    scheduler = build_scheduler()
    scheduler.start()
    logging.info("Scheduler started.")
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        scheduler.shutdown()

if __name__ == "__main__":
    asyncio.run(main())
