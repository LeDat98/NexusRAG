"""
Standalone ingestion worker.

    python -m app.worker            # run forever
    python -m app.worker --once     # drain due jobs, then exit

Run it next to the API with NEXUSRAG_INGESTION_WORKER_ENABLED=false on the API
to move parsing/embedding off the web process, or run several of them: jobs are
claimed with SKIP LOCKED, so workers never process the same job twice.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal

from app.core.database import engine
from app.services.ingestion_queue import IngestionWorker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("nexusrag.worker")


async def main(once: bool) -> None:
    import app.models  # noqa: F401  (register all mappers)
    from app.core import instance

    await instance.load(engine)  # same per-database data paths as the API

    worker = IngestionWorker()
    try:
        if once:
            await worker.recover_stale()
            await worker.run_until_idle(timeout=24 * 3600)
            return

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:  # pragma: no cover (Windows)
                pass
        worker.start()
        await stop.wait()
        logger.info("Shutdown requested; requeueing unfinished jobs")
        await worker.stop()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NexusRAG ingestion worker")
    parser.add_argument("--once", action="store_true", help="process due jobs and exit")
    asyncio.run(main(parser.parse_args().once))
